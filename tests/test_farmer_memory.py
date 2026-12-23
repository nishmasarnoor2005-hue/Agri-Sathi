# tests/test_farmer_memory.py
"""
Test Suite: Farmer Memory & Contextual Grounding
------------------------------------------------
Validates phone number normalization, farmer name extraction,
database memory persistence without mixing up callers, and
real-time agricultural tool context generation.
"""

import unittest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch

from src.utils.phone import normalize_phone_number, extract_farmer_name, JUNK_NAME_TERMS
from src.database import db
from src.edesy.session import EdesyCallSession
from src.edesy.pipeline import EdesyVoicePipeline


class TestFarmerMemory(unittest.TestCase):

    def test_01_phone_normalization(self):
        """Validates canonical E.164 normalization for varied Indian telephony inputs."""
        self.assertEqual(normalize_phone_number("6364039135"), "+916364039135")
        self.assertEqual(normalize_phone_number("06364039135"), "+916364039135")
        self.assertEqual(normalize_phone_number("916364039135"), "+916364039135")
        self.assertEqual(normalize_phone_number("+916364039135"), "+916364039135")
        self.assertEqual(normalize_phone_number("+91 63640 39135"), "+916364039135")
        self.assertEqual(normalize_phone_number("09876543210"), "+919876543210")
        self.assertEqual(normalize_phone_number("+14155552671"), "+14155552671")
        self.assertEqual(normalize_phone_number(""), "caller")

    def test_02_farmer_name_extraction(self):
        """Validates high-accuracy farmer name extraction across phrasing."""
        self.assertEqual(extract_farmer_name("Mera naam Ramesh Kumar hai"), "Ramesh Kumar")
        self.assertEqual(extract_farmer_name("My name is Aman"), "Aman")
        self.assertEqual(extract_farmer_name("I am Suresh from Mangalore"), "Suresh")
        self.assertEqual(extract_farmer_name("Nanna hesaru Shivanna"), "Shivanna")
        self.assertEqual(extract_farmer_name("Ente peru Rajesh"), "Rajesh")
        
        # When prompted by AgriSathi: "May I know your name please?"
        self.assertEqual(extract_farmer_name("Aman", is_name_prompted=True), "Aman")
        self.assertEqual(extract_farmer_name("Ramesh Kumar", is_name_prompted=True), "Ramesh Kumar")

    def test_03_junk_name_rejection(self):
        """Ensures non-names and conversational noise are discarded."""
        self.assertEqual(extract_farmer_name("It is me", is_name_prompted=True), "")
        self.assertEqual(extract_farmer_name("tell me price of tomato", is_name_prompted=True), "")
        self.assertEqual(extract_farmer_name("Hello", is_name_prompted=True), "")
        self.assertEqual(extract_farmer_name("weather in Pune", is_name_prompted=True), "")
        self.assertEqual(extract_farmer_name("yes please", is_name_prompted=True), "")

    def test_04_database_phone_lookup_and_save(self):
        """Verifies database isolates callers and retrieves correctly even if dialled with 0."""
        test_phone_normalized = "+919999888877"
        test_phone_local = "09999888877"
        
        # Save farmer name
        db.save_farmer_name(test_phone_normalized, "Devendra")
        
        # Lookup via normalized phone
        farmer = db.get_farmer(test_phone_normalized)
        self.assertIsNotNone(farmer)
        self.assertEqual(farmer.get("name"), "Devendra")
        
        # Lookup via local phone with leading 0 should resolve to the exact same profile
        farmer_local = db.get_farmer(test_phone_local)
        self.assertIsNotNone(farmer_local)
        self.assertEqual(farmer_local.get("name"), "Devendra")

    def test_05_realtime_agri_context_generation(self):
        """Verifies real-time mandi, weather, and crop diagnostic fact retrieval."""
        session = EdesyCallSession(
            call_sid="test_ctx_01",
            from_number="+916364039135",
            to_number="+917969663966"
        )
        pipeline = EdesyVoicePipeline(session, send_control_fn=AsyncMock())
        
        # Test Mandi Price Trigger
        mandi_ctx = asyncio.run(pipeline._fetch_realtime_agri_context("What is the price of tomato in Mangalore?"))
        self.assertIn("MANDI", mandi_ctx.upper())
        self.assertIn("TOMATO", mandi_ctx.upper())
        
        # Test Weather Trigger
        weather_ctx = asyncio.run(pipeline._fetch_realtime_agri_context("Will it rain in Mangalore today?"))
        self.assertIn("WEATHER", weather_ctx.upper())
        self.assertIn("MANGALORE", weather_ctx.upper())
        
        # Test Crop Disease Trigger
        diag_ctx = asyncio.run(pipeline._fetch_realtime_agri_context("My tomato plants have yellow leaves"))
        self.assertIn("DIAGNOSTIC", diag_ctx.upper())
        self.assertIn("TOMATO", diag_ctx.upper())


if __name__ == "__main__":
    unittest.main()
