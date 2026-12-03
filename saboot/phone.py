"""A phone line for Saboot: Twilio Media Streams in front of the same call pipeline the browser uses.

    caller ──PSTN──▶ Twilio ──POST /twilio/voice──▶ TwiML <Connect><Stream>
                      Twilio ◀──WebSocket /twilio/media──▶ this bridge ◀──WebSocket /ws/call──▶ Saboot

The bridge converts 8 kHz μ-law from the phone to the 16 kHz PCM the call expects, and the agent's 24 kHz PCM back to
8 kHz μ-law. The caller's number arrives with the call, so caller ID recognises a registered customer. When the agent
is interrupted, Twilio is told to drop the audio it has queued, so the caller can cut in on a phone too. The noise
gate, prompt cards, tools and ledger are the browser path's, unchanged.

Off unless TWILIO_AUTH_TOKEN is set. Every webhook is checked against Twilio's signature, and the media WebSocket
only accepts a per-call token derived from that secret.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import warnings
from typing import Any
from urllib.parse import quote

with warnings.catch_warnings():  # audioop is deprecated in 3.13; the image runs 3.12
    warnings.simplefilter("ignore", DeprecationWarning)
    import audioop

log = logging.getLogger("saboot.phone")


def secret() -> str:
    return os.environ.get("TWILIO_AUTH_TOKEN", "")


def enabled() -> bool:
    return bool(secret())


# ---------- Twilio request signatures ----------
def signature(url: str, params: dict[str, str], token: str) -> str:
    """Twilio's X-Twilio-Signature: base64(HMAC-SHA1(token, url + each param name and value, sorted by name))."""
    data = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()


def valid_signature(url: str, params: dict[str, str], given: str, token: str | None = None) -> bool:
    token = token if token is not None else secret()
    return bool(token and given) and hmac.compare_digest(signature(url, params, token), given)


def stream_token(call_sid: str) -> str:
    """A per-call token for the media WebSocket, so only the stream Twilio was told about can connect."""
    return hmac.new(secret().encode(), b"media:" + call_sid.encode(), hashlib.sha256).hexdigest()[:32]


def twiml(public_base: str, call_sid: str, caller: str) -> str:
    ws_base = public_base.replace("https://", "wss://").replace("http://", "ws://")
    url = f"{ws_base}/twilio/media?sid={quote(call_sid)}&amp;t={stream_token(call_sid)}"
    digits = "".join(ch for ch in caller if ch.isdigit())[-10:]
    return ('<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
            f'<Stream url="{url}"><Parameter name="from" value="{digits}"/></Stream>'
            "</Connect></Response>")


# ---------- audio ----------
class Codec:
    """8 kHz μ-law (phone) ↔ 16 kHz PCM16 (to the call) and 24 kHz PCM16 (from the agent) → 8 kHz μ-law."""

    def __init__(self) -> None:
        self._up: Any = None
        self._down: Any = None

    def from_phone(self, ulaw: bytes) -> bytes:
        pcm8 = audioop.ulaw2lin(ulaw, 2)
        pcm16, self._up = audioop.ratecv(pcm8, 2, 1, 8000, 16000, self._up)
        return pcm16

    def to_phone(self, pcm24: bytes) -> bytes:
        pcm8, self._down = audioop.ratecv(pcm24, 2, 1, 24000, 8000, self._down)
        return audioop.lin2ulaw(pcm8, 2)


# ---------- the bridge ----------
async def bridge(twilio_ws: Any, call_ws_url: str, connect: Any = None) -> None:
    """Relay one phone call between Twilio's media stream and Saboot's own /ws/call."""
    import websockets

    connect = connect or websockets.connect
    codec = Codec()
    start: dict[str, Any] = {}
    while not start:  # Twilio sends "connected", then "start" with the stream id and our parameters
        msg = json.loads(await twilio_ws.receive_text())
        if msg.get("event") == "start":
            start = msg["start"]
        elif msg.get("event") == "stop":
            return
    sid = start["streamSid"]
    caller = "".join(ch for ch in (start.get("customParameters") or {}).get("from", "") if ch.isdigit())[-10:]
    url = call_ws_url + (("&" if "?" in call_ws_url else "?") + f"from={caller}" if caller else "")
    log.info("phone call %s from %s", start.get("callSid"), caller[-4:].rjust(10, "•") if caller else "unknown")

    async with connect(url, max_size=None) as call:
        async def phone_to_call() -> None:
            while True:
                msg = json.loads(await twilio_ws.receive_text())
                ev = msg.get("event")
                if ev == "media" and msg.get("media", {}).get("track", "inbound") == "inbound":
                    await call.send(codec.from_phone(base64.b64decode(msg["media"]["payload"])))
                elif ev == "stop":
                    await call.send(json.dumps({"type": "end"}))
                    return

        async def call_to_phone() -> None:
            async for m in call:
                if isinstance(m, bytes):
                    payload = base64.b64encode(codec.to_phone(m)).decode()
                    await twilio_ws.send_text(json.dumps({"event": "media", "streamSid": sid, "media": {"payload": payload}}))
                else:
                    ev = json.loads(m)
                    if ev.get("type") == "interrupted":  # the caller cut in: drop what Twilio still has queued
                        await twilio_ws.send_text(json.dumps({"event": "clear", "streamSid": sid}))

        tasks = [asyncio.create_task(phone_to_call()), asyncio.create_task(call_to_phone())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
