"""
Automated Test Suite: Emotion Intelligence & Expressive Voice System
--------------------------------------------------------------------
Covers all 13 verification requirements from Section 13:
1. Happy conversation test
2. Crop loss / damage test (empathy, no laughter)
3. Worried farmer test (reassurance)
4. Angry farmer test (calm de-escalation)
5. Neutral technical question test
6. Conflicting text vs speech emotion test (vocal agitation override)
7. Low-confidence fallback to neutral test
8. Multilingual emotion test (EN, HI, KN, ML, TA, TE, MR)
9. Bark generation or mock fallback test
10. Laughter safeguard test with serious agricultural context
11. Latency impact measurement (<350ms budget)
12. Emotion intelligence disabled toggle test
13. Bark TTS disabled toggle test
"""

import asyncio
import os
import time
import unittest
import numpy as np

from src.emotion.emotion_config import (
    EmotionCategory,
    VoiceStyle,
    EmotionConfig,
)
from src.emotion.text_emotion import TextEmotionAnalyzer
from src.emotion.speech_emotion import AcousticFeatureEmotionRecognizer
from src.emotion.emotion_classifier import MultiModalEmotionClassifier
from src.emotion.emotion_context import ContextualEmotionIntelligence
from src.emotion.emotion_detector import EmotionDetector
from src.voice.emotion_voice_controller import EmotionVoiceController
from src.voice.bark_provider import BarkProvider


class TestEmotionIntelligence(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.detector = EmotionDetector()
        self.text_analyzer = TextEmotionAnalyzer()
        self.classifier = MultiModalEmotionClassifier()
        self.controller = EmotionVoiceController()
        # Reset environment overrides
        os.environ["ENABLE_EMOTION_INTELLIGENCE"] = "true"
        os.environ["ENABLE_BARK_TTS"] = "false"

    # 1. Happy conversation test
    async def test_01_happy_conversation(self):
        text = "We got a bumper harvest of wheat! Very happy and satisfied with the yield."
        res = await self.detector.detect_emotion(text=text, language="english")
        self.assertEqual(res.category, EmotionCategory.HAPPY)
        self.assertEqual(res.voice_style, VoiceStyle.WARM_CHEERFUL)
        self.assertGreater(res.confidence, 0.6)

    # 2. Crop loss / damage test (verify empathy, verify no laughter)
    async def test_02_crop_loss_damage(self):
        text = "The entire paddy crop is destroyed by floods. Heavy loss and ruined yield."
        res = await self.detector.detect_emotion(text=text, language="english")
        self.assertIn(res.category, [EmotionCategory.SAD, EmotionCategory.DISTRESSED])
        self.assertIn(res.voice_style, [VoiceStyle.GENTLE_EMPATHETIC, VoiceStyle.CALM_REASSURING])
        # Verify laughter is strictly prohibited
        allowed = ContextualEmotionIntelligence.is_laughter_allowed(
            situation_context=text,
            detected_emotion=res.category,
        )
        self.assertFalse(allowed, "Laughter MUST be prohibited on crop loss/damage!")

    # 3. Worried farmer test (verify reassurance)
    async def test_03_worried_farmer(self):
        text = "I am so worried and anxious, severe pest attack on cotton and yellow leaves spreading."
        res = await self.detector.detect_emotion(text=text, language="english")
        self.assertEqual(res.category, EmotionCategory.WORRIED)
        self.assertIn(res.voice_style, [VoiceStyle.CONCERNED_HELPFUL, VoiceStyle.CALM_REASSURING])

    # 4. Angry farmer test (verify calm de-escalation)
    async def test_04_angry_farmer(self):
        text = "This is a complete scam and fraud! The traders are cheating us and looting our money!"
        res = await self.detector.detect_emotion(text=text, language="english")
        self.assertIn(res.category, [EmotionCategory.ANGRY, EmotionCategory.FRUSTRATED])
        self.assertEqual(res.voice_style, VoiceStyle.PATIENT_CALM)

    # 5. Neutral technical question test
    async def test_05_neutral_technical_question(self):
        text = "What is the recommended dose of DAP and Urea for 2 acres of sugarcane?"
        res = await self.detector.detect_emotion(text=text, language="english")
        self.assertEqual(res.category, EmotionCategory.NEUTRAL)
        self.assertEqual(res.voice_style, VoiceStyle.CLEAR_PROFESSIONAL)

    # 6. Conflicting text vs speech emotion test (vocal agitation override)
    async def test_06_conflicting_text_vs_speech(self):
        # Text is polite words ("yes fine ok") but acoustic features indicate extreme yelling/agitation
        polite_text = "Yes fine ok, thank you."
        text_cat, text_conf, _ = self.text_analyzer.analyze(polite_text)

        # High energy audio with wide dynamic range and zero pauses simulating shouting
        speech_features = {
            "rms_energy": 0.28,
            "zero_crossing_rate": 0.18,
            "dynamic_range": 0.55,
            "pause_ratio": 0.05,
            "pitch_variability": 0.60,
        }
        fused_cat, fused_conf, source, meta = self.classifier.fuse(
            text_category=text_cat,
            text_confidence=text_conf,
            speech_features=speech_features,
            conversation_context=[],
        )
        self.assertEqual(fused_cat, EmotionCategory.ANGRY)
        self.assertEqual(meta.get("resolution_rule"), "vocal_agitation_override")

    # 7. Low-confidence fallback to neutral test
    async def test_07_low_confidence_fallback(self):
        ambiguous_text = "Um, maybe or maybe not, just checking general things."
        res = await self.detector.detect_emotion(text=ambiguous_text)
        self.assertEqual(res.category, EmotionCategory.NEUTRAL)
        self.assertEqual(res.voice_style, VoiceStyle.CLEAR_PROFESSIONAL)

    # 8. Multilingual emotion test across all 7 supported languages
    async def test_08_multilingual_emotions(self):
        multilingual_samples = [
            ("hi", "फसल बहुत अच्छी हुई है, बहुत खुशी है और बड़ा मुनाफा मिला!", EmotionCategory.HAPPY),
            ("hi", "कीड़ा लग गया है और पत्ते पीले पड़ रहे हैं, बहुत चिंता हो रही है।", EmotionCategory.WORRIED),
            ("kn", "ಉತ್ತಮ ಫಸಲು ಬಂದಿದೆ, ತುಂಬಾ ಸಂತೋಷ ಮತ್ತು ಲಾಭವಾಗಿದೆ!", EmotionCategory.HAPPY),
            ("kn", "ಬೆಳೆ ನಷ್ಟವಾಯಿತು, ಎಲ್ಲ ಹಾಳಾಗಿದೆ, ದುಃಖವಾಗುತ್ತಿದೆ.", EmotionCategory.SAD),
            ("ml", "നല്ല വിളവ് ലഭിച്ചു, വലിയ സന്തോഷമുണ്ട്!", EmotionCategory.HAPPY),
            ("ml", "കീടബാധ കാരണം ഇലകൾ മഞ്ഞളിക്കുന്നു, വലിയ ആശങ്കയുണ്ട്.", EmotionCategory.WORRIED),
            ("ta", "பெரிய நஷ்டம், பயிர் எல்லாம் நாசமாகிவிட்டது.", [EmotionCategory.SAD, EmotionCategory.DISTRESSED]),
            ("te", "పురుగు పట్టింది, ఆకులు ఎండిపోతున్నాయి, చాలా ఆందోళనగా ఉంది.", [EmotionCategory.WORRIED]),
            ("mr", "मोठे नुकसान झाले आहे, सगळे पीक वाया गेले.", [EmotionCategory.SAD, EmotionCategory.DISTRESSED]),
        ]
        for lang, phrase, expected_cats in multilingual_samples:
            if not isinstance(expected_cats, list):
                expected_cats = [expected_cats]
            cat, conf, _ = self.text_analyzer.analyze(phrase, language=lang)
            self.assertIn(
                cat,
                expected_cats,
                f"Failed for language: {lang}, phrase: '{phrase}'. Got {cat.value}, expected one of {[c.value for c in expected_cats]}",
            )

    # 9. Bark generation or mock fallback test
    async def test_09_bark_fallback(self):
        bark = BarkProvider()
        # When torch is not present or disabled, synthesize should return None without throwing
        audio = await bark.synthesize_expressive("Test [laughs] audio", VoiceStyle.PLAYFUL_LAUGH)
        self.assertIsNone(audio)

    # 10. Laughter safeguard test with serious agricultural context
    async def test_10_laughter_safeguards(self):
        serious_phrases = [
            "Heavy crop loss due to pink bollworm",
            "Farmer committed suicide in neighboring village due to debt",
            "All my tomato plants got fungal blight and died",
            "Bank issued auction notice for farm loan",
            "Starving because drought ruined everything",
        ]
        for phrase in serious_phrases:
            self.assertFalse(
                ContextualEmotionIntelligence.is_laughter_allowed(
                    situation_context=phrase,
                    detected_emotion=EmotionCategory.DISTRESSED,
                ),
                f"Laughter safeguard failed on phrase: {phrase}",
            )
            # Map style should never be PLAYFUL_LAUGH
            style = ContextualEmotionIntelligence.map_context_to_style(
                EmotionCategory.HAPPY,
                context_text=phrase,
            )
            self.assertNotEqual(style, VoiceStyle.PLAYFUL_LAUGH)

    # 11. Latency impact measurement (ensure no regression, sub-350ms budget)
    async def test_11_latency_measurement(self):
        samples = [
            "We had a great harvest this season!",
            "My crops are dying and I don't know what to do.",
            "Can you tell me the weather forecast for tomorrow?",
            "The market price is too low, traders are looting us.",
        ]
        for s in samples:
            t0 = time.perf_counter()
            res = await self.detector.detect_emotion(text=s)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(
                elapsed_ms,
                50.0,
                f"Emotion detection exceeded 50ms budget: {elapsed_ms:.2f}ms for '{s}'",
            )

    # 12. Emotion intelligence disabled toggle test
    async def test_12_disabled_toggle(self):
        os.environ["ENABLE_EMOTION_INTELLIGENCE"] = "false"
        try:
            res = await self.detector.detect_emotion("I am crying because my crop was ruined!")
            self.assertEqual(res.category, EmotionCategory.NEUTRAL)
            self.assertEqual(res.source, "disabled_fallback")
            self.assertEqual(res.voice_style, VoiceStyle.CLEAR_PROFESSIONAL)
        finally:
            os.environ["ENABLE_EMOTION_INTELLIGENCE"] = "true"

    # 13. Bark TTS disabled toggle test
    async def test_13_bark_disabled_toggle(self):
        os.environ["ENABLE_BARK_TTS"] = "false"
        bark = BarkProvider()
        self.assertFalse(bark.is_available())


if __name__ == "__main__":
    unittest.main()
