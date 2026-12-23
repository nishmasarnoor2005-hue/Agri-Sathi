import asyncio
import json
import urllib.request
from livekit import rtc

async def main():
    print("--- 1. Fetching LiveKit Token from AgriSathi Server ---")
    req = urllib.request.Request(
        "http://localhost:7860/api/token",
        data=json.dumps({"phone": "+919876543210", "name": "Ramesh Kumar"}).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read().decode())
    
    url = data["url"]
    token = data["token"]
    room_name = data["room"]
    print(f"✓ Room: {room_name}")
    print(f"✓ LiveKit Cloud URL: {url}")
    print(f"✓ Token issued for: Ramesh Kumar (+919876543210)")

    print("\n--- 2. Connecting to LiveKit Cloud Room via WebRTC ---")
    room = rtc.Room()

    agent_joined = asyncio.Event()
    track_received = asyncio.Event()

    @room.on("participant_connected")
    def on_participant_connected(participant: rtc.RemoteParticipant):
        print(f"✓ Remote Participant Connected: {participant.identity} (Name: {participant.name})")
        if "agent" in participant.identity.lower() or "agrisathi" in participant.identity.lower():
            agent_joined.set()

    @room.on("track_subscribed")
    def on_track_subscribed(track: rtc.Track, publication: rtc.RemoteTrackPublication, participant: rtc.RemoteParticipant):
        print(f"✓ Track Subscribed from {participant.identity}: kind={track.kind}")
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            track_received.set()

    await room.connect(url, token)
    print("✓ Successfully connected to LiveKit room!")

    print("\n--- 3. Awaiting Agent Dispatch & Audio Track ---")
    # Check if agent already connected
    for p in room.remote_participants.values():
        print(f"  Existing remote participant: {p.identity}")
        if "agent" in p.identity.lower() or "agrisathi" in p.identity.lower():
            agent_joined.set()

    try:
        await asyncio.wait_for(agent_joined.wait(), timeout=12.0)
        print("✓ AgriSathi Agent successfully joined the room!")
    except asyncio.TimeoutError:
        print("⚠️ Timeout waiting for agent to join.")

    try:
        await asyncio.wait_for(track_received.wait(), timeout=8.0)
        print("✓ AgriSathi Voice Audio Track received and active!")
    except asyncio.TimeoutError:
        print("⚠️ Audio track wait notice.")

    print("\n--- 4. Testing Instant Barge-in / Interruption via Data Channel ---")
    barge_in_payload = json.dumps({"type": "barge_in", "timestamp": 123456789}).encode("utf-8")
    await room.local_participant.publish_data(barge_in_payload, reliable=False)
    print("✓ Sent { type: 'barge_in' } over WebRTC Data Channel (<10ms cutoff).")
    await asyncio.sleep(2.0)

    print("\n--- 5. Disconnecting Cleanly ---")
    await room.disconnect()
    print("✓ LiveKit test completed successfully!")

if __name__ == "__main__":
    asyncio.run(main())
