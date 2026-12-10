"""
Real Estate Voice Agent — WebSocket Pipeline
TTS: ElevenLabs | STT: Deepgram | LLM: OpenAI Responses API
"""

import os
import json
import base64
import re
import asyncio
import time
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


def detect_language(text: str) -> str:
    """Choose a response-language hint from the caller's latest utterance."""
    devanagari_count = len(re.findall(r'[\u0900-\u097F]', text))
    latin_count = len(re.findall(r'[A-Za-z]', text))
    marathi_markers = (
        "मला", "आहे", "पाहिजे", "तुम्ही", "काय", "आम्ही", "नाही",
        "घर", "झाले", "हवे", "पुने", "सांग",
        "mala", "ahe", "pahije", "tumhi", "kay", "aamhi", "nahi",
    )
    hindi_markers = (
        "मुझे", "है", "चाहिए", "आप", "क्या", "में", "हूं",
        "mujhe", "chahiye", "hain", "hai", "aap", "kya", "main",
    )

    lowered = text.lower()
    if any(marker.lower() in text for marker in marathi_markers):
        return "Marathi"
    if any(marker.lower() in lowered for marker in hindi_markers):
        return "Hindi"
    if latin_count >= 4 and latin_count > devanagari_count * 1.5:
        return "English"
    if devanagari_count:
        return "Hindi"
    return "English"


class VoiceAgentSession:

    def __init__(self, session_id: str, websocket, caller_phone: str = "browser"):
        self.session_id   = session_id
        self.ws           = websocket
        self.caller_phone = caller_phone
        self.transcript: list[dict] = []
        self.conversation_history: list[dict] = []
        self.deepgram_connection = None
        self.is_active    = True
        self.is_processing = False
        self.is_speaking = False
        self.ignore_transcripts_until = 0.0
        self.pending_transcript_parts: list[str] = []
        self.current_language = "English"
        self.language_locked = False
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
        api_key = os.getenv("DEEPGRAM_API_KEY", "")
        if not api_key:
            logger.error("[Deepgram] DEEPGRAM_API_KEY missing")
            return

        dg_client = DeepgramClient(api_key)
        options = LiveOptions(
            model=os.getenv("DEEPGRAM_MODEL", "nova-3"),
            language="multi",
            smart_format=True,
            interim_results=True,
            utterance_end_ms=2200,
            vad_events=True,
            encoding="linear16",
            sample_rate=16000,
            channels=1,
        )

        self.deepgram_connection = dg_client.listen.asynclive.v("1")

        async def on_transcript(self_dg, result, **kwargs):
            try:
                now = time.monotonic()
                if (self.is_processing or self.is_speaking or
                        now < self.ignore_transcripts_until):
                    return
                sentence = result.channel.alternatives[0].transcript
                if not sentence:
                    return
                if not result.is_final:
                    await self.safe_send({
                        "type": "interim", "text": sentence
                    })
                    return

                # Deepgram's is_final marks a segment, not necessarily the
                # end of the person's turn. Buffer it until UtteranceEnd.
                self.pending_transcript_parts.append(sentence)

            except Exception as e:
                logger.error(f"[STT] Error: {e}")

        async def respond_to_pending():
            now = time.monotonic()
            if (self.is_processing or self.is_speaking or
                    now < self.ignore_transcripts_until):
                return

            text = " ".join(self.pending_transcript_parts).strip()
            self.pending_transcript_parts.clear()
            if not text:
                return

            logger.info(f"[STT] User: {text}")
            self.is_processing = True
            try:
                await self.handle_user_message(text)
            finally:
                self.is_processing = False
                self.ignore_transcripts_until = time.monotonic() + 0.6

        async def on_utterance_end(self_dg, utterance_end, **kwargs):
            try:
                await respond_to_pending()
            except Exception as e:
                logger.error(f"[STT] Utterance end error: {e}")

        self.deepgram_connection.on(LiveTranscriptionEvents.Transcript, on_transcript)
        self.deepgram_connection.on(LiveTranscriptionEvents.UtteranceEnd, on_utterance_end)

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
        # Keep sending audio continuously so Deepgram does not close the
        # stream for inactivity. STT results are filtered while the agent is
        # processing or speaking in on_transcript().
        if self.deepgram_connection:
            try:
                await self.deepgram_connection.send(audio_bytes)
            except Exception:
                pass

    # ── OpenAI LLM ───────────────────────────────────────────────────────────

    async def handle_user_message(self, text: str):
        if text == "__START__":
            greeting = (
                f"Hello! I'm {os.getenv('AGENT_NAME', 'Srishti')} from "
                f"{os.getenv('AGENCY_NAME', 'Sunrise Properties')}. "
                "How can I help you today?"
            )
            self.current_language = "English"
            self.transcript.append({"role": "assistant", "content": greeting})
            self.conversation_history.append({"role": "assistant", "content": greeting})
            await self.safe_send({
                "type": "transcript", "role": "assistant", "text": greeting
            })
            await self.speak(greeting)
            return

        detected_language = detect_language(text)
        if detected_language != self.current_language:
            logger.info(
                f"[Language] Switching from {self.current_language} "
                f"to {detected_language}"
            )
        self.current_language = detected_language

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
                instructions=(
                    self.system_prompt
                    + f"\nCURRENT CALLER LANGUAGE: {self.current_language}. "
                    "Reply in that language unless the caller clearly switches."
                ),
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
        model_id = os.getenv("ELEVENLABS_MODEL", "eleven_multilingual_v2")
        try:
            stability = float(os.getenv("ELEVENLABS_STABILITY", "0.5"))
            similarity_boost = float(os.getenv("ELEVENLABS_SIMILARITY_BOOST", "0.75"))
            style = float(os.getenv("ELEVENLABS_STYLE", "0.3"))
        except ValueError:
            logger.error("[ElevenLabs] Invalid voice setting; using defaults")
            stability = 0.5
            similarity_boost = 0.75
            style = 0.3
        use_speaker_boost = os.getenv(
            "ELEVENLABS_USE_SPEAKER_BOOST", "true"
        ).strip().lower() in {"1", "true", "yes", "on"}

        if not api_key:
            logger.error("[ElevenLabs] ELEVENLABS_API_KEY missing; using OpenAI TTS")
            await self._speak_openai(text)
            return

        self.is_speaking = True

        headers = {
            "xi-api-key": api_key,
            "Content-Type": "application/json",
        }
        payload = {
            "text": text,
            "model_id": model_id,
            "voice_settings": {
                "stability": stability,
                "similarity_boost": similarity_boost,
                "style": style,
                "use_speaker_boost": use_speaker_boost,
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
                    if resp.is_error:
                        body = await resp.aread()
                        detail = body.decode("utf-8", errors="replace")
                        logger.error(
                            f"[ElevenLabs] HTTP {resp.status_code}: {detail}"
                        )
                        await self._speak_openai(text)
                        return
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
            await self._speak_openai(text)
        except Exception as e:
            logger.error(f"[TTS] Error: {e}")
            await self._speak_openai(text)
        finally:
            self.is_speaking = False
            self.ignore_transcripts_until = time.monotonic() + 0.6

    async def _speak_openai(self, text: str):
        api_key = os.getenv("OPENAI_API_KEY", "")
        if not api_key:
            logger.error("[OpenAI TTS] OPENAI_API_KEY missing")
            await self.safe_send({"type": "audio_end"})
            return

        self.is_speaking = True
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                async with client.stream(
                    "POST",
                    "https://api.openai.com/v1/audio/speech",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": os.getenv("OPENAI_TTS_MODEL", "tts-1"),
                        "voice": os.getenv("OPENAI_TTS_VOICE", "nova"),
                        "input": text,
                        "response_format": "mp3",
                    },
                ) as resp:
                    if resp.is_error:
                        body = await resp.aread()
                        detail = body.decode("utf-8", errors="replace")
                        logger.error(f"[OpenAI TTS] HTTP {resp.status_code}: {detail}")
                        await self.safe_send({"type": "audio_end"})
                        return

                    async for chunk in resp.aiter_bytes(4096):
                        if chunk and self.is_active:
                            await self.safe_send({
                                "type": "audio",
                                "data": base64.b64encode(chunk).decode()
                            })

            await self.safe_send({"type": "audio_end"})
            logger.info(f"[OpenAI TTS] Done: {text[:50]}")
        except Exception as e:
            logger.error(f"[OpenAI TTS] Error: {e}")
            await self.safe_send({"type": "audio_end"})
        finally:
            self.is_speaking = False
            self.ignore_transcripts_until = time.monotonic() + 0.6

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
