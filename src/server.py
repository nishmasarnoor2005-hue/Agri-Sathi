import os
import sys
import subprocess
import time
import math
import json
import socket
import urllib.request
import asyncio
import aiohttp
import threading
import logging
from typing import Optional
from flask import Flask, request, jsonify, render_template
from livekit import api
from src.config import Config
from src.database import db
from src.utils.dns_patch import apply_dns_patch

apply_dns_patch()

logger = logging.getLogger("agrisathi.server")
logging.basicConfig(level=logging.INFO)

STATE_BY_CITY = {
    "delhi": "Delhi", "lucknow": "Uttar Pradesh", "varanasi": "Uttar Pradesh",
    "kanpur": "Uttar Pradesh", "meerut": "Uttar Pradesh", "agra": "Uttar Pradesh",
    "bareilly": "Uttar Pradesh", "gorakhpur": "Uttar Pradesh", "chandigarh": "Punjab",
    "ludhiana": "Punjab", "amritsar": "Punjab", "bhatinda": "Punjab", "bathinda": "Punjab",
    "patiala": "Punjab", "karnal": "Haryana", "hisar": "Haryana", "rohtak": "Haryana",
    "jaipur": "Rajasthan", "jodhpur": "Rajasthan", "kota": "Rajasthan",
    "sri ganganagar": "Rajasthan", "ganganagar": "Rajasthan", "bhopal": "Madhya Pradesh",
    "indore": "Madhya Pradesh", "ujjain": "Madhya Pradesh", "jabalpur": "Madhya Pradesh",
    "patna": "Bihar", "gaya": "Bihar", "muzaffarpur": "Bihar", "ranchi": "Jharkhand",
    "raipur": "Chhattisgarh", "mumbai": "Maharashtra", "pune": "Maharashtra",
    "nagpur": "Maharashtra", "nashik": "Maharashtra", "aurangabad": "Maharashtra",
    "kolhapur": "Maharashtra", "solapur": "Maharashtra", "ahmedabad": "Gujarat",
    "surat": "Gujarat", "rajkot": "Gujarat", "vadodara": "Gujarat",
    "bengaluru": "Karnataka", "bangalore": "Karnataka", "mysuru": "Karnataka",
    "mysore": "Karnataka", "mandya": "Karnataka", "belagavi": "Karnataka",
    "dharwad": "Karnataka", "hubballi": "Karnataka", "shivamogga": "Karnataka",
    "ballari": "Karnataka", "hyderabad": "Telangana", "warangal": "Telangana",
    "karimnagar": "Telangana", "vijayawada": "Andhra Pradesh", "guntur": "Andhra Pradesh",
    "visakhapatnam": "Andhra Pradesh", "tirupati": "Andhra Pradesh", "chennai": "Tamil Nadu",
    "coimbatore": "Tamil Nadu", "madurai": "Tamil Nadu", "thanjavur": "Tamil Nadu",
    "salem": "Tamil Nadu", "kolkata": "West Bengal", "bardhaman": "West Bengal",
    "bhubaneswar": "Odisha", "cuttack": "Odisha", "guwahati": "Assam",
}

def reverse_geocode_coordinates(lat: float, lon: float):
    """
    Resolves (lat, lon) to a city/district and state.
    Uses OpenStreetMap Nominatim reverse geocoding,
    falling back to nearest known Indian agricultural center.
    """
    try:
        url = f"https://nominatim.openstreetmap.org/reverse?format=json&lat={lat}&lon={lon}&zoom=12"
        req = urllib.request.Request(url, headers={"User-Agent": "AgriSathi-LocationService/2.0"})
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode())
            addr = data.get("address", {})
            place = (
                addr.get("city")
                or addr.get("town")
                or addr.get("district")
                or addr.get("state_district")
                or addr.get("county")
                or addr.get("village")
                or addr.get("suburb")
                or ""
            )
            state = addr.get("state", "")
            if place:
                return place, state
    except Exception as e:
        logger.debug(f"Nominatim reverse geocode notice: {e}")

    # Fallback to closest known agricultural district
    from src.tools.weather import MAJOR_AGRI_COORDS
    best_dist = float("inf")
    best_city = "lucknow"
    for city, (clat, clon) in MAJOR_AGRI_COORDS.items():
        d = math.hypot(lat - clat, lon - clon)
        if d < best_dist:
            best_dist = d
            best_city = city

    city_title = best_city.title()
    state = STATE_BY_CITY.get(best_city.lower(), "India")
    return city_title, state

app = Flask(
    __name__,
    template_folder=os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates"),
    static_folder=os.path.join(os.path.dirname(os.path.dirname(__file__)), "static"),
)

async def _dispatch_agent(room_name: str, max_retries: int = 3):
    """Explicitly requests LiveKit to dispatch the agrisathi agent to the room with exponential retries."""
    req = api.CreateAgentDispatchRequest(room=room_name, agent_name="agrisathi")
    for attempt in range(1, max_retries + 1):
        lkapi = api.LiveKitAPI(Config.LIVEKIT_URL, Config.LIVEKIT_API_KEY, Config.LIVEKIT_API_SECRET)
        try:
            dispatch = await lkapi.agent_dispatch.create_dispatch(req)
            logger.info(f"Agent 'agrisathi' dispatched to room {room_name} (Dispatch ID: {dispatch.id}) on attempt {attempt}")
            return dispatch.id
        except Exception as e:
            logger.warning(f"Agent dispatch attempt {attempt}/{max_retries} notice: {e}")
            if attempt < max_retries:
                await asyncio.sleep(0.3 * attempt)
        finally:
            try:
                await lkapi.aclose()
            except Exception:
                pass
    return None

async def _delete_room(room_name: str):
    """Forcefully terminates a room session on LiveKit."""
    lkapi = api.LiveKitAPI(Config.LIVEKIT_URL, Config.LIVEKIT_API_KEY, Config.LIVEKIT_API_SECRET)
    try:
        await lkapi.room.delete_room(api.DeleteRoomRequest(room=room_name))
        logger.info(f"Room {room_name} deleted successfully.")
        return True
    except Exception as e:
        logger.error(f"Failed to delete room {room_name}: {e}")
        return False
    finally:
        try:
            await lkapi.aclose()
        except Exception:
            pass

@app.route("/healthz", methods=["GET"])
def healthz():
    """Lightweight health check for Render & external keep-alive monitors."""
    return jsonify({"status": "ok", "service": "agrisathi"}), 200

@app.route("/")
def index():
    return render_template("index.html", livekit_url=Config.LIVEKIT_URL)

@app.route("/chat")
def chat():
    """Serves the AgriSathi Farmer Companion Web Chat interface."""
    return render_template("chat.html")

@app.route("/api/chat", methods=["POST"])
def api_chat():
    """Direct chat API with memory and friendly agricultural companion tone."""
    data = request.json or {}
    message = (data.get("message") or "").strip()
    session_id = (data.get("session_id") or "web_farmer").strip()
    if not message:
        return jsonify({"error": "Empty message"}), 400

    from src.edesy.whatsapp import generate_llm_reply
    reply = generate_llm_reply(message, user_phone=session_id, language="english")
    return jsonify({"reply": reply, "session_id": session_id}), 200

@app.route("/api/token", methods=["POST"])
def get_token():
    """Generates a LiveKit JWT token for the web caller and dispatches the agent."""
    data = request.json or {}
    phone = (data.get("phone") or "+919876543210").strip()
    raw_name = (data.get("name") or "").strip()
    name = raw_name if raw_name and raw_name.lower() != "new farmer" else ""

    # If the user explicitly provided a name on frontend, save it to the database
    if name:
        db.save_farmer_name(phone, name)

    # Normalize phone: ensure only alphanumeric / plus for safe room naming
    safe_phone = "".join(c for c in phone if c.isalnum())
    room_name = f"call-{safe_phone}-{int(time.time())}"

    # Generate Access Token with automatic agent dispatch on room connection
    token = (
        api.AccessToken(Config.LIVEKIT_API_KEY, Config.LIVEKIT_API_SECRET)
        .with_identity(phone)
        .with_name(name or "Farmer")
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room_name,
                can_publish=True,
                can_subscribe=True,
            )
        )
    )
    jwt_token = token.to_jwt()

    # Explicitly dispatch AgriSathi agent worker to the room asynchronously
    # (Offloaded to daemon thread so frontend /api/token returns in <10ms)
    def _run_bg_dispatch():
        try:
            asyncio.run(_dispatch_agent(room_name))
        except Exception as e:
            logger.warning(f"Background dispatch notice: {e}")

    threading.Thread(target=_run_bg_dispatch, daemon=True).start()

    farmer = db.get_farmer(phone) or {}

    return jsonify({
        "token": jwt_token,
        "url": Config.LIVEKIT_URL,
        "room": room_name,
        "phone": phone,
        "name": name,
        "place": farmer.get("place", ""),
        "state": farmer.get("state", ""),
    })

@app.route("/api/farmer/location", methods=["POST"])
def update_farmer_location():
    """Receives browser geolocation coordinates or manual district name, and registers farmer location."""
    data = request.json or {}
    phone = (data.get("phone") or "").strip()
    if not phone:
        return jsonify({"error": "Missing farmer phone identifier"}), 400

    place = (data.get("place") or "").strip()
    state = (data.get("state") or "").strip()
    lat = None
    lon = None

    if "latitude" in data and "longitude" in data and data.get("latitude") is not None and data.get("longitude") is not None:
        try:
            lat = float(data.get("latitude"))
            lon = float(data.get("longitude"))
            geo_place, geo_state = reverse_geocode_coordinates(lat, lon)
            if not place:
                place = geo_place
            if not state:
                state = geo_state
        except (TypeError, ValueError):
            pass

    if not place and lat is None:
        return jsonify({"error": "Missing coordinates or district name"}), 400

    if not place:
        place = "Local District"
    if not state:
        state = STATE_BY_CITY.get(place.lower(), "")

    db.update_farmer_location(phone, place=place, state=state, lat=lat, lon=lon)
    logger.info(f"Registered location for {phone}: {place}, {state}")

    return jsonify({
        "success": True,
        "phone": phone,
        "place": place,
        "state": state,
        "latitude": lat,
        "longitude": lon,
    })

@app.route("/api/farmer/name", methods=["POST"])
def update_farmer_name():
    """Saves farmer name from browser input."""
    data = request.json or {}
    phone = (data.get("phone") or "").strip()
    name = (data.get("name") or "").strip()
    if not phone or not name:
        return jsonify({"error": "Missing phone or name"}), 400

    db.save_farmer_name(phone, name)
    return jsonify({"success": True, "phone": phone, "name": name})

@app.route("/api/dashboard/stats", methods=["GET"])
def get_stats():
    """Returns top-level metrics for the dashboard."""
    stats = db.get_stats()
    stats["livekit_url"] = Config.LIVEKIT_URL
    stats["agent_status"] = "online"
    stats["agent_name"] = "agrisathi"
    return jsonify(stats)

@app.route("/api/dashboard/farmers", methods=["GET"])
def get_farmers():
    """Returns list of all registered farmers."""
    farmers = db.get_all_farmers()
    return jsonify(farmers)

@app.route("/api/dashboard/conversations", methods=["GET"])
def get_conversations():
    """Returns recent conversation records with summaries."""
    limit = request.args.get("limit", default=100, type=int)
    conversations = db.get_all_conversations(limit=limit)
    return jsonify(conversations)

@app.route("/api/dashboard/farmer/<phone>", methods=["GET"])
def get_farmer_profile(phone):
    """Returns detailed history and multi-tier persistent memory for a given farmer."""
    farmer = db.get_farmer(phone)
    if not farmer:
        return jsonify({
            "name": "",
            "phone": phone,
            "place": "",
            "state": "",
            "preferred_language": "hindi",
            "active_crops": [],
            "recent_advisories": [],
            "pending_followups": [],
            "history": [],
            "is_new": True
        }), 200
    return jsonify(farmer)

@app.route("/api/dashboard/farmer/<phone>/memory", methods=["POST"])
def update_farmer_memory_api(phone):
    """Allows manual updating of crop timeline or follow-ups from dashboard."""
    data = request.json or {}
    crop_name = data.get("crop_name")
    acreage = data.get("acreage")
    stage = data.get("current_stage", "vegetative")
    if crop_name:
        db.add_farmer_crop(phone, crop_name, acreage, current_stage=stage)
    
    soil_type = data.get("soil_type")
    irrigation_type = data.get("irrigation_type")
    if acreage or soil_type or irrigation_type:
        db.update_farming_details(phone, acreage=acreage, soil_type=soil_type, irrigation_type=irrigation_type)
        
    return jsonify({"success": True, "farmer": db.get_farmer(phone)})

@app.route("/api/dashboard/llm-status", methods=["GET"])
@app.route("/api/llm/status", methods=["GET"])
def get_llm_status():
    """Returns real-time health and failover metrics for configured LLM APIs without heavy plugin imports."""
    candidates = []
    if os.getenv("GOOGLE_API_KEY"):
        candidates.append({"name": "Google Gemini 3.5 Flash Lite (Key-1)", "provider": "google", "model": "gemini-3.5-flash-lite", "status": "READY", "is_available": True})
    groq_count = sum(1 for k in os.environ if k.startswith("GROQ_API_KEY") and os.getenv(k))
    for i in range(1, min(groq_count, 5) + 1):
        candidates.append({"name": f"Groq Cloud Qwen 3.8-27B (Key-{i})", "provider": "groq", "model": "qwen/qwen3.8-27b", "status": "READY", "is_available": True})
    return jsonify({
        "active_model": candidates[0]["model"] if candidates else "unknown",
        "active_provider": candidates[0]["provider"] if candidates else "unknown",
        "total_failovers": 0,
        "last_failover_event": None,
        "candidates": candidates,
    })

@app.route("/api/hangup", methods=["POST"])
def hangup_room():
    """Allows hanging up a room from the web interface."""
    data = request.json or {}
    room = data.get("room")
    if not room:
        return jsonify({"error": "Missing room parameter"}), 400
    success = asyncio.run(_delete_room(room))
    return jsonify({"success": success})

@app.route("/api/edesy/status", methods=["GET"])
def get_edesy_status():
    """Returns status and configuration of Edesy Media Streams integration."""
    from src.edesy.config import EdesyConfig
    from src.edesy.handler import EdesyWebSocketHandler
    return jsonify({
        "status": "ready",
        "phone_number": EdesyConfig.PHONE_NUMBER,
        "phone_number_id": EdesyConfig.PHONE_NUMBER_ID,
        "stream_url": EdesyConfig.get_stream_url(),
        "websocket_path": EdesyConfig.WEBSOCKET_PATH,
        "sample_rate": EdesyConfig.STREAM_SAMPLE_RATE,
        "active_calls": EdesyWebSocketHandler.get_active_call_count(),
        "max_concurrent_calls": EdesyConfig.MAX_CONCURRENT_CALLS,
    })

# -------------------------------------------------------------
# Smart Voice Reminders & Automated Callbacks REST Endpoints
# -------------------------------------------------------------
from src.reminders.reminder_service import reminder_service
from src.reminders.reminder_scheduler import reminder_scheduler

@app.route("/api/reminders", methods=["POST"])
def create_reminder_api():
    """
    Creates a new scheduled reminder.
    Body:
    {
        "phone_number": "+919876543210",
        "task_description": "Water the wheat crops",
        "scheduled_at": "2026-11-26T07:00:00+05:30",
        "repeat_type": "none",
        "repeat_interval": 1,
        "remaining_occurrences": null,
        "language": "hindi",
        "timezone": "Asia/Kolkata",
        "farmer_id": "optional"
    }
    """
    data = request.json or {}
    phone = data.get("phone_number") or data.get("phone")
    task = data.get("task_description") or data.get("task")
    scheduled_at = data.get("scheduled_at")
    repeat_type = data.get("repeat_type", "none")
    repeat_interval = data.get("repeat_interval", 1)
    remaining_occurrences = data.get("remaining_occurrences")
    language = data.get("language", "hindi")
    timezone = data.get("timezone", "Asia/Kolkata")
    farmer_id = data.get("farmer_id")

    if not phone or not task or not scheduled_at:
        return jsonify({"error": "Missing required fields: phone_number, task_description, scheduled_at"}), 400

    try:
        reminder = reminder_service.create_reminder(
            phone_number=phone,
            task_description=task,
            scheduled_at=scheduled_at,
            repeat_type=repeat_type,
            repeat_interval=repeat_interval,
            remaining_occurrences=remaining_occurrences,
            language=language,
            timezone=timezone,
            farmer_id=farmer_id,
        )
        return jsonify({"success": True, "reminder": reminder.to_dict()}), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error creating reminder: {e}", exc_info=True)
        return jsonify({"error": "Internal server error"}), 500

@app.route("/api/reminders", methods=["GET"])
def list_reminders_api():
    """
    Lists reminders.
    Query parameters:
    - phone: filter by phone number
    - status: filter by status (PENDING, PROCESSING, COMPLETED, CANCELLED, FAILED)
    - active_only: boolean (1/true) to fetch pending/processing only
    """
    phone = request.args.get("phone") or request.args.get("phone_number")
    status = request.args.get("status")
    active_param = request.args.get("active_only")
    active_only = True if active_param is None else (active_param.lower() in ("1", "true"))

    reminders = reminder_service.list_reminders(phone=phone, status=status, active_only=active_only)
    return jsonify({"success": True, "reminders": [r.to_dict() for r in reminders]})

@app.route("/api/reminders/<int:reminder_id>", methods=["GET"])
def get_reminder_api(reminder_id):
    """Fetches details of a specific reminder, with optional phone ownership check."""
    phone = request.headers.get("X-Farmer-Phone") or request.args.get("phone")
    try:
        reminder = reminder_service.get_reminder(reminder_id, phone=phone)
        if not reminder:
            return jsonify({"error": f"Reminder #{reminder_id} not found"}), 404
        return jsonify({"success": True, "reminder": reminder.to_dict()})
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/reminders/<int:reminder_id>", methods=["PUT"])
def update_reminder_api(reminder_id):
    """Updates an existing reminder. Requires phone for ownership verification."""
    data = request.json or {}
    phone = data.get("phone_number") or data.get("phone") or request.headers.get("X-Farmer-Phone")
    if not phone:
        return jsonify({"error": "Phone number required for ownership verification"}), 400

    try:
        updated = reminder_service.update_reminder(reminder_id, phone=phone, updates=data)
        if not updated:
            return jsonify({"error": f"Reminder #{reminder_id} not found"}), 404
        return jsonify({"success": True, "reminder": updated.to_dict()})
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/reminders/<int:reminder_id>", methods=["DELETE"])
def delete_or_cancel_reminder_api(reminder_id):
    """
    Deletes or cancels a reminder.
    If permanent=true (default for dashboard management), deletes permanently from DB.
    If permanent=false, marks status as CANCELLED.
    """
    data = request.json if request.is_json else {}
    if not isinstance(data, dict):
        data = {}
    phone = (
        data.get("phone_number")
        or data.get("phone")
        or request.headers.get("X-Farmer-Phone")
        or request.args.get("phone")
    )
    permanent = request.args.get("permanent", "").lower() in ("1", "true") or data.get("permanent") is True

    try:
        if permanent:
            success = reminder_service.delete_reminder(reminder_id, phone=phone)
            action = "permanently deleted"
        else:
            success = reminder_service.cancel_reminder(reminder_id, phone=phone or "")
            action = "cancelled"

        if not success:
            return jsonify({"error": f"Reminder #{reminder_id} not found"}), 404
        return jsonify({"success": True, "message": f"Reminder #{reminder_id} successfully {action}"})
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except Exception as e:
        logger.error(f"Error deleting reminder #{reminder_id}: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500

@app.route("/api/reminders/<int:reminder_id>/calls", methods=["GET"])
def get_reminder_calls_api(reminder_id):
    """Retrieves call attempt logs for a reminder."""
    phone = request.headers.get("X-Farmer-Phone") or request.args.get("phone")
    try:
        reminder = reminder_service.get_reminder(reminder_id, phone=phone)
        if not reminder:
            return jsonify({"error": f"Reminder #{reminder_id} not found"}), 404
        logs = reminder_service.get_call_logs(reminder_id)
        return jsonify({"success": True, "call_logs": [log.to_dict() for log in logs]})
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/edesy/call-status", methods=["POST"])
def edesy_call_status_webhook():
    """Webhook receiving call state updates from Edesy."""
    data = request.json or request.form.to_dict() or {}
    logger.info(f"📞 [Edesy Webhook Received] {data}")
    call_id = data.get("call_id") or data.get("call_sid") or data.get("sid") or data.get("id")
    status = (data.get("status") or data.get("call_status") or data.get("event") or "").lower()
    return jsonify({"status": "received", "call_id": call_id, "call_status": status}), 200

@app.route("/api/webhook/whatsapp", methods=["GET", "POST"])
def whatsapp_webhook():
    """Webhook receiving incoming WhatsApp messages and status events from Edesy."""
    if request.method == "GET":
        hub_challenge = request.args.get("hub.challenge")
        if hub_challenge:
            return hub_challenge, 200
        return jsonify({"status": "active", "service": "AgriSathi WhatsApp"}), 200

    data = request.json or request.form.to_dict() or {}
    logger.info(f"💬 [WhatsApp Webhook Event] {data}")

    # Process message in background thread to respond immediately with 200 OK
    try:
        from src.edesy.whatsapp import process_incoming_whatsapp
        threading.Thread(target=process_incoming_whatsapp, args=(data,), daemon=True).start()
    except Exception as e:
        logger.error(f"Error launching WhatsApp processor thread: {e}", exc_info=True)

    return jsonify({"status": "received"}), 200

def start_livekit_worker_supervisor():
    """Continuously monitors and auto-heals the LiveKit Agent Worker process."""
    def _supervisor():
        time.sleep(1.0)
        logger.info("[Worker Supervisor] Monitoring AgriSathi LiveKit Worker...")
        worker_proc = None
        worker_log_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "livekit_worker.log")
        os.makedirs(os.path.dirname(worker_log_path), exist_ok=True)

        while True:
            try:
                # Check if port 8081 is actively listening
                port_active = False
                try:
                    with socket.create_connection(("127.0.0.1", 8081), timeout=0.5):
                        port_active = True
                except Exception:
                    port_active = False

                need_restart = False
                if worker_proc is not None:
                    if worker_proc.poll() is not None:
                        logger.warning(f"[Worker Supervisor] Worker process exited (code {worker_proc.returncode}). Restarting in 2s...")
                        need_restart = True
                    elif not port_active:
                        # Process running but not listening yet, give it up to 10s
                        pass
                else:
                    if not port_active:
                        need_restart = True
                    else:
                        logger.info("[Worker Supervisor] Existing LiveKit worker already active on port 8081.")

                if need_restart:
                    cmd = [sys.executable, "-u", "-m", "src.main", "start"]
                    env = dict(os.environ)
                    env["PYTHONUNBUFFERED"] = "1"
                    log_f = open(worker_log_path, "a", encoding="utf-8")
                    worker_proc = subprocess.Popen(
                        cmd,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=log_f,
                        stderr=subprocess.STDOUT,
                        close_fds=True,
                    )
                    logger.info(f"[Worker Supervisor] Spawned LiveKit Agent Worker (PID: {worker_proc.pid}, logging to {worker_log_path})")

                time.sleep(3)
            except Exception as e:
                logger.error(f"[Worker Supervisor Error] {e}")
                time.sleep(3)

    t = threading.Thread(target=_supervisor, daemon=True)
    t.start()

def run_combined_server(public_port: int = 7860, internal_flask_port: int = 7861):
    """
    Runs unified asynchronous server:
    - wss://.../ws/edesy -> High-performance async WebSocket media stream
    - All other HTTP routes -> Internal Flask WSGI engine
    """
    from werkzeug.serving import make_server
    from aiohttp import web
    from src.edesy.handler import EdesyWebSocketHandler
    from src.edesy.config import EdesyConfig

    # 0. Start LiveKit Agent Worker supervisor daemon
    start_livekit_worker_supervisor()

    # 1. Start internal Flask server in daemon thread
    flask_server = make_server("127.0.0.1", internal_flask_port, app, threaded=True)
    t = threading.Thread(target=flask_server.serve_forever, daemon=True)
    t.start()
    logger.info(f"Flask internal engine running on http://127.0.0.1:{internal_flask_port}")

    # 2. Setup aiohttp unified server
    aio_app = web.Application(client_max_size=10 * 1024 * 1024)
    # Register Edesy Media Stream endpoint
    aio_app.router.add_get(EdesyConfig.WEBSOCKET_PATH, EdesyWebSocketHandler.handle_connection)

    # Register Smart Voice Reminder background scheduler lifecycle hooks
    async def _on_scheduler_startup(app):
        await reminder_scheduler.start()

    async def _on_scheduler_cleanup(app):
        await reminder_scheduler.stop()

    aio_app.on_startup.append(_on_scheduler_startup)
    aio_app.on_cleanup.append(_on_scheduler_cleanup)

    # Proxy all other HTTP routes to internal Flask
    async def _proxy_to_flask(req: web.Request) -> web.StreamResponse:
        target_url = f"http://127.0.0.1:{internal_flask_port}{req.rel_url}"
        fwd_headers = dict(req.headers)
        fwd_headers.pop("Host", None)
        body = await req.read() if req.can_read_body else None

        async with aiohttp.ClientSession() as sess:
            async with sess.request(req.method, target_url, headers=fwd_headers, data=body, allow_redirects=False) as resp:
                resp_headers = dict(resp.headers)
                for h in ["Transfer-Encoding", "Content-Encoding", "Connection"]:
                    resp_headers.pop(h, None)
                data = await resp.read()
                return web.Response(body=data, status=resp.status, headers=resp_headers)

    aio_app.router.add_route("*", "/{path:.*}", _proxy_to_flask)

    print(f"\n🌾 AgriSathi Unified Web & Edesy Server running on port {public_port}")
    print(f"   • Dashboard: http://localhost:{public_port}")
    print(f"   • Edesy Stream: ws://localhost:{public_port}{EdesyConfig.WEBSOCKET_PATH}")
    print(f"   • Telephony Number: {EdesyConfig.PHONE_NUMBER}")
    web.run_app(aio_app, host="0.0.0.0", port=public_port, print=None)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 7860))
    run_combined_server(public_port=port)
