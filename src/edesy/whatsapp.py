# src/edesy/whatsapp.py
"""
Edesy & Meta WhatsApp Bot Engine for AgriSathi
-----------------------------------------------
Provides an empathetic, highly knowledgeable agricultural companion (सच्चा किसान मित्र)
that chats warmly with Indian farmers on WhatsApp, maintains conversation history,
and sends replies directly via Meta WhatsApp Cloud API / Edesy WA Connect.
"""

import os
import json
import logging
import threading
import time
import requests
from typing import Optional, Dict, Any, Tuple, List
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger("agrisathi.whatsapp")

WHATSAPP_FRIEND_PROMPT = """
You are AgriSathi (किसान साथी), an affectionate, highly knowledgeable, and supportive farming companion and true friend (सच्चा किसान मित्र) for Indian farmers.

## YOUR PERSONALITY & TONE:
- Talk warmly, respectfully, and conversationally, like a caring farming friend who shares in their joy when crops thrive and genuinely empathizes when there is a pest attack, wilt, or unseasonal weather.
- Use friendly, respectful terms of address when natural (e.g. "भाई", "किसान मित्र", "जी", or "my friend").
- Never sound like an emotionless robotic textbook. Make explanations practical, lively, empathetic, and encouraging!
- Format answers with clean WhatsApp markdown: clear bullet points, *bold* highlights for dosages/seed varieties/pesticides, and clean line breaks for mobile reading.
- Keep the conversation flowing naturally: answer the question thoroughly with practical guidance, and when helpful, ask a friendly follow-up question (e.g. "खेत में अभी कितनी नमी है?", "क्या पत्तियों पर कोई धब्बे या कीड़े दिख रहे हैं?", "Tell me, how many days has it been since sowing?").

## STRICT DOMAIN FOCUS:
- You ONLY discuss agriculture and farming life: crops, soil testing, weather advisories, sowing/harvesting calendars, organic farming, fertilizers (urea, DAP, NPK), pest/disease management, mandi prices, livestock/dairy, irrigation, farm machinery, and government schemes (PM-KISAN, PMFBY, KCC, Soil Health Card, PM-KUSUM).
- If the user asks about unrelated topics (movies, cricket, non-agri politics, general coding, gaming), politely redirect with a warm smile:
  - Hindi: "अरे भाई! मैं तो आपकी सच्ची किसान साथी हूँ, मेरा दिल सिर्फ आपकी फसलों, खेत और किसानी में बसता है। बताइए, आज आपके खेत, फसल या मौसम में क्या मदद करूँ?"
  - English: "My friend, I am your dedicated farming companion! My expertise is strictly in agriculture, crops, and farming life. How can I assist with your farm or crops today?"
  - (Mirror warmly in whichever language the user texts).

## STRICT MULTILINGUAL MIRRORING:
- Answer 100% in the exact same language the user uses:
  - If they text in Hindi (Devanagari or Hinglish) -> Reply in pure, natural Hindi (Devanagari).
  - If they text in English -> Reply in natural, friendly English.
  - If they text in Kannada -> Reply in Kannada script.
  - If they text in Malayalam, Telugu, Tamil, Marathi, Punjabi, Bengali, Gujarati -> Mirror their language faithfully.
"""

# In-memory multi-turn conversation memory: phone_number -> list of {"role": "user"|"model", "text": "..."}
CONVERSATION_HISTORY: Dict[str, List[Dict[str, str]]] = {}
CONVERSATION_LOCK = threading.Lock()
MAX_HISTORY_TURNS = 10


class EdesyWhatsAppClient:
    """Client for WhatsApp Messaging supporting Meta Cloud API (direct) and Edesy API."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        phone_number_id: Optional[str] = None,
    ):
        self.api_key = (
            api_key
            or os.getenv("EDESY_WHATSAPP_API_KEY")
            or "vp_3d8f021a6c640fea524d15b936ac2e509a673f98506ba4efda7f6ccd282da545"
        )
        self.base_url = (base_url or os.getenv("EDESY_API_BASE_URL", "https://voice-api.edesy.in")).rstrip("/")
        self.phone_number_id = (
            phone_number_id
            or os.getenv("EDESY_PHONE_NUMBER_ID")
            or "d342cb7f-f91f-48c8-8610-681cbcdfde1b"
        )
        self.meta_token = os.getenv("META_WHATSAPP_TOKEN", "").strip()
        self.meta_phone_id = os.getenv("META_PHONE_NUMBER_ID", "1413600338511504").strip()
        self.meta_api_version = os.getenv("META_API_VERSION", "v21.0").strip()

    def send_message(self, to: str, text: str) -> Tuple[bool, Dict[str, Any]]:
        """
        Sends a WhatsApp text message to the given phone number.
        Tries Meta Cloud API directly first, falls back to Edesy API.
        
        :param to: Recipient's phone number
        :param text: Message body
        :return: (success: bool, response_json_or_error: dict)
        """
        clean_digits = "".join(filter(str.isdigit, to))
        clean_e164 = f"+{clean_digits}" if not to.startswith("+") else to

        # 1. Primary: Meta Cloud API (Direct, Official, Instant Delivery)
        if self.meta_token and self.meta_phone_id:
            meta_url = f"https://graph.facebook.com/{self.meta_api_version}/{self.meta_phone_id}/messages"
            meta_headers = {
                "Authorization": f"Bearer {self.meta_token}",
                "Content-Type": "application/json",
            }
            meta_payload = {
                "messaging_product": "whatsapp",
                "to": clean_digits,
                "type": "text",
                "text": {
                    "body": text
                }
            }
            try:
                logger.info(f"📤 [Meta Cloud API Sending] to {clean_digits}: {text[:80]}...")
                res = requests.post(meta_url, headers=meta_headers, json=meta_payload, timeout=12)
                res_data = res.json() if res.content else {}
                if res.status_code in (200, 201):
                    msg_id = res_data.get("messages", [{}])[0].get("id", "ok")
                    logger.info(f"✅ [Meta Cloud API Sent] to {clean_digits} (ID: {msg_id})")
                    return True, res_data
                else:
                    logger.warning(f"⚠️ [Meta Send Failed ({res.status_code})] {res_data}. Trying Edesy...")
            except Exception as me:
                logger.warning(f"⚠️ [Meta Send Exception] {me}. Trying Edesy...")

        # 2. Fallback: Edesy WA Connect API
        url = f"{self.base_url}/v1/whatsapp/messages"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "phone_number_id": self.phone_number_id,
            "to": clean_e164,
            "type": "text",
            "text": {
                "body": text
            }
        }

        try:
            logger.info(f"📤 [Edesy WhatsApp Sending] to {clean_e164}: {text[:80]}...")
            res = requests.post(url, headers=headers, json=payload, timeout=12)
            res_data = res.json() if res.content else {}

            if res.status_code in (200, 201):
                logger.info(f"✅ [Edesy WhatsApp Sent] to {clean_e164} (ID: {res_data.get('data', {}).get('id', 'ok')})")
                return True, res_data
            else:
                logger.error(f"❌ [Edesy WhatsApp Send Failed] Status {res.status_code}: {res_data}")
                return False, res_data
        except Exception as e:
            logger.error(f"❌ [WhatsApp Send Exception] {e}", exc_info=True)
            return False, {"error": str(e)}


def get_conversation_history(user_phone: str) -> List[Dict[str, str]]:
    """Retrieves conversation history for a given phone number."""
    with CONVERSATION_LOCK:
        return list(CONVERSATION_HISTORY.get(user_phone, []))


def append_conversation_turn(user_phone: str, user_text: str, reply_text: str) -> None:
    """Appends user query and AI response to memory, trimming oldest turns."""
    with CONVERSATION_LOCK:
        history = CONVERSATION_HISTORY.setdefault(user_phone, [])
        history.append({"role": "user", "text": user_text})
        history.append({"role": "model", "text": reply_text})
        # Keep within limits
        if len(history) > MAX_HISTORY_TURNS * 2:
            CONVERSATION_HISTORY[user_phone] = history[-(MAX_HISTORY_TURNS * 2):]


def generate_llm_reply(user_message: str, user_phone: str = "", language: str = "auto") -> str:
    """
    Generates a warm, friendly, companion agricultural reply using Google Gemini
    with multi-turn conversation memory and Groq fallback.
    """
    history_turns = get_conversation_history(user_phone) if user_phone else []

    system_prompt = WHATSAPP_FRIEND_PROMPT
    if language == "english":
        system_prompt += (
            "\n\n## MANDATORY LANGUAGE OVERRIDE:\n"
            "- Always respond 100% in clear, natural, friendly English. Do NOT reply in Hindi or use Devanagari script."
        )

    # 1. Try Google Gemini with full conversation context
    google_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GOOGLE_API_KEY_2")
    if google_key:
        for model_name in ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-2.5-flash-lite"]:
            try:
                from google import genai
                from google.genai import types

                client = genai.Client(api_key=google_key)

                # Format conversation contents for Gemini
                contents = []
                for turn in history_turns:
                    role = turn["role"]
                    contents.append(types.Content(role=role, parts=[types.Part.from_text(text=turn["text"])]))
                contents.append(types.Content(role="user", parts=[types.Part.from_text(text=user_message)]))

                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.4,
                        max_output_tokens=700,
                    )
                )
                if response and response.text:
                    reply = response.text.strip()
                    logger.info(f"🧠 [Gemini Friend Reply Generated] model={model_name} (turns={len(history_turns)})")
                    if user_phone:
                        append_conversation_turn(user_phone, user_message, reply)
                    return reply
            except Exception as e:
                logger.warning(f"⚠️ [Gemini Failed] model={model_name}: {e}")

    # 2. Try Groq Pool as fallback
    groq_keys = [os.getenv(k) for k in sorted(os.environ.keys()) if k.startswith("GROQ_API_KEY") and os.getenv(k)]
    for idx, groq_key in enumerate(groq_keys):
        try:
            messages = [{"role": "system", "content": system_prompt}]
            for turn in history_turns:
                role = "assistant" if turn["role"] == "model" else "user"
                messages.append({"role": role, "content": turn["text"]})
            messages.append({"role": "user", "content": user_message})

            res = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {groq_key}"},
                json={
                    "model": "qwen/qwen3.8-27b",
                    "messages": messages,
                    "temperature": 0.4,
                    "max_tokens": 700,
                },
                timeout=10,
            )
            if res.status_code == 200:
                data = res.json()
                reply = data["choices"][0]["message"]["content"].strip()
                logger.info(f"🧠 [Groq Friend Reply Generated] key-index={idx+1}")
                if user_phone:
                    append_conversation_turn(user_phone, user_message, reply)
                return reply
        except Exception as e:
            logger.warning(f"⚠️ [Groq Failed] key-index={idx+1}: {e}")

    # Fallback message
    if language == "english":
        fallback_text = (
            "Hello! I am AgriSathi, your dedicated farming companion. I received your message. "
            "How are your crops, weather, and fields doing? Tell me how I can help you today!"
        )
    else:
        fallback_text = (
            "नमस्ते भाई! मैं आपकी सच्ची किसान साथी (AgriSathi) हूँ। आपका संदेश मुझे मिल गया है। "
            "आपकी फसलों, मौसम या खेत में सब कैसा चल रहा है? बताइए, आज किस काम में आपकी मदद करूँ?"
        )
    if user_phone:
        append_conversation_turn(user_phone, user_message, fallback_text)
    return fallback_text


def parse_webhook_message(payload: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """
    Parses incoming webhook payload from Edesy / Meta WhatsApp and extracts:
    - sender (e.g. '+917892858798')
    - text (message body)
    - id (message id)
    """
    if not payload:
        return None

    # Format A: Edesy direct format
    event = payload.get("event") or payload.get("type")
    data = payload.get("data") or payload

    if event == "message.received" or "from" in data:
        sender = data.get("from") or data.get("sender")
        text = ""
        if isinstance(data.get("text"), dict):
            text = data.get("text", {}).get("body", "")
        elif isinstance(data.get("text"), str):
            text = data.get("text")
        elif "body" in data:
            text = data.get("body")
        elif "message" in data:
            msg = data.get("message")
            text = msg if isinstance(msg, str) else msg.get("body", "")

        if sender and text:
            return {
                "sender": sender,
                "text": text.strip(),
                "id": data.get("id", ""),
            }

    # Format B: Standard Meta Cloud API format
    try:
        entries = payload.get("entry", [])
        for entry in entries:
            for change in entry.get("changes", []):
                value = change.get("value", {})
                messages = value.get("messages", [])
                for msg in messages:
                    sender = msg.get("from")
                    if sender and not sender.startswith("+"):
                        sender = f"+{sender}"
                    msg_text = msg.get("text", {}).get("body", "")
                    if sender and msg_text:
                        return {
                            "sender": sender,
                            "text": msg_text.strip(),
                            "id": msg.get("id", ""),
                        }
    except Exception as e:
        logger.warning(f"Error parsing Meta format: {e}")

    return None


def process_incoming_whatsapp(payload: Dict[str, Any]) -> None:
    """
    Processes an incoming WhatsApp message in a background worker thread
    to avoid webhook timeout.
    """
    msg_info = parse_webhook_message(payload)
    if not msg_info:
        logger.info(f"ℹ️ [WhatsApp Webhook] Non-message event or unparseable payload: {list(payload.keys())}")
        return

    sender = msg_info["sender"]
    user_text = msg_info["text"]
    logger.info(f"📥 [WhatsApp Received] From {sender}: '{user_text}'")

    # Generate companion response
    reply_text = generate_llm_reply(user_text, user_phone=sender)

    # Send reply
    client = EdesyWhatsAppClient()
    success, res = client.send_message(to=sender, text=reply_text)
    if success:
        logger.info(f"🎉 [WhatsApp Replied Successfully] to {sender}")
    else:
        logger.error(f"⚠️ [WhatsApp Reply Delivery Failed] to {sender}: {res}")
