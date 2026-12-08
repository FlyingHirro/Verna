"""Optional local audio. Imports heavy dependencies only on explicit use."""
import json
import os
import subprocess
import threading
import time
from tools import workspace_store as store


class VoiceService:
    def __init__(self):
        self.lock = threading.Lock()
        self.stream = None
        self.frames = []
        self.model = None
        self.speaker = None
        self.started = 0
        self.timer = None
        self.inference_lock = threading.RLock()

    def start(self):
        import sounddevice as sd
        with self.lock:
            if self.stream:
                raise ValueError('Já está gravando')
            self.frames = []
            self.started = time.monotonic()
            self.stream = sd.InputStream(samplerate=16000, channels=1, dtype='float32', callback=self._audio)
            try:
                self.stream.start()
            except Exception:
                self.stream.close()
                self.stream = None
                raise
            self.timer = threading.Timer(120, self._stop_capture)
            self.timer.daemon = True
            self.timer.start()
        return {'recording': True, 'limit_seconds': 120}

    def _audio(self, data, frames, timing, status):
        # PortAudio callback: never call stream.stop here.
        if time.monotonic() - self.started <= 120:
            self.frames.append(data.copy())

    def _stop_capture(self):
        with self.lock:
            stream, self.stream = self.stream, None
            if stream:
                stream.stop()
                stream.close()
            if self.timer:
                self.timer.cancel()

    def prepare(self):
        from faster_whisper import WhisperModel
        with self.inference_lock:
            if self.model is None:
                self.model = WhisperModel('small', device='cpu', compute_type='int8', cpu_threads=4)
        return {'ready': True, 'model': 'small', 'device': 'cpu'}

    def transcribe(self):
        import numpy as np
        self._stop_capture()
        if not self.frames:
            raise ValueError('Nenhum áudio capturado')
        audio = np.concatenate(self.frames).flatten()
        self.frames = []
        return self.transcribe_audio(audio)

    def transcribe_file(self, path):
        import wave
        import numpy as np
        try:
            with wave.open(str(path), 'rb') as recording:
                if (recording.getnchannels(), recording.getsampwidth(), recording.getframerate()) != (1, 2, 16000):
                    raise ValueError('Áudio PCM mono de 16 kHz esperado.')
                if not 0 < recording.getnframes() <= 120 * 16000:
                    raise ValueError('Grave até 120 segundos.')
                audio = np.frombuffer(recording.readframes(recording.getnframes()), dtype='<i2').astype('float32') / 32768
        except (wave.Error, EOFError) as exc:
            raise ValueError('Áudio inválido.') from exc
        return self.transcribe_audio(audio)

    def transcribe_audio(self, audio):
        with self.inference_lock:
            self.prepare()
            segments, info = self.model.transcribe(audio, vad_filter=True)
            return {'text': ' '.join(s.text.strip() for s in segments), 'language': info.language}

    def transcribe_segment(self, audio, fast=False):
        """Hands-free: fast=True uses a tiny model to spot the wake word; otherwise the regular model."""
        if not fast:
            return self.transcribe_audio(audio)['text']
        from faster_whisper import WhisperModel
        with self.inference_lock:
            if getattr(self, 'wake_model', None) is None:
                self.wake_model = WhisperModel('tiny', device='cpu', compute_type='int8', cpu_threads=2)
            segments, _ = self.wake_model.transcribe(audio, beam_size=1, initial_prompt='Verna', vad_filter=False,
                                                     condition_on_previous_text=False)
            return ' '.join(s.text.strip() for s in segments)

    @staticmethod
    def _powershell(script, env=None):
        return subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)

    def voices(self):
        if os.name != 'nt':
            return self._piper_voices()
        process = self._powershell("[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; @($s.GetInstalledVoices() | ForEach-Object { @{name=$_.VoiceInfo.Name;language=$_.VoiceInfo.Culture.Name} }) | ConvertTo-Json -Compress; $s.Dispose()")
        output, error = process.communicate(timeout=15)
        if process.returncode:
            raise RuntimeError(error.decode(errors='replace'))
        raw = output.decode('utf-8-sig', errors='replace').strip()
        values = json.loads(raw or '[]')
        return [values] if isinstance(values, dict) else values

    @staticmethod
    def _piper_voices():
        """Read-aloud voices outside Windows: the Piper catalog (downloaded on first use)."""
        from App import voice_tts
        return [{'name': voice, 'language': voice.split('-', 1)[0].replace('_', '-'), 'label': label,
                 'installed': voice_tts.installed(voice)} for voice, label in voice_tts.VOICES]

    def speak(self, text, voice=None):
        self.stop_speech()
        voices = self.voices()
        preference = store.get('setting', 'voice') or {}
        voice = voice or preference.get('name')
        if voice and not any(v['name'] == voice for v in voices):
            raise ValueError('Voz selecionada não está instalada')
        if not voice:
            english = sorted((v for v in voices if v['language'].lower().startswith('en')), key=lambda v: v['language'].lower() != 'en-us')
            if not english:
                raise ValueError('Instale uma voz inglesa em Configurações do Windows → Hora e idioma → Fala, ou selecione outra voz no painel Voz.')
            voice = english[0]['name']
        if os.name != 'nt':
            from App.voice_tts import PiperSpeaker
            self.speaker = PiperSpeaker(voice=voice)
            self.speaker.say(str(text)[:20000])
            return {'speaking': True, 'voice': voice}
        env = dict(os.environ, VERNA_SPEAK_TEXT=str(text)[:20000], VERNA_SPEAK_VOICE=voice)
        script = "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SelectVoice($env:VERNA_SPEAK_VOICE); $s.Speak($env:VERNA_SPEAK_TEXT); $s.Dispose()"
        self.speaker = self._powershell(script, env)
        return {'speaking': True, 'voice': voice}

    def stop_speech(self):
        speaker, self.speaker = self.speaker, None
        if speaker is None:
            return True
        if not isinstance(speaker, subprocess.Popen):  # A Piper speaker (outside Windows).
            speaker.stop()
            return True
        if speaker.poll() is None:
            speaker.terminate()
        speaker.communicate(timeout=5)
        return True

    def close(self):
        self._stop_capture()
        self.frames = []
        self.stop_speech()
