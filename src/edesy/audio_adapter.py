# src/edesy/audio_adapter.py
"""
Audio Format Adapter for Edesy Media Streams
---------------------------------------------
Handles conversions between Edesy L16 PCM audio and Agri-Sathi STT/TTS engines.
Ensures:
- 16-bit signed PCM, little-endian, mono.
- High-fidelity resampling between 8kHz, 16kHz, and 24kHz.
- Precise 20ms audio frame slicing (640 bytes at 16kHz, 320 bytes at 8kHz).
- RMS energy calculation for VAD and barge-in detection.
"""

import math
import struct
import logging
from typing import List, Tuple, Generator, Optional
import numpy as np

logger = logging.getLogger("agrisathi.edesy.audio")

# Optional audioop import (Python 3.12 compatibility)
try:
    import audioop  # type: ignore
    _HAS_AUDIOOP = True
except (ImportError, ModuleNotFoundError):
    _HAS_AUDIOOP = False


class AudioAdapter:
    """Provides high-performance PCM audio conversions and frame slicing."""

    @staticmethod
    def get_frame_byte_size(sample_rate: int, frame_duration_ms: int = 20) -> int:
        """
        Calculates exact byte count for a given frame duration in mono 16-bit PCM.
        Formula: (sample_rate * frame_duration_ms / 1000) * 2 bytes/sample.
        """
        samples = int(sample_rate * (frame_duration_ms / 1000.0))
        return samples * 2  # 2 bytes per sample for 16-bit PCM

    @staticmethod
    def slice_into_frames(
        pcm_data: bytes, sample_rate: int, frame_duration_ms: int = 20
    ) -> List[bytes]:
        """
        Splits arbitrary-length PCM byte buffer into uniform 20ms frames.
        Discards or pads trailing partial frame if less than 2 bytes.
        """
        frame_size = AudioAdapter.get_frame_byte_size(sample_rate, frame_duration_ms)
        if frame_size <= 0:
            return []

        # Ensure byte length is multiple of 2 (16-bit samples)
        usable_len = (len(pcm_data) // 2) * 2
        data = pcm_data[:usable_len]

        frames: List[bytes] = []
        for i in range(0, len(data), frame_size):
            chunk = data[i : i + frame_size]
            if len(chunk) == frame_size:
                frames.append(chunk)
            elif len(chunk) > 0:
                # Pad final partial frame with silence (0x00) to keep frame size exact
                padded = chunk + b"\x00" * (frame_size - len(chunk))
                frames.append(padded)

        return frames

    @staticmethod
    def resample_pcm(
        pcm_bytes: bytes, in_rate: int, out_rate: int, channels: int = 1
    ) -> bytes:
        """
        Resamples signed 16-bit PCM between in_rate and out_rate.
        Uses audioop.ratecv if available, falling back to numpy interpolation.
        """
        if in_rate == out_rate or not pcm_bytes:
            return pcm_bytes

        # Ensure input length is even (16-bit PCM)
        usable_len = (len(pcm_bytes) // 2) * 2
        clean_bytes = pcm_bytes[:usable_len]

        if _HAS_AUDIOOP:
            try:
                # audioop.ratecv(fragment, width, nchannels, inrate, outrate, state[, weightA[, weightB]])
                converted, _ = audioop.ratecv(clean_bytes, 2, channels, in_rate, out_rate, None)
                return converted
            except Exception as e:
                logger.debug(f"audioop resampling fallback to numpy: {e}")

        # High-quality NumPy linear interpolation fallback
        try:
            samples = np.frombuffer(clean_bytes, dtype=np.int16)
            if len(samples) == 0:
                return b""

            in_length = len(samples)
            out_length = int(round(in_length * (out_rate / in_rate)))
            if out_length <= 0:
                return b""

            in_indices = np.linspace(0, in_length - 1, in_length)
            out_indices = np.linspace(0, in_length - 1, out_length)
            resampled_samples = np.interp(out_indices, in_indices, samples).astype(np.int16)
            return resampled_samples.tobytes()
        except Exception as exc:
            logger.error(f"Error in numpy resampling ({in_rate} -> {out_rate}): {exc}")
            return clean_bytes

    @staticmethod
    def calculate_rms(pcm_bytes: bytes) -> float:
        """
        Calculates Root-Mean-Square (RMS) amplitude normalized to [0.0, 1.0].
        Used to detect user voice activity and barge-in.
        """
        if not pcm_bytes or len(pcm_bytes) < 2:
            return 0.0

        if _HAS_AUDIOOP:
            try:
                raw_rms = audioop.rms(pcm_bytes, 2)
                return min(1.0, raw_rms / 32767.0)
            except Exception:
                pass

        try:
            samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
            if len(samples) == 0:
                return 0.0
            rms = np.sqrt(np.mean(samples ** 2))
            return float(min(1.0, rms / 32767.0))
        except Exception:
            return 0.0

    _RINGBACK_CACHE: dict = {}

    @staticmethod
    def generate_ringback_frames(sample_rate: int = 16000, duration_s: float = 1.8) -> List[bytes]:
        """
        Generates standard realistic telephone ringback tone (400Hz + 450Hz dual tone),
        pre-sliced into exact 20ms frames with smooth envelope transitions to prevent pops.
        Cached in-memory for zero generation latency.
        """
        cache_key = (sample_rate, round(duration_s, 2))
        if cache_key in AudioAdapter._RINGBACK_CACHE:
            return AudioAdapter._RINGBACK_CACHE[cache_key]

        f1, f2 = 400.0, 450.0
        frame_bytes = AudioAdapter.get_frame_byte_size(sample_rate, 20)
        total_samples = int(sample_rate * duration_s)

        pcm_data = bytearray()
        for i in range(total_samples):
            t = i / sample_rate
            # Ring 1: 0.05s to 0.75s (0.7s burst) | Ring 2: 1.10s to 1.70s (0.6s burst)
            is_ringing = (0.05 <= t <= 0.75) or (1.10 <= t <= 1.70)
            if is_ringing:
                local_t = (t - 0.05) if t <= 0.75 else (t - 1.10)
                burst_len = 0.70 if t <= 0.75 else 0.60
                env = max(0.0, min(local_t / 0.04, (burst_len - local_t) / 0.04, 1.0))
                sample = 0.22 * math.sin(2 * math.pi * f1 * t) + 0.22 * math.sin(2 * math.pi * f2 * t)
                val = int(sample * env * 32767)
            else:
                val = 0
            pcm_data.extend(struct.pack("<h", max(-32768, min(32767, val))))

        frames = AudioAdapter.slice_into_frames(bytes(pcm_data), sample_rate, 20)
        AudioAdapter._RINGBACK_CACHE[cache_key] = frames
        return frames

    @staticmethod
    def is_speech_active(pcm_bytes: bytes, threshold: float = 0.04) -> bool:
        """
        Quick check if audio frame contains audible speech above noise threshold.
        """
        return AudioAdapter.calculate_rms(pcm_bytes) >= threshold
