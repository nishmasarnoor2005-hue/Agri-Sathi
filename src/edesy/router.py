# src/edesy/router.py
"""
Edesy Phone Number Routing & Stream Test CLI
---------------------------------------------
Utility to inspect Edesy phone numbers, configure media stream routing,
and execute preflight WebSocket tests against Edesy Media Servers.
"""

import os
import sys
import json
import asyncio
import argparse
import aiohttp
from typing import Dict, Any, Optional

from src.edesy.config import EdesyConfig


class EdesyClient:
    """REST client for the Edesy Voice API."""

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.api_key = api_key or EdesyConfig.API_KEY
        self.base_url = (base_url or EdesyConfig.API_BASE_URL).rstrip("/")
        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def list_phone_numbers(self) -> Dict[str, Any]:
        """Fetches all purchased phone numbers."""
        url = f"{self.base_url}/v1/phone-numbers"
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(url) as resp:
                return await resp.json()

    async def get_phone_number(self, phone_number_id: str) -> Dict[str, Any]:
        """Gets details of a single phone number."""
        url = f"{self.base_url}/v1/phone-numbers/{phone_number_id}"
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(url) as resp:
                return await resp.json()

    async def configure_inbound_media_stream(
        self,
        phone_number_id: str,
        stream_url: str,
        sample_rate: int = 16000,
        app_name: str = "Agri-Sathi Inbound Stream",
    ) -> Dict[str, Any]:
        """
        Routes the Indian phone number to your public WebSocket media stream.
        Creates or updates an application with target_type 'stream' and binds
        the phone number to it.
        """
        async with aiohttp.ClientSession(headers=self.headers) as session:
            # 1. Create stream application
            app_payload = {
                "name": app_name,
                "inbound_target_type": "stream",
                "inbound_stream_url": stream_url,
                "inbound_stream_sample_rate": sample_rate,
            }
            app_url = f"{self.base_url}/v1/applications"
            async with session.post(app_url, json=app_payload) as resp:
                app_data = await resp.json()
                if resp.status not in (200, 201):
                    return {"status_code": resp.status, "data": app_data}
                
                app_id = app_data.get("data", {}).get("id")

            # 2. Assign phone number to application
            assign_url = f"{self.base_url}/v1/applications/{app_id}/assign"
            assign_payload = {"phone_number_ids": [phone_number_id]}
            async with session.post(assign_url, json=assign_payload) as resp:
                assign_data = await resp.json()
                return {
                    "status_code": resp.status,
                    "application_id": app_id,
                    "data": assign_data,
                }

    async def test_media_stream(
        self, stream_url: str, sample_rate: int = 16000, seconds: int = 2
    ) -> Dict[str, Any]:
        """
        Runs a preflight WebSocket connection test from Edesy's media infrastructure.
        POST /v1/stream-test
        Payload:
        {
          "stream_url": "wss://YOUR_DOMAIN/ws/edesy",
          "sample_rate": 16000,
          "seconds": 2
        }
        """
        url = f"{self.base_url}/v1/stream-test"
        payload = {
            "stream_url": stream_url,
            "sample_rate": sample_rate,
            "seconds": seconds,
        }
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.post(url, json=payload) as resp:
                status = resp.status
                data = await resp.json()
                return {"status_code": status, "data": data}


async def main():
    parser = argparse.ArgumentParser(description="Edesy Phone Routing & Stream Verification Tool")
    parser.add_argument("--list", action="store_true", help="List all phone numbers")
    parser.add_argument("--test-stream", type=str, help="Run preflight stream test with public wss:// URL")
    parser.add_argument("--set-inbound", type=str, help="Configure inbound stream URL for Agri-Sathi number")
    parser.add_argument("--number-id", type=str, default=EdesyConfig.PHONE_NUMBER_ID, help="Edesy Phone Number ID")
    parser.add_argument("--sample-rate", type=int, default=16000, help="Sample rate (8000 or 16000)")

    args = parser.parse_args()
    client = EdesyClient()

    if args.list:
        print("\n🔍 Fetching purchased phone numbers from Edesy...")
        res = await client.list_phone_numbers()
        print(json.dumps(res, indent=2))

    elif args.test_stream:
        url = args.test_stream
        print(f"\n📡 Executing stream preflight test against: {url} ({args.sample_rate}Hz)...")
        res = await client.test_media_stream(url, sample_rate=args.sample_rate)
        print(json.dumps(res, indent=2))

    elif args.set_inbound:
        url = args.set_inbound
        print(f"\n📞 Configuring inbound routing for number ID {args.number_id} -> {url}...")
        res = await client.configure_inbound_media_stream(args.number_id, url, sample_rate=args.sample_rate)
        print(json.dumps(res, indent=2))

    else:
        parser.print_help()


if __name__ == "__main__":
    asyncio.run(main())
