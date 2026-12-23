# src/utils/phone.py
"""
Phone Number Normalization & Farmer Name Extraction Utility
-----------------------------------------------------------
Ensures consistent phone identity across all telecom and WebRTC channels,
preventing caller profile collisions and erroneous name assignments.
"""

import re
import logging
from typing import Optional

logger = logging.getLogger("agrisathi.utils.phone")

JUNK_NAME_TERMS = {
    "farmer", "me", "myself", "kisan", "caller", "user", "anonymous",
    "hello", "hi", "hey", "namaste", "vanakkam", "namaskara",
    "sir", "madam", "yes", "no", "ha", "haan", "nahi", "none", "null",
    "tomato", "potato", "onion", "wheat", "rice", "paddy", "weather", "mandi", "price",
    "please", "tell", "help", "know", "question", "problem",
}


def normalize_phone_number(raw_phone: Optional[str]) -> str:
    """
    Normalizes any telephone input into standard Indian E.164 format (+91XXXXXXXXXX).
    Handles leading zeros (06364039135 -> +916364039135), 10-digit formats (6364039135 -> +916364039135),
    91-prefixed numbers (916364039135 -> +916364039135), and existing E.164 strings.
    """
    if not raw_phone:
        return "caller"

    # Remove all formatting whitespace, brackets, hyphens
    cleaned = re.sub(r"[^\d+]", "", str(raw_phone).strip())

    # Extract pure digits
    digits = re.sub(r"\D", "", cleaned)

    if not digits:
        return cleaned or "caller"

    # 10-digit Indian mobile (e.g. 9876543210)
    if len(digits) == 10:
        return f"+91{digits}"

    # 11-digit starting with 0 (e.g. 09876543210)
    if len(digits) == 11 and digits.startswith("0"):
        return f"+91{digits[1:]}"

    # 12-digit starting with 91 (e.g. 919876543210)
    if len(digits) == 12 and digits.startswith("91"):
        return f"+{digits}"

    # International number already with leading +
    if cleaned.startswith("+") and len(digits) >= 10:
        return f"+{digits}"

    # Any other 10+ digit sequence -> use last 10 digits as Indian national number
    if len(digits) >= 10:
        return f"+91{digits[-10:]}"

    return cleaned or "caller"


def clean_name_token(token: str) -> str:
    """Strips conversational noise and affixes from a candidate name."""
    cand = token.strip(".,!?:;\"' \t\n\r")
    # Remove leading identification prefixes
    cand = re.sub(
        r"^(i am|my name is|this is|i\'m|mera naam|nanna hesaru|ente peru|naa peru|naam hai|naam|name)\s+",
        "", cand, flags=re.IGNORECASE
    ).strip()
    # Remove trailing auxiliary markers
    cand = re.sub(
        r"\s+(hai|he|aanu|ide|hundi|here|ji|bol raha hoon|bol rahi hoon|bol raha hu)$",
        "", cand, flags=re.IGNORECASE
    ).strip()
    return cand.strip(".,!?:;\"' ")


def extract_farmer_name(text: str, is_name_prompted: bool = False) -> str:
    """
    Extracts a legitimate farmer name from an utterance while discarding junk tokens.
    
    Args:
        text: Spoken utterance transcript from the caller.
        is_name_prompted: True if AgriSathi explicitly asked for their name in the previous turn.
    """
    if not text:
        return ""

    clean = text.strip()

    # Rule 1: Explicit introduction patterns across Indian languages
    intro_patterns = [
        r"(?:my name is|i am|this is|i\'m)\s+([A-Za-z\s]+?)(?:\s+(?:from|and|here)|[.,!?]|$)",
        r"(?:mera naam|naam hai|naam)\s+([A-Za-z\u0900-\u097F\s]+?)(?:\s+(?:hai|he|bol)|[.,!?]|$)",
        r"(?:nanna hesaru)\s+([A-Za-z\u0C80-\u0CFF\s]+?)(?:\s+(?:antha|ide)|[.,!?]|$)",
        r"(?:ente peru)\s+([A-Za-z\u0D00-\u0D7F\s]+?)(?:\s+(?:aanu)|[.,!?]|$)",
    ]

    for p in intro_patterns:
        m = re.search(p, clean, re.IGNORECASE)
        if m:
            cand = clean_name_token(m.group(1))
            words = cand.split()
            if 1 <= len(words) <= 3 and len(cand) >= 2:
                lower_words = [w.lower() for w in words]
                if not any(w in JUNK_NAME_TERMS for w in lower_words):
                    return cand.title()

    # Rule 2: If the AI just asked "May I know your name please?", the entire utterance is likely their name
    if is_name_prompted:
        cand = clean_name_token(clean)
        words = cand.split()
        if 1 <= len(words) <= 3 and len(cand) >= 2:
            lower_words = [w.lower() for w in words]
            # Ensure no command, crop, or junk words exist in the utterance
            if not any(w in JUNK_NAME_TERMS for w in lower_words):
                return cand.title()

    return ""
