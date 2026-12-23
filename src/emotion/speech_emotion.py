# src/emotion/speech_emotion.py
"""
Speech Emotion Recognition (SER) & Acoustic Feature Analyzer
------------------------------------------------------------
Analyzes vocal acoustic characteristics (RMS energy, pitch variance,
tempo, pause ratios, speech bursts) independently of text sentiment.
Modular and pluggable with low-latency execution (<10ms).
"""

import math
import logging
from abc import ABC, abstractmethod
from typing import Tuple, Dict, Any, Optional, List
import numpy as np

from src.emotion.emotion_config import EmotionCategory

logger = logging.getLogger("agrisathi.emotion.speech")


class BaseSpeechEmotionRecognizer(ABC):
    """Abstract interface for speech emotion recognition providers."""

    @abstractmethod
    def analyze_audio(
        self,
        audio_samples: Optional[np.ndarray],
        sample_rate: int = 16000,
        word_timings: Optional[List[Dict[str, Any]]] = None
    ) -> Tuple[EmotionCategory, float, Dict[str, Any]]:
        """Analyzes speech audio and returns (category, confidence, acoustic_features)."""
        pass


class AcousticFeatureEmotionRecognizer(BaseSpeechEmotionRecognizer):
    """
    Real-time acoustic signal analyzer calculating prosodic and energy features:
    - RMS Energy (volume, acoustic intensity)
    - Zero-Crossing Rate (roughness, breathiness, high-frequency agitation)
    - Temporal rhythm & pause ratio (speech rate, hesitations, stutters)
    - Energy dynamic range (monotone vs expressive variation)
    """

    def analyze_audio(
        self,
        audio_samples: Optional[np.ndarray],
        sample_rate: int = 16000,
        word_timings: Optional[List[Dict[str, Any]]] = None
    ) -> Tuple[EmotionCategory, float, Dict[str, Any]]:
        """
        Computes acoustic markers and classifies vocal emotional state.
        If audio data is insufficient or ambiguous, returns NEUTRAL with low confidence.
        """
        features: Dict[str, Any] = {}

        if audio_samples is None or len(audio_samples) < (sample_rate * 0.25):
            # Less than 250ms of audio: fallback to neutral
            return EmotionCategory.NEUTRAL, 0.40, {"reason": "insufficient_audio_length"}

        # Normalize audio to float32 between -1.0 and 1.0
        if audio_samples.dtype != np.float32:
            if np.issubdtype(audio_samples.dtype, np.integer):
                max_val = float(np.iinfo(audio_samples.dtype).max)
                samples = audio_samples.astype(np.float32) / max_val
            else:
                samples = audio_samples.astype(np.float32)
        else:
            samples = audio_samples

        total_samples = len(samples)
        duration_sec = total_samples / float(sample_rate)
        features["duration_sec"] = round(duration_sec, 2)

        # 1. Energy Analysis (RMS)
        rms = float(np.sqrt(np.mean(samples ** 2)))
        features["rms_energy"] = round(rms, 4)

        # 2. Zero-Crossing Rate (ZCR)
        zcr = float(np.mean(np.abs(np.diff(np.sign(samples)))) / 2.0)
        features["zero_crossing_rate"] = round(zcr, 4)

        # 3. Dynamic Range & Energy Envelope
        # Split into 50ms frames to observe variability
        frame_size = int(sample_rate * 0.05)
        if frame_size > 0 and len(samples) >= frame_size:
            num_frames = len(samples) // frame_size
            frame_energies = [
                float(np.sqrt(np.mean(samples[i * frame_size:(i + 1) * frame_size] ** 2)))
                for i in range(num_frames)
            ]
            energy_std = float(np.std(frame_energies))
            energy_max = float(np.max(frame_energies))
            features["energy_std"] = round(energy_std, 4)
            features["energy_max"] = round(energy_max, 4)
        else:
            energy_std = 0.0
            energy_max = rms

        # 4. Temporal Rhythm & Pauses
        silence_threshold = 0.015
        if frame_size > 0 and len(samples) >= frame_size:
            silent_frames = sum(1 for e in frame_energies if e < silence_threshold)
            pause_ratio = silent_frames / float(len(frame_energies))
            features["pause_ratio"] = round(pause_ratio, 2)
        else:
            pause_ratio = 0.0

        # Word timing velocity if provided from Deepgram STT
        speech_rate_wps = 0.0
        if word_timings and duration_sec > 0:
            speech_rate_wps = len(word_timings) / duration_sec
            features["words_per_sec"] = round(speech_rate_wps, 2)

        # =========================================================================
        # Acoustic Classification Logic
        # Rules follow established vocal prosody research:
        # - High RMS + High Energy Std + High ZCR -> Anger or High Frustration
        # - High RMS + High Energy Std + Moderate ZCR -> Excitement / Happy
        # - Low RMS + High Pause Ratio + Low Energy Std -> Sadness or Distress
        # - Moderate RMS + High Pause Ratio + Hesitant tempo -> Worry or Confusion
        # - Moderate/Consistent Energy + Balanced ZCR -> Neutral
        # =========================================================================

        scores: Dict[EmotionCategory, float] = {cat: 0.0 for cat in EmotionCategory}

        # Case 1: High Energy, Intense Voice (Anger vs Excitement)
        if rms > 0.08:
            if zcr > 0.12 or energy_std > 0.06:
                scores[EmotionCategory.ANGRY] += 0.70
                scores[EmotionCategory.FRUSTRATED] += 0.55
            else:
                scores[EmotionCategory.EXCITED] += 0.65
                scores[EmotionCategory.HAPPY] += 0.50

        # Case 2: Subdued, Weak, or Trembling Voice (Sadness, Distress, Worry)
        elif rms < 0.025:
            if pause_ratio > 0.35:
                scores[EmotionCategory.DISTRESSED] += 0.65
                scores[EmotionCategory.SAD] += 0.60
            else:
                scores[EmotionCategory.WORRIED] += 0.50
                scores[EmotionCategory.SAD] += 0.45

        # Case 3: Hesitant Speech Rate with frequent pauses (Worry or Confusion)
        elif pause_ratio > 0.40 or (speech_rate_wps > 0 and speech_rate_wps < 1.6):
            scores[EmotionCategory.CONFUSED] += 0.55
            scores[EmotionCategory.WORRIED] += 0.50

        # Case 4: Fast Rushed Speech (Worry / Panic)
        elif speech_rate_wps > 3.8:
            scores[EmotionCategory.WORRIED] += 0.55
            scores[EmotionCategory.FRUSTRATED] += 0.45

        # Default Neutral bias for balanced, conversational acoustic characteristics
        else:
            scores[EmotionCategory.NEUTRAL] += 0.65

        # Select highest scoring acoustic candidate
        best_category = EmotionCategory.NEUTRAL
        best_score = 0.0

        for cat, sc in scores.items():
            if sc > best_score:
                best_score = sc
                best_category = cat

        # Acoustic confidence is calibrated conservative (0.45 - 0.85) to avoid false assumptions
        confidence = min(0.85, max(0.40, best_score))

        return best_category, confidence, features
