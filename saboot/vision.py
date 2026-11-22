"""Read a fibre router's status lights from one photo with Gemini (structured output).

Steady states only (on / off / red); a single photo can't time blinking reliably,
so "blinking" is reported only when the photo itself makes it clear, and low
confidence is surfaced instead of guessed.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any

from google import genai
from google.genai import types

VISION_MODEL = os.environ.get("VISION_MODEL", "gemini-3.8-flash")

PROMPT = """You are looking at a photo of a home fibre router (ONT) taken by a customer on a support call.
Read its status lights. Typical labels: POWER / PWR, PON, LOS, INTERNET / NET / WAN, LAN, Wi-Fi.
Meanings: PON green = registered on the fibre network. LOS red = no optical signal (cable loose, bent or cut).
LOS off = fine. INTERNET green = online.
Report only what you can actually see. If a light is not visible or unreadable, use "unknown".
Set confidence (0 to 1) for the whole reading; lower it for glare, blur, distance or a cropped panel."""

SCHEMA = types.Schema(
    type="OBJECT",
    properties={
        "power": types.Schema(type="STRING", enum=["on", "off", "unknown"]),
        "pon": types.Schema(type="STRING", enum=["on", "off", "blinking", "unknown"]),
        "los": types.Schema(type="STRING", enum=["off", "red", "red_blinking", "unknown"]),
        "internet": types.Schema(type="STRING", enum=["on", "off", "unknown"]),
        "confidence": types.Schema(type="NUMBER"),
        "notes": types.Schema(type="STRING"),
    },
    required=["power", "pon", "los", "internet", "confidence"],
)

_client: genai.Client | None = None


def client() -> genai.Client:
    global _client
    if _client is None:
        _client = genai.Client(
            vertexai=True,
            project=os.environ.get("GOOGLE_CLOUD_PROJECT"),
            location=os.environ.get("VISION_LOCATION", "global"),  # newer Flash models are served on the global endpoint
        )
    return _client


FAST_MODEL = os.environ.get("VISION_FAST_MODEL", "gemini-3.5-flash-lite")
STRONG_TIMEOUT_S = float(os.environ.get("VISION_STRONG_TIMEOUT_S", "6"))
TOTAL_TIMEOUT_S = float(os.environ.get("VISION_TOTAL_TIMEOUT_S", "8"))
LIGHTS = ("power", "pon", "los", "internet")


async def _read(model: str, jpeg: bytes, thinking: str | None) -> dict[str, Any]:
    resp = await client().aio.models.generate_content(
        model=model,
        contents=[types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"), PROMPT],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=SCHEMA,
            temperature=0,
            thinking_config=types.ThinkingConfig(thinking_level=thinking) if thinking else None,
        ),
    )
    reading = dict(resp.parsed) if isinstance(resp.parsed, dict) else {}
    reading["confidence"] = float(reading.get("confidence") or 0)
    return reading


async def read_router(jpeg: bytes) -> dict[str, Any]:
    """Two readers at once: a fast one and a stronger one with a time limit.

    The stronger reading wins when it arrives in time. If it doesn't, the fast
    reading is used but its confidence is capped, because a fast model can be
    confidently wrong (e.g. a powered-off router in glare read as all lights on).
    """
    fast = asyncio.create_task(_read(FAST_MODEL, jpeg, None))
    strong = asyncio.create_task(_read(VISION_MODEL, jpeg, "LOW"))
    try:
        reading = await asyncio.wait_for(asyncio.shield(strong), STRONG_TIMEOUT_S)
        reading["source"] = VISION_MODEL
        try:
            f = await asyncio.wait_for(fast, 1.0)
            reading["readers_agree"] = all(f.get(k) == reading.get(k) for k in LIGHTS)
        except Exception:
            pass
        return reading
    except Exception:
        strong.cancel()
    try:
        reading = await asyncio.wait_for(fast, max(1.0, TOTAL_TIMEOUT_S - STRONG_TIMEOUT_S))
    except Exception:
        fast.cancel()
        return {"power": "unknown", "pon": "unknown", "los": "unknown", "internet": "unknown", "confidence": 0.0,
                "source": "none", "notes": "couldn't read the photo in time; ask the caller which lights are on"}
    # below the 0.6 the rules trust, so a quick-only reading never creates a conflict on its own
    reading["confidence"] = min(reading["confidence"], 0.55)
    reading["source"] = FAST_MODEL
    reading["notes"] = (reading.get("notes") or "") + " (quick reading; confirm with the caller)"
    return reading


def summarize(r: dict[str, Any]) -> str:
    return f"PON {r.get('pon')}, LOS {r.get('los')}, Internet {r.get('internet')}, power {r.get('power')} (confidence {r.get('confidence', 0):.2f})"
