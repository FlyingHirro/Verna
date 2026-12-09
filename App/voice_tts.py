"""Neural speech with Piper: on-demand voice download and streamed, interruptible playback.

Text arrives as the reply streams; complete sentences are synthesized and
played while the rest is still being generated. ``stop()`` interrupts at once
(barge-in). Markdown, code and links are reduced to speakable text.
"""
import queue
import re
import threading

from tools.toolkit_support import DATA_DIR

VOICE_DIR = DATA_DIR / 'piper-voices'
DEFAULT_VOICE = 'pt_BR-faber-medium'
# Brazilian Portuguese voices (all male in the Piper catalog) and natural US English female voices.
VOICES = [
    ('pt_BR-faber-medium', 'Faber · português (Brasil), masculina'),
    ('pt_BR-cadu-medium', 'Cadu · português (Brasil), masculina'),
    ('pt_BR-jeff-medium', 'Jeff · português (Brasil), masculina'),
    ('en_US-amy-medium', 'Amy · inglês (EUA), feminina'),
    ('en_US-kristin-medium', 'Kristin · inglês (EUA), feminina'),
    ('en_US-lessac-medium', 'Lessac · inglês (EUA), feminina'),
    ('en_US-ljspeech-high', 'LJSpeech · inglês (EUA), feminina, alta qualidade'),
]
_SENTENCE_END = re.compile(r'(?<=[.!?…:;])\s+|\n{2,}')


def speakable(text):
    """Turn Markdown into something worth saying out loud."""
    text = re.sub(r'```.*?```', ' (trecho de código na tela) ', text, flags=re.S)
    text = re.sub(r'`([^`]*)`', r'\1', text)
    text = re.sub(r'!\[[^\]]*\]\([^)]*\)', ' ', text)
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'https?://\S+', ' (link na tela) ', text)
    text = re.sub(r'^\s{0,3}(#{1,6}|[-*+]|\d+[.)])\s+', '', text, flags=re.M)
    text = re.sub(r'[*_~|>#]+', '', text)
    text = re.sub(r'\$\$.*?\$\$|\$[^$\n]+\$', ' (fórmula na tela) ', text, flags=re.S)
    return re.sub(r'[ \t]+', ' ', text).strip()


def installed(voice):
    return (VOICE_DIR / f'{voice}.onnx').is_file() and (VOICE_DIR / f'{voice}.onnx.json').is_file()


def download(voice):
    if voice not in dict(VOICES):
        raise ValueError(f'Unknown Piper voice: {voice}')
    if not installed(voice):
        from piper.download_voices import download_voice
        VOICE_DIR.mkdir(parents=True, exist_ok=True)
        download_voice(voice, VOICE_DIR)
    return {'voice': voice, 'installed': installed(voice)}


class PiperSpeaker:
    """One playback thread; a queue of sentences; stop() clears everything."""

    def __init__(self, on_state=lambda state: None, voice=None):
        self.on_state = on_state
        self.voice = voice           # a fixed voice; None follows the saved hands-free choice
        self.lock = threading.RLock()
        self.loaded = {}
        self.sentences = queue.Queue()
        self.generation = 0          # bumped by stop(); stale sentences are dropped
        self.buffer = ''             # streamed text not yet spoken (incomplete sentence)
        self.fed = ''                # all streamed text of the current reply
        self.idle = threading.Event()
        self.idle.set()
        self.thread = None

    # --- streaming interface -----------------------------------------------------
    def feed(self, delta):
        with self.lock:
            self.fed += delta
            self.buffer += delta
            parts = _SENTENCE_END.split(self.buffer)
            self.buffer = parts.pop()
            for part in parts:
                self._enqueue(part)

    def finish(self, final_text):
        """The reply is complete: speak what is left, or re-sync if the stream was reset."""
        final_text = final_text or ''
        with self.lock:
            fed, pending = self.fed, self.buffer
            if final_text.startswith(fed):
                self._enqueue(pending + final_text[len(fed):])  # say what the stream did not finish
            else:
                self.stop()                                     # stream diverged: say the final text
                self._enqueue(final_text)
            self.buffer, self.fed = '', ''

    def reset_stream(self):
        """The model discarded its streamed text (e.g. it switched to a tool call)."""
        self.stop()

    def say(self, text):
        with self.lock:
            self._enqueue(text)

    def stop(self):
        with self.lock:
            self.generation += 1
            self.buffer, self.fed = '', ''
            while not self.sentences.empty():
                try:
                    self.sentences.get_nowait()
                except queue.Empty:
                    break
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass

    def wait_idle(self, timeout=None):
        return self.idle.wait(timeout)

    @property
    def speaking(self):
        return not self.idle.is_set()

    # --- internals ---------------------------------------------------------------
    def _enqueue(self, text):
        text = speakable(text)
        if not re.search(r'\w', text):
            return
        self.idle.clear()
        self.sentences.put((self.generation, text))
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._play_loop, name='verna-tts', daemon=True)
            self.thread.start()

    def _voice(self):
        from tools import workspace_store as store
        name = self.voice or (store.get('setting', 'voice') or {}).get('piper') or DEFAULT_VOICE
        if name not in self.loaded:
            download(name)
            from piper import PiperVoice
            self.loaded[name] = PiperVoice.load(VOICE_DIR / f'{name}.onnx')
        return self.loaded[name]

    def _play_loop(self):
        import numpy as np
        import sounddevice as sd
        while True:
            try:
                generation, text = self.sentences.get(timeout=1.0)
            except queue.Empty:
                if self.sentences.empty():
                    self.idle.set()
                    self.on_state('idle')
                    return
                continue
            if generation != self.generation:
                continue
            try:
                voice = self._voice()
                self.on_state('speaking')
                for chunk in voice.synthesize(text):
                    if generation != self.generation:
                        break
                    audio = np.frombuffer(chunk.audio_int16_bytes, dtype=np.int16)
                    sd.play(audio, chunk.sample_rate)
                    sd.wait()
            except Exception as exc:
                print(f'[voice] speech failed: {type(exc).__name__}: {exc}')
            if self.sentences.empty():
                self.idle.set()
                self.on_state('idle')
