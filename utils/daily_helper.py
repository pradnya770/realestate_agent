"""
Daily.co room and token management.
Creates ephemeral rooms per call — auto-expires after 10 minutes.
"""

import os
import httpx
from loguru import logger


DAILY_API_URL = os.getenv("DAILY_API_URL", "https://api.daily.co/v1")
DAILY_API_KEY = os.getenv("DAILY_API_KEY", "")


async def create_room(call_sid: str) -> dict:
    """Create a Daily room for a single call. Returns {url, name}."""
    headers = {
        "Authorization": f"Bearer {DAILY_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "name": f"realestate-{call_sid[:12]}",
        "properties": {
            "exp": int(__import__("time").time()) + 600,   # 10 min TTL
            "max_participants": 2,
            "enable_prejoin_ui": False,
            "enable_chat": False,
            "start_audio_off": False,
            "start_video_off": True,   # Audio-only call
        },
    }

    async with httpx.AsyncClient() as client:
        resp = await client.post(f"{DAILY_API_URL}/rooms", json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        logger.info(f"[Daily] Room created: {data['url']}")
        return {"url": data["url"], "name": data["name"]}


async def create_token(room_name: str, is_owner: bool = True) -> str:
    """Create a meeting token for the bot (owner) or caller (guest)."""
    headers = {
        "Authorization": f"Bearer {DAILY_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "properties": {
            "room_name": room_name,
            "is_owner": is_owner,
            "exp": int(__import__("time").time()) + 600,
        }
    }

    async with httpx.AsyncClient() as client:
        resp = await client.post(f"{DAILY_API_URL}/meeting-tokens", json=payload, headers=headers)
        resp.raise_for_status()
        token = resp.json()["token"]
        logger.info(f"[Daily] Token created for room {room_name}")
        return token


async def delete_room(room_name: str) -> None:
    """Clean up room after call ends."""
    headers = {"Authorization": f"Bearer {DAILY_API_KEY}"}
    async with httpx.AsyncClient() as client:
        await client.delete(f"{DAILY_API_URL}/rooms/{room_name}", headers=headers)
        logger.info(f"[Daily] Room {room_name} deleted")
