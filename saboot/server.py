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
import hmac
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import parse_qsl
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from google.genai import types

from . import call as calls
from . import audio, insights, isp, knowledge, ledger, memory, ops_client, phone
from .store import store

WEB = Path(__file__).resolve().parent.parent / "web"
DEMO_CODE = os.environ.get("DEMO_CODE", "")
logging.basicConfig(level=logging.DEBUG if os.environ.get("SABOOT_DEBUG") == "1" else logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for noisy in ("websockets", "httpx", "httpcore", "google_genai", "urllib3", "asyncio"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

log = logging.getLogger("saboot.server")
app = FastAPI(title="Saboot")


def _check(code: str | None) -> None:
    if DEMO_CODE and code != DEMO_CODE:
        raise HTTPException(401, "access code required")


@app.on_event("startup")
async def _seed_if_empty() -> None:
    if not store().get("customers", "HY20481733"):
        isp.seed()
    if knowledge.backend() == "agent_search":  # fetch credentials now, not on the first caller's question
        asyncio.get_running_loop().run_in_executor(None, knowledge._token)
    if os.environ.get("GOOGLE_CLOUD_PROJECT") and os.environ.get("SABOOT_WARM_INSIGHTS", "1") == "1":
        asyncio.get_running_loop().run_in_executor(None, lambda: insights.themes(wait=True))  # page opens warm


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/dispatcher")
async def dispatcher() -> FileResponse:
    return FileResponse(WEB / "dispatcher.html")


@app.get("/insights")
async def insights_page() -> FileResponse:
    return FileResponse(WEB / "insights.html")


@app.get("/api/insights")
async def insights_summary(request: Request) -> JSONResponse:
    _check(request.headers.get("x-demo-code") or request.query_params.get("code"))
    return JSONResponse(insights.summary(dict(request.query_params)))


@app.get("/api/insights/themes")
async def insights_themes(request: Request) -> JSONResponse:
    _check(request.headers.get("x-demo-code") or request.query_params.get("code"))
    return JSONResponse(await asyncio.to_thread(insights.themes))


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "live_model": calls.LIVE_MODEL}


@app.get("/api/cases")
async def cases(request: Request) -> JSONResponse:
    _check(request.headers.get("x-demo-code") or request.query_params.get("code"))
    status, area = request.query_params.get("status"), request.query_params.get("area")
    rows = sorted(store().list("cases"), key=lambda c: c.get("opened", ""), reverse=True)
    for r in rows:
        r["live"] = r["id"] in calls.ACTIVE
        cust = (store().get("customers", r["customer_id"]) if r.get("customer_id") else None) or {}
        r["area"], r["customer_name"] = cust.get("area"), cust.get("name")
    if status:
        rows = [r for r in rows if r.get("status") == status]
    if area:
        rows = [r for r in rows if (r.get("area") or "") == area.lower()]
    return JSONResponse(rows[:25])


@app.get("/api/cases/{case_id}")
async def one_case(case_id: str, request: Request) -> JSONResponse:
    _check(request.headers.get("x-demo-code") or request.query_params.get("code"))
    c = store().get("cases", case_id)
    if not c:
        raise HTTPException(404, "no such case")
    return JSONResponse({**c, "id": case_id, "live": case_id in calls.ACTIVE})


# ---------- Network Ops (used by the Network Ops agent and the NOC console) ----------
@app.get("/api/network/health")
async def network_health(request: Request) -> JSONResponse:
    _check(request.headers.get("x-demo-code") or request.query_params.get("code"))
    return JSONResponse(isp.area_health())


@app.post("/api/network/proposals")
async def network_propose(request: Request) -> dict[str, Any]:
    _check(request.headers.get("x-demo-code"))
    b = await request.json()
    if b.get("building_id") not in isp.BUILDINGS:
        raise HTTPException(404, "unknown building")
    return isp.propose_outage(b["building_id"], str(b.get("summary", ""))[:300], str(b.get("source", "network ops agent"))[:80])


@app.post("/api/network/outages")
async def network_declare(request: Request) -> dict[str, Any]:
    """Declaring an outage is a human decision: approved_by names the NOC person who confirmed it."""
    _check(request.headers.get("x-demo-code"))
    b = await request.json()
    if b.get("building_id") not in isp.BUILDINGS:
        raise HTTPException(404, "unknown building")
    if not str(b.get("approved_by", "")).strip():
        raise HTTPException(400, "approved_by (the NOC person who confirmed) is required")
    o = isp.declare_outage(b["building_id"], str(b["approved_by"])[:80], str(b.get("cause", "building splitter fault"))[:200],
                           str(b.get("eta", "within 4 hours"))[:80])
    area = isp.BUILDINGS[b["building_id"]]["area"]
    told = 0
    for live in list(calls.ACTIVE.values()):  # callers in that area who are on the line now hear it straight away
        cust = isp.find_customer(live.customer_id) if live.customer_id else None
        if cust and cust.get("area") == area:
            await live.on_outage(o)
            told += 1
    return {**o, "told_live_callers": told}


@app.post("/api/agents/{agent}/ask")
async def ask_agent(agent: str, request: Request) -> dict[str, Any]:
    """Console chat with the back-office agents over A2A (the same agents Gemini Enterprise talks to)."""
    _check(request.headers.get("x-demo-code"))
    url = {"dispatch": os.environ.get("OPS_DISPATCH_A2A_URL"), "network": os.environ.get("OPS_NETWORK_A2A_URL")}.get(agent)
    if not url:
        raise HTTPException(503, f"the {agent} agent is not configured (set OPS_{agent.upper()}_A2A_URL)")
    text = str((await request.json()).get("text", ""))[:1000]
    try:
        return {"ok": True, "reply": await ops_client.ask(url, text, timeout_s=60)}  # a person is waiting, not a caller
    except Exception as e:
        return {"ok": False, "reply": f"agent unavailable: {type(e).__name__}"}


@app.post("/api/cases/{case_id}/decision")
async def decide(case_id: str, request: Request) -> dict[str, Any]:
    _check(request.headers.get("x-demo-code"))
    body = await request.json()
    approved, note = bool(body.get("approved")), str(body.get("note", ""))[:200]
    if body.get("by"):
        note = f"{note} (decided by {str(body['by'])[:60]})".strip()
    live = calls.ACTIVE.get(case_id)
    if live:
        await live.on_decision(approved, note)
    else:
        ledger.update(case_id, status="dispatched" if approved else "visit_declined", dispatch_decision={"approved": approved, "note": note, "at": isp.now()})
    return {"ok": True, "live": bool(live)}


@app.post("/api/sim/building/{building_id}/fault")
async def sim_building(building_id: str, request: Request) -> dict[str, Any]:
    _check(request.headers.get("x-demo-code"))
    if building_id not in isp.BUILDINGS:
        raise HTTPException(404)
    return await isp.sim_building_fault(building_id)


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
    for c in store().list("cases"):  # earlier takes' calls; the seeded prior case (C-HIST…) stays, calls in progress too
        if not str(c.get("id", "")).startswith("C-HIST") and c.get("id") not in calls.ACTIVE:
            store().delete("cases", c["id"])
    asyncio.get_running_loop().run_in_executor(None, _reset_memory)  # each demo take starts from the same memory
    return {"ok": True}


def _reset_memory() -> None:
    try:
        log.info("memory reset: removed %d learned memories", memory.reset_demo())
    except Exception as e:
        log.warning("memory reset failed: %r", e)


# ---------- phone line (Twilio), off unless TWILIO_AUTH_TOKEN is set ----------
@app.post("/twilio/voice")
async def twilio_voice(request: Request) -> Response:
    if not phone.enabled():
        raise HTTPException(404)
    form = dict(parse_qsl((await request.body()).decode(), keep_blank_values=True))  # Twilio posts url-encoded forms
    base = os.environ.get("SABOOT_PUBLIC_URL") or f"https://{request.headers.get('host', '')}"
    url = base.rstrip("/") + request.url.path + (f"?{request.url.query}" if request.url.query else "")
    if not phone.valid_signature(url, form, request.headers.get("x-twilio-signature", "")):
        raise HTTPException(403, "bad signature")
    return Response(phone.twiml(base.rstrip("/"), form.get("CallSid", ""), form.get("From", "")), media_type="text/xml")


@app.websocket("/twilio/media")
async def twilio_media(ws: WebSocket) -> None:
    sid, token = ws.query_params.get("sid", ""), ws.query_params.get("t", "")
    if not (phone.enabled() and sid and hmac.compare_digest(token, phone.stream_token(sid))):
        await ws.close(code=4403)
        return
    await ws.accept()
    port = (ws.scope.get("server") or ("127.0.0.1", int(os.environ.get("PORT", "8080"))))[1]
    try:
        await phone.bridge(ws, f"ws://127.0.0.1:{port}/ws/call?code={DEMO_CODE}")
    except WebSocketDisconnect:
        pass
    except Exception as e:  # the caller hears silence and Twilio hangs up; leave a trace
        log.warning("phone bridge ended: %r", e)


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
    call.learn = ws.query_params.get("learn", "1") != "0"  # eval and test calls don't teach Memory Bank
    # Caller ID: on a phone line (SIP) the number arrives with the call; the web demo passes ?from=. Digits only.
    caller_number = "".join(ch for ch in ws.query_params.get("from", "") if ch.isdigit())[-10:]
    call.caller_number = caller_number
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
                    if gate:  # barge-in over the agent needs deliberate speech
                        gate.agent_talking = call.playback_end > time.monotonic() or time.monotonic() - call.last_agent_audio_at < 0.3
                    pcm = gate.process(msg["bytes"]) if gate else msg["bytes"]  # turn a talking TV down (audio.py)
                    if gate and gate.is_open:  # the caller's last loud frame (the gate holds open after it)
                        call.caller_voice_at = time.monotonic() - (gate.hold - gate.left) * 0.02
                    end = False
                    if pauser and gate:  # don't stream (and pay for) silence between utterances
                        pcm, end = pauser.step(pcm, gate.is_open)
                    if pcm:
                        await call.session.send_realtime_input(audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000"))
                    if end:
                        await call.session.send_realtime_input(audio_stream_end=True)
                elif msg.get("text"):
                    ev = json.loads(msg["text"])
                    if ev.get("type") == "photo":
                        asyncio.create_task(call.on_photo(base64.b64decode(ev["data"])))
                    elif ev.get("type") == "frame" and call.session and time.monotonic() - last_frame[0] >= 0.9:
                        last_frame[0] = time.monotonic()  # live camera into Gemini Live, at most ~1 fps
                        jpeg = base64.b64decode(ev["data"])
                        if len(jpeg) < 400_000:
                            await call.session.send_realtime_input(video=types.Blob(data=jpeg, mime_type="image/jpeg"))
                            call.frames_seen += 1
                    elif ev.get("type") == "text" and call.session:
                        call.heard_caller()
                        call.caller_voice_at = time.monotonic()
                        call.add_transcript("caller", ev["text"])
                        if call.language_said in ("hindi", "hinglish"):
                            await call.show_language()
                        await call.session.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=ev["text"])]), turn_complete=True)
                    elif ev.get("type") == "end":
                        break
        except WebSocketDisconnect:
            pass
        finally:
            closed.set()

    last_frame = [0.0]
    gate = audio.NearFieldGate() if audio.ENABLED else None
    pauser = audio.StreamPauser() if audio.PAUSE_STREAM else None
    reader = asyncio.create_task(from_browser())
    first = True
    try:
        while not closed.is_set():
            # (re)connect: Live sessions are rotated by the server; resume with the last handle
            async with client.aio.live.connect(model=calls.LIVE_MODEL, config=calls.live_config(call.resume_handle, call.stage, call.waiting_tools(), call.facts())) as session:
                call.session = session
                if first:
                    first = False
                    await session.send_client_content(
                        turns=types.Content(role="user", parts=[types.Part(text=_greeting(caller_number))]), turn_complete=True)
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


def _greeting(caller_number: str) -> str:
    """The first instruction. If the caller's number is a registered mobile, the agent greets them by first name and
    asks them to confirm, so nobody has to read out a ten-character ID in a noisy room (the caller still confirms:
    caller ID alone can be spoofed)."""
    c = isp.find_customer(mobile=caller_number) if len(caller_number) == 10 else None
    if not c:
        return "[call connected] Greet the caller in one short Hindi sentence and ask what the problem is."
    first = c["name"].split()[0]
    return (f"[call connected from {caller_number}, the registered mobile of {first} ({c['locality']})] Greet them in one short "
            f"Hindi sentence by first name and ask them to confirm it's them ('{first} ji bol rahe hain?') and what the problem "
            f"is. When they confirm, call find_customer with mobile {caller_number}. If they say no, ask for their customer ID.")


async def _pump_forever(call: calls.Call) -> None:
    while True:  # receive() yields one model turn at a time
        await calls.pump(call)


app.mount("/static", StaticFiles(directory=WEB), name="static")
