"""
Real Estate Voice Agent — WebSocket Pipeline
TTS: ElevenLabs | STT: Deepgram | LLM: OpenAI Responses API
"""

import os
import json
import base64
import re
import asyncio
import httpx
from loguru import logger
from deepgram import DeepgramClient, LiveTranscriptionEvents, LiveOptions
from openai import AsyncOpenAI

from prompts.system_prompt import get_system_prompt
from utils.lead_store import extract_lead_from_transcript, save_lead

ELEVENLABS_API_URL = "https://api.elevenlabs.io/v1/text-to-speech"


def clean_text(text: str) -> str:
    """Remove emojis and non-TTS-friendly characters."""
    return re.sub(r'[^\x00-\x7F\u0900-\u097F\u0A00-\u0A7F\u0020-\u007E ]', '', text).strip()


class VoiceAgentSession:

    def __init__(self, session_id: str, websocket, caller_phone: str = "browser"):
        self.session_id   = session_id
        self.ws           = websocket
        self.caller_phone = caller_phone
        self.transcript: list[dict] = []
        self.conversation_history: list[dict] = []
        self.deepgram_connection = None
        self.is_active    = True
        self.system_prompt = get_system_prompt()
        self._ws_lock = asyncio.Lock()  # Ensure single WS send at a time

    async def safe_send(self, payload: dict):
        if not self.is_active:
            return
        async with self._ws_lock:
            try:
                await self.ws.send_text(json.dumps(payload))
            except Exception as e:
                logger.error(f"[ws] send failed:{e}")

    # ── Deepgram STT ──────────────────────────────────────────────────────────

    async def start_deepgram(self):
        # DISABLED for the demo — browser Web Speech API (startBrowserSR in
        # main.py) already handles STT client-side and sends recognized text
        # as `text_input`. Running Deepgram at the same time double-transcribes
        # every utterance (and can pick up the agent's own TTS through the mic,
        # feeding it back into the conversation). Do NOT remove this early
        # return without also removing the browser SR path in main.py.
        logger.info("[Deepgram] Skipped — using browser Web Speech STT instead")
        return
        # --- unreachable below until Deepgram is deliberately re-enabled ---

        api_key = os.getenv("DEEPGRAM_API_KEY", "")
        if not api_key:
            logger.error("[Deepgram] DEEPGRAM_API_KEY missing")
            return

        dg_client = DeepgramClient(api_key)
        options = LiveOptions(
            model="nova-2",
            language="hi",
            smart_format=True,
            interim_results=True,
            utterance_end_ms=1200,
            vad_events=True,
            encoding="linear16",
            sample_rate=16000,
            channels=1,
        )

        self.deepgram_connection = dg_client.listen.asynclive.v("1")

        async def on_transcript(self_dg, result, **kwargs):
            try:
                sentence = result.channel.alternatives[0].transcript
                if not sentence:
                    return
                if not result.is_final:
                    await self.safe_send({
                        "type": "interim", "text": sentence
                    })
                    return
                logger.info(f"[STT] User: {sentence}")
                await self.handle_user_message(sentence)
            except Exception as e:
                logger.error(f"[STT] Error: {e}")

        self.deepgram_connection.on(LiveTranscriptionEvents.Transcript, on_transcript)

        try:
            await self.deepgram_connection.start(options)
            logger.info(f"[Session {self.session_id}] Deepgram connected")
            await self.safe_send({
                "type": "stt_status", "text": "Deepgram STT connected — ready to listen", "ok": True
            })
        except Exception as e:
            logger.error(f"[Deepgram] Failed: {e}")
            self.deepgram_connection = None
            await self.safe_send({
                "type": "stt_status", "text": str(e), "ok": False
            })

    async def send_audio_to_deepgram(self, audio_bytes: bytes):
        # No-op while Deepgram is disabled — self.deepgram_connection stays None.
        if self.deepgram_connection:
            try:
                await self.deepgram_connection.send(audio_bytes)
            except Exception:
                pass

    # ── OpenAI LLM ───────────────────────────────────────────────────────────

    async def handle_user_message(self, text: str):
        self.transcript.append({"role": "user", "content": text})
        self.conversation_history.append({"role": "user", "content": text})

        await self.safe_send({
            "type": "transcript", "role": "user", "text": text
        })

        api_key = os.getenv("OPENAI_API_KEY", "")
        if not api_key:
            logger.error("[LLM] OPENAI_API_KEY missing")
            return

        try:
            client = AsyncOpenAI(api_key=api_key)
            response = await client.responses.create(
                model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                instructions=self.system_prompt,
                input=self.conversation_history,
                max_output_tokens=300,
            )
            reply = clean_text(response.output_text)

            logger.info(f"[LLM] Agent: {reply}")

            self.transcript.append({"role": "assistant", "content": reply})
            self.conversation_history.append({"role": "assistant", "content": reply})

            await self.safe_send({
                "type": "transcript", "role": "assistant", "text": reply
            })

            await self.speak(reply)

        except Exception as e:
            logger.error(f"[LLM] Error: {e}")
            await self._speak_fallback()

    async def _speak_fallback(self):
        """Keep the call alive with a spoken apology instead of going silent
        on a transient API error — a dead mic mid-demo is far worse than a
        generic recovery line."""
        fallback = "Maaf kijiye, thoda network issue aa raha hai. Kya aap dobara bol sakte hain?"
        try:
            self.conversation_history.append({"role": "assistant", "content": fallback})
            await self.safe_send({"type": "transcript", "role": "assistant", "text": fallback})
            await self.speak(fallback)
        except Exception as e:
            logger.error(f"[Fallback] failed too: {e}")

    # ── ElevenLabs TTS ────────────────────────────────────────────────────────

    async def speak(self, text: str):
        api_key  = os.getenv("ELEVENLABS_API_KEY", "")
        voice_id = os.getenv("ELEVENLABS_VOICE_ID", "cgSgspJ2msm6clMCkdW9")

        if not api_key:
            logger.error("[ElevenLabs] ELEVENLABS_API_KEY missing")
            await self.safe_send({"type": "audio_end"})
            return

        headers = {
            "xi-api-key": api_key,
            "Content-Type": "application/json",
        }
        payload = {
            "text": text,
            "model_id": "eleven_multilingual_v2",
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.75,
                "style": 0.3,
                "use_speaker_boost": True,
            },
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                async with client.stream(
                    "POST",
                    f"{ELEVENLABS_API_URL}/{voice_id}",
                    headers=headers,
                    json=payload,
                ) as resp:
                    resp.raise_for_status()
                    async for chunk in resp.aiter_bytes(4096):
                        if chunk and self.is_active:
                            await self.safe_send({
                                "type": "audio",
                                "data": base64.b64encode(chunk).decode()
                            })

            await self.safe_send({"type": "audio_end"})
            logger.info(f"[TTS] Done: {text[:50]}")

        except httpx.HTTPStatusError as e:
            try:
                await e.response.aread()
                logger.error(f"[ElevenLabs] HTTP {e.response.status_code}: {e.response.text}")
            except Exception:
                logger.error(f"[ElevenLabs] HTTP {e.response.status_code} (body unreadable)")
            await self.safe_send({"type": "audio_end"})
        except Exception as e:
            logger.error(f"[TTS] Error: {e}")
            await self.safe_send({"type": "audio_end"})

    # ── Greeting ──────────────────────────────────────────────────────────────

    async def send_greeting(self):
        await self.handle_user_message("__START__")

    # ── Cleanup ───────────────────────────────────────────────────────────────

    async def close(self):
        self.is_active = False
        if self.deepgram_connection:
            try:
                await self.deepgram_connection.finish()
            except Exception:
                pass

        if self.transcript:
            try:
                lead = await extract_lead_from_transcript(
                    call_sid=self.session_id,
                    transcript=[m for m in self.transcript
                                if not m["content"].startswith("__")],
                    phone=self.caller_phone,
                )
                await save_lead(lead)
                logger.info(f"[Session {self.session_id}] Lead saved: {lead.name} | {lead.score}")
            except Exception as e:
                logger.error(f"[Session] Lead extraction failed: {e}")
