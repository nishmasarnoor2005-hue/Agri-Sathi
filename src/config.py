import os
from dotenv import load_dotenv

# Load .env file
load_dotenv()

class Config:
    """
    Single source of truth for all application configuration.
    Failed checks happen here at startup, not deep in the code.
    """
    LIVEKIT_URL = os.getenv("LIVEKIT_URL")
    LIVEKIT_API_KEY = os.getenv("LIVEKIT_API_KEY")
    LIVEKIT_API_SECRET = os.getenv("LIVEKIT_API_SECRET")
    GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
    GOOGLE_API_KEY_2 = os.getenv("GOOGLE_API_KEY_2")  # Second Gemini key for load balancing
    WEB_API_KEY = os.getenv("WEB_API_KEY")  # For Gemini with web search
    SUMMARY_API_KEY = os.getenv("SUMMARY_API_KEY")  # For session summarization
    GROQ_API_KEY = os.getenv("GROQ_API_KEY")  # For Groq LLM (main agent)
    GROQ_API_KEY_2 = os.getenv("GROQ_API_KEY_2")  # For Groq summarization (lower-end model)
    CARTESIA_API_KEY = os.getenv("CARTESIA_API_KEY")  # For Cartesia TTS
    CARTESIA_VOICE_ID = os.getenv("CARTESIA_VOICE_ID", "0f14d8cb-f039-41fe-a813-a9b4bee7eed8")

    @classmethod
    def get_cartesia_keys(cls) -> list[str]:
        """Returns all configured Cartesia API keys in priority order (primary + fallbacks)."""
        keys: list[str] = []
        if cls.CARTESIA_API_KEY and cls.CARTESIA_API_KEY.strip():
            keys.append(cls.CARTESIA_API_KEY.strip())
        for i in range(2, 21):
            k = os.getenv(f"CARTESIA_API_KEY_{i}")
            if k and k.strip() and k.strip() not in keys:
                keys.append(k.strip())
        fb = os.getenv("CARTESIA_FALLBACK_KEYS", "")
        for k in fb.split(","):
            k = k.strip()
            if k and k not in keys:
                keys.append(k)
        return keys
    # GOOGLE_TTS_API_KEY = os.getenv("GOOGLE_TTS_API_KEY")  # For Google STT/TTS
    DEEPGRAM_API_KEY = os.getenv("DEEPGRAM_API_KEY")  # For Deepgram STT/TTS
    # Weather & Agri Monitoring API
    AGRO_API_KEY = os.getenv("AGRO_API_KEY") or "5254dacacec80c9ea60335bf302bd46c"
    WEATHER_API_KEY = os.getenv("WEATHER_API_KEY") or os.getenv("OPENWEATHERMAP_API_KEY") or "30e1bb5017240d0ab32be68eea525ba1"
    MANDI_API_KEY = os.getenv("MANDI_API_KEY") or "579b464db66ec23bdd0000016b24d5b4a3534eba400491f0d9f1a066"
    
    # Logic Configuration
    MAX_CALL_DURATION = int(os.getenv("MAX_CALL_DURATION", "1800"))  # 30 minutes generous limit
    ENABLE_BARGE_IN = os.getenv("ENABLE_BARGE_IN", "true").lower() in ("true", "1", "yes")
    
    # Edesy Media Streams Telephony
    EDESY_API_KEY = os.getenv("EDESY_API_KEY", "vp_a124518f8a39311b8aeb9e894dd1999dc98e137e8927f763f0f5b75d8f5975f5")
    EDESY_API_BASE_URL = os.getenv("EDESY_API_BASE_URL", "https://voice-api.edesy.in")
    EDESY_BASE_URL = os.getenv("EDESY_BASE_URL") or EDESY_API_BASE_URL
    EDESY_PHONE_NUMBER_ID = os.getenv("EDESY_PHONE_NUMBER_ID", "d342cb7f-f91f-48c8-8610-681cbcdfde1b")
    EDESY_PHONE_NUMBER = os.getenv("EDESY_PHONE_NUMBER", "+917969663966")
    EDESY_CALLER_ID = os.getenv("EDESY_CALLER_ID") or EDESY_PHONE_NUMBER
    EDESY_STREAM_SAMPLE_RATE = int(os.getenv("EDESY_STREAM_SAMPLE_RATE", "16000"))
    EDESY_WEBSOCKET_PATH = os.getenv("EDESY_WEBSOCKET_PATH", "/ws/edesy")
    EDESY_MAX_CONCURRENT_CALLS = int(os.getenv("EDESY_MAX_CONCURRENT_CALLS", "10"))
    EDESY_AUDIO_FRAME_DURATION_MS = int(os.getenv("EDESY_AUDIO_FRAME_DURATION_MS", "20"))
    
    # Smart Reminder & Automated Callback Configuration
    REMINDER_POLL_INTERVAL = int(os.getenv("REMINDER_POLL_INTERVAL", "10"))
    REMINDER_MAX_RETRIES = int(os.getenv("REMINDER_MAX_RETRIES", "3"))
    _retry_ints = os.getenv("REMINDER_RETRY_INTERVALS", "300,600")
    REMINDER_RETRY_INTERVALS = [int(x.strip()) for x in _retry_ints.split(",") if x.strip()]
    REMINDER_DEFAULT_TIMEZONE = os.getenv("REMINDER_DEFAULT_TIMEZONE", "Asia/Kolkata")
    REMINDER_CALL_PERMITTED_START_HOUR = int(os.getenv("REMINDER_CALL_PERMITTED_START_HOUR", "6"))
    REMINDER_CALL_PERMITTED_END_HOUR = int(os.getenv("REMINDER_CALL_PERMITTED_END_HOUR", "21"))
    
    @classmethod
    def validate(cls):
        """Ensure critical variables are set.
        
        Note: LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET are NOT validated here
        because LiveKit Cloud injects them automatically at runtime.
        """
        missing = []
        # if not cls.LIVEKIT_URL: missing.append("LIVEKIT_URL")
        # if not cls.LIVEKIT_API_KEY: missing.append("LIVEKIT_API_KEY")
        # if not cls.LIVEKIT_API_SECRET: missing.append("LIVEKIT_API_SECRET")
        # if not cls.GOOGLE_API_KEY: missing.append("GOOGLE_API_KEY")
        if not cls.WEB_API_KEY: missing.append("WEB_API_KEY")
        if not cls.CARTESIA_API_KEY: missing.append("CARTESIA_API_KEY")
        if not cls.DEEPGRAM_API_KEY: missing.append("DEEPGRAM_API_KEY")

        if missing:
            raise ValueError(f"Missing required environment variables: {', '.join(missing)}")

# Validate on import (fail fast)
# Config.validate()  # Commented out for now so you can run dry tests
