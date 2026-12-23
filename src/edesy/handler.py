# src/edesy/handler.py
"""
Edesy WebSocket Media Stream Handler
------------------------------------
Accepts and manages incoming WebSocket connections from Edesy Media Streams.
Handles:
- Initial metadata validation and session creation
- Bidirectional binary PCM audio streaming (20ms frames)
- Interruption / barge-in control messages ({"type":"killAudio"})
- DTMF events ({"event":"dtmf","dtmf":"..."})
- Graceful disconnect and resource cleanup ({"type":"disconnect"})
"""

import json
import time
import asyncio
import logging
from typing import Dict, Any, Optional

from aiohttp import web, WSMsgType

from src.edesy.config import EdesyConfig
from src.edesy.session import EdesyCallSession
from src.edesy.pipeline import EdesyVoicePipeline
from src.edesy.audio_adapter import AudioAdapter

logger = logging.getLogger("agrisathi.edesy.handler")

# Active concurrent call registry
_active_sessions: Dict[str, EdesyCallSession] = {}


class EdesyWebSocketHandler:
    """Manages the full lifecycle of an Edesy Media Stream WebSocket connection."""

    @staticmethod
    def get_active_call_count() -> int:
        return len(_active_sessions)

    @staticmethod
    async def handle_connection(request: web.Request) -> web.WebSocketResponse:
        """Endpoint handler for wss://YOUR_DOMAIN/ws/edesy."""
        # 1. Concurrency limit check
        if len(_active_sessions) >= EdesyConfig.MAX_CONCURRENT_CALLS:
            logger.warning(
                f"[Edesy Rejection] Max concurrent calls limit ({EdesyConfig.MAX_CONCURRENT_CALLS}) reached."
            )
            return web.Response(status=429, text="Max concurrent calls limit reached")

        ws = web.WebSocketResponse(
            max_msg_size=1024 * 1024,  # 1MB limit for security
            heartbeat=25.0,
        )
        await ws.prepare(request)
        logger.info(f"[Edesy WS] New connection established from {request.remote}")

        session: Optional[EdesyCallSession] = None
        pipeline: Optional[EdesyVoicePipeline] = None
        sender_task: Optional[asyncio.Task] = None

        async def send_control(msg_dict: Dict[str, Any]) -> None:
            """Sends JSON control frame to Edesy."""
            if not ws.closed:
                try:
                    await ws.send_str(json.dumps(msg_dict))
                except Exception as ce:
                    logger.debug(f"[Edesy Control Frame Error] {ce}")

        try:
            # 2. Wait for initial JSON metadata frame
            first_msg = await ws.receive()
            if first_msg.type != WSMsgType.TEXT:
                logger.error(f"[Edesy Protocol Error] Expected JSON text metadata as first frame, got {first_msg.type}")
                await ws.close(code=1002, message=b"Expected metadata frame")
                return ws

            try:
                metadata = json.loads(first_msg.data)
            except Exception as pe:
                logger.error(f"[Edesy Protocol Error] Failed to parse initial metadata JSON: {pe}")
                await ws.close(code=1007, message=b"Invalid JSON metadata")
                return ws

            # Validate and instantiate session
            session = EdesyCallSession.from_metadata(metadata)
            if "call_type" in request.query:
                session.custom_parameters["call_type"] = request.query["call_type"]
            if "reminder_id" in request.query:
                session.custom_parameters["reminder_id"] = request.query["reminder_id"]
            _active_sessions[session.call_sid] = session

            # 3. Outgoing audio sender loop (pacing 20ms frames to Edesy at real-time rate)
            # Started immediately so ring tone and greeting are sent with zero delay
            async def _audio_sender_loop():
                try:
                    next_send_time = time.monotonic()
                    while session.is_active and not ws.closed:
                        frame = await session.outgoing_audio_queue.get()
                        if frame and len(frame) > 0 and not session.is_speech_cancelled:
                            await ws.send_bytes(frame)
                            session.total_frames_sent += 1
                            if session.total_frames_sent % 50 == 1:
                                logger.info(f"[Audio Out] Sent frame #{session.total_frames_sent} ({len(frame)} bytes) to caller {session.from_number}")

                            # Pace audio output at 20ms per frame to match real-time telephony RTP rate
                            next_send_time += 0.020
                            sleep_duration = next_send_time - time.monotonic()
                            if sleep_duration > 0.002:
                                await asyncio.sleep(sleep_duration)
                            elif sleep_duration < -0.100:
                                next_send_time = time.monotonic()

                        session.outgoing_audio_queue.task_done()
                except asyncio.CancelledError:
                    pass
                except Exception as se:
                    logger.error(f"[Outgoing Audio Sender Error] {se}", exc_info=True)

            sender_task = asyncio.create_task(_audio_sender_loop())

            # 4. Initialize Agri-Sathi Voice Pipeline (connects STT & plays ringback + greeting)
            pipeline = EdesyVoicePipeline(session, send_control_fn=send_control)
            await pipeline.start()

            # 5. Incoming message receiver loop
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    # Inbound raw PCM audio from caller
                    pcm_chunk = msg.data
                    if pcm_chunk and session.is_active:
                        session.total_frames_received += 1
                        if session.total_frames_received % 50 == 1:
                            rms = AudioAdapter.calculate_rms(pcm_chunk)
                            logger.info(f"[Caller Audio In] Frame #{session.total_frames_received} ({len(pcm_chunk)} bytes, RMS={rms:.4f}) from caller {session.from_number}")
                        # Push to incoming audio queue for Deepgram STT
                        try:
                            session.incoming_audio_queue.put_nowait(pcm_chunk)
                        except asyncio.QueueFull:
                            # Drop oldest if queue is full to prevent lag
                            try:
                                session.incoming_audio_queue.get_nowait()
                            except asyncio.QueueEmpty:
                                pass
                            session.incoming_audio_queue.put_nowait(pcm_chunk)

                elif msg.type == WSMsgType.TEXT:
                    logger.info(f"[Edesy WS Text Frame] {msg.data[:200]}")
                    try:
                        text_payload = json.loads(msg.data)
                        event_type = text_payload.get("event") or text_payload.get("type")

                        # Handle DTMF Keypad Events
                        if event_type == "dtmf":
                            digit = text_payload.get("dtmf") or text_payload.get("digit")
                            if digit:
                                session.handle_dtmf(str(digit))

                        # Handle killAudio from telephony
                        elif event_type == "killAudio":
                            session.interrupt()

                        # Handle disconnect from telephony
                        elif event_type == "disconnect":
                            logger.info(f"[Edesy Telephony Disconnect] Call {session.call_sid} ended by network.")
                            break

                    except Exception as te:
                        logger.debug(f"[Text message parse notice] {te}")

                elif msg.type in (WSMsgType.CLOSED, WSMsgType.ERROR):
                    break

        except Exception as exc:
            logger.error(f"[Edesy Connection Handler Error] {exc}", exc_info=True)

        finally:
            # 6. Cleanup & Resource Finalization
            logger.info(f"[Edesy WS] Cleaning up call session for {session.call_sid if session else 'unknown'}")
            if sender_task:
                sender_task.cancel()
            if pipeline:
                await pipeline.close()
            if session:
                await session.finalize_session()
                _active_sessions.pop(session.call_sid, None)

            if not ws.closed:
                try:
                    await ws.close()
                except Exception:
                    pass

        return ws
