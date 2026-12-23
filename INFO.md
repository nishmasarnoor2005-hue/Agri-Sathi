# 🌾 AgriSathi: Complete Technical Documentation & Architecture Reference

> **The Multilingual Real-Time Voice Intelligence Platform for Indian Agriculture**  
> Direct Inbound Telephony (`+917969663966`) & WebRTC Web Assistant (`localhost:7860`)

---

## 📑 Table of Contents
1. [System Overview & Mission](#1-system-overview--mission)
2. [High-Level Architecture](#2-high-level-architecture)
3. [Dual-Channel Audio & Streaming Ingestion](#3-dual-channel-audio--streaming-ingestion)
   - [A. Telephony Inbound (Edesy Media Streams)](#a-telephony-inbound-edesy-media-streams)
   - [B. WebRTC Inbound (LiveKit Cloud)](#b-webrtc-inbound-livekit-cloud)
4. [End-to-End Call Lifecycle & Workflow](#4-end-to-end-call-lifecycle--workflow)
5. [AI Intelligence & Processing Pipeline](#5-ai-intelligence--processing-pipeline)
   - [Speech-to-Text (STT): Deepgram Nova-3](#speech-to-text-stt-deepgram-nova-3)
   - [Large Language Model (LLM): Groq Qwen 3.8-27B & Gemini 2.5](#large-language-model-llm-groq-qwen-38-27b--gemini-25)
   - [Text-to-Speech (TTS): Cartesia Sonic (Nisha Voice)](#text-to-speech-tts-cartesia-sonic-nisha-voice)
   - [Emotion Intelligence & Voice Cadence Controller](#emotion-intelligence--voice-cadence-controller)
6. [Agricultural Tools & Data Integrations](#6-agricultural-tools--data-integrations)
   - [Mandi Market Prices API](#mandi-market-prices-api)
   - [Weather & AgroMonitoring API](#weather--agromonitoring-api)
   - [Agricultural Knowledge & Crop Diagnostic Engine](#agricultural-knowledge--crop-diagnostic-engine)
   - [Farmer Identity & Profile Management](#farmer-identity--profile-management)
7. [High Availability & Fault Resilience](#7-high-availability--fault-resilience)
   - [24/7 Self-Healing Tunnel Supervisor](#247-self-healing-tunnel-supervisor)
   - [Multi-Key Failover Pools (Groq 29-Key & Cartesia 7-Key Pools)](#multi-key-failover-pools)
   - [Resilient Anycast & DNS Route Patching](#resilient-anycast--dns-route-patching)
   - [Sub-300ms Turn Pipeline & Real-Time Frame Pacing](#sub-300ms-turn-pipeline--real-time-frame-pacing)
8. [Database Schema & Memory Architecture](#8-database-schema--memory-architecture)
9. [Project Directory & Module Reference](#9-project-directory--module-reference)
10. [Operations, Deployment & Debugging](#10-operations-deployment--debugging)

---

## 1. System Overview & Mission

**AgriSathi** is an ultra-low-latency, voice-first AI advisory platform engineered specifically for Indian farmers. The overwhelming majority of rural farmers operate standard feature phones or dial via cellular carriers without smartphone apps, mobile data, or complex UI navigation.

AgriSathi eliminates this digital barrier by answering ordinary incoming phone calls on **`+917969663966`** (as well as browser WebRTC), immediately recognizing the farmer's dialect, retrieving their personal farming context (land location, crops, recent challenges), and delivering empathetic, natural, human-speed spoken advice in their native language (Hindi, Hinglish, Kannada, Telugu, Tamil, Marathi, Punjabi, Gujarati, and English).

---

## 2. High-Level Architecture

```
                          ┌─────────────────────────┐
                          │   Indian Farmer (Cell)   │
                          └───────────┬─────────────┘
                                      │ Inbound Phone Call (+917969663966)
                                      ▼
                          ┌─────────────────────────┐
                          │ Edesy Telephony Carrier │
                          └───────────┬─────────────┘
                                      │ WSS Audio Stream (L16 PCM, 16kHz)
                                      ▼
                          ┌─────────────────────────┐
                          │ Cloudflare Secure Tunnel│
                          └───────────┬─────────────┘
                                      │ ws://localhost:7860/ws/edesy
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────────┐
│                           AGRISATHI UNIFIED ENGINE                              │
│                                                                                 │
│   ┌─────────────────────┐   ┌───────────────────────┐   ┌───────────────────┐   │
│   │ Tunnel Supervisor   │   │ Pre-Greeting Ringback │   │ DNS Route Patch   │   │
│   │ Auto Webhook Sync   │   │ Dual-Tone Multi-Freq  │   │ Deepgram Anycast  │   │
│   └─────────────────────┘   └───────────────────────┘   │ Cartesia Edge IPs │   │
│                                                         └───────────────────┘   │
│   ┌─────────────────────────────────────────────────────────────────────────┐   │
│   │                   Edesy Media Stream Handler (AsyncIO)                  │   │
│   │      • 20ms Frame Slicing (640 bytes)    • Strict RTP Clock Pacing      │   │
│   │      • Barge-in / Audio Interrupts       • Real-time RMS Energy VAD     │   │
│   └──────────────┬───────────────────────────────────────────▲──────────────┘   │
│                  │ Caller PCM Audio                          │ TTS PCM Audio    │
│                  ▼                                           │                  │
│   ┌─────────────────────────────┐             ┌──────────────┴──────────────┐   │
│   │ Deepgram Nova-3 STT Stream  │             │ Cartesia Sonic TTS Engine   │   │
│   │ • Multi-language Streaming  │             │ • Nisha Voice (Indian Accent│   │
│   │ • Interim & Final Transcripts             │ • 7-Key Auto-Rotation Pool  │   │
│   └──────────────┬──────────────┘             │ • Indian Phonetic Normalizer│   │
│                  │ Text Transcript            └──────────────▲──────────────┘   │
│                  ▼                                           │ Words / Audio    │
│   ┌─────────────────────────────┐             ┌──────────────┴──────────────┐   │
│   │ Emotion & Dialect Detector  │             │ Sentence Accumulator Stream │   │
│   │ • Hindi/English/Regional    │             │ • Punctuation Boundary Chunk│   │
│   │ • Farmer Stress / Confusion ├────────────►│ • Sub-300ms First Turn TTFT │   │
│   └──────────────┬──────────────┘ Emotion Tone└──────────────▲──────────────┘   │
│                  │                                           │                  │
│                  ▼                                           │                  │
│   ┌──────────────────────────────────────────────────────────┴──────────────┐   │
│   │               Resilient LLM Core (Auto-Switching Engine)                │   │
│   │      • Primary: Groq Cloud Qwen 3.8-27B (29 API Keys Failover Pool)     │   │
│   │      • Fallback: Google Gemini 2.5 Flash / Flash Lite                   │   │
│   │      • Agricultural Persona & Returning Caller Memory Injection         │   │
│   └──────────────┬──────────────────────────────────────────────────────────┘   │
│                  │ Tool Execution Requests                                      │
│                  ▼                                                              │
│   ┌─────────────────────────────────────────────────────────────────────────┐   │
│   │                         Agricultural Tools Suite                        │   │
│   │   • Mandi Prices (Govt APMC)      • OpenWeatherMap & AgroMonitoring     │   │
│   │   • Crop Diagnostics Engine       • SQLite Persistent Memory Store      │   │
│   └─────────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Dual-Channel Audio & Streaming Ingestion

AgriSathi operates two concurrent ingest channels sharing the same LLM reasoning and knowledge tools:

### A. Telephony Inbound (Edesy Media Streams)
- **Carrier Route**: Indian PSTN/cellular inbound via DID `+917969663966`.
- **Protocol**: Full-duplex WebSocket (`wss://<domain>/ws/edesy`).
- **Format**: 16-bit Signed Linear PCM, 16000 Hz, Little-Endian, Mono (`linear16`).
- **Frame Slicing**: Strict 20ms frames = 320 samples × 2 bytes = **640 bytes per frame**.
- **Audio Pacing**: Real-time sender loop strictly enforces a 20ms transmission schedule to match telecom RTP jitter buffers and prevent audio stutter or buffer underrun.

### B. WebRTC Inbound (LiveKit Cloud)
- **Route**: Browser client via `localhost:7860` Web UI.
- **Protocol**: WebRTC Data & Media Channels managed by LiveKit Agents.
- **Voice Activity Detection**: Silero VAD coupled with LiveKit multilingual turn detectors.
- **Sample Rate**: 24,000 Hz wideband audio.

---

## 4. End-to-End Call Lifecycle & Detailed Call Workflow

AgriSathi operates on an asynchronous event-driven state machine. Below is the complete visual sequence, state transitions, payload specifications, and turn loops that govern every inbound telephone call.

---

### A. Sequence Diagram: Full Inbound Telephony Flow

```mermaid
sequenceDiagram
    autonumber
    actor Farmer as 👨‍🌾 Farmer (Phone Call)
    participant Carrier as 📡 Edesy Carrier / PSTN
    participant Handler as ⚙️ AgriSathi Edesy Handler
    participant Memory as 🗄️ SQLite Database
    participant STT as 🎙️ Deepgram Nova-3 (STT)
    participant LLM as 🧠 Groq Qwen 3.8-27B (LLM)
    participant TTS as 🔊 Cartesia Sonic (TTS)

    Farmer->>Carrier: Dials +917969663966
    Carrier->>Handler: WSS Connect (/ws/edesy)
    Carrier->>Handler: Send JSON Start Metadata (callSid, caller_id)
    
    par 1. Database Lookup
        Handler->>Memory: Lookup Caller Phone (+916364039135)
        Memory-->>Handler: Return Profile (Name, Crops, Previous Summaries)
    and 2. Pre-Greeting Ringback
        Handler->>Carrier: Stream 80 frames (1.6s) Telephone Ring (400Hz+450Hz)
        Carrier->>Farmer: Plays Realistic Telephone Ring
    and 3. Parallel Background Handshake
        Handler->>STT: Establish Persistent WSS Stream (IPv4 Anycast)
        Handler->>TTS: Pre-buffer Greeting Speech in Background
    end

    Note over Handler,Carrier: Ring ends smoothly (1.6s); Greeting begins with 0ms silence
    Handler->>Carrier: Stream Nisha Voice PCM Audio Frames
    Carrier->>Farmer: "Hello Ramesh ji! Welcome back to AgriSathi..."

    loop Multi-Turn Conversational Dialogue
        Farmer->>Carrier: Speaks query ("Mera tamatar me keeda laga hai...")
        Carrier->>Handler: Streams Binary 20ms PCM Audio Frames (640 bytes)
        Handler->>STT: Pump Inbound Audio Chunks
        STT-->>Handler: Real-time Transcript Tokens
        STT-->>Handler: Speech Final = True ("Mera tamatar me keeda laga hai...")
        
        Handler->>Handler: Classify Emotion (Worried) & Language (Hindi)
        Handler->>LLM: Stream Prompt + Transcript + Farmer Context
        
        opt Agricultural Tool Execution
            LLM->>Handler: invoke_tool(crop_diagnostic, crop="tomato", symptom="pest")
            Handler-->>LLM: Return Treatment (Coragen 0.3ml/L or Neem Oil)
        end
        
        LLM-->>Handler: Stream Generated Spoken Tokens
        Handler->>TTS: Sentence Accumulator Slices (Clause-by-Clause)
        TTS-->>Handler: 16kHz PCM Audio Stream
        Handler->>Carrier: Paced 20ms Audio Frames (with RTP pacing)
        Carrier->>Farmer: Speaks Spoken Advisory in Nisha's Empathetic Voice
    end

    Note over Farmer,Carrier: Caller hangs up (Call Completed)
    Carrier->>Handler: WebSocket Close Frame
    Handler->>LLM: Generate 3-Bullet Summary & Next Follow-Up
    LLM-->>Handler: Summary Text
    Handler->>Memory: Commit Summary, Active Crops & Advisory Record
    Handler->>Carrier: Close Telephony Session (Finalizing Duration & Frames)
```

---

### B. State Machine Transitions

Every call moves through strict deterministic states:

```mermaid
stateDiagram-v2
    [*] --> CONNECTING: Inbound WebSocket handshake
    CONNECTING --> RINGING: Parse metadata & start sender loop
    
    state RINGING {
        [*] --> STREAM_RING_TONE: Send 400Hz+450Hz dual tone (1.6s)
        STREAM_RING_TONE --> CONNECT_STT: Background Deepgram handshake
        STREAM_RING_TONE --> PREBUFFER_GREETING: Background Cartesia synth
    }
    
    RINGING --> GREETING: Ring ends / Greeting playback starts
    GREETING --> LISTENING: Greeting finished
    GREETING --> BARGE_IN: Caller interrupts during greeting
    
    state CONVERSATION_LOOP {
        LISTENING --> ACCUMULATING_SPEECH: Inbound PCM frames arriving
        ACCUMULATING_SPEECH --> SPEECH_FINAL: Deepgram endpointing reached (350ms)
        SPEECH_FINAL --> THINKING: Dispatch turn to Groq LLM
        THINKING --> TOOL_EXECUTION: LLM requests mandi/weather/crop data
        TOOL_EXECUTION --> THINKING: Tool result returned to LLM
        THINKING --> SPEAKING: First sentence chunk sent to Cartesia
        SPEAKING --> LISTENING: TTS audio queue drained
        SPEAKING --> BARGE_IN: Farmer speaks while AI is talking
        BARGE_IN --> LISTENING: Immediate audio queue purge & cancel TTS
    }
    
    LISTENING --> TEARDOWN: WebSocket close / Hangup
    SPEAKING --> TEARDOWN: WebSocket close / Hangup
    
    state TEARDOWN {
        [*] --> GENERATE_SUMMARY: Groq summarizer task
        GENERATE_SUMMARY --> COMMIT_DB: Save summary & follow-ups to SQLite
        COMMIT_DB --> [*]
    }
    
    TEARDOWN --> [*]
```

---

### C. Detailed Turn-by-Turn Audio & Message Payloads

#### 1. Inbound Connection & Metadata Frame (Step 1–2)
Edesy sends an initial JSON control packet over the WebSocket before any binary audio starts:
```json
{
  "event": "start",
  "start": {
    "callSid": "f017bd9c-9ac3-4463-9ef1-519c606f56e8",
    "streamSid": "stream_1795596458",
    "accountSid": "a1983c05-ea06-491f-b3ba-b9a432af7aa4",
    "from": "+916364039135",
    "to": "+917969663966",
    "customParameters": {
      "caller_id": "+916364039135"
    },
    "mediaFormat": {
      "encoding": "audio/x-l16",
      "sampleRate": 16000,
      "channels": 1
    }
  }
}
```

#### 2. Ringback & Greeting Pipeline (Step 3–4)
- **Ringback Dual-Tone**:
  - Frequencies: $f_1 = 400.0\text{ Hz}$, $f_2 = 450.0\text{ Hz}$.
  - Math formula per sample: $s(t) = \text{env}(t) \times \left( 0.22 \sin(2\pi f_1 t) + 0.22 \sin(2\pi f_2 t) \right) \times 32767$.
  - Chunked into **80 frames** (1.6s total duration, 640 bytes per frame).
- **Cartesia Voice Request**:
```json
{
  "context_id": "ctx_sonic_1732529900",
  "model_id": "sonic-latest",
  "transcript": "Hello Ramesh ji! Welcome back to AgriSathi. How is your tomato crop doing today?",
  "voice": {
    "mode": "id",
    "id": "0f14d8cb-f039-41fe-a813-a9b4bee7eed8",
    "__experimental_controls": {
      "speed": 0.05,
      "emotion": ["positivity:high"]
    }
  },
  "output_format": {
    "container": "raw",
    "encoding": "pcm_s16le",
    "sample_rate": 16000
  }
}
```

#### 3. Deepgram STT Streaming Message (Step 5–7)
Raw PCM audio chunks are streamed to Deepgram via WebSocket (`wss://api.deepgram.com/v1/listen?model=nova-3&encoding=linear16&sample_rate=16000`). Deepgram streams back interim and final JSON events:
```json
{
  "type": "Results",
  "channel_index": [0, 1],
  "duration": 1.42,
  "start": 0.0,
  "is_final": true,
  "speech_final": true,
  "channel": {
    "alternatives": [
      {
        "transcript": "Mera tamatar me keeda lag gaya hai dawai batao",
        "confidence": 0.962,
        "words": [
          {"word": "mera", "start": 0.12, "end": 0.35, "confidence": 0.98},
          {"word": "tamatar", "start": 0.36, "end": 0.72, "confidence": 0.95}
        ]
      }
    ]
  }
}
```

#### 4. Instant Barge-In (Interruption) Workflow
When the agent is speaking and the caller starts talking:
1. `AudioAdapter.calculate_rms(pcm_chunk)` detects incoming acoustic energy above threshold ($RMS \ge 0.04$).
2. Deepgram STT emits early transcript tokens ($\ge 3$ spoken words).
3. `session.cancel_current_speech()` executes immediately:
   - Sets `session.is_speech_cancelled = True`.
   - Drains all pending frames from `outgoing_audio_queue`.
   - Sends cancellation to Cartesia: `ws.send_str(json.dumps({"context_id": context_id, "cancel": True}))`.
   - Sends killAudio control frame to Edesy: `send_control({"type": "killAudio"})`.
4. Output speech stops instantly within **50 milliseconds**, giving the caller immediate control of the floor.

#### 5. Post-Call Teardown & Summarization Workflow
When the WebSocket connection closes (caller disconnects):
1. `session.finalize_session()` logs call diagnostics:
   ```text
   INFO: [Session Finalizing] Call SID: f017bd9c... | Duration: 63.7s | Turns: 7 | Interruptions: 0 | Frames In: 3170 | Frames Out: 1384
   ```
2. Invokes Groq LLM background summarization worker with prompt:
   - *"Summarize this farmer consultation in 1-2 concise sentences focusing on crop issues, treatments recommended, and next steps."*
3. Commits to SQLite Database:
   - Inserts record into `conversation_summaries`
   - Updates `farmers` record with newly detected crops/location
   - Inserts any unaddressed questions into `pending_followups`
   - Logs specific agricultural advisories to `advisories` table

---

---

## 5. AI Intelligence & Processing Pipeline

### Speech-to-Text (STT): Deepgram Nova-3
- **Model**: `nova-3`
- **Features**: Real-time streaming WebSocket, dynamic code-switching (`language=multi`), interim transcript streaming, smart formatting, and 350ms endpointing.
- **Routing**: Pinned directly to Anycast node `208.184.56.201` via `dns_patch.py` to eliminate high-latency Indian ISP routing drops.

### Large Language Model (LLM): Groq Qwen 3.8-27B & Gemini 2.5
- **Primary LLM**: `groq/qwen/qwen3.8-27b`
  - High inference velocity: First token generated in **180ms – 450ms**.
  - Highly capable in Hindi, Hinglish, and vernacular context reasoning.
  - Guided by a strict 2-sentence conversational rule: Speaks concisely like a human on a telephone, never dumping long bullet points.
- **Fallback LLM**: Google Gemini 2.5 Flash / Flash Lite with native Google Search grounding for real-time web retrieval.
- **Resilience**: Managed by `src/utils/resilient_llm.py` with automatic latency tracking and failover.

### Text-to-Speech (TTS): Cartesia Sonic (Nisha Voice)
- **Model**: `sonic-latest` (Multilingual)
- **Voice ID**: `0f14d8cb-f039-41fe-a813-a9b4bee7eed8` ("Nisha" Indian English & Hindi accent)
- **Sample Rate**: Native 16,000 Hz 16-bit PCM (telephony) and 24,000 Hz (WebRTC).
- **Cartesia Indian Phonetic Normalizer**:
  - Currency: `₹1,200` $\rightarrow$ *"1,200 rupees"*
  - Rates: `₹45/kg` $\rightarrow$ *"45 rupees per kilo"*
  - Land units: `2 ha` $\rightarrow$ *"2 hectares"*, `5 acre` $\rightarrow$ *"5 acres"*
  - Agricultural acronyms: `APMC` $\rightarrow$ *"A P M C"*, `MSP` $\rightarrow$ *"M S P"*, `PM-KISAN` $\rightarrow$ *"P M Kisan"*, `NPK` $\rightarrow$ *"N P K"*
  - Decimals: `18.50` $\rightarrow$ *"18 point 50"* (prevents sudden sentence stops).

### Emotion Intelligence & Voice Cadence Controller
- **Detector**: `src/emotion/emotion_detector.py`
  - Analyzes farmer transcript text and acoustic RMS variations.
  - Categories: `HAPPY`, `EXCITED`, `SAD`, `DISTRESSED`, `WORRIED`, `FRUSTRATED`, `ANGRY`, `CONFUSED`, `NEUTRAL`.
- **Modulation**:
  - Dynamically injects Cartesia `__experimental_controls` for speed and emotion tags (`positivity:high`, `sadness:high`, `curiosity:high`).
  - Example: When a distressed farmer reports crop damage, the agent reduces speech rate by 8%, softens the voice tone, and responds with immediate comforting reassurance before giving technical advice.

---

## 6. Agricultural Tools & Data Integrations

The agent has direct access to four primary tool libraries invoked autonomously during conversation:

| Tool | Source File | Capability |
| :--- | :--- | :--- |
| **Mandi Price Checker** | `src/tools/mandi.py` | Queries official Agmarknet / APMC market APIs for live wholesale commodity rates across Indian mandis. Includes fuzzy crop matching (e.g. "aloo" $\rightarrow$ "Potato", "pyaaz" $\rightarrow$ "Onion"). |
| **Weather & Agro Monitoring** | `src/tools/weather.py` | Pulls live weather, 5-day rain forecasts, humidity, and temperature from OpenWeatherMap, plus specialized soil moisture and NDVI indexes from AgroMonitoring API. |
| **Crop Diagnostic DB** | `src/tools/agri_knowledge.py` | Built-in offline diagnostic expert rules for 40+ Indian crops (wheat, paddy, cotton, sugarcane, tomato, mustard, etc.), identifying symptoms, fungal/bacterial pests, and organic vs. chemical treatments. |
| **Farmer Registration** | `src/tools/registration.py` | Captures farmer name, location/state, land holding, and crops in the background; persists them into SQLite without interrupting conversational flow. |

---

## 7. High Availability & Fault Resilience

AgriSathi is designed to run unattended 24/7 with zero human intervention required to fix network drops, expired API keys, or broken webhooks:

### 24/7 Self-Healing Tunnel Supervisor (`src/utils/tunnel_supervisor.py`)
- Cloudflare free tunnels occasionally disconnect or regenerate domains when the local network drops.
- The supervisor runs as a dedicated background daemon:
  1. Continually monitors `cloudflared` tunnel process health and local port `7860`.
  2. Extracts the assigned public hostname (`*.trycloudflare.com`).
  3. Updates `.env` (`EDESY_PUBLIC_DOMAIN`).
  4. Calls the **Edesy REST API** (`PATCH https://voice-api.edesy.in/v1/applications/a1983c05-ea06-491f-b3ba-b9a432af7aa4`) to immediately re-point the telephony carrier's inbound media stream webhook to the active URL: `wss://<new-domain>/ws/edesy`.

### Multi-Key Failover Pools
- **Groq LLM Pool (29 Keys)**:
  - Configured in `.env` as `GROQ_API_KEY`, `GROQ_API_KEY_2`, ..., `GROQ_API_KEY_29`.
  - If any key encounters HTTP 429 (Rate Limit) or quota exhaustion, `resilient_llm.py` automatically routes the turn to the next healthy key in less than 50 milliseconds.
- **Cartesia TTS Pool (7 Keys)**:
  - Configured in `.env` as `CARTESIA_API_KEY` through `CARTESIA_API_KEY_7`.
  - If a key expires or runs out of credits (`HTTP 401`, `402`, `403`), `cartesia_enhancer.py` automatically rotates to the next key and resumes audio synthesis with zero dropped calls.

### Resilient Anycast & DNS Route Patching (`src/utils/dns_patch.py`)
- Standard Indian ISP DNS frequently returns unreachable Anycast nodes for Deepgram (`4.53.203.19`) and macOS local mDNS frequently drops `api.cartesia.ai` resolution (`nodename nor servname provided, or not known`).
- `dns_patch.py` hooks `socket.getaddrinfo`:
  - **Deepgram**: Automatically routes `api.deepgram.com` exclusively to verified node `208.184.56.201` (30ms Anycast latency).
  - **Cartesia**: Pre-caches and falls back to verified AWS CloudFront edge IPs (`52.84.205.117`, `52.84.205.76`, `52.84.205.20`, `52.84.205.34`), completely immunizing the system from macOS DNS timeouts.

### Sub-300ms Turn Pipeline & Real-Time Frame Pacing
- **Sentence Accumulator**: Streams partial tokens from the LLM, slicing at clause boundaries (commas, question marks, periods) so Cartesia can begin generating audio before the LLM finishes the full response.
- **Turn Latency**:
  - TTFT (Time to First Token): **270 ms**
  - TTFS (Time to First Sound Frame): **274 ms**
  - TTFA (Time to First Audio Playback): **261 ms**

---

## 8. Database Schema & Memory Architecture

AgriSathi maintains a persistent SQLite store at `agrisathi.db` (managed via `src/database.py`).

```sql
-- 1. Farmer Master Profile
CREATE TABLE IF NOT EXISTS farmers (
    phone TEXT PRIMARY KEY,
    name TEXT,
    language TEXT DEFAULT 'hindi',
    place TEXT,
    state TEXT,
    crops TEXT,                -- JSON Array of registered crops
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. Call Summaries & Longitudinal Memory
CREATE TABLE IF NOT EXISTS conversation_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT,
    summary TEXT,              -- 3-bullet concise summary of discussed topics
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(phone) REFERENCES farmers(phone)
);

-- 3. Pending Follow-up Topics & Action Items
CREATE TABLE IF NOT EXISTS pending_followups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT,
    topic TEXT,                -- e.g. "Check tomato blight recovery after Coragen application"
    status TEXT DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(phone) REFERENCES farmers(phone)
);

-- 4. Agricultural Advisory Logs
CREATE TABLE IF NOT EXISTS advisories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT,
    category TEXT,             -- Disease, Weather, Market, General
    advisory_text TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

---

## 9. Project Directory & Module Reference

```
Agri-Sathi-main 2/
├── .env                              # API keys, carrier configuration, and fallback pools
├── agrisathi.db                      # Persistent SQLite database
├── INFO.md                           # Comprehensive Technical Documentation (This file)
├── README.md                         # Project Introduction
│
├── src/
│   ├── server.py                     # Unified AIOHTTP Web & Edesy Telephony Server (:7860)
│   ├── agent.py                      # LiveKit WebRTC Agent worker definition
│   ├── main.py                       # LiveKit CLI entrypoint (`python -m src.main dev`)
│   ├── config.py                     # Central configuration loader & validator
│   ├── database.py                   # SQLite database interface & migrations
│   ├── prompt.py                     # System persona prompt with conversational constraints
│   │
│   ├── edesy/                        # Telephony Media Streams Engine
│   │   ├── handler.py                # WebSocket connection lifecycle & frame pacing
│   │   ├── pipeline.py               # Telephony STT -> LLM -> TTS Turn Coordinator
│   │   ├── session.py                # Per-call session state, metrics & audio queues
│   │   ├── audio_adapter.py          # PCM frame slicer, RMS VAD & Ringback generator
│   │   └── config.py                 # Telephony timing, buffer, and channel constants
│   │
│   ├── voice/                        # Expressive Voice & Speech Synthesis
│   │   ├── cartesia_enhancer.py      # Cartesia Sonic client, 7-key failover & text normalizer
│   │   ├── emotion_voice_controller.py# Voice delivery planner & speed governor
│   │   ├── expressive_tts.py         # Multi-provider fallback orchestrator
│   │   └── bark_provider.py          # Local neural voice experimental fallback
│   │
│   ├── emotion/                      # Emotion Recognition & Empathy Engine
│   │   ├── emotion_detector.py       # Multi-signal sentiment & frustration classifier
│   │   ├── emotion_config.py         # EmotionCategory and VoiceStyle enums
│   │   ├── emotion_context.py        # Contextual emotional intelligence history
│   │   ├── text_emotion.py           # Linguistic emotion analyzer
│   │   └── speech_emotion.py         # Acoustic pitch & energy analyzer
│   │
│   ├── tools/                        # Agricultural Capability Tools
│   │   ├── mandi.py                  # Real-time wholesale mandi prices tool
│   │   ├── weather.py                # AgroMonitoring & OpenWeatherMap tool
│   │   ├── agri_knowledge.py         # Offline crop diagnostic symptom database
│   │   ├── registration.py           # In-call background farmer registration tool
│   │   └── language_detection.py     # Vernacular language detection & code-switching
│   │
│   ├── handlers/                     # Session Event Handlers
│   │   ├── conversation.py           # Language switching & conversation state tracking
│   │   └── summary.py                # Post-call summarizer invoking Groq LLM
│   │
│   └── utils/                        # Infrastructure, Networking & Diagnostics
│       ├── tunnel_supervisor.py      # 24/7 Self-healing Cloudflare daemon + Edesy REST sync
│       ├── dns_patch.py              # Low-latency Anycast routing & DNS cache patch
│       ├── resilient_llm.py          # 29-key Groq auto-switching LLM router
│       ├── resilient_tts.py          # Cartesia LiveKit plugin adapter with health probing
│       ├── sentence_accumulator.py   # Streaming token accumulator for minimal TTFT
│       ├── latency_tracker.py        # Per-turn TTFT, TTFS, TTFA latency profiler
│       └── phone.py                  # Indian E.164 phone number parser
```

---

## 10. Operations, Deployment & Debugging

### Starting the Full Stack

Three cooperating services run in the background:

```bash
# 1. Start the 24/7 Tunnel Supervisor (auto-syncs public domain to Edesy app)
.venv/bin/python -u src/utils/tunnel_supervisor.py &

# 2. Start the Unified Server (Edesy Telephony WS on 7860 + Dashboard)
.venv/bin/python -u src/server.py &

# 3. Start the LiveKit Agent Worker (WebRTC Web Calls)
.venv/bin/python -m src.main dev &
```

### Inspecting Live Telephony Calls

To watch an ongoing phone call in real-time with frame counts, STT transcription, and LLM latency:

```bash
tail -f <task_log_path> | grep -E "(Audio Out|Caller Spoke|Turn Latency|Session Finalizing)"
```

### Simulating a Full Call Without Using Cellular Minutes

You can simulate an inbound telephony call directly against the local server:

```bash
.venv/bin/python -c '
import asyncio, websockets, json

async def simulate():
    uri = "ws://localhost:7860/ws/edesy"
    async with websockets.connect(uri) as ws:
        await ws.send(json.dumps({
            "event": "start",
            "start": {
                "callSid": "sim-test-01",
                "customParameters": {"caller_id": "+916364039135"},
                "mediaFormat": {"sampleRate": 16000}
            }
        }))
        for _ in range(50):
            msg = await ws.recv()
            if isinstance(msg, bytes):
                print(f"Received audio frame: {len(msg)} bytes")
asyncio.run(simulate())
'
```

---
*Maintained by the AgriSathi AI Engineering Team.*
