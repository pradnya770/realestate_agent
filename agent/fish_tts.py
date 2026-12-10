"""
Fish Audio TTS wrapper compatible with Pipecat's BaseTTSService.
Fish Audio supports Hindi, Marathi, English natively — single voice handles all three.
"""

import os
import asyncio
from typing import AsyncGenerator
from loguru import logger

from pipecat.services.ai_services import TTSService
from pipecat.frames.frames import (
    AudioRawFrame,
    StartFrame,
    EndFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
)

try:
    import httpx
except ImportError:
    raise ImportError("Install httpx: pip install httpx")


FISH_AUDIO_API_URL = "https://api.fish.audio/v1/tts"


class FishAudioTTSService(TTSService):
    """
    Fish Audio TTS for Pipecat.
    - Streams PCM audio chunks back into the pipeline
    - Single voice handles Hindi, Marathi, English (auto-detected)
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        voice_id: str | None = None,
        sample_rate: int = 16000,
        chunk_size: int = 4096,
        latency: str = "normal",   # "normal" | "balanced"
        **kwargs,
    ):
        super().__init__(**kwargs)
        self._api_key = api_key or os.getenv("FISH_AUDIO_API_KEY", "")
        self._voice_id = voice_id or os.getenv("FISH_AUDIO_VOICE_ID", "")
        self._sample_rate = sample_rate
        self._chunk_size = chunk_size
        self._latency = latency

        if not self._api_key:
            raise ValueError("FISH_AUDIO_API_KEY is required")
        if not self._voice_id:
            raise ValueError("FISH_AUDIO_VOICE_ID is required")

    async def run_tts(self, text: str) -> AsyncGenerator[AudioRawFrame, None]:
        logger.debug(f"[FishAudio TTS] Synthesizing: {text[:60]}...")

        payload = {
            "text": text,
            "reference_id": self._voice_id,
            "format": "pcm",
            "mp3_bitrate": 128,
            "opus_bitrate": -1000,
            "latency": self._latency,
            "normalize": True,
            "streaming": True,
        }

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        yield TTSStartedFrame()

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                async with client.stream(
                    "POST",
                    FISH_AUDIO_API_URL,
                    json=payload,
                    headers=headers,
                ) as response:
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes(self._chunk_size):
                        if chunk:
                            yield AudioRawFrame(
                                audio=chunk,
                                sample_rate=self._sample_rate,
                                num_channels=1,
                            )
        except httpx.HTTPStatusError as e:
            logger.error(f"[FishAudio TTS] HTTP error {e.response.status_code}: {e.response.text}")
            raise
        except Exception as e:
            logger.error(f"[FishAudio TTS] Error: {e}")
            raise

        yield TTSStoppedFrame()
