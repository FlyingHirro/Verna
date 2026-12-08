"""Text the model shows before calling tools stays on screen; it never vanishes or gets swapped.

A full answer followed by a tool call (interactive_menu, a check, a completion call) used to be
erased by a stream 'reset': the answer appeared, disappeared, and was sometimes replaced.
"""
import json
import unittest
from unittest.mock import Mock, patch

from App.verna_core import VernaCore
from tools.llamacpp_backend.provider_client import ResponseView as ChatResponse

ANSWER = 'Here is the full answer, with every detail the user asked for.'


def chunk(content='', tool_calls=None, **kwargs):
    message = {'role': 'assistant', 'content': content}
    if tool_calls:
        message['tool_calls'] = tool_calls
    return ChatResponse(model='fixture', message=message, **kwargs)


def call(name, **arguments):
    return {'function': {'name': name, 'arguments': arguments}}


def native_round(text, calls=None):
    pieces = [chunk(text[:10]), chunk(text[10:])] if text else []
    if calls:
        pieces.append(chunk(tool_calls=calls))
    return pieces + [chunk(done=True, done_reason='stop')]


def json_round(text, calls=None):
    source = json.dumps({'response': text, 'tool_calls': [
        {'name': c['function']['name'], 'arguments': c['function']['arguments']} for c in calls or []]})
    return [chunk(source[i:i + 7]) for i in range(0, len(source), 7)] + [chunk(done=True, done_reason='stop')]


class StreamKeepTests(unittest.TestCase):
    def run_turn(self, rounds, *, json_mode=False, autonomous=False):
        events = []
        menu = Mock(return_value={'cancelled': False, 'answer': 'Yes', 'timed_out': False})
        core = VernaCore(None, persistir=False, on_texto=events.append, interact=menu)
        core._json_tool_mode = json_mode
        streams = iter(rounds)
        with patch('App.verna_core.inference_client') as factory, \
                patch.object(core, '_preparar_toolkit'), \
                patch.object(core, '_run_recorded_tool', side_effect=lambda name, args, run: run()):
            client = factory.return_value.__enter__.return_value
            client.chat.side_effect = lambda *a, **k: (piece for piece in next(streams))
            send = core.enviar_mensagem_autonoma if autonomous else core.enviar_mensagem
            result = send('Answer me, then ask before going on.')
        return result, [(e['kind'], e['text']) for e in events if e['kind'] in ('delta', 'reset', 'keep')]

    @staticmethod
    def screen(events):
        """What a client shows: kept text plus the live preview, as the UIs apply the events."""
        kept, live = [], ''
        for kind, text in events:
            if kind == 'delta':
                live += text
            elif kind == 'reset':
                live = ''
            elif kind == 'keep':
                kept.append(live)
                live = ''
        return kept, live

    def test_answer_before_a_tool_call_stays_on_screen(self):
        for json_mode, make in ((False, native_round), (True, json_round)):
            with self.subTest(json=json_mode):
                result, events = self.run_turn([
                    make(ANSWER, [call('interactive_menu', question='Go on?', options=['Yes', 'No'])]),
                    make('Going on, then.')], json_mode=json_mode)
                self.assertEqual(result, 'Going on, then.')
                self.assertIn(('keep', ''), events)
                kept, _ = self.screen(events)
                self.assertEqual(kept, [ANSWER])

    def test_lone_completion_ends_with_the_fuller_text_shown(self):
        for json_mode, make in ((False, native_round), (True, json_round)):
            with self.subTest(json=json_mode):
                result, events = self.run_turn([
                    make(ANSWER, [call('concluir_tarefa_autonoma', resumo='Done.', status='completed')])],
                    json_mode=json_mode)
                self.assertEqual(result, ANSWER)
                self.assertNotIn(('keep', ''), events)  # The final answer replaces the preview with itself.

    def test_lone_completion_keeps_a_fuller_resumo(self):
        result, _ = self.run_turn([
            native_round('Done.', [call('concluir_tarefa_autonoma', resumo=ANSWER, status='completed')])])
        self.assertEqual(result, ANSWER)

    def test_text_refused_by_the_stop_hook_stays(self):
        hook = Mock(side_effect=['Run the tests first.', None])
        events_turn = [native_round(ANSWER), native_round('Tests pass. ' + ANSWER)]
        with patch.object(VernaCore, '_stop_hook_reason', hook):
            result, events = self.run_turn(events_turn)
        self.assertEqual(result, 'Tests pass. ' + ANSWER)
        self.assertEqual(self.screen(events)[0], [ANSWER])

    def test_autonomous_completion_uses_the_fuller_text_shown(self):
        result, _ = self.run_turn([
            native_round(ANSWER, [call('concluir_tarefa_autonoma', resumo='Done.', status='completed')])],
            autonomous=True)
        self.assertEqual(result, ANSWER)

    def test_whitespace_before_a_call_is_not_kept(self):
        events = []
        core = VernaCore(None, persistir=False, on_texto=events.append)
        core._acumular_stream((p for p in native_round('  \n', [call('time_flow', action='now')])),
                              {'role': 'assistant', 'content': ''}, {}, {'thinking_chars': 0})
        self.assertEqual(events[-1]['kind'], 'reset')


from tests.inference_isolation import isolate_module  # noqa: E402

isolate_module(globals())
