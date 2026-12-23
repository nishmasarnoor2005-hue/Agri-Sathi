from dotenv import load_dotenv
load_dotenv()

from src.utils.dns_patch import apply_dns_patch
apply_dns_patch()

from livekit.agents import cli, WorkerOptions
import logging
import os
import sys
import time
from src.agent import entrypoint
from src.config import Config

# Configure basic logging for the application
logging.basicConfig(level=logging.INFO)


def prewarm_fnc(proc):
    """
    Called before the worker starts accepting jobs.
    We validate config here and prewarm VAD to prevent in-call event loop stalls.
    """
    try:
        apply_dns_patch()
        Config.validate()
        print("✅ Configuration validated successfully!")
        from livekit.plugins import silero
        proc.userdata["vad"] = silero.VAD.load()
        print("✅ Silero VAD prewarmed successfully!")
    except Exception as e:
        print(f"❌ Initialization Error: {e}")
        raise


if __name__ == "__main__":
    print("🚀 AgriSathi Worker starting...")
    while True:
        try:
            cli.run_app(
                WorkerOptions(
                    entrypoint_fnc=entrypoint,
                    prewarm_fnc=prewarm_fnc,
                    ws_url=Config.LIVEKIT_URL,
                    api_key=Config.LIVEKIT_API_KEY,
                    api_secret=Config.LIVEKIT_API_SECRET,
                    initialize_process_timeout=60.0,
                    num_idle_processes=0 if (os.getenv("LOW_MEMORY_MODE", "").lower() == "true" or os.getenv("RENDER")) else 1,
                    agent_name="agrisathi",
                    max_retry=999999,
                )
            )
            break
        except KeyboardInterrupt:
            print("🛑 LiveKit worker stopped by user.")
            break
        except SystemExit as err:
            if err.code in (0, None):
                break
            print(f"⚠️ LiveKit worker exited ({err.code}). Auto-reconnecting in 3 seconds...")
            time.sleep(3)
        except Exception as err:
            print(f"⚠️ LiveKit worker disconnected ({err}). Auto-reconnecting in 3 seconds...")
            time.sleep(3)

