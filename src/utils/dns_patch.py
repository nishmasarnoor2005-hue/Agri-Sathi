# src/utils/dns_patch.py
"""
Resilient Anycast & DNS Route Patch for AgriSathi
-------------------------------------------------
1. Deepgram: Routes api.deepgram.com to the verified Anycast node: 208.184.56.201.
2. Cartesia: Pre-caches verified Anycast/CloudFront edge nodes for api.cartesia.ai
   and api.cartesia.io to prevent transient macOS mDNS drops from terminating TTS.
"""

import socket
import logging

logger = logging.getLogger("agrisathi.dns_patch")

_VERIFIED_DEEPGRAM_IP = "208.184.56.201"
_VERIFIED_CARTESIA_IPS = [
    "52.84.205.117",
    "52.84.205.76",
    "52.84.205.20",
    "52.84.205.34",
]

_orig_getaddrinfo = socket.getaddrinfo

def _resilient_getaddrinfo(host, port, *args, **kwargs):
    host_str = host.decode("utf-8", errors="ignore") if isinstance(host, bytes) else (str(host) if host is not None else "")
    # Deepgram: Pin directly to verified low-latency node
    if host_str == "api.deepgram.com":
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (_VERIFIED_DEEPGRAM_IP, port))
        ]

    # Cartesia: Try system DNS first; on macOS mDNS timeout/failure, fallback to verified edge IPs
    if host_str in ("api.cartesia.ai", "api.cartesia.io"):
        try:
            res = _orig_getaddrinfo(host, port, *args, **kwargs)
            if res:
                return res
        except (socket.gaierror, socket.herror, TimeoutError):
            pass
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
            for ip in _VERIFIED_CARTESIA_IPS
        ]

    # For all hosts: Prioritize IPv4 (AF_INET) to prevent macOS IPv6 routing hangs
    try:
        res = _orig_getaddrinfo(host, port, *args, **kwargs)
        if res:
            ipv4_first = [r for r in res if r[0] == socket.AF_INET] + [r for r in res if r[0] != socket.AF_INET]
            return ipv4_first
    except Exception:
        pass

    return _orig_getaddrinfo(host, port, *args, **kwargs)

def apply_dns_patch() -> None:
    """Patches socket.getaddrinfo for resilient telephony & WebRTC streaming."""
    socket.getaddrinfo = _resilient_getaddrinfo
    logger.info("[DNS Patch] Active: Global IPv4 Priority, Deepgram Anycast (208.184.56.201) & Cartesia Resilient DNS.")
