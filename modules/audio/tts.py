import asyncio
import logging
import os
import shutil
import subprocess
import threading
import time
import wave
from contextvars import ContextVar

from modules import quiet_hours
from modules.audio import private_audio

logger = logging.getLogger("TTS")

VOICES_DIR = os.path.expanduser("~/.sarah/piper_voices")
DEFAULT_VOICE = "en_US-lessac-medium"

_PLAYERS = ["paplay", "aplay", "ffplay"]
PLAYBACK_LIMIT_S = 60
# True when the words being answered were spoken. Otherwise quiet hours mean text only; a meeting always does.
spoken_to = ContextVar("spoken_to", default=False)


class TextToSpeech:
    """
    Local, offline text-to-speech via Piper (github.com/OHF-Voice/piper1-gpl)
    - fast even on CPU, no PyTorch/GPU dependency, chosen over XTTS v2
    because this only needs to run on client-class machines (never the Pi
    "brain" node - see agents/sarah_identity.md), and over espeak because
    Piper's neural voices sound far less robotic.

    Speaks through this machine's own speakers when someone asks Sarah a
    question directly on it (see sarah_cli.py). Model is loaded lazily on
    first use and kept in memory after that.
    """

    def __init__(self, voice: str = DEFAULT_VOICE):
        self.voice_name = voice
        self._voice = None  # lazy-loaded piper.PiperVoice
        self._speaking = set()  # one cancel event per speech in progress
        self.player = next((p for p in _PLAYERS if shutil.which(p)), None)
        if not self.player:
            logger.warning("No audio player found (tried paplay/aplay/ffplay) - speech will not be played.")

    def _load_voice(self):
        if self._voice is not None:
            return self._voice
        model_path = os.path.join(VOICES_DIR, f"{self.voice_name}.onnx")
        if not os.path.exists(model_path):
            logger.warning(
                f"Piper voice not found at {model_path}. Run: "
                f"python3 -m piper.download_voices --download-dir {VOICES_DIR} {self.voice_name}"
            )
            return None
        from piper import PiperVoice
        self._voice = PiperVoice.load(model_path)
        return self._voice

    def _play(self, wav_path: str, cancelled: threading.Event) -> bool:
        if cancelled.is_set():
            return False
        process = subprocess.Popen([self.player, wav_path], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + PLAYBACK_LIMIT_S
        try:
            while not cancelled.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                status = process.poll()
                if status is not None:
                    return status == 0 and time.monotonic() < deadline and not cancelled.is_set()
                cancelled.wait(min(0.05, remaining))
            return False
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()

    def _speak_sync(self, text: str, cancelled: threading.Event) -> bool:
        wav_path = None
        try:
            voice = self._load_voice()
            if voice is None or not self.player or cancelled.is_set():
                return False
            private_audio.sweep()
            wav_path = private_audio.new_file()
            with wave.open(wav_path, "wb") as wav_file:
                voice.synthesize_wav(text, wav_file)

            return self._play(wav_path, cancelled)
        except Exception as e:
            logger.warning(f"TTS playback failed: {e}")
            return False
        finally:
            if wav_path:
                try:
                    os.remove(wav_path)
                except OSError:
                    pass

    def stop(self):
        """End whatever is being said, at once."""
        for cancelled in list(self._speaking):
            cancelled.set()

    async def speak(self, text: str) -> bool:
        """Report completed playback, not whether anyone heard it."""
        if not text or not quiet_hours.may_speak(spoken_to.get()):
            return False
        cancelled = threading.Event()
        self._speaking.add(cancelled)
        try:
            played = await asyncio.to_thread(self._speak_sync, text, cancelled)
            return played is True and not cancelled.is_set()
        finally:
            cancelled.set()
            self._speaking.discard(cancelled)


tts = TextToSpeech()
