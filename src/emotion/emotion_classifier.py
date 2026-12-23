# src/emotion/emotion_classifier.py
"""
Multi-Modal Emotion Classifier & Fusion Engine
---------------------------------------------
Fuses text-based semantic cues, acoustic vocal features, and conversational
history into a consolidated emotion state with confidence scoring.
Resolves modal conflicts safely (e.g. sarcastic text vs angry voice).
"""

import logging
from typing import Dict, Any, Optional, List, Tuple
from src.emotion.emotion_config import EmotionCategory, EmotionConfig

logger = logging.getLogger("agrisathi.emotion.classifier")


class MultiModalEmotionClassifier:
    """
    Fuses multi-modal emotional signals with safety bounds.
    """

    def __init__(self, confidence_threshold: Optional[float] = None):
        self.confidence_threshold = (
            confidence_threshold
            if confidence_threshold is not None
            else EmotionConfig.get_confidence_threshold()
        )

    def fuse(
        self,
        text_category: EmotionCategory,
        text_confidence: float,
        text_features: Optional[Dict[str, Any]] = None,
        speech_category: Optional[EmotionCategory] = None,
        speech_confidence: Optional[float] = None,
        speech_features: Optional[Dict[str, Any]] = None,
        conversation_history: Optional[List[str]] = None,
        conversation_context: Optional[List[str]] = None,
        **kwargs,
    ) -> Tuple[EmotionCategory, float, str, Dict[str, Any]]:
        """
        Merges text emotion and speech emotion.
        Returns (fused_category, confidence, primary_source, fusion_meta).
        """
        history = conversation_history or conversation_context or []
        text_feat = text_features or {}
        speech_feat = speech_features or {}

        # Infer speech category and confidence from speech_features if not explicitly provided
        if speech_category is None:
            rms = speech_feat.get("rms_energy", 0.05)
            zcr = speech_feat.get("zero_crossing_rate", 0.05)
            if rms > 0.15 and zcr > 0.10:
                speech_category = EmotionCategory.ANGRY
                speech_confidence = 0.85
            elif rms < 0.03:
                speech_category = EmotionCategory.SAD
                speech_confidence = 0.65
            else:
                speech_category = EmotionCategory.NEUTRAL
                speech_confidence = 0.50

        if speech_confidence is None:
            speech_confidence = 0.50

        fusion_meta: Dict[str, Any] = {
            "text_category": text_category.value,
            "text_confidence": round(text_confidence, 3),
            "speech_category": speech_category.value,
            "speech_confidence": round(speech_confidence, 3),
            "history_depth": len(history),
        }

        # 1. Critical Safety Override: Distressed keywords ALWAYS take precedence
        # When a farmer expresses suicide, ruin, or extreme distress, never ignore it.
        if text_category == EmotionCategory.DISTRESSED and text_confidence >= 0.65:
            fusion_meta["resolution_rule"] = "critical_distress_safety_override"
            return EmotionCategory.DISTRESSED, text_confidence, "text_distress_guard", fusion_meta

        # 2. Strong Vocal Emotion Override (Resolves sarcasm or conflicting text)
        # If speech shows high energy/anger (>0.75 confidence) while text was superficially polite or neutral
        if speech_category in (EmotionCategory.ANGRY, EmotionCategory.FRUSTRATED) and speech_confidence >= 0.72:
            if text_category in (EmotionCategory.HAPPY, EmotionCategory.NEUTRAL):
                fusion_meta["resolution_rule"] = "vocal_agitation_override"
                fused_conf = (speech_confidence * 0.75) + (text_confidence * 0.25)
                return speech_category, round(fused_conf, 3), "speech_acoustic", fusion_meta

        # 3. High Text Alignment (Both modalities agree)
        if text_category == speech_category and text_category != EmotionCategory.NEUTRAL:
            boosted_conf = min(0.99, max(text_confidence, speech_confidence) + 0.15)
            fusion_meta["resolution_rule"] = "bimodal_agreement_boost"
            return text_category, round(boosted_conf, 3), "fused_bimodal", fusion_meta

        # 4. Complementary Contextual Fusion
        # Text is rich in semantic domain vocabulary (pests, blight, fertilizer, crop loss)
        # Weight text slightly higher for agricultural topics (0.60 text, 0.40 speech)
        weights = {"text": 0.60, "speech": 0.40}
        
        # If speech was evaluated with low confidence (e.g. no audio or short utterance)
        if speech_features.get("reason") == "insufficient_audio_length" or speech_confidence <= 0.45:
            weights["text"] = 0.85
            weights["speech"] = 0.15

        # Compute combined score for the dominant candidates
        text_weight = weights["text"] * text_confidence
        speech_weight = weights["speech"] * speech_confidence

        if text_category != EmotionCategory.NEUTRAL and text_weight >= speech_weight:
            final_cat = text_category
            final_conf = min(0.95, (text_confidence * 0.7) + (speech_confidence * 0.3))
            source = "text_weighted"
        elif speech_category != EmotionCategory.NEUTRAL and speech_weight > text_weight:
            final_cat = speech_category
            final_conf = min(0.95, (speech_confidence * 0.7) + (text_confidence * 0.3))
            source = "speech_weighted"
        else:
            final_cat = EmotionCategory.NEUTRAL
            final_conf = 0.90
            source = "neutral_baseline"

        # 5. History Contextual Smoothing
        # If farmer was worried in the previous turn and current turn is ambiguous, retain mild worry
        if conversation_history and len(conversation_history) >= 2 and final_cat == EmotionCategory.NEUTRAL:
            last_turns = " ".join(conversation_history[-2:]).lower()
            if any(k in last_turns for k in ["worried", "lost", "ruined", "pest", "yellow", "सूख", "कीड़ा"]):
                fusion_meta["history_context_applied"] = True
                final_cat = EmotionCategory.WORRIED
                final_conf = 0.58
                source = "history_continuity"

        # 6. Apply Confidence Threshold Guardrail
        # If confidence is below threshold, safely default to NEUTRAL to avoid misattributing emotion
        if final_conf < self.confidence_threshold:
            fusion_meta["threshold_fallback"] = True
            fusion_meta["original_category"] = final_cat.value
            return EmotionCategory.NEUTRAL, round(final_conf, 3), "confidence_threshold_fallback", fusion_meta

        return final_cat, round(final_conf, 3), source, fusion_meta
