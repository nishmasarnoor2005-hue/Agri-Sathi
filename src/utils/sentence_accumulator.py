# src/utils/sentence_accumulator.py
"""
Streaming Sentence & Phrase Boundary Accumulator
------------------------------------------------
Accumulates streaming LLM tokens in real-time and segments them into
syntactically complete, natural spoken sentences for Cartesia TTS streaming.
Prevents false sentence splitting on decimals (e.g., 2.5 kg), abbreviations
(e.g., APMC, Dr., Rs.), or currency markers.
"""

import re
from typing import AsyncIterator, List, Optional

# Abbreviations and tokens that should not trigger sentence termination
COMMON_ABBREVIATIONS = {
    "dr.", "mr.", "mrs.", "ms.", "prof.", "sr.", "jr.",
    "e.g.", "i.e.", "etc.", "vs.", "approx.",
    "rs.", "inr.", "kg.", "gm.", "km.", "ft.",
    "apmc.", "ha.", "no.", "p.m.", "a.m."
}

# Sentence termination characters across English and Indic scripts
SENTENCE_TERMINATORS = {".", "!", "?", "।", "|", "\n"}


class StreamingSentenceAccumulator:
    """
    Consumes streaming LLM token chunks and yields complete, natural sentences
    as soon as a valid sentence boundary is detected.
    """

    def __init__(self, min_sentence_words: int = 3, min_chars: int = 15):
        self.min_sentence_words = min_sentence_words
        self.min_chars = min_chars
        self._buffer: str = ""
        self._sentences_yielded: int = 0

    def add_token(self, token: str) -> List[str]:
        """
        Appends a streaming token chunk to the internal buffer and returns
        any complete sentences that have finished forming.
        """
        if not token:
            return []

        self._buffer += token
        return self._extract_completed_sentences()

    def _extract_completed_sentences(self) -> List[str]:
        completed = []

        while True:
            boundary_idx = self._find_next_sentence_boundary(self._buffer)
            if boundary_idx is None:
                break

            sentence = self._buffer[:boundary_idx].strip()
            self._buffer = self._buffer[boundary_idx:].lstrip()

            if sentence and len(sentence.split()) >= self.min_sentence_words:
                completed.append(sentence)
                self._sentences_yielded += 1

        return completed

    def finalize(self) -> List[str]:
        """Flushes any remaining text in the buffer at the end of the LLM stream."""
        remaining = self._buffer.strip()
        self._buffer = ""
        if remaining:
            self._sentences_yielded += 1
            return [remaining]
        return []

    def _find_next_sentence_boundary(self, text: str) -> Optional[int]:
        """
        Finds the end index of the first legitimate sentence boundary.
        Returns None if no full sentence is formed yet.
        """
        length = len(text)
        if length < self.min_chars:
            return None

        i = 0
        while i < length:
            char = text[i]

            if char in SENTENCE_TERMINATORS:
                # Check for Indic purna viram (।) or newline
                if char in ("।", "|", "\n"):
                    return i + 1

                # If character is dot / exclamation / question
                if char in (".", "!", "?"):
                    # Check 1: Avoid decimal numbers (e.g., 2.5 or ₹18.50)
                    if char == ".":
                        if i > 0 and i < length - 1:
                            prev_c = text[i - 1]
                            next_c = text[i + 1]
                            if prev_c.isdigit() and next_c.isdigit():
                                i += 1
                                continue

                    # Check 2: Avoid common abbreviations (e.g., Rs., Dr., APMC.)
                    sub_before = text[: i + 1].strip()
                    last_word = sub_before.split()[-1].lower() if sub_before.split() else ""
                    if last_word in COMMON_ABBREVIATIONS:
                        i += 1
                        continue

                    # Check 3: Check that it's followed by whitespace or end of string
                    if i == length - 1 or text[i + 1].isspace() or text[i + 1] in ('"', "'", "”", "’"):
                        candidate = text[: i + 1].strip()
                        if len(candidate.split()) >= self.min_sentence_words:
                            return i + 1

            i += 1

        return None
