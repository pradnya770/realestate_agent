"""
Simple in-memory + JSON lead store.
In production, swap json file write for Supabase/PostgreSQL insert.
"""

import json
import os
import asyncio
from datetime import datetime
from pathlib import Path
from loguru import logger
from pydantic import BaseModel
from typing import Optional

LEADS_FILE = Path("leads.json")


class Lead(BaseModel):
    call_sid: str
    timestamp: str = ""
    name: Optional[str] = None
    phone: Optional[str] = None
    language_detected: Optional[str] = None  # hi / mr / en
    interest: Optional[str] = None           # buy / rent
    property_type: Optional[str] = None      # flat / plot / bungalow / commercial
    budget: Optional[str] = None
    bhk: Optional[str] = None
    location_pref: Optional[str] = None
    timeline: Optional[str] = None           # urgent / 3mo / 6mo / exploring
    appointment_date: Optional[str] = None
    appointment_time: Optional[str] = None
    score: Optional[str] = None              # HOT / WARM / COLD
    conversation_summary: Optional[str] = None

    def model_post_init(self, __context):
        if not self.timestamp:
            self.timestamp = datetime.now().isoformat()


async def save_lead(lead: Lead) -> None:
    """Append lead to leads.json (and optionally Supabase)."""
    leads = []
    if LEADS_FILE.exists():
        try:
            leads = json.loads(LEADS_FILE.read_text(encoding="utf-8"))
        except Exception:
            leads = []

    leads.append(lead.model_dump())
    LEADS_FILE.write_text(
        json.dumps(leads, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info(f"[LeadStore] Saved lead for call {lead.call_sid}")

    # ── Supabase integration (uncomment when ready) ──────────────
    # from supabase import create_client
    # sb = create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_KEY"))
    # sb.table("voice_leads").insert(lead.model_dump()).execute()


async def extract_lead_from_transcript(
    call_sid: str,
    transcript: list[dict],
    phone: str | None = None,
) -> Lead:
    """
    Use OpenAI to extract structured lead data from the conversation transcript.
    Called at end of each call.
    """
    from openai import AsyncOpenAI

    api_key = os.getenv("OPENAI_API_KEY", "")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY missing")
    client = AsyncOpenAI(api_key=api_key)
    convo_text = "\n".join(
        f"{m['role'].upper()}: {m['content']}" for m in transcript
    )

    extraction_prompt = f"""
Extract structured real estate lead data from this call transcript.
Return ONLY valid JSON, no markdown, no explanation.

Transcript:
{convo_text}

Return this exact JSON structure (use null for missing fields):
{{
  "name": "caller name or null",
  "language_detected": "hi or mr or en",
  "interest": "buy or rent or null",
  "property_type": "flat or plot or bungalow or commercial or null",
  "budget": "budget range as string or null",
  "bhk": "1BHK or 2BHK or 3BHK or null",
  "location_pref": "area name or null",
  "timeline": "urgent or 3mo or 6mo or exploring or null",
  "appointment_date": "date string or null",
  "appointment_time": "time string or null",
  "score": "HOT or WARM or COLD",
  "conversation_summary": "2 sentence summary"
}}
"""

    response = await client.responses.create(
        model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        input=extraction_prompt,
        max_output_tokens=500,
    )

    raw = response.output_text.strip()
    # Strip markdown fences if present
    raw = raw.replace("```json", "").replace("```", "").strip()

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning(f"[LeadStore] Could not parse extraction JSON: {raw}")
        data = {}

    lead = Lead(
        call_sid=call_sid,
        phone=phone,
        **{k: v for k, v in data.items() if v is not None},
    )
    return lead
