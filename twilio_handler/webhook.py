"""
Twilio webhook — bridges PSTN calls to the WebSocket voice agent.
Twilio calls your number → webhook → agent handles via WebSocket media stream.
"""

import os
import json
import uuid
import asyncio
import base64
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Form, Response
from twilio.twiml.voice_response import VoiceResponse, Connect, Stream
from loguru import logger

from agent.pipeline import VoiceAgentSession

router = APIRouter(prefix="/twilio", tags=["Twilio"])
PUBLIC_URL = os.getenv("PUBLIC_URL", "https://your-server.com")
active_calls: dict[str, VoiceAgentSession] = {}


@router.post("/incoming")
async def incoming_call(
    CallSid: str = Form(...),
    From: str = Form(...),
    To: str = Form(...),
):
    """Twilio calls this on inbound call. Returns TwiML to stream audio."""
    logger.info(f"[Twilio] Incoming {CallSid} from {From}")

    host = PUBLIC_URL.replace("https://", "").replace("http://", "")
    response = VoiceResponse()
    connect = Connect()
    connect.stream(url=f"wss://{host}/twilio/stream/{CallSid}")
    response.append(connect)
    return Response(content=str(response), media_type="application/xml")


@router.websocket("/stream/{call_sid}")
async def twilio_stream(websocket: WebSocket, call_sid: str):
    """
    Twilio sends audio here as WebSocket media stream (mulaw 8kHz).
    We forward to VoiceAgentSession which handles STT → OpenAI → TTS.
    """
    await websocket.accept()
    caller_phone = "unknown"
    session = VoiceAgentSession(call_sid, websocket, caller_phone)
    active_calls[call_sid] = session

    try:
        await session.start_deepgram()
        await session.send_greeting()

        while True:
            message = await websocket.receive_text()
            data = json.loads(message)
            event = data.get("event")

            if event == "start":
                caller_phone = data.get("start", {}).get("customParameters", {}).get("from", "unknown")
                logger.info(f"[Twilio Stream] Call {call_sid} started")

            elif event == "media":
                # Twilio sends mulaw-encoded audio as base64
                payload = data["media"]["payload"]
                audio_bytes = base64.b64decode(payload)
                await session.send_audio_to_deepgram(audio_bytes)

            elif event == "stop":
                logger.info(f"[Twilio Stream] Call {call_sid} stopped")
                break

    except WebSocketDisconnect:
        logger.info(f"[Twilio Stream] {call_sid} disconnected")
    except Exception as e:
        logger.error(f"[Twilio Stream] {call_sid} error: {e}")
    finally:
        await session.close()
        active_calls.pop(call_sid, None)


@router.post("/status")
async def call_status(CallSid: str = Form(...), CallStatus: str = Form(...)):
    logger.info(f"[Twilio] {CallSid} → {CallStatus}")
    return Response(content="OK")
