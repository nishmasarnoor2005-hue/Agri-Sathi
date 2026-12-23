# src/reminders/reminder_intents.py
"""
AgriSathi Smart Reminder & Automated Callback System - NLU & Intent Engine
--------------------------------------------------------------------------
Extracts structured reminder intents, dates, times, frequencies, and tasks from
multilingual conversational farmer dialogue. Supports confirmation & clarification flows.
"""

import re
import json
import logging
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, Tuple, List
import zoneinfo

from src.config import Config
from src.utils.resilient_llm import resilient_engine

logger = logging.getLogger("agrisathi.reminders.intents")

REMINDER_SYSTEM_PROMPT = """You are AgriSathi's Reminder Intelligence Parser.
Extract reminder scheduling intent from farmer speech into structured JSON.
Current Reference Time: {current_time_iso} (Timezone: {timezone})

Supported Intents:
- CREATE_REMINDER: Single future reminder (e.g. 'in 5 minutes', 'tomorrow at 7 AM')
- CREATE_RECURRING_REMINDER: Recurring schedule (e.g. 'every day at 9 AM for 5 days', 'every Monday')
- LIST_REMINDERS: Inquiry about existing reminders (e.g. 'what reminders do I have?', 'mere reminders batao')
- CANCEL_REMINDER: Request to cancel a reminder (e.g. 'cancel my watering reminder')
- UPDATE_REMINDER: Request to reschedule or modify (e.g. 'change reminder to 10 AM')
- CONFIRM_REMINDER: User confirming a proposed reminder (e.g. 'yes schedule it', 'haan kar do', 'theek hai')

JSON Output Schema:
{{
  "intent": "CREATE_REMINDER" | "CREATE_RECURRING_REMINDER" | "LIST_REMINDERS" | "CANCEL_REMINDER" | "UPDATE_REMINDER" | "CONFIRM_REMINDER" | "UNKNOWN",
  "task_description": "Clean description of the farming activity (e.g. 'Water crops', 'Apply fertilizer')",
  "scheduled_at": "YYYY-MM-DDTHH:MM:SS",
  "repeat_type": "none" | "daily" | "weekly" | "custom",
  "repeat_interval": 1,
  "remaining_occurrences": 5 or null,
  "needs_clarification": false,
  "clarification_question": "Short question if task reason or date/time is missing or ambiguous",
  "confirmation_prompt": "Friendly summary of the parsed reminder to speak to the farmer"
}}
Output strictly valid JSON only. No markdown formatting.
"""


class ReminderIntentParser:
    """Parses natural language speech into validated reminder intents and schedules."""

    def __init__(self, default_tz: str = "Asia/Kolkata"):
        self.default_tz = default_tz

    def parse(self, user_text: str, language: str = "hindi") -> Dict[str, Any]:
        """
        Parses user utterance using fast deterministic heuristics first,
        falling back to LLM extraction for conversational variants.
        """
        clean_text = user_text.strip().lower()
        now_dt = datetime.now(zoneinfo.ZoneInfo(self.default_tz))

        # 1. Fast Heuristic: LIST_REMINDERS
        if any(p in clean_text for p in [
            "what reminders", "list reminders", "show my reminders", "show reminders",
            "mere reminder", "kaunse reminder", "reminder batao", "kya reminder hai",
            "mere kitne reminder", "active reminder"
        ]):
            return {
                "intent": "LIST_REMINDERS",
                "task_description": "",
                "scheduled_at": None,
                "repeat_type": "none",
                "needs_clarification": false if False else False,
            }

        # 2. Fast Heuristic: CANCEL_REMINDER
        cancel_matches = re.findall(
            r"(?:cancel|delete|stop|hatao|band karo|rok do)\s+(?:my\s+)?(?:reminder\s+for\s+|reminder\s+)?(.*)",
            clean_text,
        ) or re.findall(r"(.*)\s+(?:cancel|delete|hatao|band karo)", clean_text)
        if ("cancel" in clean_text or "hatao" in clean_text or "band karo" in clean_text or "stop" in clean_text) and "reminder" in clean_text:
            task = cancel_matches[0].replace("reminder", "").strip() if cancel_matches else ""
            return {
                "intent": "CANCEL_REMINDER",
                "task_description": task,
                "scheduled_at": None,
                "repeat_type": "none",
                "needs_clarification": False,
            }

        # 3. Fast Heuristic: CONFIRM_REMINDER
        if clean_text in ("yes", "haan", "ha", "haanji", "theek hai", "yes please", "confirm", "kar do", "set kar do", "schedule it"):
            return {
                "intent": "CONFIRM_REMINDER",
                "task_description": "",
                "scheduled_at": None,
                "repeat_type": "none",
                "needs_clarification": False,
            }

        # 4. Fast Heuristic: "in X minutes" / "X minute baad"
        # e.g. "Remind me to water my crops in five minutes", "in 5 minutes", "5 minute baad", "5 मिनट बाद"
        min_match = re.search(r"(?:in|after)\s+(\d+|one|two|three|four|five|ten|fifteen|twenty|thirty)\s*(?:minutes?|mins?)\b", clean_text, re.IGNORECASE)
        if not min_match:
            min_match = re.search(r"(\d+|[०-९]+|ek|do|teen|chaar|paanch|das|pandrah|bees|एक|दो|तीन|चार|पांच|दस|पंद्रह|बीस)\s*(?:मिनट|minutes?|min|ನಿಮಿಷ)\s*(?:ke\s+baad|baad|mein|me|alli)?", clean_text, re.IGNORECASE)

        if min_match:
            mins = self._word_to_int(min_match.group(1))
            sched_dt = now_dt + timedelta(minutes=mins)
            task = self._clean_task_description(clean_text, min_match.group(0))
            is_generic = self._is_generic_task(task)
            clarify_q = (
                "ज़रूर, मैं आपके बताए समय पर कॉल कर दूँगा। लेकिन आप किस काम या वजह के बारे में याद दिलाना चाहते हैं? जैसे फसल में पानी देना, खाद डालना या मंडी का भाव देखना?"
                if language == "hindi"
                else "I will be happy to schedule that call. What specific reason or task should I remind you about? (For example: watering crops, applying fertilizer, or checking market rates?)"
            )
            return {
                "intent": "CREATE_REMINDER",
                "task_description": task if not is_generic else "",
                "scheduled_at": sched_dt.isoformat(),
                "repeat_type": "none",
                "repeat_interval": 1,
                "remaining_occurrences": None,
                "needs_clarification": is_generic,
                "clarification_question": clarify_q if is_generic else None,
                "confirmation_prompt": self.generate_confirmation_prompt(task, sched_dt, "none", language) if not is_generic else clarify_q,
            }

        # 5. Fast Heuristic: "every day at X AM/PM for N days"
        # e.g. "Call me every day at 9 AM for the next five days to water my crops."
        every_day_match = re.search(
            r"(?:every\s+day|har\s+din|roz|rozaana|har\s+roz|ಪ್ರತಿದಿನ)\s*(?:at\s*)?(\d{1,2}(?::\d{2})?\s*(?:am|pm|baje|बजे|ಗಂಟೆಗೆ)?)(?:\s+for\s+(?:the\s+next\s+)?(\d+|one|two|three|four|five|six|seven|paanch|din|days)\s*(?:days|din)?)?",
            clean_text,
        )
        if every_day_match:
            time_str = every_day_match.group(1)
            days_str = every_day_match.group(2)
            occurrences = self._word_to_int(days_str) if days_str else None
            sched_dt = self._parse_time_today_or_tomorrow(time_str, now_dt)
            task = self._clean_task_description(clean_text, every_day_match.group(0))
            is_generic = self._is_generic_task(task)
            clarify_q = (
                "ज़रूर, मैं रोज़ाना कॉल कर दूँगा। लेकिन आप किस काम या विषय के बारे में याद दिलाना चाहते हैं? जैसे फसल में पानी देना या खाद डालना?"
                if language == "hindi"
                else "I will be happy to schedule daily calls. What specific task or reason should I remind you about?"
            )
            return {
                "intent": "CREATE_RECURRING_REMINDER",
                "task_description": task if not is_generic else "",
                "scheduled_at": sched_dt.isoformat(),
                "repeat_type": "daily",
                "repeat_interval": 1,
                "remaining_occurrences": occurrences,
                "needs_clarification": is_generic,
                "clarification_question": clarify_q if is_generic else None,
                "confirmation_prompt": self.generate_confirmation_prompt(task, sched_dt, "daily", language, occurrences) if not is_generic else clarify_q,
            }

        # 6. Fast Heuristic: "tomorrow at X AM/PM" / "kal subah X baje"
        tomorrow_match = re.search(r"(?:tomorrow|kal|कल|naale|ನಾಳೆ)\s*(?:morning|evening|subah|shaam|dopahar|सुबह|शाम|दोपहर|ಬೆಳಿಗ್ಗೆ)?\s*(?:at\s*)?(\d{1,2}(?::\d{2})?\s*(?:am|pm|baje|बजे|ಗಂಟೆಗೆ)?)", clean_text)
        if tomorrow_match:
            time_str = tomorrow_match.group(1)
            sched_dt = self._parse_time_on_date(now_dt + timedelta(days=1), time_str)
            task = self._clean_task_description(clean_text, tomorrow_match.group(0))
            is_generic = self._is_generic_task(task)
            clarify_q = (
                "ज़रूर, मैं कल कॉल कर दूँगा। लेकिन आप किस काम या वजह के बारे में याद दिलाना चाहते हैं? जैसे फसल में पानी देना, खाद डालना या कुछ और?"
                if language == "hindi"
                else "I will be happy to schedule that call for tomorrow. What specific reason or task should I remind you about?"
            )
            return {
                "intent": "CREATE_REMINDER",
                "task_description": task if not is_generic else "",
                "scheduled_at": sched_dt.isoformat(),
                "repeat_type": "none",
                "repeat_interval": 1,
                "remaining_occurrences": None,
                "needs_clarification": is_generic,
                "clarification_question": clarify_q if is_generic else None,
                "confirmation_prompt": self.generate_confirmation_prompt(task, sched_dt, "none", language) if not is_generic else clarify_q,
            }

        # 7. Fast Heuristic: "every Monday" / "har somwar"
        weekly_match = re.search(r"every\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)", clean_text)
        if weekly_match:
            day_name = weekly_match.group(1)
            sched_dt = self._next_weekday(now_dt, day_name, default_hour=9)
            task = self._clean_task_description(clean_text, weekly_match.group(0))
            is_generic = self._is_generic_task(task)
            clarify_q = (
                f"ज़रूर, मैं हर {day_name} को कॉल कर दूँगा। लेकिन आप किस काम के बारे में याद दिलाना चाहते हैं? जैसे सिंचाई या खेत का निरीक्षण?"
                if language == "hindi"
                else f"I can schedule a call every {day_name}. What specific task or reason should I remind you about?"
            )
            return {
                "intent": "CREATE_RECURRING_REMINDER",
                "task_description": task if not is_generic else "",
                "scheduled_at": sched_dt.isoformat(),
                "repeat_type": "weekly",
                "repeat_interval": 1,
                "remaining_occurrences": None,
                "needs_clarification": is_generic,
                "clarification_question": clarify_q if is_generic else None,
                "confirmation_prompt": self.generate_confirmation_prompt(task, sched_dt, "weekly", language) if not is_generic else clarify_q,
            }

        # 7b. Fast Heuristic: "at X AM/PM" or "X baje"
        # e.g. "Remind me at 10 AM", "Call me at 7 PM", "Mujhe 8 baje call karna"
        time_match = re.search(r"(?:at\s*)?(\d{1,2}(?::\d{2})?\s*(?:am|pm|baje|बजे|ಗಂಟೆಗೆ))\b", clean_text, re.IGNORECASE)
        if time_match and any(w in clean_text for w in ("remind", "call", "phone", "याद", "कॉल", "फोन", "रिमाइंडर", "schedule")):
            time_str = time_match.group(1)
            sched_dt = self._parse_time_today_or_tomorrow(time_str, now_dt)
            task = self._clean_task_description(clean_text, time_match.group(0))
            is_generic = self._is_generic_task(task)
            clarify_q = (
                "ज़रूर, मैं आपके बताए समय पर कॉल कर दूँगा। लेकिन आप किस काम या वजह के बारे में याद दिलाना चाहते हैं? जैसे फसल में पानी देना, खाद डालना या मंडी का भाव देखना?"
                if language == "hindi"
                else "I will be happy to schedule that call. What specific reason or task should I remind you about? (For example: watering crops, applying fertilizer, or checking market rates?)"
            )
            return {
                "intent": "CREATE_REMINDER",
                "task_description": task if not is_generic else "",
                "scheduled_at": sched_dt.isoformat(),
                "repeat_type": "none",
                "repeat_interval": 1,
                "remaining_occurrences": None,
                "needs_clarification": is_generic,
                "clarification_question": clarify_q if is_generic else None,
                "confirmation_prompt": self.generate_confirmation_prompt(task, sched_dt, "none", language) if not is_generic else clarify_q,
            }

        # 8. Fast Heuristic: Missing Time / Clarification Needed
        # If user asked for a reminder but specified no time
        if any(w in clean_text for w in ("remind me to", "call me to", "yaad dilana", "reminder lagao")):
            if not any(t in clean_text for t in ("minute", "baje", "am", "pm", "morning", "tomorrow", "subah", "shaam", "dopahar", "kal")):
                task = re.sub(r"(?:remind me to|call me to|yaad dilana|reminder lagao)\s*", "", clean_text).strip()
                clarify_q = (
                    "आप किस समय रिमाइंडर लगाना चाहते हैं?"
                    if language == "hindi"
                    else "At what time would you like me to schedule your reminder?"
                )
                return {
                    "intent": "CREATE_REMINDER",
                    "task_description": task or "Agricultural activity",
                    "scheduled_at": None,
                    "repeat_type": "none",
                    "needs_clarification": True,
                    "clarification_question": clarify_q,
                }

        # 9. LLM Resilient Extraction Fallback for colloquial/complex utterances
        return self._extract_with_llm(user_text, now_dt, language)

    def _extract_with_llm(self, text: str, now_dt: datetime, language: str) -> Dict[str, Any]:
        """Calls Groq/Gemini to extract structured reminder JSON."""
        prompt = REMINDER_SYSTEM_PROMPT.format(
            current_time_iso=now_dt.isoformat(),
            timezone=self.default_tz,
        )
        try:
            import requests
            headers = {
                "Authorization": f"Bearer {Config.GROQ_API_KEY}",
                "Content-Type": "application/json",
            }
            payload = {
                "model": "llama-3.3-70b-versatile",
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": f"Farmer Utterance: '{text}' (Language: {language})"}
                ],
                "temperature": 0.1,
                "response_format": {"type": "json_object"}
            }
            resp = requests.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=payload, timeout=5)
            if resp.status_code == 200:
                content = resp.json()["choices"][0]["message"]["content"]
                clean_res = re.sub(r"```(?:json)?\s*|\s*```", "", content).strip()
                data = json.loads(clean_res)
                if data.get("intent") in ("CREATE_REMINDER", "CREATE_RECURRING_REMINDER"):
                    if self._is_generic_task(data.get("task_description")):
                        data["needs_clarification"] = True
                        data["clarification_question"] = (
                            "आप किस बारे में रिमाइंडर चाहते हैं? जैसे फसल में पानी देना, खाद डालना या मंडी का भाव देखना?"
                            if language == "hindi"
                            else "What specific reason or task should I remind you about?"
                        )
                return data
        except Exception as e:
            logger.warning(f"[Reminder NLU Fallback Exception] {e}")

        return {
            "intent": "UNKNOWN",
            "task_description": text,
            "scheduled_at": None,
            "repeat_type": "none",
            "needs_clarification": False,
        }

    @staticmethod
    def generate_confirmation_prompt(
        task: str,
        scheduled_at: datetime,
        repeat_type: str = "none",
        language: str = "hindi",
        occurrences: Optional[int] = None,
    ) -> str:
        """Generates clear, concise natural language confirmation to repeat details to the farmer."""
        time_str = scheduled_at.strftime("%I:%M %p")
        date_str = scheduled_at.strftime("%d %B")

        if language == "hindi":
            if repeat_type == "daily":
                occ_str = f" अगले {occurrences} दिनों तक" if occurrences else ""
                return f"मैंने समझ लिया: रोज़ाना {time_str} पर{occ_str} '{task}' का रिमाइंडर। क्या मैं इसे सेट कर दूँ?"
            elif repeat_type == "weekly":
                day_name = scheduled_at.strftime("%A")
                return f"मैंने समझ लिया: हर {day_name} {time_str} पर '{task}' का रिमाइंडर। क्या मैं इसे सेट कर दूँ?"
            else:
                return f"मैंने समझ लिया: {date_str} को {time_str} पर '{task}' का रिमाइंडर। क्या मैं इसे सेट कर दूँ?"
        else:
            if repeat_type == "daily":
                occ_str = f" for the next {occurrences} days" if occurrences else ""
                return f"Understood: A daily reminder at {time_str}{occ_str} to '{task}'. Should I confirm and schedule this?"
            elif repeat_type == "weekly":
                day_name = scheduled_at.strftime("%A")
                return f"Understood: Every {day_name} at {time_str} to '{task}'. Should I confirm and schedule this?"
            else:
                return f"Understood: A reminder on {date_str} at {time_str} to '{task}'. Should I confirm and schedule this?"

    @staticmethod
    def _word_to_int(word_or_digit: Optional[str]) -> int:
        if not word_or_digit:
            return 1
        word_or_digit = str(word_or_digit).strip().lower()
        if word_or_digit.isdigit():
            return int(word_or_digit)
        mapping = {
            "one": 1, "ek": 1, "two": 2, "do": 2, "three": 3, "teen": 3,
            "four": 4, "chaar": 4, "five": 5, "paanch": 5, "six": 6, "chheh": 6,
            "seven": 7, "saat": 7, "eight": 8, "aath": 8, "nine": 9, "nau": 9,
            "ten": 10, "das": 10, "fifteen": 15, "pandrah": 15, "twenty": 20, "bees": 20,
            "thirty": 30, "tees": 30,
            "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "छह": 6,
            "सात": 7, "आठ": 8, "नौ": 9, "दस": 10, "पंद्रह": 15, "बीस": 20, "तीस": 30,
            "ಒಂದು": 1, "ಎರಡು": 2, "ಮೂರು": 3, "ನಾಲ್ಕು": 4, "ಐದು": 5, "ಹತ್ತು": 10
        }
        return mapping.get(word_or_digit, 1)

    @staticmethod
    def _is_generic_task(task: Optional[str]) -> bool:
        """Determines if a task description is empty, generic, or missing a real reason."""
        if not task:
            return True
        t = re.sub(r"[?!.,\"';:()\[\]{}]", " ", task).lower().strip()
        t = re.sub(r"\s+", " ", t)
        if not t or len(t) < 3:
            return True

        generic_terms = {
            "", "call", "reminder", "phone", "call me", "remind", "remind me", "phone karna", "kuch",
            "farming task", "agricultural activity", "farm task", "task", "something", "anything",
            "farming activity", "call karna", "yaad dilana", "reminder lagao",
            "reminder lagana", "mujhe call karna", "baat karna", "call dena",
            "ek call", "phone kar dena", "can you", "could you", "will you", "would you",
            "can you call", "can you call me", "could you call me", "will you call me",
            "call me back", "call back", "give a", "give me a", "give me a call",
            "kar dena", "karna", "karo", "kardo", "kar dijiye",
            "फोन करना", "याद दिलाना", "रिमाइंडर", "कॉल", "कॉल करना",
            "मुझे कॉल करना", "मुझे फोन करना", "ಜ್ಞಾಪನೆ", "ಜ್ಞಾಪಿಸು", "ಕಾಲ್ ಮಾಡು"
        }
        if t in generic_terms:
            return True

        generic_words = {
            # English
            "can", "could", "will", "would", "shall", "should", "may", "might", "must",
            "you", "u", "i", "me", "my", "we", "us", "our", "he", "him", "she", "her",
            "they", "them", "it", "its", "this", "that", "these", "those",
            "please", "plz", "kindly", "just", "give", "ring", "make", "do", "set", "have", "has", "had",
            "a", "an", "the", "to", "for", "about", "at", "in", "on", "of", "by", "with",
            "call", "calling", "caller", "remind", "reminding", "reminder", "phone", "phoning", "dial",
            "back", "again", "later", "soon", "now", "today", "tomorrow", "tonight",
            "yes", "no", "okay", "ok", "k", "hello", "hi", "hey", "so", "well",
            "what", "why", "how", "when", "where", "who", "which",
            "is", "am", "are", "was", "were", "be", "been", "being",
            "get", "got", "tell", "say", "ask", "talk", "speak",
            "task", "farm", "farming", "agricultural", "activity", "something", "anything",

            # Hindi / Hinglish
            "kya", "aap", "tum", "tu", "mujhe", "mujhko", "mera", "meri", "mere", "ham", "hum", "humein", "humko",
            "kripya", "zara", "bhai", "ji", "saab",
            "karna", "karo", "kardo", "kar", "dena", "dedo", "de", "dijiye", "kariye", "kijiyega",
            "sakoge", "sakte", "sakti", "sakta", "sakenge", "sakengi", "paoge", "paaoge",
            "ho", "hain", "hai", "tha", "thi", "the", "hoga", "hogi", "honge",
            "ek", "kuch", "koi", "baat", "phone", "call", "remind", "reminder", "yaad", "dilana", "dila",
            "lagao", "lagana", "laga", "set", "rakho", "rakhna",
            "bhi", "toh", "to", "hi", "se", "ko", "ke", "liye", "keliye", "baad", "mein", "me", "par", "pe",
            "wapas", "vaapas", "phir", "fir", "dobara", "dubara",
            "ute",

            # Devanagari Hindi
            "मुझे", "कॉल", "करना", "फोन", "याद", "दिलाना", "रिमाइंडर", "लगाना", "कर", "देना", "वापस", "फिर", "दोबारा",
            "क्या", "आप", "सकते", "हो", "हैं", "है", "एक", "बात", "कुछ", "कोई",

            # Kannada
            "nimage", "nanage", "ondhu", "ondu", "call", "maadi", "maadu", "kare", "jnapisi", "jnapane",
            "dayavittu", "hage", "hege", "idu", "adu", "ಜ್ಞಾಪಿಸು", "ಕಾಲ್", "ಮಾಡು"
        }
        words = [w.strip() for w in t.split() if w.strip()]
        return not words or all(w in generic_words for w in words)

    @staticmethod
    def _clean_task_description(full_text: str, time_pattern: str) -> str:
        """Strips out scheduling boilerplate to isolate the core farming action."""
        cleaned = re.sub(re.escape(time_pattern), "", full_text, flags=re.IGNORECASE)
        boilerplate_patterns = [
            r"\b(?:can|could|will|would|shall|should|may|might)\s+you(?:\s+please)?\b",
            r"\b(?:please|kindly|zara|kripya|kripya karke)\b",
            r"\b(?:remind me to|remind me that to|remind me that|remind me|remind)\b",
            r"\b(?:call me to|call me back to|call me back|call me|give me a call|give a call|ring me|make a call|call)\b",
            r"\b(?:set a reminder to|set a reminder for|set a reminder|schedule a reminder for|schedule a reminder to|schedule a reminder|set reminder|schedule call)\b",
            r"\b(?:kya aap|aap|kya tum|tum|mujhe|mujhko|humein|humko)\b",
            r"\b(?:call karna|call karo|call kar dena|call kar do|call kijiye|phone karna|phone karo|phone kar dena|baat karna)\b",
            r"\b(?:yaad dilana|yaad dila dena|yaad dila do|yaad dilao|reminder lagao|reminder lagana|reminder set karo|reminder set karna)\b",
            r"\b(?:sakoge|sakte ho|sakte hain|sakti ho|sakti hain|hoga|ho sake toh|kar paoge|sakta hai)\b",
            r"\b(?:phone kar dena|phone karna|phone karo)\b",
            r"\b(?:kar dena|kar do|kardo|kar dijiye|karna|karo)\b",
            r"\b(?:back|again|wapas|vaapas|phir|fir|dobara|dubara)\b",
            r"\b(?:ko|ke liye|keliye|ka kaam|ka reason|to|for|about)\b",
            r"\b(?:ಜ್ಞಾಪಿಸು|ಕಾಲ್ ಮಾಡು|ನೆನಪಿಸು|ಕರೆ ಮಾಡು)\b",
        ]
        for bp in boilerplate_patterns:
            cleaned = re.sub(bp, "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"[?!.,\"';:()\[\]{}]", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned.capitalize() if cleaned else ""

    @staticmethod
    def _parse_time_today_or_tomorrow(time_str: str, now_dt: datetime) -> datetime:
        """Parses time like '9 AM' or '7:30 PM' and assigns to today or tomorrow."""
        clean = time_str.replace("baje", "").strip().lower()
        hr, mn = 9, 0
        is_pm = "pm" in clean or "shaam" in clean or "raat" in clean
        is_am = "am" in clean or "subah" in clean

        digits = re.findall(r"\d+", clean)
        if digits:
            hr = int(digits[0])
            if len(digits) > 1:
                mn = int(digits[1])
            if is_pm and hr < 12:
                hr += 12
            elif is_am and hr == 12:
                hr = 0

        target = now_dt.replace(hour=hr, minute=mn, second=0, microsecond=0)
        if target <= now_dt:
            target += timedelta(days=1)
        return target

    @staticmethod
    def _parse_time_on_date(date_dt: datetime, time_str: str) -> datetime:
        clean = time_str.replace("baje", "").strip().lower()
        hr, mn = 7, 0
        is_pm = "pm" in clean or "shaam" in clean or "raat" in clean
        is_am = "am" in clean or "subah" in clean

        digits = re.findall(r"\d+", clean)
        if digits:
            hr = int(digits[0])
            if len(digits) > 1:
                mn = int(digits[1])
            if is_pm and hr < 12:
                hr += 12
            elif is_am and hr == 12:
                hr = 0

        return date_dt.replace(hour=hr, minute=mn, second=0, microsecond=0)

    @staticmethod
    def _next_weekday(now_dt: datetime, weekday_name: str, default_hour: int = 9) -> datetime:
        days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        target_idx = days.index(weekday_name.lower())
        current_idx = now_dt.weekday()
        days_ahead = (target_idx - current_idx) % 7
        if days_ahead == 0 and now_dt.hour >= default_hour:
            days_ahead = 7
        target = now_dt + timedelta(days=days_ahead)
        return target.replace(hour=default_hour, minute=0, second=0, microsecond=0)


# Singleton intent parser
reminder_intent_parser = ReminderIntentParser()
