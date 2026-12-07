import threading
import time
import unittest
from unittest import mock

import numpy as np

from App import voice_tts
from App.voice_conversation import HandsFree, Segmenter, split_wake, FRAME
from App.voice_tts import PiperSpeaker, speakable


class WakeWordTests(unittest.TestCase):
    def test_wake_word_and_command(self):
        self.assertEqual(split_wake('Verna, que horas são agora?'), (True, 'que horas são agora'))
        self.assertEqual(split_wake('Berna que horas são'), (True, 'que horas são'))
        self.assertEqual(split_wake('Verna.'), (True, ''))
        self.assertEqual(split_wake('Verna ok'), (True, ''))  # one word is not a command
        self.assertEqual(split_wake('vamos almoçar mais tarde'), (False, ''))
        self.assertEqual(split_wake('governança corporativa'), (False, ''))
        self.assertEqual(split_wake(''), (False, ''))


class SegmenterTests(unittest.TestCase):
    def stream(self, *parts):
        seg, out = Segmenter(), []
        audio = np.concatenate(parts).astype('float32')
        for start in range(0, len(audio) - FRAME + 1, FRAME):
            found = seg.push(audio[start:start + FRAME], 6)
            if found is not None:
                out.append(found)
        return out

    def quiet(self, seconds):
        return np.random.default_rng(1).normal(0, 0.002, int(16000 * seconds))

    def tone(self, seconds):
        t = np.arange(int(16000 * seconds)) / 16000
        return 0.2 * np.sin(2 * np.pi * 220 * t)

    def test_one_utterance_between_silences(self):
        found = self.stream(self.quiet(1), self.tone(1.5), self.quiet(1.5))
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(len(found[0]) / 16000, 1.5 + 0.8, delta=0.4)

    def test_silence_and_clicks_produce_nothing(self):
        self.assertEqual(self.stream(self.quiet(3)), [])
        self.assertEqual(self.stream(self.quiet(1), self.tone(0.03), self.quiet(1)), [])

    def test_long_speech_is_cut_at_the_limit(self):
        found = self.stream(self.quiet(0.5), self.tone(10), self.quiet(1))
        self.assertGreaterEqual(len(found), 1)
        self.assertLessEqual(len(found[0]) / 16000, 6.1)


class SpeakableTests(unittest.TestCase):
    def test_markdown_becomes_speech(self):
        text = speakable('## Título\n**Negrito** e `cmd`.\n```py\nprint(1)\n```\nVeja [docs](https://x.y) e https://a.b/c')
        self.assertNotIn('#', text)
        self.assertNotIn('*', text)
        self.assertNotIn('print(1)', text)
        self.assertIn('trecho de código', text)
        self.assertIn('docs', text)
        self.assertNotIn('https://', text)


class SpeakerStreamTests(unittest.TestCase):
    def setUp(self):
        self.spoken = []
        self.speaker = PiperSpeaker()
        patcher = mock.patch.object(self.speaker, '_enqueue', side_effect=lambda text: self.spoken.append(text)
                                    if speakable(text) else None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sentences_are_spoken_as_they_complete(self):
        self.speaker.feed('Olá, Hiro. Tudo')
        self.assertEqual(self.spoken, ['Olá, Hiro.'])
        self.speaker.feed(' certo? Sim')
        self.assertEqual(self.spoken, ['Olá, Hiro.', 'Tudo certo?'])
        self.speaker.finish('Olá, Hiro. Tudo certo? Sim, tudo.')
        self.assertEqual(self.spoken[-1], 'Sim, tudo.')

    def test_diverged_stream_speaks_the_final_text(self):
        self.speaker.feed('Vou procurar isso. ')
        with mock.patch.object(self.speaker, 'stop', wraps=self.speaker.stop) as stop:
            self.speaker.finish('Encontrei: são 15h.')
        stop.assert_called()
        self.assertEqual(self.spoken[-1], 'Encontrei: são 15h.')


class FakeSpeaker:
    def __init__(self):
        self.said, self.stopped, self.speaking = [], 0, False

    def say(self, text): self.said.append(text)
    def stop(self): self.stopped += 1
    def wait_idle(self, timeout=None): return True


class HandsFreeFlowTests(unittest.TestCase):
    def make(self, transcripts):
        self.commands, self.states = [], []
        self.speaker = FakeSpeaker()
        replies = iter(transcripts)
        hands = HandsFree(lambda audio, fast: next(replies), self.commands.append, self.speaker,
                          on_state=self.states.append)
        hands.wake_enabled = True
        hands.mode = 'waiting'
        return hands

    def run_pending(self, hands, mode):
        hands.pending.append((mode, np.zeros(16000, dtype='float32')))
        hands._process()

    def test_wake_word_with_command_sends_it(self):
        hands = self.make(['Verna, que horas são agora?'])
        self.run_pending(hands, 'waiting')
        self.assertEqual(self.commands, ['que horas são agora'])
        self.assertEqual(hands.mode, 'busy')

    def test_bare_wake_word_answers_and_listens(self):
        hands = self.make(['Verna.', 'abre a pasta de downloads'])
        self.run_pending(hands, 'waiting')
        self.assertEqual(self.speaker.said, ['Oi?'])
        self.assertEqual(hands.mode, 'listening')
        self.run_pending(hands, 'listening')
        self.assertEqual(self.commands, ['abre a pasta de downloads'])

    def test_other_speech_is_ignored(self):
        hands = self.make(['vamos almoçar mais tarde'])
        self.run_pending(hands, 'waiting')
        self.assertEqual(self.commands, [])
        self.assertEqual(hands.mode, 'waiting')

    def test_hotkey_interrupts_speech_and_listens(self):
        hands = self.make([])
        with mock.patch.object(hands, '_open_mic'):
            hands.hotkey()
        self.assertEqual(self.speaker.stopped, 1)
        self.assertEqual(hands.mode, 'listening')

    def test_follow_up_window_after_answer(self):
        hands = self.make([])
        hands.mode = 'busy'
        hands.answer_finished()
        for _ in range(50):
            if hands.mode == 'listening':
                break
            time.sleep(0.02)
        self.assertEqual(hands.mode, 'listening')
        self.assertIsNotNone(hands.deadline)

    def test_wake_word_ignored_while_verna_speaks(self):
        hands = self.make(['Verna, para tudo'])
        self.speaker.speaking = True
        hands.segmenter.push = mock.Mock(return_value=np.zeros(100, dtype='float32'))
        hands._audio(np.zeros((FRAME, 1), dtype='float32'), FRAME, None, None)
        hands.segmenter.push.assert_not_called()
        self.assertEqual(hands.pending, [])

    def test_disabled_by_default(self):
        hands = HandsFree(lambda *a: '', lambda *a: None, FakeSpeaker())
        self.assertEqual(hands.status(), {'wake_word': False, 'hotkey': False, 'state': 'off'})


import importlib.util

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None

@unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
class BridgeVoiceTests(unittest.TestCase):
    def bridge(self):
        from App.verna_ui_bridge import Api
        api = Api.__new__(Api)
        api._window = None
        api._mobile_event = lambda *a: None
        api.conversation_id_ativa = 7
        api._speaker = mock.Mock()
        api._handsfree = mock.Mock()
        api._voice_conversation = None
        return api

    def test_only_voice_turns_are_spoken(self):
        api = self.bridge()
        api._on_texto({'conversation_id': 7, 'kind': 'delta', 'text': 'Oi.'})
        api._speaker.feed.assert_not_called()
        api._voice_conversation = 7
        api._on_texto({'conversation_id': 7, 'kind': 'delta', 'text': 'Oi.'})
        api._on_texto({'conversation_id': 8, 'kind': 'delta', 'text': 'Outra conversa.'})
        api._speaker.feed.assert_called_once_with('Oi.')
        api._on_texto({'conversation_id': 7, 'kind': 'reset'})
        api._speaker.reset_stream.assert_called_once()

    def test_turn_end_finishes_speech_and_opens_follow_up(self):
        api = self.bridge()
        api._voice_conversation = 7
        api._voice_turn_finished(7, 'Pronto.')
        api._speaker.finish.assert_called_once_with('Pronto.')
        api._handsfree.answer_finished.assert_called_once()
        self.assertIsNone(api._voice_conversation)
        api._voice_turn_finished(7, 'De novo')
        api._speaker.finish.assert_called_once()


class VoiceCatalogTests(unittest.TestCase):
    def test_default_voice_is_listed_and_unknown_voice_rejected(self):
        self.assertIn(voice_tts.DEFAULT_VOICE, dict(voice_tts.VOICES))
        with self.assertRaises(ValueError):
            voice_tts.download('xx_XX-nope-low')

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
