"""Audio recorder using sounddevice (native PortAudio bindings, no shell/PowerShell)."""

import io
import logging
import threading
import wave

import numpy as np
import sounddevice as sd

from agent.config import settings

logger = logging.getLogger(__name__)


class AudioRecorder:
    """Captures audio from a USB microphone using sounddevice (PortAudio)."""

    def __init__(self):
        self._is_recording = False
        self._frames: list[np.ndarray] = []
        self._stream: sd.InputStream | None = None
        self._lock = threading.Lock()

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    def start(self) -> None:
        with self._lock:
            if self._is_recording:
                logger.warning("Already recording, ignoring start command")
                return

            self._frames = []
            self._stream = sd.InputStream(
                samplerate=settings.AUDIO_SAMPLE_RATE,
                channels=settings.AUDIO_CHANNELS,
                dtype="int16",
                device=settings.AUDIO_DEVICE_INDEX,
                callback=self._audio_callback,
            )
            self._stream.start()
            self._is_recording = True
            logger.info("Recording started (rate=%d)", settings.AUDIO_SAMPLE_RATE)

    def stop(self) -> bytes:
        with self._lock:
            if not self._is_recording:
                logger.warning("Not recording, ignoring stop command")
                return b""

            self._stream.stop()
            self._stream.close()
            self._stream = None
            self._is_recording = False

            audio_data = np.concatenate(self._frames, axis=0) if self._frames else np.array([], dtype="int16")
            self._frames = []

        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wf:
            wf.setnchannels(settings.AUDIO_CHANNELS)
            wf.setsampwidth(2)  # int16 = 2 bytes
            wf.setframerate(settings.AUDIO_SAMPLE_RATE)
            wf.writeframes(audio_data.tobytes())

        wav_bytes = wav_buffer.getvalue()
        duration_sec = len(audio_data) / settings.AUDIO_SAMPLE_RATE
        logger.info("Recording stopped: %.1f sec, %d bytes", duration_sec, len(wav_bytes))
        return wav_bytes

    def _audio_callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            logger.warning("Audio status: %s", status)
        self._frames.append(indata.copy())
