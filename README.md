# 🏠 Real Estate Voice Agent
**Multilingual AI voice agent — Hindi + Marathi + English**  
Stack: Pipecat + ElevenLabs TTS + OpenAI + Deepgram STT + Twilio + Daily.co

---

## What It Does

- Answers inbound calls on your Twilio number
- Greets callers in Hindi, switches to Marathi or English automatically
- Qualifies real estate leads (buy/rent, budget, BHK, location, timeline)
- Books appointments verbally and confirms them
- Extracts structured lead data post-call using OpenAI and saves to `leads.json`
- Sub-500ms response latency via Fish Audio streaming TTS

---

## Architecture

```
Caller → Twilio Number
           ↓  (PSTN → SIP)
       Twilio <Stream> → Your Server (WebSocket)
           ↓
       Daily.co Room (WebRTC bridge)
           ↓
       Pipecat Pipeline:
         Deepgram STT (nova-2, multilingual)
           ↓
         OpenAI (conversation brain)
           ↓
         Fish Audio TTS (Hindi/Marathi/English voice)
           ↓
       Audio back to caller via Daily → Twilio
```

---

## Setup

### 1. Get API Keys

| Service | Where | Cost |
|---|---|---|
| **Fish Audio** | https://fish.audio | ~$0.015/min |
| **Deepgram** | https://deepgram.com | $200 free credit |
| **OpenAI** | https://platform.openai.com | Pay per token |
| **Daily.co** | https://daily.co | 10k min/mo free |
| **Twilio** | https://twilio.com | ~₹1,500/mo Indian DID |

### 2. Clone Voice on Fish Audio
1. Go to https://fish.audio
2. Click "Create Voice" → upload 30-60 sec audio of your desired voice
3. Copy the `reference_id` → paste as `FISH_AUDIO_VOICE_ID` in `.env`

**OR** use a preset Hindi voice from their library.

### 3. Configure

```bash
cp .env.example .env
# Fill in all values in .env
```

### 4. Install & Run

```bash
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

### 5. Expose Publicly (dev)

```bash
ngrok http 8000
# Copy the https URL → set as PUBLIC_URL in .env
```

### 6. Configure Twilio Webhook

In Twilio Console → Phone Numbers → Your Number:
- **Voice webhook (POST):** `https://your-ngrok-url/twilio/incoming`
- **Status callback (POST):** `https://your-ngrok-url/twilio/status`

---

## Local Testing (No Twilio)

```bash
python test_local.py
# Open http://localhost:7860/client/ in browser
# Click Connect → talk to the agent directly
```

---

## View Captured Leads

```bash
# After calls, leads are saved to leads.json
# Also available via API:
curl http://localhost:8000/leads
```

Each lead contains:
```json
{
  "call_sid": "CA...",
  "name": "Rahul Sharma",
  "phone": "+919876543210",
  "language_detected": "hi",
  "interest": "buy",
  "property_type": "flat",
  "budget": "70-80 lakh",
  "bhk": "2BHK",
  "location_pref": "Baner",
  "timeline": "3mo",
  "appointment_date": "tomorrow",
  "appointment_time": "11:00 AM",
  "score": "HOT",
  "conversation_summary": "..."
}
```

---

## Customization

### Change Agency / City
Edit `.env`:
```
AGENCY_NAME=Your Realty
AGENT_NAME=Anjali
CITY=Mumbai
```

### Add More Properties
Edit `prompts/system_prompt.py` → `SAMPLE PROPERTIES YOU CAN MENTION` section.

### Switch to Supabase
In `utils/lead_store.py`, uncomment the Supabase block and set `SUPABASE_URL` + `SUPABASE_KEY`.

### Outbound Calls
```python
from twilio.rest import Client
client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
call = client.calls.create(
    to="+919876543210",
    from_=TWILIO_PHONE_NUMBER,
    url="https://your-server.com/twilio/incoming",  # reuse same pipeline
)
```

---

## Deploy to Production

```bash
# Docker
docker build -t realestate-voice-agent .
docker run -p 8000:8000 --env-file .env realestate-voice-agent

# Or deploy to Railway / Render / Hetzner VPS
# Min specs: 2 vCPU, 2GB RAM
```

---

## Cost Estimate (100 calls/day, avg 3 min each)

| Service | Monthly Cost |
|---|---|
| Fish Audio TTS | ~$135 |
| Deepgram STT | ~$40 |
| OpenAI | ~$30 |
| Daily.co | Free tier or ~$20 |
| Twilio (Indian DID) | ~₹2,000 |
| VPS (Hetzner CX21) | ~€5 |
| **Total** | **~₹18,000-20,000/mo** |

---

## File Structure

```
realestate-voice-agent/
├── main.py                    # FastAPI app entrypoint
├── test_local.py              # Local browser test
├── requirements.txt
├── Dockerfile
├── .env.example
├── agent/
│   ├── pipeline.py            # Core Pipecat pipeline
│   └── fish_tts.py            # Fish Audio TTS service
├── prompts/
│   └── system_prompt.py       # Claude system prompt (Hinglish/Marathi/EN)
├── twilio_handler/
│   └── webhook.py             # Twilio webhook endpoints
└── utils/
    ├── daily_helper.py        # Daily.co room management
    └── lead_store.py          # Lead extraction + storage
```
