# src/utils/tunnel_supervisor.py
"""
Self-Healing Tunnel Supervisor for Agri-Sathi Telephony
-------------------------------------------------------
Maintains 24/7 uptime for inbound telephony calls (+917969663966) by:
1. Spawning and monitoring cloudflared tunnel to localhost:7860.
2. Capturing the live public domain (e.g., xyz.trycloudflare.com).
3. Automatically updating the Edesy Media Streams application webhook via REST API.
4. Performing continuous heartbeat checks against the tunnel.
5. Auto-healing and repairing the tunnel instantly if Cloudflare edge drops or revokes the tunnel.
"""

import os
import re
import sys
import time
import signal
import asyncio
import logging
import urllib.request
import json
import subprocess
from pathlib import Path

# Force IPv4 priority on macOS to prevent Cloudflare / STT IPv6 timeouts
from src.utils.dns_patch import apply_dns_patch
apply_dns_patch()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [TunnelSupervisor] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("agrisathi.tunnel_supervisor")

CLOUDFLARED_BIN = "/opt/homebrew/bin/cloudflared"
LOCAL_TARGET_URL = "http://127.0.0.1:7860"
HEALTH_CHECK_PATH = "/api/dashboard/stats"
EDESY_API_BASE = "https://voice-api.edesy.in"
EDESY_API_KEY = os.getenv(
    "EDESY_API_KEY",
    "vp_3d8f021a6c640fea524d15b936ac2e509a673f98506ba4efda7f6ccd282da545",
)
EDESY_APP_ID = "a1983c05-ea06-491f-b3ba-b9a432af7aa4"
ENV_FILE_PATH = Path(__file__).resolve().parent.parent.parent / ".env"
TUNNEL_INFO_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "tunnel_info.json"

DOMAIN_REGEX = re.compile(r"https://((?!api\.)[a-zA-Z0-9-]+\.trycloudflare\.com)")


def update_env_file(domain: str) -> None:
    """Updates EDESY_PUBLIC_DOMAIN in .env file and persists tunnel info."""
    os.environ["EDESY_PUBLIC_DOMAIN"] = domain
    try:
        TUNNEL_INFO_PATH.parent.mkdir(parents=True, exist_ok=True)
        TUNNEL_INFO_PATH.write_text(json.dumps({
            "domain": domain,
            "whatsapp_webhook": f"https://{domain}/api/webhook/whatsapp",
            "edesy_stream_url": f"wss://{domain}/ws/edesy",
            "updated_at": time.time()
        }, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning(f"Could not write tunnel_info.json: {e}")

    if not ENV_FILE_PATH.exists():
        return
    try:
        content = ENV_FILE_PATH.read_text(encoding="utf-8")
        if "EDESY_PUBLIC_DOMAIN=" in content:
            new_content = re.sub(
                r"EDESY_PUBLIC_DOMAIN=.*",
                f"EDESY_PUBLIC_DOMAIN={domain}",
                content,
            )
        else:
            new_content = content + f"\nEDESY_PUBLIC_DOMAIN={domain}\n"
        ENV_FILE_PATH.write_text(new_content, encoding="utf-8")
        logger.info(f"Updated .env with EDESY_PUBLIC_DOMAIN={domain}")
    except Exception as e:
        logger.warning(f"Could not update .env file: {e}")


def update_edesy_webhook(domain: str) -> bool:
    """Updates Edesy application inbound_stream_url via REST API with resilient retries."""
    stream_url = f"wss://{domain}/ws/edesy"
    endpoint = f"{EDESY_API_BASE}/v1/applications/{EDESY_APP_ID}"
    headers = {
        "x-api-key": EDESY_API_KEY,
        "Content-Type": "application/json",
        "User-Agent": "AgriSathi-TunnelSupervisor/1.0",
    }
    payload_dict = {"inbound_stream_url": stream_url}
    payload = json.dumps(payload_dict).encode("utf-8")

    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(
                endpoint, data=payload, headers=headers, method="PATCH"
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                logger.info(
                    f"✅ Successfully synchronized Edesy Webhook to: {stream_url}"
                )
                return True
        except Exception as exc:
            logger.warning(f"urllib sync attempt {attempt}/3 failed: {exc}")
            time.sleep(1.0)

    # Fallback to curl subprocess
    try:
        import subprocess
        res = subprocess.run(
            [
                "curl", "-s", "-X", "PATCH",
                "-H", f"x-api-key: {EDESY_API_KEY}",
                "-H", "Content-Type: application/json",
                "-d", json.dumps(payload_dict),
                endpoint,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if "inbound_stream_url" in res.stdout:
            logger.info(f"✅ (via curl) Successfully synchronized Edesy Webhook to: {stream_url}")
            return True
        else:
            logger.error(f"❌ Failed to update Edesy webhook via curl: {res.stdout or res.stderr}")
            return False
    except Exception as ce:
        logger.error(f"❌ Curl fallback also failed: {ce}")
        return False


def update_whatsapp_webhook(domain: str) -> bool:
    """Updates Edesy WhatsApp webhook subscription with the new public tunnel URL."""
    wa_key = os.getenv("EDESY_WHATSAPP_API_KEY", "vp_317b434949c700ee7714936f7996b60bf9f0f0457900c9ee623ff085f88fc378")
    webhook_url = f"https://{domain}/api/webhook/whatsapp"
    headers = {
        "Authorization": f"Bearer {wa_key}",
        "Content-Type": "application/json",
    }
    base = os.getenv("EDESY_API_BASE_URL", "https://voice-api.edesy.in").rstrip("/")

    # 1. Fetch current webhooks and delete stale ones
    try:
        req = urllib.request.Request(f"{base}/v1/whatsapp/webhooks", headers=headers)
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for wh in data.get("data", []):
                wh_id = wh.get("id")
                del_req = urllib.request.Request(f"{base}/v1/whatsapp/webhooks/{wh_id}", headers=headers, method="DELETE")
                try:
                    with urllib.request.urlopen(del_req, timeout=5):
                        pass
                except Exception:
                    pass
    except Exception as e:
        logger.warning(f"Could not clean old WhatsApp webhooks: {e}")

    # 2. Register fresh webhook
    payload = json.dumps({
        "url": webhook_url,
        "event_types": ["message.received", "message.status"]
    }).encode("utf-8")

    try:
        req = urllib.request.Request(f"{base}/v1/whatsapp/webhooks", data=payload, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            logger.info(f"✅ WhatsApp Webhook synchronized to: {webhook_url}")
            return True
    except Exception as e:
        logger.error(f"❌ Failed to register WhatsApp Webhook ({webhook_url}): {e}")
        return False


class TunnelSupervisor:
    """Supervises cloudflared process and guarantees tunnel connectivity."""

    def __init__(self):
        self.current_process: asyncio.subprocess.Process = None
        self.current_domain: str = None
        self.running: bool = True

    async def start(self):
        """Main supervision loop."""
        logger.info("Starting Agri-Sathi 24/7 Self-Healing Tunnel Supervisor...")

        while self.running:
            try:
                success = await self._run_tunnel_cycle()
                if not self.running:
                    break
                logger.warning("Tunnel cycle exited. Restarting tunnel in 2 seconds...")
                await asyncio.sleep(2)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Unexpected error in tunnel cycle: {e}", exc_info=True)
                await asyncio.sleep(3)

        logger.info("Tunnel supervisor stopped.")

    async def _run_tunnel_cycle(self) -> bool:
        """Runs a single tunnel lifecycle until termination or failure."""
        cmd = [CLOUDFLARED_BIN, "tunnel", "--url", LOCAL_TARGET_URL]
        logger.info(f"Launching fresh tunnel: {' '.join(cmd)}")

        self.current_process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        domain_future = asyncio.get_event_loop().create_future()

        # Task to read stderr and find the domain
        async def read_stderr():
            while self.running:
                line = await self.current_process.stderr.readline()
                if not line:
                    break
                decoded = line.decode("utf-8", errors="replace").strip()
                if any(err_sig in decoded for err_sig in [
                    "Unauthorized: Tunnel not found",
                    "ERR Register tunnel error",
                    "Quitting",
                ]):
                    logger.warning(f"Cloudflare fatal error: {decoded}")
                    if not domain_future.done():
                        domain_future.set_exception(RuntimeError("Tunnel failed to register"))
                    if self.current_process and self.current_process.returncode is None:
                        try:
                            self.current_process.terminate()
                        except Exception:
                            pass
                    break

                match = DOMAIN_REGEX.search(decoded)
                if match and not domain_future.done():
                    found_domain = match.group(1).strip()
                    if found_domain and not found_domain.startswith("api."):
                        domain_future.set_result(found_domain)
                        logger.info(f"🌐 Active tunnel domain acquired: {found_domain}")

        stderr_task = asyncio.create_task(read_stderr())

        try:
            # Wait up to 25 seconds for domain acquisition
            domain = await asyncio.wait_for(domain_future, timeout=25.0)
            self.current_domain = domain

            # 1. Update .env file
            update_env_file(domain)

            # 2. Update Edesy application webhook
            update_edesy_webhook(domain)
            update_whatsapp_webhook(domain)

            # 3. Monitor tunnel health via process state, stderr events, local backend, and public routing
            public_fail_count = 0
            while self.running:
                await asyncio.sleep(10)

                # Check process alive
                if self.current_process.returncode is not None:
                    logger.warning(f"cloudflared exited with code {self.current_process.returncode}. Triggering heal...")
                    break

                if stderr_task.done():
                    logger.warning("cloudflared stderr stream terminated. Triggering heal...")
                    break

                # Verify local Agri-Sathi server is answering
                is_local_healthy = await self._check_local_health()
                if not is_local_healthy:
                    logger.warning("Local server http://127.0.0.1:7860 not responding. Waiting...")

                # Verify public domain is answering externally
                is_public_healthy = await self._check_public_health(domain)
                if not is_public_healthy:
                    public_fail_count += 1
                    logger.warning(f"Public domain https://{domain} unreachable (fail {public_fail_count}/10)...")
                    if public_fail_count >= 10:
                        logger.error(f"Public tunnel https://{domain} is dead. Restarting cloudflared now...")
                        break
                else:
                    public_fail_count = 0

        except (asyncio.TimeoutError, RuntimeError) as err:
            logger.error(f"Failed to acquire live domain from tunnel: {err}")
        finally:
            stderr_task.cancel()
            await self._kill_process()

        return True

    async def _check_public_health(self, domain: str) -> bool:
        """Verifies that the trycloudflare public domain is currently routing to our app using IPv4."""
        loop = asyncio.get_event_loop()

        def _do_ping():
            try:
                res = subprocess.run(
                    ["curl", "-4", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-m", "5", f"https://{domain}{HEALTH_CHECK_PATH}"],
                    capture_output=True,
                    text=True,
                    timeout=7,
                )
                if res.stdout.strip() == "200":
                    return True
            except Exception:
                pass

            try:
                url = f"https://{domain}{HEALTH_CHECK_PATH}"
                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": "AgriSathi-Watchdog/1.0"},
                )
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status == 200
            except Exception:
                return False

        try:
            return await loop.run_in_executor(None, _do_ping)
        except Exception:
            return False

    async def _check_local_health(self) -> bool:
        """Pings local backend to ensure Agri-Sathi server is up."""
        loop = asyncio.get_event_loop()

        def _do_ping():
            try:
                res = subprocess.run(
                    ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-m", "3", f"http://127.0.0.1:7860{HEALTH_CHECK_PATH}"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if res.stdout.strip() == "200":
                    return True
            except Exception:
                pass

            try:
                url = f"http://127.0.0.1:7860{HEALTH_CHECK_PATH}"
                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": "AgriSathi-Watchdog/1.0"},
                )
                with urllib.request.urlopen(req, timeout=3) as r:
                    return r.status == 200
            except Exception:
                return False

        try:
            return await loop.run_in_executor(None, _do_ping)
        except Exception:
            return False

    async def _kill_process(self):
        """Gracefully terminates and cleans up cloudflared process."""
        if self.current_process:
            try:
                self.current_process.terminate()
                await asyncio.wait_for(self.current_process.wait(), timeout=3.0)
            except Exception:
                try:
                    self.current_process.kill()
                except Exception:
                    pass
            self.current_process = None


def main():
    supervisor = TunnelSupervisor()

    def handle_sig(sig, frame):
        logger.info(f"Received exit signal {sig}. Shutting down...")
        supervisor.running = False
        if supervisor.current_process:
            try:
                supervisor.current_process.kill()
            except Exception:
                pass
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    asyncio.run(supervisor.start())


if __name__ == "__main__":
    main()
