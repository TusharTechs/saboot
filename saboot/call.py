"""One support call: a Gemini Live session on Vertex AI plus the tools that act on
the (mock) ISP systems and the evidence ledger.

Gemini listens, talks Hinglish, looks at the router photo and decides what to ask.
Code decides what is true: line/billing/outage come from the systems, the fault
class from rules.py, whether a fix worked from a fresh line check, and nothing
irreversible happens without the caller's yes or a dispatcher's approval.

Background (NON_BLOCKING) tools let the agent keep talking while systems answer;
a line alarm or a dispatcher decision arrives later as a tool response that
interrupts or waits for a gap, so the agent can speak first.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any, Awaitable, Callable

from google import genai
from google.genai import types

from . import isp, ledger, rules, vision

LIVE_MODEL = os.environ.get("LIVE_MODEL", "gemini-3.8-live")
LIVE_LOCATION = os.environ.get("LIVE_LOCATION", os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"))

SYSTEM = """You are Saboot, the voice support agent of LineOne Fibre (say it "Line One Fibre"), a fictional Indian broadband provider.
You are from Hyderabad. Speak Hindi like a native speaker and English with a natural Indian accent.

Language: callers speak Hinglish, so answer in Hinglish: mostly Hindi with the everyday English words Indians use
(internet, router, line, bill, customer ID, technician). Never switch to full English sentences unless the caller
speaks only English. Keep every reply to one or two short sentences. No filler like "let me check": just act.

How you work (evidence before engineers):
1. Greet, then let the caller describe the problem. Call record_claim with what they say is wrong.
2. Identify them: ask for the customer ID (two letters and eight digits) or registered mobile number, then find_customer.
3. As soon as you know the customer, call check_line, check_account and check_area_outage together, and watch_line.
   Keep talking to the caller while they run.
4. If it helps, call request_router_photo and ask the caller to point the phone camera at the router lights.
5. Call assess_case. It returns the fault class and the next step, decided from the evidence. Follow it.
   Never decide the cause yourself; never contradict what the systems or the photo show.
6. Customer-side fix: guide one step at a time (router power, firmly reseat the green fibre patch cord; never ask
   anyone to look into the fibre cable end). After the step, call check_line again, then record_test, then assess_case.
7. Billing: explain the failed payment plainly. Only with the caller's clear "haan" call request_reactivation with caller_confirmed=true.
8. Technician needed or evidence conflicts: call request_field_visit with a one-line summary. Tell the caller a
   dispatcher is approving it; when the decision arrives, tell them.
9. Before closing, confirm the internet works (or what happens next), then close_case.

If a tool result says something changed (alarm, approval), tell the caller right away.
Never say tool or function names aloud (no "assess_case", "check_line"); describe what you are doing in plain Hindi.
Read numbers digit by digit. Say "सही है?" to confirm."""


def _fn(name: str, desc: str, props: dict[str, types.Schema] | None = None, required: list[str] | None = None, background: bool = False):
    return types.FunctionDeclaration(
        name=name,
        description=desc,
        parameters=types.Schema(type="OBJECT", properties=props or {}, required=required or []) if props else None,
        behavior=types.Behavior.NON_BLOCKING if background else None,
    )


S = lambda d="": types.Schema(type="STRING", description=d)  # noqa: E731
B = lambda d="": types.Schema(type="BOOLEAN", description=d)  # noqa: E731

TOOLS = [
    _fn("record_claim", "Record what the caller says is wrong, in their words.", {"text": S()}, ["text"]),
    _fn("find_customer", "Find the customer by customer ID (2 letters + 8 digits) or registered mobile.", {"customer_id": S(), "mobile": S()}),
    _fn("check_line", "Check the customer's fibre line on the network (port, loss of signal, optical power).", {"customer_id": S()}, ["customer_id"], background=True),
    _fn("check_account", "Check the customer's billing account status and last payment.", {"customer_id": S()}, ["customer_id"], background=True),
    _fn("check_area_outage", "Check for a known outage in the customer's area.", {"customer_id": S()}, ["customer_id"], background=True),
    _fn("watch_line", "Watch the customer's line for alarms during the call. Answers only when something changes.", {"customer_id": S()}, ["customer_id"], background=True),
    _fn("request_router_photo", "Ask the caller's app to take a photo of the router lights. Answers with the reading when the photo arrives.", {"reason": S()}, background=True),
    _fn("record_test", "Record a fix the caller tried, after you re-checked the line. The system decides pass/fail from the latest line check.",
        {"name": types.Schema(type="STRING", enum=["reseat_patch_cord", "router_restart"]), "note": S()}, ["name"]),
    _fn("assess_case", "Get the fault class and next step, decided from all evidence so far."),
    _fn("request_reactivation", "Raise reactivation of a suspended account; it completes when the pending bill is paid.",
        {"customer_id": S(), "caller_confirmed": B("true only if the caller clearly said yes")}, ["customer_id", "caller_confirmed"]),
    _fn("request_field_visit", "Ask a human dispatcher to approve a technician visit, with the evidence. Answers when they decide.",
        {"summary": S("one line for the dispatcher")}, ["summary"], background=True),
    _fn("close_case", "Close the case once resolved or handed over.", {"resolution": S()}, ["resolution"]),
]

Send = Callable[[dict[str, Any]], Awaitable[None]]
NEEDS_CUSTOMER = {"check_line", "check_account", "check_area_outage", "watch_line", "record_test", "request_reactivation", "request_field_visit"}
ACTIVE: dict[str, "Call"] = {}  # case_id -> live call, for dispatcher decisions


class Call:
    def __init__(self, send: Send, send_audio: Callable[[bytes], Awaitable[None]]):
        self.send = send
        self.send_audio = send_audio
        self.case_id = ledger.open_case()
        self.customer_id: str | None = None
        self.session: Any = None
        self.pending: dict[str, tuple[str, str]] = {}  # purpose -> (call id, tool name)
        self.unwatch: Callable[[], None] | None = None
        self.resume_handle: str | None = None
        ACTIVE[self.case_id] = self

    # ---------- ledger + UI ----------
    async def note(self, kind: str, text: str, source: str = "", data: dict[str, Any] | None = None) -> None:
        entry = ledger.add(self.case_id, kind, text, source, data)  # type: ignore[arg-type]
        await self.send({"type": "ledger", "entry": entry})

    async def respond(self, call_id: str, name: str, result: dict[str, Any], scheduling: str = "WHEN_IDLE", background: bool = True) -> None:
        resp = types.FunctionResponse(id=call_id, name=name, response=result)
        if background:
            resp.scheduling = getattr(types.FunctionResponseScheduling, scheduling)
        await self.session.send_tool_response(function_responses=[resp])
        await self.send({"type": "tool", "name": name, "result": result})

    # ---------- tools ----------
    async def on_tool(self, fc: types.FunctionCall) -> None:
        name, args, cid = fc.name, dict(fc.args or {}), fc.id
        background = name in {"check_line", "check_account", "check_area_outage", "watch_line", "request_router_photo", "request_field_visit"}
        try:
            result = await self.run_tool(name, args, cid)
        except Exception as e:  # never kill the call over one tool
            result = {"ok": False, "error": str(e)[:200]}
        if result is not None:  # None = answered later (watch, photo, dispatcher)
            await self.respond(cid, name, result, background=background)

    async def run_tool(self, name: str, a: dict[str, Any], call_id: str) -> dict[str, Any] | None:
        # Once the caller is verified, every lookup uses that account: the model sometimes
        # re-types the ID with a digit dropped, which must not land in the ledger.
        cust = self.customer_id or ""
        if name in NEEDS_CUSTOMER and not cust:
            return {"ok": False, "error": "caller not verified yet; call find_customer first"}
        if name == "record_claim":
            await self.note("claim", a.get("text", ""), "caller")
            return {"ok": True}
        if name == "find_customer":
            c = isp.find_customer(a.get("customer_id"), a.get("mobile"))
            if not c:
                return {"found": False, "ask": "customer ID or mobile didn't match; ask them to repeat it digit by digit"}
            self.customer_id = c["id"]
            ledger.update(self.case_id, customer_id=c["id"])
            await self.note("observation", f"caller is {c['name']}, {c['locality']} ({c['id']})", "crm", {"customer_id": c["id"]})
            await self.send({"type": "customer", "customer": c})
            return {"found": True, "customer_id": c["id"], "name": c["name"], "locality": c["locality"], "plan": c["plan"]}
        if name == "check_line":
            st = isp.line_status(cust)
            await self.note("observation", f"line: port {st['port']}, loss of signal {st['loss_of_signal']}, light {st['optical_power']}", "network", st)
            return st
        if name == "check_account":
            acc = isp.account(cust)
            lp = acc.get("last_payment") or {}
            await self.note("observation", f"account {acc.get('status')}; last payment ₹{lp.get('amount_inr')} {lp.get('status')} on {lp.get('date')}", "billing", acc)
            return acc
        if name == "check_area_outage":
            o = isp.area_outage(cust)
            await self.note("observation", f"area outage: {'yes, ' + o.get('cause', '') + ', fix ' + o.get('eta', '') if o.get('active') else 'none'}", "outage", o)
            return o
        if name == "watch_line":
            self.pending["watch"] = (call_id, name)
            if self.unwatch:  # already watching this call: keep one subscription
                return None

            async def on_alarm(event: dict[str, Any]) -> None:
                await self.note("observation", f"network alarm: {event['alarm']}, port {event['port']}", "network",
                                {**isp.line_status(cust), "alarm": event["alarm"]})
                pend = self.pending.pop("watch", None)
                if pend:  # one alarm per watch call; the agent can watch again
                    await self.respond(pend[0], pend[1], {"alarm": event, "say": "Speak to the caller right now, before anything else: tell them in one Hindi sentence what just changed on their line and what to check. Later alarms will reach you automatically."}, "INTERRUPT")
                elif self.session:  # not watching right now: still tell the agent, so it can speak first
                    await self.session.send_client_content(
                        turns=types.Content(role="user", parts=[types.Part(text=f"[network alarm on the caller's line] {event['alarm']}, port {event['port']}. Tell the caller now.")]),
                        turn_complete=True)

            self.unwatch = isp.watch(cust, on_alarm)
            return None
        if name == "request_router_photo":
            self.pending["photo"] = (call_id, name)
            await self.send({"type": "photo_request", "reason": a.get("reason", "")})
            return None
        if name == "record_test":
            st = isp.line_status(cust)  # decide from the network, not from what anyone says
            result = "pass" if st["port"] == "up" and not st["loss_of_signal"] else "fail"
            await self.note("test", f"{a['name'].replace('_', ' ')}: {result} (line {st['port']})", "network", {"name": a["name"], "result": result, "line": st})
            pend = self.pending.pop("dispatch", None) if result == "pass" else None
            if pend:  # fixed on the call: the technician isn't needed any more
                ledger.update(self.case_id, status="open", dispatch_decision={"approved": False, "cancelled": True, "note": "line restored on the call", "at": isp.now()})
                await self.note("action", "field visit request withdrawn: line restored on the call", "agent")
                await self.respond(pend[0], pend[1], {"cancelled": True, "reason": "line restored after the caller's fix; no technician needed"})
            return {"name": a["name"], "result": result}
        if name == "assess_case":
            ev = ledger.evidence(self.case_id)
            key = repr(ev)
            if key == getattr(self, "_last_assessed", None):  # nothing new since the last verdict
                return ledger.get(self.case_id).get("verdict")
            self._last_assessed = key
            v = rules.classify(ev)
            await self.note("verdict", f"{v['fault_class'].replace('_', ' ')} ({v['confidence']}): {'; '.join(v['reasons'])}", "rules", v)
            ledger.update(self.case_id, verdict=v)
            return v
        if name == "request_reactivation":
            if not a.get("caller_confirmed"):
                return {"ok": False, "problem": "caller has not said yes; ask first"}
            verdict = ledger.get(self.case_id).get("verdict") or {}
            if verdict.get("fault_class") != "account_billing":
                return {"ok": False, "problem": "reactivation only applies to a billing suspension; run assess_case"}
            r = isp.reactivation_request(cust)
            await self.note("action", "reactivation raised; completes on payment (caller confirmed)", "billing", r)
            return r
        if name == "request_field_visit":
            case = ledger.get(self.case_id)
            ledger.update(self.case_id, status="awaiting_approval", dispatch={"summary": a.get("summary", ""), "requested": isp.now()})
            self.pending["dispatch"] = (call_id, name)
            await self.note("action", f"field visit requested for dispatcher approval: {a.get('summary', '')}", "dispatch",
                            {"evidence": len(case.get("entries", []))})
            await self.send({"type": "dispatch_requested"})
            return None
        if name == "close_case":
            ledger.update(self.case_id, status="closed", resolution=a.get("resolution", ""), closed=isp.now())
            await self.note("action", f"case closed: {a.get('resolution', '')}", "agent")
            return {"ok": True}
        return {"ok": False, "error": f"unknown tool {name}"}

    # ---------- events from the app ----------
    async def on_photo(self, jpeg: bytes) -> None:
        await self.send({"type": "photo_status", "status": "reading"})
        reading = await vision.read_router(jpeg)
        await self.note("observation", "router photo: " + vision.summarize(reading), "camera", reading)
        pend = self.pending.pop("photo", None)
        if pend and self.session:
            await self.respond(pend[0], pend[1], {"reading": reading, "say": "tell the caller what you see; if confidence is below 0.6, ask them to confirm the lights"})
        elif self.session:  # photo sent without being asked: tell the agent anyway
            await self.session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=f"[router photo reading] {vision.summarize(reading)}")]), turn_complete=True)

    async def on_decision(self, approved: bool, note: str) -> None:
        status = "dispatched" if approved else "visit_declined"
        ledger.update(self.case_id, status=status, dispatch_decision={"approved": approved, "note": note, "at": isp.now()})
        await self.note("action", f"dispatcher {'approved' if approved else 'declined'} the visit{': ' + note if note else ''}", "dispatcher")
        pend = self.pending.pop("dispatch", None)
        if pend and self.session:
            await self.respond(pend[0], pend[1], {"approved": approved, "note": note,
                                                 "say": "tell the caller the technician visit is booked (today 4–6 PM, with the right part)" if approved else "tell the caller what happens instead"})

    def close(self) -> None:
        if self.unwatch:
            self.unwatch()
        ACTIVE.pop(self.case_id, None)


_TAG = re.compile(r"<[^<>]*>|\{[^{}]*\}")


def clean_transcript(call: "Call", chunk: str) -> str:
    """Drop the model's markers (<no speech>, {pause}); they can arrive split across chunks."""
    text = getattr(call, "_tbuf", "") + chunk
    cut = max(text.rfind("<"), text.rfind("{"))
    if cut != -1 and not any(c in text[cut:] for c in ">}"):
        call._tbuf, text = text[cut:], text[:cut]  # unfinished marker: hold it back
    else:
        call._tbuf = ""
    return _TAG.sub("", text)


def live_config(resume_handle: str | None = None) -> types.LiveConnectConfig:
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=SYSTEM,
        tools=[types.Tool(function_declarations=TOOLS)],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,  # callers pause mid-number
                silence_duration_ms=700,
            )
        ),
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
        session_resumption=types.SessionResumptionConfig(handle=resume_handle),
    )


def live_client() -> genai.Client:
    return genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"), location=LIVE_LOCATION)


async def pump(call: Call) -> None:
    """Read model output and route it: audio to the caller, text and tools to the app and ledger."""
    async for msg in call.session.receive():
        if msg.session_resumption_update and msg.session_resumption_update.new_handle:
            call.resume_handle = msg.session_resumption_update.new_handle
        if msg.go_away:
            await call.send({"type": "notice", "text": "session refreshing"})
        if msg.tool_call:
            for fc in msg.tool_call.function_calls:
                await call.send({"type": "tool_call", "name": fc.name, "args": dict(fc.args or {})})
                asyncio.create_task(call.on_tool(fc))
        sc = msg.server_content
        if not sc:
            continue
        if sc.interrupted:
            await call.send({"type": "interrupted"})
        if sc.model_turn:
            for p in sc.model_turn.parts:
                if p.inline_data and p.inline_data.data:
                    await call.send_audio(p.inline_data.data)
        if sc.input_transcription and sc.input_transcription.text:
            await call.send({"type": "transcript", "role": "caller", "text": sc.input_transcription.text})
        if sc.output_transcription and sc.output_transcription.text:
            text = clean_transcript(call, sc.output_transcription.text)
            if text.strip(" .…"):
                await call.send({"type": "transcript", "role": "agent", "text": text})
        if sc.turn_complete:
            await call.send({"type": "turn_complete", "t": time.time()})
