"""Hands-free conversation: say "Verna" or press Ctrl+Alt+V, speak, hear the answer.

Opt-in and off by default. One microphone stream feeds an energy-based voice
activity detector; short utterances are checked for the wake word with a tiny
local Whisper model, commands are transcribed with the regular model. While
Verna speaks, the wake word is ignored (her own voice must not trigger it);
the hotkey always interrupts. After an answer, a short follow-up window
accepts a reply without the wake word.

States pushed to the UI: off, waiting (wake word), listening (command),
transcribing, thinking, speaking.
"""
import os
import re
import threading
import time

SAMPLE_RATE = 16000
FRAME = 480                  # 30 ms
START_FRAMES = 3             # speech frames needed to open a segment
END_SILENCE_FRAMES = 27      # ~0.8 s of silence closes it
MAX_WAKE_SECONDS = 6
MAX_COMMAND_SECONDS = 30
COMMAND_START_TIMEOUT = 8.0
FOLLOW_UP_SECONDS = 6.0
WAKE = re.compile(r'\b(v|b|w)[eé]rn[ai]a?s?\b', re.IGNORECASE)
HOTKEY_ID = 0xBE12


def split_wake(text):
    """Return (heard_wake_word, command_after_it)."""
    match = WAKE.search(text or '')
    if not match:
        return False, ''
    rest = text[match.end():].strip(' ,.!?:;-')
    return True, rest if len(re.findall(r'\w+', rest)) >= 2 else ''


class Segmenter:
    """Energy VAD with an adaptive noise floor; yields complete utterances."""

    def __init__(self):
        self.floor = 0.004
        self.active = False
        self.speech_run = 0
        self.silence_run = 0
        self.frames = []

    def push(self, frame, max_seconds):
        import numpy as np
        rms = float(np.sqrt(np.mean(np.square(frame))))
        loud = rms > max(0.012, self.floor * 3.0)
        if not self.active:
            self.floor = 0.98 * self.floor + 0.02 * rms if not loud else self.floor
            self.speech_run = self.speech_run + 1 if loud else 0
            self.frames = (self.frames + [frame])[-START_FRAMES - 5:]  # keep the onset
            if self.speech_run >= START_FRAMES:
                self.active, self.silence_run = True, 0
            return None
        self.frames.append(frame)
        self.silence_run = 0 if loud else self.silence_run + 1
        too_long = len(self.frames) * FRAME >= max_seconds * SAMPLE_RATE
        if self.silence_run >= END_SILENCE_FRAMES or too_long:
            audio = np.concatenate(self.frames)
            self.reset()
            return audio
        return None

    def reset(self):
        self.active, self.speech_run, self.silence_run, self.frames = False, 0, 0, []


class HandsFree:
    def __init__(self, transcribe, on_command, speaker, on_state=lambda state: None, wake_model='tiny'):
        """transcribe(audio, fast) -> text; on_command(text) sends it as a chat message."""
        self.transcribe, self.on_command, self.speaker, self.on_state = transcribe, on_command, speaker, on_state
        self.wake_model = wake_model
        self.lock = threading.RLock()
        self.wake_enabled = False
        self.hotkey_enabled = False
        self.mode = 'off'            # off | waiting | listening | busy
        self.deadline = None         # listening ends here if nobody speaks
        self.stream = None
        self.segmenter = Segmenter()
        self.pending = []
        self.worker = None
        self.hotkey_thread = None
        self.hotkey_thread_id = None
        self.portal_shortcut = None  # Linux: the XDG GlobalShortcuts portal instead of RegisterHotKey

    # --- configuration --------------------------------------------------------
    def configure(self, wake_word, hotkey):
        with self.lock:
            self.wake_enabled, self.hotkey_enabled = bool(wake_word), bool(hotkey)
            if self.hotkey_enabled:
                self._start_hotkey()
            else:
                self._stop_hotkey()
            if self.wake_enabled:
                self._open_mic()
                if self.mode in ('off', 'busy') and not self.speaker.speaking:
                    self._set_mode('waiting')
            elif self.mode in ('waiting', 'off'):
                self._close_mic()
                self._set_mode('off')
        return self.status()

    def status(self):
        status = {'wake_word': self.wake_enabled, 'hotkey': self.hotkey_enabled, 'state': self.mode}
        note = self.hotkey_note()
        if note:
            status['hotkey_note'] = note
        return status

    def hotkey_note(self):
        """Outside Windows: what the user still has to do for the shortcut to work, if anything."""
        shortcut = self.portal_shortcut
        if os.name == 'nt' or not self.hotkey_enabled or shortcut is None:
            return None
        info = shortcut.status()
        if info['state'] == 'error':
            return 'Atalho indisponível: ' + str(info['error'])
        if info['trigger']:
            return f"Atalho ativo: {info['trigger']}."
        if info['state'] == 'waiting':
            return 'Confirme o atalho na janela que o sistema abriu.'
        if os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'):
            # Without verna.desktop (verna --install-desktop) the portal names the app itself.
            if not info['app_id']:
                return ('No Hyprland, associe Ctrl+Alt+V ao atalho "…:voice" que aparece em hyprctl globalshortcuts '
                        '(ou rode verna --install-desktop para ele se chamar verna:voice).')
            name = f"{info['app_id']}:voice"
            return (f'No Hyprland, associe Ctrl+Alt+V a {name}: bind = CTRL ALT, V, global, {name} '
                    f'(hyprland.conf) ou hl.dsp.global("{name}") (configuração em Lua).')
        return 'Escolha a tecla do atalho "Verna: falar ou interromper" nas configurações de atalhos do sistema.'

    def close(self):
        self.configure(False, False)
        self._close_mic()

    # --- events -----------------------------------------------------------------
    def hotkey(self):
        """Ctrl+Alt+V: interrupt speech and listen now."""
        self.speaker.stop()
        self._open_mic()
        self.listen(COMMAND_START_TIMEOUT)

    def listen(self, timeout):
        with self.lock:
            self.segmenter.reset()
            self.deadline = time.monotonic() + timeout
            self._set_mode('listening')

    def answer_finished(self):
        """Called when the voice turn's reply is complete: allow a follow-up once speech ends."""
        def wait_then_listen():
            self.speaker.wait_idle(300)
            with self.lock:
                if self.mode == 'busy':
                    self.listen(FOLLOW_UP_SECONDS)
        threading.Thread(target=wait_then_listen, name='verna-voice-followup', daemon=True).start()

    # --- microphone ---------------------------------------------------------------
    def _open_mic(self):
        if self.stream is not None:
            return
        import sounddevice as sd
        self.stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype='float32', blocksize=FRAME,
                                     callback=self._audio)
        self.stream.start()

    def _close_mic(self):
        stream, self.stream = self.stream, None
        if stream:
            stream.stop()
            stream.close()

    def _audio(self, data, frames, timing, status):
        # PortAudio thread: keep it cheap; heavy work happens on the worker.
        frame = data[:, 0].copy()
        with self.lock:
            mode = self.mode
            if mode == 'listening' and self.deadline and time.monotonic() > self.deadline and not self.segmenter.active:
                self.deadline = None
                self._set_mode('waiting' if self.wake_enabled else 'off')
                if not self.wake_enabled and not self.hotkey_enabled:
                    threading.Thread(target=self._close_mic, daemon=True).start()
                return
            if mode not in ('waiting', 'listening') or (mode == 'waiting' and self.speaker.speaking):
                return
            audio = self.segmenter.push(frame, MAX_WAKE_SECONDS if mode == 'waiting' else MAX_COMMAND_SECONDS)
            if audio is None:
                return
            self.pending.append((mode, audio))
            if self.worker is None or not self.worker.is_alive():
                self.worker = threading.Thread(target=self._process, name='verna-voice', daemon=True)
                self.worker.start()

    def _process(self):
        while True:
            with self.lock:
                if not self.pending:
                    return
                mode, audio = self.pending.pop(0)
            try:
                if mode == 'waiting':
                    heard, command = split_wake(self.transcribe(audio, fast=True))
                    if not heard:
                        continue
                    if command:
                        self._dispatch(command)
                    else:
                        self.speaker.say('Oi?')
                        self.speaker.wait_idle(5)
                        self.listen(COMMAND_START_TIMEOUT)
                else:
                    self._set_mode('transcribing')
                    text = self.transcribe(audio, fast=False).strip()
                    if re.search(r'\w', text):
                        self._dispatch(split_wake(text)[1] or text)
                    else:
                        self._set_mode('waiting' if self.wake_enabled else 'off')
            except Exception as exc:
                print(f'[voice] {type(exc).__name__}: {exc}')
                self._set_mode('waiting' if self.wake_enabled else 'off')

    def _dispatch(self, text):
        with self.lock:
            self.pending.clear()
            self.segmenter.reset()
            self._set_mode('busy')
        self.on_state('thinking')
        self.on_command(text)

    def _set_mode(self, mode):
        self.mode = mode
        self.on_state(mode)

    # --- global hotkey -------------------------------------------------------------
    def _start_hotkey(self):
        if os.name != 'nt':
            if self.portal_shortcut is None:
                from App.global_shortcut import PortalShortcut
                self.portal_shortcut = PortalShortcut('voice', 'Verna: falar ou interromper', 'CTRL+ALT+v',
                                                      self.hotkey)
            self.portal_shortcut.start()
            return
        if self.hotkey_thread and self.hotkey_thread.is_alive():
            return
        import ctypes
        import ctypes.wintypes as wt
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        kernel32 = ctypes.WinDLL('kernel32')
        ready = threading.Event()

        def loop():
            self.hotkey_thread_id = kernel32.GetCurrentThreadId()
            ok = user32.RegisterHotKey(None, HOTKEY_ID, 0x0002 | 0x0001 | 0x4000, 0x56)  # Ctrl+Alt+V, no repeat
            ready.set()
            if not ok:
                print('[voice] Ctrl+Alt+V is already used by another program')
                return
            message = wt.MSG()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == 0x0312 and message.wParam == HOTKEY_ID:
                    try:
                        self.hotkey()
                    except Exception as exc:
                        print(f'[voice] hotkey: {type(exc).__name__}: {exc}')
            user32.UnregisterHotKey(None, HOTKEY_ID)
        self.hotkey_thread = threading.Thread(target=loop, name='verna-voice-hotkey', daemon=True)
        self.hotkey_thread.start()
        ready.wait(2)

    def _stop_hotkey(self):
        if self.portal_shortcut is not None:
            self.portal_shortcut.stop()
            self.portal_shortcut = None
        if self.hotkey_thread and self.hotkey_thread.is_alive() and self.hotkey_thread_id:
            import ctypes
            ctypes.WinDLL('user32').PostThreadMessageW(self.hotkey_thread_id, 0x0012, 0, 0)  # WM_QUIT
            self.hotkey_thread.join(2)
        self.hotkey_thread = None
