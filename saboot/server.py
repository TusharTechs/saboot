"""Saboot web service (Cloud Run): the caller app, the dispatcher console and the API.

  GET  /                         caller app            GET  /dispatcher   dispatcher console
  WS   /ws/call?code=…           live call: binary PCM16 16 kHz in, binary PCM16 24 kHz out, JSON events both ways
  GET  /api/cases                recent cases with their evidence ledgers
  POST /api/cases/{id}/decision  dispatcher approves or declines a field visit
  POST /api/sim/{customer}/{unplug|replug|pay}   demo network and billing events (mock OLT, UPI payment)
  POST /api/reset                re-seed the demo customers
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from google.genai import types

from . import call as calls
from . import isp, ledger
from .store import store

WEB = Path(__file__).resolve().parent.parent / "web"
DEMO_CODE = os.environ.get("DEMO_CODE", "")
logging.basicConfig(level=logging.DEBUG if os.environ.get("SABOOT_DEBUG") == "1" else logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for noisy in ("websockets", "httpx", "httpcore", "google_genai", "urllib3", "asyncio"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

app = FastAPI(title="Saboot")


def _check(code: str | None) -> None:
    if DEMO_CODE and code != DEMO_CODE:
        raise HTTPException(401, "access code required")


@app.on_event("startup")
async def _seed_if_empty() -> None:
    if not store().get("customers", "HY20481733"):
        isp.seed()


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/dispatcher")
async def dispatcher() -> FileResponse:
    return FileResponse(WEB / "dispatcher.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "live_model": calls.LIVE_MODEL}


@app.get("/api/cases")
async def cases(request: Request) -> JSONResponse:
    _check(request.headers.get("x-demo-code") or request.query_params.get("code"))
    rows = sorted(store().list("cases"), key=lambda c: c.get("opened", ""), reverse=True)[:25]
    for r in rows:
        r["live"] = r["id"] in calls.ACTIVE
    return JSONResponse(rows)


@app.post("/api/cases/{case_id}/decision")
async def decide(case_id: str, request: Request) -> dict[str, Any]:
    _check(request.headers.get("x-demo-code"))
    body = await request.json()
    approved, note = bool(body.get("approved")), str(body.get("note", ""))[:200]
    live = calls.ACTIVE.get(case_id)
    if live:
        await live.on_decision(approved, note)
    else:
        ledger.update(case_id, status="dispatched" if approved else "visit_declined", dispatch_decision={"approved": approved, "note": note, "at": isp.now()})
    return {"ok": True, "live": bool(live)}


@app.post("/api/sim/{customer_id}/{event}")
async def sim(customer_id: str, event: str, request: Request) -> dict[str, Any]:
    _check(request.headers.get("x-demo-code"))
    if event == "unplug":
        return await isp.sim_unplug(customer_id)
    if event == "replug":
        return await isp.sim_replug(customer_id)
    if event == "pay":  # the caller pays in their UPI app mid-call
        return isp.sim_payment(customer_id)
    raise HTTPException(404)


@app.post("/api/reset")
async def reset(request: Request) -> dict[str, Any]:
    _check(request.headers.get("x-demo-code"))
    isp.seed()
    return {"ok": True}


@app.websocket("/ws/call")
async def ws_call(ws: WebSocket) -> None:
    await ws.accept()
    if DEMO_CODE and ws.query_params.get("code") != DEMO_CODE:
        await ws.send_json({"type": "error", "text": "access code required"})
        await ws.close(code=4401)
        return
    lock = asyncio.Lock()

    async def send(event: dict[str, Any]) -> None:
        async with lock:
            await ws.send_text(json.dumps(event, ensure_ascii=False, default=str))

    async def send_audio(pcm: bytes) -> None:
        async with lock:
            await ws.send_bytes(pcm)

    call = calls.Call(send, send_audio)
    await send({"type": "case", "case_id": call.case_id, "model": calls.LIVE_MODEL})
    client = calls.live_client()
    closed = asyncio.Event()

    async def from_browser() -> None:
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None and call.session:
                    await call.session.send_realtime_input(audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
                elif msg.get("text"):
                    ev = json.loads(msg["text"])
                    if ev.get("type") == "photo":
                        asyncio.create_task(call.on_photo(base64.b64decode(ev["data"])))
                    elif ev.get("type") == "text" and call.session:
                        call.heard_caller()
                        await call.session.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=ev["text"])]), turn_complete=True)
                    elif ev.get("type") == "end":
                        break
        except WebSocketDisconnect:
            pass
        finally:
            closed.set()

    reader = asyncio.create_task(from_browser())
    first = True
    try:
        while not closed.is_set():
            # (re)connect: Live sessions are rotated by the server; resume with the last handle
            async with client.aio.live.connect(model=calls.LIVE_MODEL, config=calls.live_config(call.resume_handle)) as session:
                call.session = session
                if first:
                    first = False
                    await session.send_client_content(
                        turns=types.Content(role="user", parts=[types.Part(text="[call connected] Greet the caller in one short Hindi sentence and ask what the problem is.")]),
                        turn_complete=True,
                    )
                pump = asyncio.create_task(_pump_forever(call))
                waiter = asyncio.create_task(closed.wait())
                done, _ = await asyncio.wait({pump, waiter}, return_when=asyncio.FIRST_COMPLETED)
                for t in (pump, waiter):
                    if not t.done():
                        t.cancel()
                if pump in done and pump.exception() and not closed.is_set():
                    await send({"type": "notice", "text": f"reconnecting: {type(pump.exception()).__name__}"})
                    if not call.resume_handle:
                        break
    except Exception as e:  # surface the failure to the app instead of dropping silently
        try:
            await send({"type": "error", "text": f"{type(e).__name__}: {str(e)[:200]}"})
        except Exception:
            pass
    finally:
        call.close()
        reader.cancel()
        try:
            await ws.close()
        except Exception:
            pass


async def _pump_forever(call: calls.Call) -> None:
    while True:  # receive() yields one model turn at a time
        await calls.pump(call)


app.mount("/static", StaticFiles(directory=WEB), name="static")
