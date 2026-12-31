import asyncio
import logging
import threading

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

from modules.audio.audio_config import CHUNK, SAMPLE_RATE
from modules.audio.confidence import doubt
from modules.audio.heard import Heard
from modules.audio.threads import stoppable

logger = logging.getLogger("STT")

SILENCE_RMS_THRESHOLD = 300      # int16 RMS below this counts as silence
SILENCE_DURATION_S = 1.2         # stop recording after this much trailing silence
MAX_UTTERANCE_S = 15.0           # hard cap so a stuck mic can't record forever


class SpeechToText:
    """
    Records a single utterance from the microphone (starting immediately -
    call this right after WakeWordListener.wait() fires) and transcribes it
    locally with faster-whisper. Recording stops on trailing silence or the
    max-duration cap, whichever comes first.
    """

    def __init__(self, model_size: str = "base", device: str = "cpu", compute_type: str = "int8", mic_device=None):
        self.mic_device = mic_device
        self._model = None
        self._lock = threading.Lock()
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type

    def _load_model(self):
        if self._model is None:
            self._model = WhisperModel(self._model_size, device=self._device, compute_type=self._compute_type)
        return self._model

    def _record_sync(self, wait_s=None, max_s=None, stop=None):
        """Without wait_s, record at once. With it, return None unless sound starts within wait_s."""
        frames = []
        silence_chunks = waited = 0
        silence_chunk_limit = int(SILENCE_DURATION_S * SAMPLE_RATE / CHUNK)
        wait_chunks = None if wait_s is None else int(wait_s * SAMPLE_RATE / CHUNK)
        max_chunks = int((max_s or MAX_UTTERANCE_S) * SAMPLE_RATE / CHUNK)
        started = wait_s is None

        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                             blocksize=CHUNK, device=self.mic_device) as stream:
            while len(frames) < max_chunks or not started:
                if stop is not None and stop.is_set():
                    return None
                data, _ = stream.read(CHUNK)
                chunk = data[:, 0]
                quiet = np.sqrt(np.mean(chunk.astype(np.float64) ** 2)) < SILENCE_RMS_THRESHOLD
                if not started:
                    frames = [*frames[-2:], chunk]
                    waited += 1
                    if not quiet:
                        started = True
                    elif waited >= wait_chunks:
                        return None
                    continue
                frames.append(chunk)
                silence_chunks = silence_chunks + 1 if quiet else 0
                if len(frames) > 3 and silence_chunks >= silence_chunk_limit:
                    break

        return np.concatenate(frames) if frames else np.array([], dtype=np.int16)

    def _transcribe_sync(self, audio: np.ndarray) -> Heard:
        if audio.size == 0:
            return Heard("")
        with self._lock:
            model = self._load_model()
            audio_float = audio.astype(np.float32) / 32768.0
            segments, _info = model.transcribe(audio_float, language="en")
            segments = list(segments)
        return Heard(" ".join(s.text.strip() for s in segments).strip(), doubt(segments))

    async def record(self, wait_s=None, max_s=None):
        """The audio stays in memory; nothing is written to disk."""
        return await stoppable(self._record_sync, wait_s, max_s)

    async def transcribe(self, audio) -> Heard:
        return await asyncio.to_thread(self._transcribe_sync, audio)
