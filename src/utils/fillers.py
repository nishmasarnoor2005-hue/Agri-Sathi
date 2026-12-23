# src/utils/fillers.py
"""
Multilingual Processing & Thinking Fillers for AgriSathi
---------------------------------------------------------
Immediately speaks an acknowledgment in the caller's spoken language
whenever a tool or data lookup is initiated, eliminating silence.
"""

import logging
from typing import Any

logger = logging.getLogger("agrisathi.fillers")

PROCESSING_PHRASES = {
    "kannada": "ಒಂದು ಕ್ಷಣ ಕಾಯಿರಿ, ನಾನು ಪರಿಶೀಲಿಸಿ ತಿಳಿಸುತ್ತೇನೆ.",
    "hindi": "एक सेकंड रुकिए, मैं जानकारी देखकर बताती हूँ।",
    "telugu": "ఒక్క క్షణం ఆగండి, నేను వివరాలు చూసి చెబుతాను.",
    "tamil": "ஒரு நிமிடம் காத்திருங்கள், நான் சரிபார்த்து சொல்கிறேன்.",
    "malayalam": "ഒരു നിമിഷം കാത്തിരിക്കൂ, ഞാൻ പരിശോധിച്ചു പറയാം.",
    "marathi": "एक मिनिट थांबा, मी माहिती तपासून सांगते.",
    "punjabi": "ਇੱਕ ਮਿੰਟ ਰੁਕੋ ਜੀ, ਮੈਂ ਜਾਣਕਾਰੀ ਚੈੱਕ ਕਰਕੇ ਦੱਸਦੀ ਹਾਂ।",
    "bengali": "একটু অপেক্ষা করুন, আমি তথ্য দেখে জানাচ্ছি।",
    "gujarati": "એક મિનિટ રાહ જુઓ, હું માહિતી જોઈને જણાવું છું.",
    "english": "Just a moment, let me check that for you.",
}

def acknowledge_processing(context: Any, custom_phrase: str = None) -> None:
    """
    Speaks an immediate bridge phrase in the caller's language without polluting chat history.
    """
    try:
        if not context or not hasattr(context, "session"):
            return
        
        session = context.session
        lang = str(session.userdata.get("language", "english")).lower().strip()
        
        # Select phrase based on language
        phrase = custom_phrase or PROCESSING_PHRASES.get(lang, PROCESSING_PHRASES["english"])
        
        logger.info(f"🗣️ Speaking processing filler in [{lang}]: '{phrase}'")
        session.say(phrase, allow_interruptions=True, add_to_chat_ctx=False)
    except Exception as e:
        logger.debug(f"Acknowledgment speech notice: {e}")
