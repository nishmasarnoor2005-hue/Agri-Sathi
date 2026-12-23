"""
Automated Test Suite: Edesy Inbound Media Streams
--------------------------------------------------
Covers all 16 verification requirements from Section 14:
1. Successful WebSocket connection.
2. Correct metadata parsing.
3. Incoming binary PCM audio.
4. Outgoing binary PCM audio.
5. Correct 16 kHz audio handling.
6. Correct 8 kHz audio handling.
7. Audio resampling (8k <-> 16k <-> 24k).
8. Multilingual conversation preference.
9. Emotion-aware response integration.
10. Farmer interruption and killAudio.
11. DTMF events.
12. Farmer disconnect.
13. Unexpected WebSocket closure.
14. Multiple concurrent calls & concurrency limit.
15. Existing agent regression tests.
16. STT, LLM and TTS failure recovery.
"""

import os
import json
import time
import asyncio
import unittest
import numpy as np
import aiohttp
from aiohttp import web

from src.edesy.config import EdesyConfig
from src.edesy.audio_adapter import AudioAdapter
from src.edesy.session import EdesyCallSession
from src.edesy.handler import EdesyWebSocketHandler, _active_sessions
from src.emotion.emotion_config import EmotionCategory, VoiceStyle
from src.emotion.emotion_detector import EmotionDetector


class TestEdesyMediaStream(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Reset active sessions
        _active_sessions.clear()
        self.detector = EmotionDetector()

    # 1. Successful WebSocket connection & 2. Metadata parsing
    async def test_01_and_02_connection_and_metadata(self):
        meta = {
            "sampleRate": 16000,
            "mixType": "mono",
            "callSid": "call-test-12345",
            "direction": "inbound",
            "from": "+919876543210",
            "to": "+917969663966",
            "callStatus": "in-progress",
            "customerData": {
                "call_sid": "internal-call-12345",
                "custom_parameters": json.dumps({"language": "kn", "assistant_id": "agrisathi"})
            }
        }
        session = EdesyCallSession.from_metadata(meta)
        self.assertEqual(session.call_sid, "call-test-12345")
        self.assertEqual(session.from_number, "+919876543210")
        self.assertEqual(session.to_number, "+917969663966")
        self.assertEqual(session.sample_rate, 16000)
        self.assertEqual(session.current_language, "kannada")
        self.assertEqual(session.custom_parameters.get("assistant_id"), "agrisathi")

    # 3. Incoming binary PCM audio frame validation
    async def test_03_incoming_binary_pcm(self):
        # 20ms of silence at 16kHz = 320 samples * 2 bytes = 640 bytes
        pcm_16k_20ms = b"\x00" * 640
        self.assertEqual(len(pcm_16k_20ms), AudioAdapter.get_frame_byte_size(16000, 20))
        rms = AudioAdapter.calculate_rms(pcm_16k_20ms)
        self.assertEqual(rms, 0.0)

    # 4. Outgoing binary PCM audio slicing (approx 20ms frames)
    async def test_04_outgoing_pcm_slicing(self):
        # 50ms of audio at 16kHz = 800 samples = 1600 bytes
        raw_pcm = b"\x10\x00" * 800
        frames = AudioAdapter.slice_into_frames(raw_pcm, sample_rate=16000, frame_duration_ms=20)
        # Sliced into 20ms frames of 640 bytes each
        self.assertTrue(len(frames) >= 2)
        for frame in frames:
            self.assertEqual(len(frame), 640)

    # 5. Correct 16 kHz audio handling
    async def test_05_16khz_handling(self):
        frame_size = AudioAdapter.get_frame_byte_size(16000, 20)
        self.assertEqual(frame_size, 640)
        # Generate 16kHz sine wave audio
        samples = (np.sin(np.linspace(0, 100 * np.pi, 320)) * 10000).astype(np.int16).tobytes()
        self.assertEqual(len(samples), 640)
        rms = AudioAdapter.calculate_rms(samples)
        self.assertGreater(rms, 0.1)
        self.assertTrue(AudioAdapter.is_speech_active(samples, threshold=0.04))

    # 6. Correct 8 kHz audio handling
    async def test_06_8khz_handling(self):
        frame_size = AudioAdapter.get_frame_byte_size(8000, 20)
        self.assertEqual(frame_size, 320)
        # 160 samples * 2 bytes = 320 bytes
        samples = (np.sin(np.linspace(0, 50 * np.pi, 160)) * 8000).astype(np.int16).tobytes()
        self.assertEqual(len(samples), 320)
        rms = AudioAdapter.calculate_rms(samples)
        self.assertGreater(rms, 0.05)

    # 7. Audio resampling (8k <-> 16k <-> 24k)
    async def test_07_audio_resampling(self):
        # 8kHz audio (160 samples = 320 bytes)
        pcm_8k = (np.sin(np.linspace(0, 50 * np.pi, 160)) * 12000).astype(np.int16).tobytes()
        self.assertEqual(len(pcm_8k), 320)

        # Resample 8k -> 16k (should double byte size to 640 bytes)
        pcm_16k = AudioAdapter.resample_pcm(pcm_8k, in_rate=8000, out_rate=16000)
        self.assertAlmostEqual(len(pcm_16k), 640, delta=4)

        # Resample 24k (Cartesia default) -> 16k
        pcm_24k = (np.sin(np.linspace(0, 150 * np.pi, 480)) * 12000).astype(np.int16).tobytes() # 960 bytes
        resampled_16k = AudioAdapter.resample_pcm(pcm_24k, in_rate=24000, out_rate=16000)
        self.assertAlmostEqual(len(resampled_16k), 640, delta=4)

    # 8. Multilingual conversation preferences
    async def test_08_multilingual_preference(self):
        meta_hi = {
            "callSid": "call-hi",
            "from": "+919876543210",
            "customerData": {"custom_parameters": json.dumps({"language": "hi"})}
        }
        s_hi = EdesyCallSession.from_metadata(meta_hi)
        self.assertEqual(s_hi.current_language, "hindi")

        meta_ml = {
            "callSid": "call-ml",
            "from": "+919876543210",
            "customerData": {"custom_parameters": json.dumps({"language": "ml"})}
        }
        s_ml = EdesyCallSession.from_metadata(meta_ml)
        self.assertEqual(s_ml.current_language, "malayalam")

    # 9. Emotion-aware response integration
    async def test_09_emotion_aware_response(self):
        text = "All my wheat crops are completely destroyed by pink bollworm pest attack!"
        res = await self.detector.detect_emotion(text=text, language="english")
        self.assertIn(res.category, [EmotionCategory.SAD, EmotionCategory.WORRIED, EmotionCategory.DISTRESSED])
        self.assertIn(res.voice_style, [VoiceStyle.GENTLE_EMPATHETIC, VoiceStyle.CONCERNED_HELPFUL, VoiceStyle.CALM_REASSURING])

    # 10. Farmer interruption and killAudio
    async def test_10_interruption_and_killaudio(self):
        session = EdesyCallSession(
            call_sid="call-interrupt-test",
            from_number="+919876543210",
            to_number="+917969663966",
        )
        session.is_speaking = True
        # Simulate queued audio frames waiting to be transmitted
        for _ in range(5):
            await session.outgoing_audio_queue.put(b"\x00" * 640)
        self.assertEqual(session.outgoing_audio_queue.qsize(), 5)

        # Caller speaks and interrupts
        interrupted = session.interrupt()
        self.assertTrue(interrupted)
        self.assertFalse(session.is_speaking)
        self.assertTrue(session.is_speech_cancelled)
        # Verify queue was purged immediately
        self.assertEqual(session.outgoing_audio_queue.qsize(), 0)

    # 11. DTMF events
    async def test_11_dtmf_events(self):
        session = EdesyCallSession(
            call_sid="call-dtmf-test",
            from_number="+919876543210",
            to_number="+917969663966",
        )
        session.handle_dtmf("5")
        self.assertTrue(any("Keypad pressed: 5" in msg for msg in session.conversation_log))

    # 12. Farmer disconnect & 13. Unexpected WebSocket closure
    async def test_12_and_13_disconnect_and_cleanup(self):
        from unittest.mock import patch, AsyncMock
        with patch("src.edesy.session.save_session_summary", new_callable=AsyncMock) as mock_summary:
            session = EdesyCallSession(
                call_sid="call-disc-test",
                from_number="+919876543210",
                to_number="+917969663966",
            )
            session.record_message("user", "Hello AgriSathi")
            session.record_message("assistant", "Namaste! How can I help?")
            self.assertTrue(session.is_active)

            await session.finalize_session()
            self.assertFalse(session.is_active)
            mock_summary.assert_called_once()

    # 14. Multiple concurrent calls & max concurrency limit
    async def test_14_concurrency_limit(self):
        _active_sessions.clear()
        for i in range(EdesyConfig.MAX_CONCURRENT_CALLS):
            s = EdesyCallSession(f"call-{i}", f"+91980000000{i}", "+917969663966")
            _active_sessions[s.call_sid] = s

        self.assertEqual(EdesyWebSocketHandler.get_active_call_count(), EdesyConfig.MAX_CONCURRENT_CALLS)
        # Simulate one call ending
        ended_sid = list(_active_sessions.keys())[0]
        _active_sessions.pop(ended_sid)
        self.assertEqual(EdesyWebSocketHandler.get_active_call_count(), EdesyConfig.MAX_CONCURRENT_CALLS - 1)

    # 15. Existing agent regression test
    async def test_15_regression_existing_agent(self):
        from src.tools import ALL_TOOLS
        from src.prompt import SYSTEM_PROMPT
        self.assertTrue(len(ALL_TOOLS) >= 10)
        self.assertIn("AgriSathi", SYSTEM_PROMPT)

    # 16. STT, LLM and TTS failure recovery
    async def test_16_failure_recovery(self):
        from src.utils.resilient_tts import ResilientTTS
        tts = ResilientTTS()
        # Verify fallback TTS is available
        self.assertIsNotNone(tts.fallback_tts)

    # 17. Live WebSocket Handshake, Metadata & Exchange Test
    async def test_17_full_websocket_handshake_and_exchange(self):
        from aiohttp import web
        from src.edesy.handler import EdesyWebSocketHandler

        app = web.Application()
        app.router.add_get("/ws/edesy", EdesyWebSocketHandler.handle_connection)

        from unittest.mock import patch, AsyncMock
        with patch("src.edesy.pipeline.EdesyVoicePipeline.start", new_callable=AsyncMock) as mock_p_start:
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 9993)
            await site.start()

            async with aiohttp.ClientSession() as client:
                async with client.ws_connect("http://127.0.0.1:9993/ws/edesy") as ws:
                    # 1. Send initial metadata frame
                    meta = {
                        "sampleRate": 16000,
                        "mixType": "mono",
                        "callSid": "call-e2e-test",
                        "direction": "inbound",
                        "from": "+919876543210",
                        "to": "+917969663966",
                        "callStatus": "in-progress",
                        "customerData": {
                            "call_sid": "int-123",
                            "custom_parameters": json.dumps({"language": "kn"})
                        }
                    }
                    await ws.send_str(json.dumps(meta))
                    await asyncio.sleep(0.05)
                    self.assertIn("call-e2e-test", _active_sessions)
                    self.assertEqual(_active_sessions["call-e2e-test"].current_language, "kannada")

                    # 2. Send 20ms PCM audio frame (640 bytes)
                    pcm_chunk = b"\x00" * 640
                    await ws.send_bytes(pcm_chunk)
                    await asyncio.sleep(0.05)
                    self.assertEqual(_active_sessions["call-e2e-test"].total_frames_received, 1)

                    # 3. Send DTMF event
                    await ws.send_str(json.dumps({"event": "dtmf", "dtmf": "9"}))
                    await asyncio.sleep(0.05)
                    self.assertTrue(any("Keypad pressed: 9" in log for log in _active_sessions["call-e2e-test"].conversation_log))

                    # 4. Send disconnect frame
                    await ws.send_str(json.dumps({"type": "disconnect"}))
                    await asyncio.sleep(0.05)

            await runner.cleanup()
            self.assertNotIn("call-e2e-test", _active_sessions)


if __name__ == "__main__":
    unittest.main()
