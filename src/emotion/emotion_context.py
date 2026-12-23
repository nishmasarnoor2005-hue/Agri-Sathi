# src/emotion/emotion_context.py
"""
Contextual Emotion Intelligence & Voice Tone Planner
----------------------------------------------------
Translates detected emotional signals and agricultural situations
into appropriate conversational tones, voice styles, and LLM directives.
Enforces strict responsible AI safeguards (never laugh at loss/distress).
"""

import logging
from typing import Dict, Any, Tuple
from src.emotion.emotion_config import EmotionCategory, VoiceStyle

logger = logging.getLogger("agrisathi.emotion.context")


# Strict Safeguards: Situations where laughter or flippant tone is strictly prohibited
FORBIDDEN_LAUGHTER_KEYWORDS = [
    "loss", "ruin", "suicide", "debt", "pest", "disease", "damage",
    "dead", "failed", "blight", "rot", "flood", "drought", "loan",
    "hospital", "nuksan", "barbaad", "karza", "aatmahatya", "sukha",
    "ro raha", "sick", "illness", "auction", "auctioned", "dying"
]


class ContextualEmotionIntelligence:
    """
    Determines the appropriate emotional response and delivery style
    based on the farmer's agricultural context and emotional state.
    """

    @classmethod
    def is_laughter_allowed(
        cls,
        situation_context: str,
        detected_emotion: EmotionCategory = EmotionCategory.NEUTRAL,
    ) -> bool:
        """
        Enforces responsible AI guardrails: strictly forbids laughter or frivolous tones
        during distress, crop failure, disease, debt, suicide, or tragedy.
        """
        text_lower = (situation_context or "").lower()
        if detected_emotion in (EmotionCategory.DISTRESSED, EmotionCategory.SAD, EmotionCategory.ANGRY, EmotionCategory.FRUSTRATED):
            return False
        if any(keyword in text_lower for keyword in FORBIDDEN_LAUGHTER_KEYWORDS):
            return False
        return True

    @classmethod
    def map_context_to_style(
        cls,
        category: EmotionCategory,
        context_text: str = "",
    ) -> VoiceStyle:
        """Convenience method to resolve target VoiceStyle given category and context."""
        style, _, _ = cls.resolve_response_style(category, context_text)
        return style

    @classmethod
    def resolve_response_style(
        cls,
        category: EmotionCategory,
        text: str,
        confidence: float = 1.0,
    ) -> Tuple[VoiceStyle, str, Dict[str, Any]]:
        """
        Determines (VoiceStyle, conversational_instruction, metadata).
        """
        text_lower = text.lower() if text else ""
        is_serious_situation = any(k in text_lower for k in FORBIDDEN_LAUGHTER_KEYWORDS)
        
        meta = {
            "category": category.value,
            "confidence": confidence,
            "is_serious_situation": is_serious_situation,
        }

        # 1. Extreme Distress
        if category == EmotionCategory.DISTRESSED or any(k in text_lower for k in ["suicide", "aatmahatya", "kill myself", "lost everything"]):
            style = VoiceStyle.CALM_REASSURING
            instruction = (
                "EMOTION DIRECTIVE [CRITICAL DISTRESS]: The farmer is facing extreme emotional or financial distress. "
                "Respond with deep calmness, respect, and utmost empathy. Reassure them that they are not alone and that solutions exist. "
                "Provide immediate practical support and helpline resources calmly. NEVER sound hurried or dismissive."
            )
            return style, instruction, meta

        # 2. Sadness or Crop Damage
        if category == EmotionCategory.SAD or any(k in text_lower for k in ["crop loss", "nuksan", "destroyed", "died", "ruined"]):
            style = VoiceStyle.GENTLE_EMPATHETIC
            instruction = (
                "EMOTION DIRECTIVE [EMPATHETIC]: The farmer has suffered a loss or setback. "
                "Speak with a gentle, supportive, and understanding tone. Validate their feelings first with a comforting sentence "
                "before offering agronomic or recovery advice."
            )
            return style, instruction, meta

        # 3. Worried / Pest Infestation / Drought
        if category == EmotionCategory.WORRIED or any(k in text_lower for k in ["pest", "keeda", "yellow leaves", "drying", "disease"]):
            style = VoiceStyle.CONCERNED_HELPFUL
            instruction = (
                "EMOTION DIRECTIVE [REASSURING]: The farmer is worried about their crop or field. "
                "Respond with a calm, reassuring, and helpful tone. Give them confidence that the problem can be tackled, "
                "and clearly lay out the immediate steps they should take."
            )
            return style, instruction, meta

        # 4. Frustrated or Angry
        if category in (EmotionCategory.FRUSTRATED, EmotionCategory.ANGRY):
            style = VoiceStyle.PATIENT_CALM
            instruction = (
                "EMOTION DIRECTIVE [PATIENT]: The farmer is frustrated or angry (e.g. regarding mandi rates, delays, or bureaucracy). "
                "Stay completely patient, polite, calm, and respectful. Do not argue, deflect, or get defensive. "
                "Acknowledge their difficulty empathetically and provide clear, transparent facts."
            )
            return style, instruction, meta

        # 5. Confused
        if category == EmotionCategory.CONFUSED:
            style = VoiceStyle.CLEAR_PROFESSIONAL
            instruction = (
                "EMOTION DIRECTIVE [CLARIFICATION]: The farmer is confused or uncertain. "
                "Speak very clearly and break down information into simple, easy-to-follow single steps. "
                "Avoid technical jargon and confirm whether they understood."
            )
            return style, instruction, meta

        # 6. Happy or Excited (Bumper harvest, good price)
        if category in (EmotionCategory.HAPPY, EmotionCategory.EXCITED):
            # Guardrail: Check if serious keywords are present
            if is_serious_situation:
                style = VoiceStyle.CLEAR_PROFESSIONAL
                instruction = "EMOTION DIRECTIVE [PROFESSIONAL]: Maintain a supportive, balanced, professional tone."
            else:
                style = VoiceStyle.WARM_CHEERFUL
                instruction = (
                    "EMOTION DIRECTIVE [WARM & CHEERFUL]: The farmer is happy or celebrating a good harvest/profit! "
                    "Share in their joy warmly and enthusiastically. Congratulate them genuinely and encourage their success."
                )
            return style, instruction, meta

        # 7. Default Neutral / Technical
        style = VoiceStyle.CLEAR_PROFESSIONAL
        instruction = (
            "EMOTION DIRECTIVE [PROFESSIONAL]: The farmer is asking a technical or informational question. "
            "Respond in a friendly, clear, respectful, and professional tone."
        )
        return style, instruction, meta

    @classmethod
    def get_structured_prompt_block(
        cls,
        category: EmotionCategory = EmotionCategory.NEUTRAL,
        confidence: float = 0.90,
        voice_style: VoiceStyle = VoiceStyle.CLEAR_PROFESSIONAL,
        language: str = "english",
        text: str = "",
        farming_context: str = "",
    ) -> str:
        """
        Formats a system prompt injection block describing the current emotional context.
        """
        effective_text = text or farming_context or ""
        _, instruction, _ = cls.resolve_response_style(category, effective_text, confidence)
        
        block = (
            f"\n\n--- [ACTIVE EMOTIONAL INTELLIGENCE CONTEXT] ---\n"
            f"• Detected Farmer Emotion: {category.value.upper()} (Confidence: {confidence:.2f})\n"
            f"• Target Vocal Style: {voice_style.value}\n"
            f"• Primary Spoken Language: {language.upper()}\n"
            f"• Guidance: {instruction}\n"
            f"• Non-Verbal Expressiveness: Reflect warmth and empathy in words naturally. Do NOT emit raw brackets or markdown asterisks."
        )
        return block
