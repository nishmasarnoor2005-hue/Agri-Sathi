# src/edesy/config.py
"""
Edesy Inbound Media Streams Configuration
------------------------------------------
Central configuration for Edesy telephony and media stream handling.
"""

import os
from typing import Optional
from dotenv import load_dotenv

load_dotenv()


class EdesyConfig:
    """Configuration settings for Edesy Media Streams."""

    API_KEY: str = os.getenv(
        "EDESY_API_KEY",
        "vp_3d8f021a6c640fea524d15b936ac2e509a673f98506ba4efda7f6ccd282da545",
    )
    API_BASE_URL: str = os.getenv("EDESY_API_BASE_URL", "https://voice-api.edesy.in")
    PHONE_NUMBER_ID: str = os.getenv(
        "EDESY_PHONE_NUMBER_ID", "d342cb7f-f91f-48c8-8610-681cbcdfde1b"
    )
    PHONE_NUMBER: str = os.getenv("EDESY_PHONE_NUMBER", "+917969663966")
    STREAM_SAMPLE_RATE: int = int(os.getenv("EDESY_STREAM_SAMPLE_RATE", "16000"))
    WEBSOCKET_PATH: str = os.getenv("EDESY_WEBSOCKET_PATH", "/ws/edesy")
    MAX_CONCURRENT_CALLS: int = int(os.getenv("EDESY_MAX_CONCURRENT_CALLS", "10"))
    AUDIO_FRAME_DURATION_MS: int = int(os.getenv("EDESY_AUDIO_FRAME_DURATION_MS", "20"))
    PUBLIC_DOMAIN: str = os.getenv("EDESY_PUBLIC_DOMAIN", "").strip()

    @classmethod
    def get_stream_url(cls, domain: Optional[str] = None) -> str:
        """Constructs the full public wss:// URL for Edesy Media Streams."""
        dom = domain or os.getenv("EDESY_PUBLIC_DOMAIN", "").strip() or cls.PUBLIC_DOMAIN
        if not dom:
            dom = "localhost:7860"
        
        # Strip existing protocol if supplied
        dom = dom.replace("https://", "").replace("http://", "").replace("wss://", "").replace("ws://", "").strip("/")
        return f"wss://{dom}{cls.WEBSOCKET_PATH}"

    @classmethod
    def validate(cls) -> None:
        """Validates critical Edesy configurations."""
        if not cls.API_KEY:
            raise ValueError("Missing EDESY_API_KEY in environment.")
        if cls.STREAM_SAMPLE_RATE not in (8000, 16000):
            raise ValueError(f"Unsupported EDESY_STREAM_SAMPLE_RATE: {cls.STREAM_SAMPLE_RATE}. Must be 8000 or 16000.")
