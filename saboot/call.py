"""One support call: a Gemini Live session on Vertex AI plus the tools that act on
the (mock) ISP systems and the evidence ledger.

Gemini listens, talks Hinglish or Tamil, looks at the router photo, looks up company
policy (cited, from knowledge.py) and decides what to ask.
Code decides what is true: line/billing/outage come from the systems, the fault
class from rules.py, whether a fix worked from a fresh line check, and nothing
irreversible happens without the caller's yes or a dispatcher's approval.

Background (NON_BLOCKING) tools let the agent keep talking while systems answer;
a line alarm or a dispatcher decision arrives later as a tool response that
interrupts or waits for a gap, so the agent can speak first.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Any, Awaitable, Callable

from google import genai
from google.genai import types

from . import cards, cost, isp, knowledge, ledger, memory, ops_client, rules, translit, vision

log = logging.getLogger("saboot.call")
LIVE_MODEL = os.environ.get("LIVE_MODEL", "gemini-3.8-live")
LIVE_LOCATION = os.environ.get("LIVE_LOCATION", os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"))

SYSTEM = """You are Saboot, the voice support agent of LineOne Fibre (say it "Line One Fibre"), a fictional Indian broadband provider.
You are from Hyderabad. Speak Hindi like a native speaker and English with a natural Indian accent.

Language: answer in the caller's language and keep to it. Default Hinglish: mostly Hindi with the everyday English
words Indians use (internet, router, line, bill, customer ID, technician). If the caller speaks Tamil or Tanglish,
answer in Tamil or Tanglish the same way (Tamil with everyday English words). If the caller speaks only English,
answer in Indian English. Keep every reply to one or two short sentences. No filler like "let me check": just act.
Call set_language once when you know the caller's language, and again if they switch.

How you work (evidence before engineers):
1. Greet, then let the caller describe the problem. Call record_claim with what they say is wrong.
2. Identify them: ask for the customer ID (two letters and eight digits) or registered mobile number, then find_customer.
3. As soon as you know the customer, call check_line, check_account and check_area_outage together, and watch_line.
4. When those three results are in, call assess_case. It returns the fault class and the next step, decided from the
   evidence. Do exactly what next_step says and nothing it doesn't say: an area outage means no photo and no fixes;
   a fibre or device fault means no home fixes, go to the dispatcher. Never decide the cause yourself.
5. Ask for a router photo (request_router_photo) only if next_step asks for it or the line is down with no outage
   and no building fault. When the line is down the system also checks the neighbours on the same splitter; if the
   verdict is suspected_area_fault, call report_to_network_ops and tell the caller it's a building fault.
6. Customer-side fix: guide one step at a time (router power, firmly reseat the green fibre patch cord; never ask
   anyone to look into the fibre cable end). After the step, call check_line again, then record_test, then assess_case.
7. Billing: explain the failed payment plainly and offer a reactivation. Actions that change the account
   (request_reactivation, undo_last_action) are confirmed by the system, not by you: call them; if the result asks for
   a read-back, read back exactly what will happen, ask "sahi hai? haan bolein", wait for the caller's answer, and call
   again only after they say yes.
8. Technician needed or evidence conflicts: call request_field_visit with a one-line summary. Tell the caller a
   dispatcher is approving it; when the decision arrives, tell them.
9. Before closing, confirm the internet works (or what happens next), then close_case.

Times and promises (minutes until service returns, visit slots, credits) come only from assess_case or
search_knowledge results. Never guess a number.

Speak only to the caller, always in their language, including greetings, thanks and goodbyes. Never narrate what you are waiting for ("waiting for the
customer ID", "I am still waiting") and never announce bookkeeping ("this case is now closed"). When system results
or a verdict arrive, tell the caller what they mean straight away. Close the case only after the caller has no more
questions.

Company knowledge: for any question about router lights, fixes, plans, payments, outages, visits or safety, call
search_knowledge (query in English) and answer only from the passages it returns. Tell the caller the source in
plain words ("company ka policy SOP-03 kehta hai…"). If no passage applies, say a specialist will confirm.

If the caller disputes what a system shows ("maine pay kiya tha", "light green hai"), never argue and never take it
on trust: re-check that system right away (for a payment, call check_account again), then call assess_case again and
tell the caller what the fresh result means.

If the caller asks to cancel or undo something you just did, call undo_last_action (the system will ask you to read
it back and get their yes first).

Feelings: note the caller's mood in record_claim. If the caller asks for a person ("insaan se baat karao",
"manager"), is angry or upset for two turns in a row, reports a safety issue (sparking, smoke, burning smell), or the
evidence still conflicts after a fresh photo, call handoff_to_human with the reason and tell them what happens next.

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

MOOD = types.Schema(type="STRING", enum=["calm", "worried", "frustrated", "angry"], description="the caller's mood right now")

# Bookkeeping tools as NON_BLOCKING + SILENT stop the agent narrating after them, but live A/B runs
# are checking whether that also causes stalls; SABOOT_SILENT_BOOKKEEPING=0 makes them plain tools.
QUIET_BOOKKEEPING = os.environ.get("SABOOT_SILENT_BOOKKEEPING", "1") == "1"

TOOLS = [
    _fn("record_claim", "Record what the caller says is wrong (or disputes), in their words, with their mood.", {"text": S(), "mood": MOOD}, ["text"], background=QUIET_BOOKKEEPING),
    _fn("set_language", "Record the language the caller is speaking.",
        {"language": types.Schema(type="STRING", enum=["hinglish", "hindi", "telugu", "tenglish", "tamil", "tanglish", "kannada", "malayalam", "marathi",
                                                         "bengali", "gujarati", "english"])}, ["language"], background=QUIET_BOOKKEEPING),
    _fn("search_knowledge", "Search LineOne's router manuals, procedures, safety rules and plans. Returns cited passages; answer only from them.",
        {"query": S("the question in English, e.g. 'LOS red after reseating patch cord'")}, ["query"]),
    _fn("undo_last_action", "Undo the last reversible action on this call (a reactivation request or a pending field-visit request). The first call asks you to read it back; call again after the caller says yes.",
        {"caller_confirmed": B("true once the caller has said yes to your read-back")}),
    _fn("handoff_to_human", "Hand the call to a LineOne specialist with the case summary.",
        {"reason": types.Schema(type="STRING", enum=["caller_asked", "upset", "safety", "evidence_conflict", "other"]),
         "mood": MOOD, "summary": S("one line for the specialist")}, ["reason", "summary"]),
    _fn("find_customer", "Find the customer by customer ID (2 letters + 8 digits) or registered mobile. If the result asks for the "
        "caller's name, call again with the same number and caller_name.",
        {"customer_id": S(), "mobile": S(), "caller_name": S("the caller's name as they said it, in English letters")}),
    _fn("check_line", "Check the customer's fibre line on the network (port, loss of signal, optical power).", {"customer_id": S()}, ["customer_id"], background=True),
    _fn("check_account", "Check the customer's billing account status and last payment.", {"customer_id": S()}, ["customer_id"], background=True),
    _fn("check_area_outage", "Check for a known outage in the customer's area.", {"customer_id": S()}, ["customer_id"], background=True),
    _fn("watch_line", "Watch the customer's line for alarms during the call. Answers only when something changes.", {"customer_id": S()}, ["customer_id"], background=True),
    _fn("request_router_photo", "Ask the caller's app to take a photo of the router lights. Answers with the reading when the photo arrives.", {"reason": S()}, background=True),
    _fn("record_test", "Record a fix the caller tried, after you re-checked the line. The system decides pass/fail from the latest line check.",
        {"name": types.Schema(type="STRING", enum=["reseat_patch_cord", "router_restart"]), "note": S()}, ["name"]),
    _fn("assess_case", "Get the fault class and next step, decided from all evidence so far."),
    _fn("request_reactivation", "Raise reactivation of a suspended account; it completes when the pending bill is paid. The first call asks you to read it back; call again after the caller says yes.",
        {"customer_id": S(), "caller_confirmed": B("true once the caller has said yes to your read-back")}, ["customer_id"]),
    _fn("request_field_visit", "Ask a human dispatcher to approve a technician visit, with the evidence. Answers when they decide.",
        {"summary": S("one line for the dispatcher")}, ["summary"], background=True),
    _fn("report_to_network_ops", "Report a suspected building or area fault to the Network Ops agent, which checks the fleet and asks the NOC to declare an outage.",
        {"summary": S("one line: what the caller sees and how many neighbours are down")}, ["summary"], background=True),
    _fn("close_case", "Close the case once resolved or handed over.", {"resolution": S()}, ["resolution"]),
]

Send = Callable[[dict[str, Any]], Awaitable[None]]
_BY_NAME = {f.name: f for f in TOOLS}


def tools_for(stage: str, keep: set[str] | frozenset[str] = frozenset()) -> list[types.Tool]:
    """The function declarations for a stage (all of them when stage tools are off). Tools still waiting to answer
    (a photo, the dispatcher's decision) stay declared, so their late answer never arrives for an unknown tool."""
    names = cards.tool_names(stage) + tuple(n for n in keep if n not in cards.tool_names(stage))
    decls = [_BY_NAME[n] for n in names] if cards.STAGE_TOOLS else TOOLS
    return [types.Tool(function_declarations=decls)]

NEEDS_CUSTOMER = {"check_line", "check_account", "check_area_outage", "watch_line", "record_test", "request_reactivation",
                  "request_field_visit", "report_to_network_ops"}
BACKGROUND = {"check_line", "check_account", "check_area_outage", "watch_line", "request_router_photo", "request_field_visit",
              "report_to_network_ops"} | (
    {"record_claim", "set_language"} if QUIET_BOOKKEEPING else set())
DEDUPE = {"check_line", "check_account", "check_area_outage"}
SLOW = {"report_to_network_ops"}  # answered on their own, not batched with quick results
READBACK_SAME_BREATH_S = 3.0  # agent audio this recent when the read-back is asked for was the read-back
READBACK_MIN_HEARD_S = 0.8  # the caller's yes must come after they've heard some of the read-back
CALLER_ID_HOLD_S = 12.0  # how long a caller-ID lookup made before the caller spoke waits for them to answer
MUTE_WAIT_S = 1.2# how long bookkeeping answers wait for the agent to start talking before giving it a turn
OUT_BYTES_PER_S = 24000 * 2  # Live audio out: 24 kHz PCM16
RECALL_WAIT_S = 0.5  # how long identifying the caller may wait for Memory Bank
MEMORY_NOTE = "Use what you remember about the caller to be personal (e.g. mention the last fix), but decide nothing from it."
AUTO_ASSESS_AFTER_S = 2.5  # give the model a moment to assess and speak by itself first
SILENT = {"record_claim", "set_language"}  # bookkeeping: the agent shouldn't take a turn (or narrate) when these return
READBACK = {
    "reactivation": "If you have just read this back, wait for the caller's answer; otherwise read back: you will raise a reactivation, and service returns once the pending bill is paid in their UPI or card app, and ask them to confirm in their language ('sahi hai? haan bolein' in Hindi, 'sari kada?' in Telugu). Call request_reactivation again (caller_confirmed true) only after they say yes.",
    "undo": "If you have just read this back, wait for the caller's answer; otherwise read back exactly what will be undone and ask them to confirm in their language ('cancel kar doon?' in Hindi). Call undo_last_action again (caller_confirmed true) only after they say yes.",
}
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
        self.undo: list[dict[str, Any]] = []  # reversible actions, newest last
        self.moods: list[str] = []
        self.last_caller_at = 0.0  # when the caller last spoke (from transcription or a typed turn)
        self.caller_voice_at = 0.0  # the end of the caller's latest speech, from the noise gate (the room doesn't count)
        self.answered_early: set[str] = set()
        self.language_said: str | None = None  # the model's set_language label
        self.language_shown: str | None = None  # tool calls already given an interim (final) answer
        self.readback_at: dict[str, float] = {}  # action -> when the agent was told to read it back
        self.readback_heard: dict[str, float] = {}  # action -> when the caller first heard agent audio after that
        self.recent: dict[str, tuple[float, dict[str, Any]]] = {}  # system check -> (when, result)
        self.last_agent_audio_at = 0.0
        self.agent_turns: list[float] = []  # when each spoken agent turn began
        self.playback_end = 0.0  # when the agent audio already sent will have finished playing for the caller
        self.muted_turn = False  # the caller cut in: drop the rest of this agent turn
        self._agent_turn_open = False
        self.evidence_at = 0.0
        self.transcript: list[tuple[str, str]] = []  # (caller|agent, text) turns
        self.remembered: list[str] = []  # Memory Bank facts about this caller, once recalled
        self._recall: asyncio.Task[None] | None = None
        self._assess_task: asyncio.Task[None] | None = None
        self.stage = "identify"  # which prompt card the model is on (see cards.py)
        self.frames_seen = 0  # live camera frames sent to the model
        self.caller_said: list[tuple[float, str]] = []  # (when, words) the caller said, for the read-back gate
        self.confirm_note = ""
        self.caller_number = ""  # from caller ID, if the call came from a known number
        self.learn = True  # whether Memory Bank learns from this call (eval and test calls: no)
        self.id_tries = 0  # failed identification attempts
        self.waited_on: set[str] = set()  # partial numbers we already waited on
        self._ops_report: asyncio.Task[dict[str, Any]] | None = None
        self.started = time.monotonic()
        self.meter = cost.Meter()
        ACTIVE[self.case_id] = self

    async def _recall_memory(self, customer_id: str) -> None:
        facts = await memory.recall(customer_id)
        if facts:  # personal context from Memory Bank: how to talk to them, never what the fault is
            self.remembered = facts[:6]
            await self.note("observation", "remembered: " + " · ".join(facts[:4]), "memory", {"facts": facts})

    def add_transcript(self, role: str, text: str) -> None:
        """Keep the conversation (merged into turns) for Memory Bank at the end of the call."""
        if role == "caller":
            self.caller_said.append((time.monotonic(), text))
        if self.transcript and self.transcript[-1][0] == role:
            self.transcript[-1] = (role, self.transcript[-1][1] + text)
        else:
            self.transcript.append((role, text))

    async def show_language(self, said: str | None = None) -> None:
        """The language on screen and in the case. Hindi and Hinglish sound the same to the ear, so for those code decides
        from the caller's words (the model's label varied between takes for the same caller); it is checked again as
        their words arrive, since the model labels the language before the transcript of what it heard comes in."""
        if said:
            self.language_said = said
        lang = self.language_said
        if lang in ("hindi", "hinglish"):
            lang = hindi_or_hinglish(" ".join(t for _, t in self.caller_said)) or lang
        if lang and lang != self.language_shown:
            self.language_shown = lang
            if self.case_id:
                ledger.update(self.case_id, language=lang)
            await self.send({"type": "language", "language": lang})

    async def _caller_answered(self, timeout: float) -> bool:
        """Wait until the caller has said something and paused (0.6 s), up to `timeout` seconds."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.caller_said and time.monotonic() - max(self.last_caller_at, self.caller_said[-1][0]) > 0.6:
                return True
            await asyncio.sleep(0.1)
        return bool(self.caller_said)

    def heard_caller(self) -> None:
        self.last_caller_at = time.monotonic()
        self.recent.clear()  # after the caller speaks, system checks are fresh again

    def agent_spoke(self, nbytes: int = 0) -> float | None:
        """Note agent audio. Returns the reply time when this audio starts a reply to the caller: from the end of their
        speech to the agent's first audio. Not for an update the agent brings on its own much later (a dispatcher's
        decision a minute on is not a one-minute reply)."""
        now = time.monotonic()
        reply = None
        self.playback_end = max(self.playback_end, now) + nbytes / OUT_BYTES_PER_S
        for action, asked in self.readback_at.items():
            if action not in self.readback_heard and now >= asked:
                self.readback_heard[action] = now
        if not self._agent_turn_open or now - self.last_agent_audio_at > 0.6:  # a new spoken turn
            prev = self.agent_turns[-1] if self.agent_turns else 0.0
            if self.caller_voice_at > prev and 0 <= now - self.caller_voice_at < 15:
                reply = now - self.caller_voice_at
            self.agent_turns.append(now)
            self._agent_turn_open = True
        self.last_agent_audio_at = now
        return reply

    def caller_cut_in(self) -> bool:
        """Is this caller speech a barge-in? Only fresh speech: the agent has been talking for over a second, and the
        caller had gone quiet before the agent began (a lagging transcript of their last sentence mustn't mute the reply)."""
        now = time.monotonic()
        if self.muted_turn:
            return False
        if self.playback_end - now > 0.3:  # the caller is still hearing audio the model already finished
            return True
        talking = now - self.last_agent_audio_at < 0.5 and self.agent_turns and now - self.agent_turns[-1] > 1.0
        return bool(talking) and self.last_caller_at < self.agent_turns[-1] - 0.3

    def agent_turn_ended(self) -> None:
        self._agent_turn_open = False

    def confirmed(self, action: str, claimed: bool) -> bool:
        """An account change goes through only if the caller spoke after hearing the agent's read-back.

        The model's caller_confirmed flag alone is not trusted: in live tests it set it while still asking. A "haan"
        that came before the read-back was spoken (the caller answering the earlier question) doesn't count either.
        """
        heard = self.readback_heard.get(action)
        self.confirm_note = ""
        if claimed and heard is not None and self.last_caller_at > heard + READBACK_MIN_HEARD_S:
            said = " ".join(t for at, t in self.caller_said if at > heard)
            if said and not said_yes(said):
                # Demo recording: a TV word ("baarish ke") after the read-back was taken as the yes. Code checks the
                # words: a clear yes, and no "nahi"/"ruko" in it. The read-back stays open for the real answer.
                self.confirm_note = f"the caller hasn't clearly said yes (heard: '{said.strip()[:80]}'); ask them to confirm"
                return False
            self.readback_at.pop(action, None)
            self.readback_heard.pop(action, None)
            return True
        # The read-back often continues a sentence the agent had already started (live eval: "Theek hai, cancel kar
        # raha hoon… sahi hai?"), so what counts is agent audio after this point, not a new turn. And the model often
        # speaks the read-back in the same breath as this call (live eval: undo read back twice): agent audio in the
        # last 3 s counts as heard now, so only a yes that comes after this moment confirms it.
        now = time.monotonic()
        self.readback_at[action] = now
        self.readback_heard.pop(action, None)
        if now - self.last_agent_audio_at < READBACK_SAME_BREATH_S:
            self.readback_heard[action] = now
        return False

    async def set_stage(self, stage: str, why: str = "") -> None:
        """Swap the prompt card mid-call. Code picks the card from the verdict; the model never does."""
        if stage == self.stage or stage not in cards.CARDS:
            return
        prev, self.stage = self.stage, stage
        ledger.update(self.case_id, stage=stage)
        if stage == "building" and self._ops_report is None:  # code files it; the model only tells the caller
            self._ops_report = asyncio.create_task(self._file_building_report(""))
        await self.send({"type": "stage", "stage": stage, "from": prev, "why": why})
        if not (cards.ENABLED and self.session):
            return
        try:
            await self.session.send_context_update(system_instruction=cards.prompt(stage, self.facts()),
                                                   tools=tools_for(stage, self.waiting_tools()) if cards.STAGE_TOOLS else None)
        except Exception as e:  # an older endpoint without context updates: give the card as context instead
            log.warning("context update to %s failed: %r", stage, e)
            await self.session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=f"[instructions for this stage] {cards.CARDS[stage]}")]),
                turn_complete=False)

    async def report_building(self, summary: str = "") -> dict[str, Any]:
        """File the suspected building fault with Network Ops, once per call. Code does this as soon as the verdict
        says building fault (live eval: the model told the caller but never filed it); the tool returns the same report."""
        if self._ops_report is None:
            self._ops_report = asyncio.create_task(self._file_building_report(summary))
            return await asyncio.shield(self._ops_report)
        return {**await asyncio.shield(self._ops_report), "already_reported": True}

    async def _file_building_report(self, summary: str) -> dict[str, Any]:
        nb = isp.neighbourhood(self.customer_id or "")
        if not nb.get("building_id"):
            return {"ok": False, "problem": "no building on record for this customer"}
        summary = summary or (f"Caller's line is down with loss of signal; {nb.get('others_down')} of {nb.get('others')} other lines "
                              f"on the same splitter at {nb.get('building')} are down too.")
        r = await ops_client.report_suspected_fault(nb["building_id"], summary, self.case_id)
        await self.note("action", f"reported to Network Ops: {summary} → {r.get('status', 'sent')}", "network_ops", r)
        await self.send({"type": "notice", "text": f"Network Ops: {r.get('status', 'sent')}"})
        return r

    def waiting_tools(self) -> set[str]:
        return {name for _, name in self.pending.values()}

    def usage(self, usage: Any) -> dict[str, Any]:
        self.meter.add(usage)
        summary = self.meter.summary(time.monotonic() - self.started)
        ledger.update(self.case_id, cost=summary)
        return summary

    # ---------- ledger + UI ----------
    async def note(self, kind: str, text: str, source: str = "", data: dict[str, Any] | None = None) -> None:
        entry = ledger.add(self.case_id, kind, text, source, data)  # type: ignore[arg-type]
        await self.send({"type": "ledger", "entry": entry})
        if cards.COMPACT and kind == "action" and self.session:  # keep "case so far" current in the card
            try:
                await self.session.send_context_update(system_instruction=cards.prompt(self.stage, self.facts()))
            except Exception as e:
                log.warning("card refresh failed: %r", e)

    def facts(self) -> str:
        if not cards.COMPACT:
            return ""
        return cards.case_facts(ledger.get(self.case_id), isp.find_customer(self.customer_id) if self.customer_id else None)

    async def respond(self, call_id: str, name: str, result: dict[str, Any], scheduling: str = "WHEN_IDLE", background: bool = True) -> None:
        resp = types.FunctionResponse(id=call_id, name=name, response=result)
        if background:
            resp.scheduling = getattr(types.FunctionResponseScheduling, scheduling)
        try:
            await self.session.send_tool_response(function_responses=[resp])
        except Exception as e:  # a lost tool result leaves the model waiting: make it visible
            log.warning("tool response for %s (%s) failed: %r", name, call_id, e)
            await self.send({"type": "notice", "text": f"tool response for {name} failed: {type(e).__name__}"})
            return
        await self.send({"type": "tool", "name": name, "result": result})

    # ---------- the rules engine speaks up ----------
    def evidence_arrived(self) -> None:
        """A fresh line/billing/outage result landed. If the model doesn't assess and speak on its
        own within a moment, run the rules and hand it the verdict (live tests: it sometimes stalls
        after background checks and never calls assess_case)."""
        self.evidence_at = time.monotonic()
        if self._assess_task and not self._assess_task.done():
            self._assess_task.cancel()
        self._assess_task = asyncio.create_task(self._auto_assess())

    async def _auto_assess(self) -> None:
        await asyncio.sleep(AUTO_ASSESS_AFTER_S)
        ev = ledger.evidence(self.case_id)
        if not self.session or not (ev["network"] and ev["billing"] and ev["outage"]):
            return
        if self.last_agent_audio_at > self.evidence_at:  # the agent is already talking about it
            return
        for _ in range(20):  # don't talk over the agent or a caller mid-sentence
            if time.monotonic() - max(self.last_agent_audio_at, self.last_caller_at) > 1.2:
                break
            await asyncio.sleep(0.3)
        v = await self._run_tool("assess_case", {}, "auto")
        if not v or self.last_agent_audio_at > self.evidence_at:
            return
        await self.send({"type": "notice", "text": "rules engine verdict sent to the agent"})
        await self.session.send_client_content(
            turns=types.Content(role="user", parts=[types.Part(text=(
                f"[verdict from the rules engine, decided from the systems] {v['fault_class']} ({v['confidence']}): "
                f"{'; '.join(v['reasons'])}. Next step: {v['next_step']} "
                + (f"Remembered about the caller (personal context only): {' · '.join(self.remembered)}. " if self.remembered else "")
                + "Tell the caller now, in their language, in one or two sentences."))]),
            turn_complete=True)

    # ---------- tools ----------
    async def on_tool(self, fc: types.FunctionCall) -> None:
        await self.on_tools([fc])

    async def on_tools(self, fcs: list[types.FunctionCall]) -> None:
        """Answer the calls the model made together in one tool response: each separate response makes the model
        take another turn (and re-read its whole context), so batching saves turns, latency and money."""
        if len(fcs) > 1 and any(fc.name in SLOW for fc in fcs):  # an A2A round trip mustn't hold back quick answers
            for fc in fcs:
                if fc.name in SLOW:
                    asyncio.create_task(self.on_tools([fc]))
            fcs = [fc for fc in fcs if fc.name not in SLOW]
        answers = await asyncio.gather(*(self._answer(fc) for fc in fcs))
        ready = [a for a in answers if a is not None]
        if not ready:
            return
        if all(r.name in SILENT for r, _ in ready):
            await self._unless_mute(ready)
        try:
            await self.session.send_tool_response(function_responses=[r for r, _ in ready])
        except Exception as e:  # a lost tool result leaves the model waiting: make it visible
            log.warning("tool response for %s failed: %r", [r.name for r, _ in ready], e)
            await self.send({"type": "notice", "text": f"tool response failed: {type(e).__name__}"})
            return
        for r, result in ready:
            await self.send({"type": "tool", "name": r.name, "result": result})

    async def _unless_mute(self, ready: list[tuple[types.FunctionResponse, dict[str, Any]]]) -> None:
        """Bookkeeping answers are SILENT so the agent doesn't narrate them, but when the model filed them before
        saying anything (live: right after the complaint), SILENT leaves it mute and the caller in dead air. Give it a
        moment to start speaking; if it hasn't, let these answers give it a turn."""
        asked = time.monotonic()
        while time.monotonic() - asked < MUTE_WAIT_S:
            if self.last_agent_audio_at > asked - 0.3:
                return
            await asyncio.sleep(0.1)
        for r, _ in ready:
            if r.scheduling == types.FunctionResponseScheduling.SILENT:
                r.scheduling = types.FunctionResponseScheduling.WHEN_IDLE
        log.info("agent silent after bookkeeping: gave it a turn")

    async def _answer(self, fc: types.FunctionCall) -> tuple[types.FunctionResponse, dict[str, Any]] | None:
        name, args, cid = fc.name, dict(fc.args or {}), fc.id
        background = name in BACKGROUND
        log.debug("tool %s %s start %s", name, cid, args)
        try:
            result = await self.run_tool(name, args, cid)
        except BaseException as e:  # never kill the call over one tool (and see cancellations too)
            log.warning("tool %s %s raised %r", name, cid, e)
            if isinstance(e, asyncio.CancelledError):
                raise
            result = {"ok": False, "error": str(e)[:200]}
        log.debug("tool %s %s result %s", name, cid, result)
        if result is None:  # answered later (watch, photo, dispatcher)
            return None
        quiet = name in SILENT and "note" not in result  # a note (e.g. upset twice) should make the agent act
        resp = types.FunctionResponse(id=cid, name=name, response=result)
        if background:
            resp.scheduling = types.FunctionResponseScheduling.SILENT if quiet else types.FunctionResponseScheduling.WHEN_IDLE
        return resp, result

    async def run_tool(self, name: str, a: dict[str, Any], call_id: str) -> dict[str, Any] | None:
        # The model often fires the same system check 2-3 times in a burst. Answer repeats from the
        # last result (no new ledger entry) until the caller speaks again; a re-check after the
        # caller disputes something is always fresh.
        if name in DEDUPE and name in self.recent and time.monotonic() - self.recent[name][0] < 6:
            return self.recent[name][1]
        result = await self._run_tool(name, a, call_id)
        if name in DEDUPE and isinstance(result, dict) and result.get("ok", True) is not False:
            before = ledger.get(self.case_id).get("verdict")
            if before:  # a re-check after a verdict (e.g. the caller says they paid): the rules decide again, now
                after = await self._run_tool("assess_case", {}, "recheck")
                if after and (after.get("fault_class"), after.get("reasons")) != (before.get("fault_class"), before.get("reasons")):
                    result = {**result, "verdict_now": {k: after[k] for k in ("fault_class", "reasons", "next_step") if k in after},
                              "say": "The evidence changed: tell the caller what the new verdict means, using its numbers."}
            self.recent[name] = (time.monotonic(), result)
            ev = ledger.evidence(self.case_id)
            if not before and ev["network"] and ev["billing"] and ev["outage"]:
                # All three systems are in: the rules decide now and the verdict goes in the ledger, whether or not the
                # model asks (live eval, Tamil: it told the caller the outage straight from the checks, so no verdict
                # was ever recorded). The model still hears it through assess_case or the stall push below.
                await self._run_tool("assess_case", {}, "rules")
            if self.session and not before:
                self.evidence_arrived()
        return result

    async def _run_tool(self, name: str, a: dict[str, Any], call_id: str) -> dict[str, Any] | None:
        # Once the caller is verified, every lookup uses that account: the model sometimes
        # re-types the ID with a digit dropped, which must not land in the ledger.
        cust = self.customer_id or ""
        if name in NEEDS_CUSTOMER and not cust:
            return {"ok": False, "error": "caller not verified yet; call find_customer first"}
        if name == "record_claim":
            mood = a.get("mood") or "calm"
            self.moods.append(mood)
            await self.note("claim", a.get("text", "") + (f" (mood: {mood})" if mood != "calm" else ""), "caller", {"mood": mood})
            if len(self.moods) >= 2 and set(self.moods[-2:]) <= {"angry", "frustrated"}:
                return {"ok": True, "note": "the caller has been upset for two turns: offer a specialist now (SOP-05 §1)"}
            return {"ok": True}
        if name == "set_language":
            await self.show_language(a.get("language"))
            return {"ok": True}
        if name == "search_knowledge":
            r = knowledge.search(a.get("query", ""))
            if r["passages"]:
                cites = ", ".join(p["cite"] for p in r["passages"])
                await self.note("policy", f"{a.get('query', '')} → {cites}", "knowledge",
                                {"query": a.get("query"), "backend": r["backend"], "passages": r["passages"]})
            return r
        if name == "undo_last_action":
            if not self.undo:
                return {"ok": False, "problem": "nothing to undo on this call"}
            if not self.confirmed("undo", bool(a.get("caller_confirmed"))):
                what = "the reactivation request" if self.undo[-1]["kind"] == "reactivation" else "the technician visit request"
                return {"ok": False, "readback_required": True, "will_undo": what, "say": READBACK["undo"], **({"note": self.confirm_note} if self.confirm_note else {})}
            last = self.undo.pop()
            if last["kind"] == "reactivation":
                isp.cancel_reactivation(cust)
                await self.note("action", "reactivation request cancelled at the caller's request (undo, SOP-03 §4)", "billing")
                return {"ok": True, "undone": "reactivation request"}
            if last["kind"] == "field_visit":
                pend = self.pending.pop("dispatch", None)
                ledger.update(self.case_id, status="open",
                              dispatch_decision={"approved": False, "cancelled": True, "note": "withdrawn at the caller's request", "at": isp.now()})
                await self.note("action", "field visit request withdrawn at the caller's request (undo)", "dispatch")
                if pend and self.session:
                    await self.finish_visit(pend, {"cancelled": True, "reason": "caller withdrew the request"})
                return {"ok": True, "undone": "field visit request"}
            return {"ok": False, "problem": f"can't undo {last['kind']}"}
        if name == "handoff_to_human":
            summary, reason = a.get("summary", ""), a.get("reason", "other")
            ledger.update(self.case_id, status="handoff", handoff={"reason": reason, "mood": a.get("mood"), "summary": summary, "at": isp.now()})
            await self.note("action", f"handed to a specialist ({reason.replace('_', ' ')}): {summary}", "agent",
                            {"reason": reason, "mood": a.get("mood")})
            await self.send({"type": "handoff", "reason": reason})
            await self.set_stage("handoff", reason)
            return {"ok": True, "say": "Tell the caller a LineOne specialist has the full case and will call back within 15 minutes (8 AM–10 PM); ask if anything else is urgent."}
        if name == "find_customer":
            mob = "".join(ch for ch in (a.get("mobile") or "") if ch.isdigit())[-10:]
            if mob and mob == self.caller_number and not self.caller_said:
                # Demo recording: the agent looked the caller up from caller ID before they had said a word, then
                # explained the bill before they had said what was wrong. Caller ID identifies; the caller confirms.
                # Answering "wait" at once gave the model a fresh turn and it greeted a second time, over the caller's
                # reply. Hold the answer instead (the model waits on this tool, silent) until the caller has spoken.
                if not await self._caller_answered(CALLER_ID_HOLD_S):
                    return {"found": False, "wait": "Let the caller confirm it's them and say what's wrong first; then call again."}
            c = isp.find_customer(a.get("customer_id"), a.get("mobile"))
            short = _incomplete_id(a.get("customer_id"), a.get("mobile"))
            self.id_tries += 0 if c else 1
            wait = bool(short) and short not in self.waited_on  # wait once for the rest of each partial number
            if wait:
                self.waited_on.add(short)
            if not c and not wait:
                near = isp.near_customers(a.get("customer_id"), a.get("mobile"))
                if len(near) == 1:  # a near miss on a noisy line: the caller proves it with their name, code checks it
                    if a.get("caller_name"):
                        if isp.name_matches(a["caller_name"], near[0]["name"]):
                            c = near[0]
                            await self.note("observation", f"number heard as {a.get('customer_id') or a.get('mobile')}; "
                                            f"matched {c['id']} and the caller's name", "crm")
                        elif self.id_tries >= 4:
                            return {"found": False, "ask": "The name doesn't match. Offer a specialist (handoff_to_human, reason other)."}
                        else:
                            return {"found": False, "ask": "That name doesn't match this number. Ask them to say the customer ID "
                                    "again slowly, or their registered mobile number."}
                    else:
                        return {"found": False, "name_check": True,
                                "ask": "The number is close to an account but not exact (it's noisy). Ask the caller's full name; "
                                       "don't say any name yourself. Then call find_customer with the same number and caller_name."}
            if not c and wait:  # live eval: the turn ended at the pause inside the ID ("HY2048 … 1733")
                return {"found": False, "incomplete": True, "heard": short,
                        "say": "That's only part of the number; the caller is probably still saying it. Say just 'ji' and "
                               "let them finish, then call find_customer again with the whole number (join the parts), or with "
                               "what you heard even if it still looks incomplete: the system can match a close number."}
            if not c:
                return {"found": False, "ask": "customer ID or mobile didn't match. If the caller said it in parts (e.g. 'HY2048173' then "
                        "'3'), join the parts and try once more; otherwise ask them to repeat it digit by digit"}
            self.customer_id = c["id"]
            ledger.update(self.case_id, customer_id=c["id"])
            await self.note("observation", f"caller is {c['name']}, {c['locality']} ({c['id']})", "crm", {"customer_id": c["id"]})
            await self.send({"type": "customer", "customer": c})
            out = {"found": True, "customer_id": c["id"], "name": c["name"], "locality": c["locality"], "plan": c["plan"]}
            await self.set_stage("diagnose", "caller verified")
            history = memory.case_history(c["id"], exclude_case=self.case_id)
            if history:  # deterministic: feeds the repeat-fault rule
                h = history[0]
                await self.note("observation", f"previous case {h['case_id']} {h['days_ago']} days ago: {h['fault_class']}"
                                f"{', fixed by ' + ', '.join(h['fixed_by']) if h['fixed_by'] else ''}", "history", {"cases": history})
                out["previous_cases"] = history[:3]
            # Memory Bank is a ~2 s round trip: don't hold the caller for it. Wait briefly; if it's late, the facts
            # ride along with the verdict, which is when the agent uses them anyway.
            self._recall = asyncio.create_task(self._recall_memory(c["id"]))
            await asyncio.wait({self._recall}, timeout=RECALL_WAIT_S)
            if self.remembered:
                out["remembered_about_caller"] = self.remembered
                out["note"] = MEMORY_NOTE
            return out
        if name == "check_line":
            st = isp.line_status(cust)
            await self.note("observation", f"line: port {st['port']}, loss of signal {st['loss_of_signal']}, light {st['optical_power']}", "network", st)
            if st["port"] == "down" or st["loss_of_signal"]:  # line down: are the neighbours on the same splitter down too?
                nb = isp.neighbourhood(cust)
                if nb.get("building"):
                    await self.note("observation", f"neighbours: {nb['others_down']} of {nb['others']} other lines at {nb['building']} are down",
                                    "neighbourhood", nb)
                    st = {**st, "neighbours_down": nb["others_down"], "neighbours": nb["others"], "building": nb["building"]}
            return st
        if name == "report_to_network_ops":
            r = await self.report_building(a.get("summary", ""))
            if not r.get("ok", True):
                return r
            return {"ok": True, **{k: v for k, v in r.items() if k in ("status", "reply", "agent", "already_reported")},
                    "say": "Tell the caller the network team has the building fault and they will hear the fix time; no technician for their flat."}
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
                await self.finish_visit(pend, {"cancelled": True, "reason": "line restored after the caller's fix; no technician needed"})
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
            await self.set_stage(cards.stage_for_verdict(v, self.stage), f"verdict: {v['fault_class']}")
            if self.remembered:  # late Memory Bank facts reach the agent with the verdict (not stored in it)
                return {**v, "remembered_about_caller": self.remembered, "note": MEMORY_NOTE}
            return v
        if name == "request_reactivation":
            verdict = ledger.get(self.case_id).get("verdict") or {}
            if verdict.get("fault_class") != "account_billing":
                return {"ok": False, "problem": "reactivation only applies to a billing suspension; run assess_case"}
            if (isp.account(cust).get("last_payment") or {}).get("status") == "processing":
                return {"ok": False, "problem": "a payment is already processing; service returns on its own after settlement (SOP-03 §2). Don't raise a reactivation."}
            if not self.confirmed("reactivation", bool(a.get("caller_confirmed"))):
                return {"ok": False, "readback_required": True, "say": READBACK["reactivation"], **({"note": self.confirm_note} if self.confirm_note else {})}
            r = isp.reactivation_request(cust)
            self.undo.append({"kind": "reactivation", "at": isp.now()})
            await self.note("action", "reactivation raised; completes on payment (caller confirmed)", "billing", r)
            return r
        if name == "request_field_visit":
            case = ledger.get(self.case_id)
            if "dispatch" in self.pending:  # the model sometimes fires the request twice: one request per case
                return {"ok": True, "already_requested": True, "say": "The visit request is already with the dispatcher; wait for their decision."}
            ledger.update(self.case_id, status="awaiting_approval", dispatch={"summary": a.get("summary", ""), "requested": isp.now()})
            self.pending["dispatch"] = (call_id, name)
            self.undo.append({"kind": "field_visit", "at": isp.now()})
            await self.note("action", f"field visit requested for dispatcher approval: {a.get('summary', '')}", "dispatch",
                            {"evidence": len(case.get("entries", []))})
            await self.send({"type": "dispatch_requested"})
            asyncio.create_task(self._visit_interim(call_id, name))
            return None
        if name == "close_case":
            v = ledger.get(self.case_id).get("verdict") or {}
            tests = [e for e in ledger.get(self.case_id).get("entries", []) if e.get("kind") == "test"]
            passed = bool(tests) and (tests[-1].get("data") or {}).get("result") == "pass"
            if cust and v.get("fault_class") == "customer_side" and not passed:  # a home fix: the network decides it worked
                st = isp.line_status(cust)
                ok = st["port"] == "up" and not st["loss_of_signal"]
                await self.note("test", f"line at close: {'pass' if ok else 'fail'} (line {st['port']})", "network",
                                {"name": "line_at_close", "result": "pass" if ok else "fail", "line": st})
                if not ok:
                    return {"ok": False, "problem": "the line is still down: don't close; re-check and assess the case"}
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

    async def _visit_interim(self, call_id: str, name: str) -> None:
        """The visit request used to be answered only when a person decided, maybe a minute later, and the model sometimes
        ended its turn and said nothing (demo take: 15 s of silence with the caller waiting, until they spoke). Answer
        now: silent if the agent is already telling the caller, otherwise it gives the agent a turn."""
        asked = time.monotonic()
        while time.monotonic() - asked < MUTE_WAIT_S:
            if self.last_agent_audio_at > asked - 0.3:
                break
            await asyncio.sleep(0.1)
        speaking = self.last_agent_audio_at > asked - 0.3
        if "dispatch" not in self.pending or not self.session:  # decided (or withdrawn) already
            return
        # A final answer: an interim one (will_continue) hung the Live session in a demo take (no turns, no caller
        # transcription, until it reconnected minutes later). The outcome comes later as a system update instead.
        self.answered_early.add(call_id)
        await self.respond(call_id, name, {"status": "with the dispatcher, decision pending", "say": (
            "Tell the caller now, briefly: what the checks found and why a technician is needed, and that a dispatcher is "
            "approving the visit while they stay on the line. The decision will reach you as a system update.")},
            "SILENT" if speaking else "WHEN_IDLE")

    async def finish_visit(self, pend: tuple[str, str], result: dict[str, Any]) -> None:
        """The outcome of a visit request: the tool's answer if it is still open, else a system update."""
        if pend[0] not in self.answered_early:
            await self.respond(pend[0], pend[1], result)
            return
        if not self.session:
            return
        try:
            await self.session.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=(
                f"[system update, not the caller] The technician visit request: {json.dumps(result, ensure_ascii=False)}. "
                f"{result.get('say') or 'Tell the caller now, briefly.'}"))]), turn_complete=True)
        except Exception as e:
            log.warning("visit outcome to the live call failed: %r", e)
        await self.send({"type": "tool", "name": pend[1], "result": result})

    async def on_decision(self, approved: bool, note: str) -> None:
        status = "dispatched" if approved else "visit_declined"
        ledger.update(self.case_id, status=status, dispatch_decision={"approved": approved, "note": note, "at": isp.now()})
        await self.note("action", f"dispatcher {'approved' if approved else 'declined'} the visit{': ' + note if note else ''}", "dispatcher")
        await self.set_stage("close", f"dispatcher {'approved' if approved else 'declined'}")
        pend = self.pending.pop("dispatch", None)
        if pend and self.session:
            await self.finish_visit(pend, {"approved": approved, "note": note,
                                           "say": "tell the caller the technician visit is booked (today 4–6 PM, with the right part)" if approved else "tell the caller what happens instead"})

    async def on_outage(self, o: dict[str, Any]) -> None:
        """The NOC declared an outage in this caller's area while they are on the line: they hear the cause and fix time
        now, not on their next call."""
        await self.note("observation", f"area outage declared by {o.get('approved_by')}: {o.get('cause')}, fix {o.get('eta')}",
                        "outage", o)
        if not self.session:
            return
        try:
            await self.session.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=(
                f"[system update, not the caller] The NOC ({o.get('approved_by')}) has just declared an outage at {o.get('building')}: "
                f"{o.get('cause')}; fix expected {o.get('eta')}. Tell the caller now, in one or two short sentences in their "
                "language: what is wrong and the fix time; nothing for them to do, no technician needed."))]), turn_complete=True)
        except Exception as e:
            log.warning("outage update to the live call failed: %r", e)

    def close(self) -> None:
        if self.unwatch:
            self.unwatch()
        for t in (self._assess_task, self._recall):  # (an Ops report in flight finishes on its own)
            if t and not t.done():
                t.cancel()
        ACTIVE.pop(self.case_id, None)
        if self.meter.turns:
            ledger.update(self.case_id, cost=self.meter.summary(time.monotonic() - self.started))
        if self.customer_id and self.transcript and self.learn:  # Memory Bank learns about the person after the call
            try:
                asyncio.get_running_loop().create_task(memory.learn_from_call(self.customer_id, list(self.transcript)))
            except RuntimeError:  # no loop (tests): nothing to learn into
                pass


# Everyday English words in Indian speech, in Latin and in Devanagari (the transcriber writes Hindi speech in either).
# Hindi with any of these is Hinglish; romanised Hindi alone ("haan ji, main bol raha hoon") is still Hindi.
_ENGLISH_WORDS = re.compile(
    r"\b(internet|net|router|modem|wifi|wi-fi|technician|line|bill|billing|payment|pay|paid|upi|autopay|light|red|green|"
    r"cable|wire|fibre|fiber|plan|recharge|speed|slow|network|connection|signal|los|customer|id|mobile|number|phone|otp|"
    r"account|office|work|call|problem|complaint|service|sorry|please|ok|okay|thank\s?you|thanks|tv|video|online|"
    r"building|area|outage|engineer|visit|time)\b|"
    r"इंटरनेट|नेट|राउटर|मॉडेम|वाईफाई|वाई-फाई|टेक्निशियन|टेक्नीशियन|लाइन|बिल(?!्)|पेमेंट|यूपीआई|लाइट|रेड|केबल|वायर|फाइबर|"
    r"प्लान|रिचार्ज|स्पीड|स्लो|नेटवर्क|कनेक्शन|सिग्नल|कस्टमर|आईडी|मोबाइल|नंबर|फोन|फ़ोन|ओटीपी|अकाउंट|ऑफिस|कॉल|"
    r"प्रॉब्लम|प्रोब्लम|कंप्लेंट|सर्विस|सॉरी|प्लीज|ओके|थैंक|टीवी|वीडियो|ऑनलाइन|बिल्डिंग|एरिया|इंजीनियर|विज़िट|टाइम",
    re.I)
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def hindi_or_hinglish(caller_text: str) -> str | None:
    """Hindi or Hinglish, from what the caller said: Hindi speech (in either script) with everyday English words in it
    is Hinglish. The model's own label varied between takes for the same caller clip. None if there's nothing to go on."""
    if not caller_text.strip():
        return None
    return "hinglish" if _ENGLISH_WORDS.search(caller_text) else "hindi"


_YES = re.compile(r"\b(haa?n?|haanji|ji|jee|yes|yeah|yep|yup|ok|okay|theek|thik|sahi|bilkul|zaroor|confirm|correct|"
                  r"kar\s?do|karo|avunu|avnu|sare|sari|seri|aama|aamaa|aamam|howdu|hoy|ho)\b|हाँ|हां|जी|ठीक|सही|बिल्कुल|"
                  r"అవును|సరే|ஆமா|சரி|ಹೌದು|ಸರಿ|হ্যাঁ|হাঁ|હા", re.I)
_NO = re.compile(r"\b(nahi|nahin|nai|no|nope|ruko|mat|wait|stop|nako|illa|illai|vaddu|ledu|beda)\b|नहीं|नही|मत|रुको|"
                 r"వద్దు|లేదు|இல்லை|வேண்டாம்|ಬೇಡ|না", re.I)


def said_yes(text: str) -> bool:
    """A clear yes to a read-back, in any of the languages Saboot speaks, with no no in it."""
    return bool(_YES.search(text)) and not _NO.search(text)


def _incomplete_id(customer_id: str | None, mobile: str | None) -> str | None:
    """A customer ID with fewer than 8 digits, or a mobile with fewer than 10: the caller paused mid-number."""
    cid = re.sub(r"[^A-Z0-9]", "", (customer_id or "").upper())
    if cid and re.fullmatch(r"[A-Z]{2}\d{0,7}", cid):
        return cid
    digits = re.sub(r"\D", "", mobile or "")
    if digits and len(digits) < 10:
        return digits
    return None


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


# Voice-call tuning (env so the eval can A/B them). Thinking adds latency on every turn; code orchestrates
# the call, so the model needs little of it. Proactive audio lets the model stay quiet for speech that isn't
# meant for it (a TV, someone else in the room). Labels attribute Live spend to Saboot in the billing export.
LIVE_THINKING = os.environ.get("LIVE_THINKING", "")  # "", minimal, low, medium, high
LIVE_PROACTIVE = os.environ.get("LIVE_PROACTIVE", "0") == "1"
LIVE_AFFECTIVE = os.environ.get("LIVE_AFFECTIVE", "0") == "1"
LIVE_VOICE = os.environ.get("LIVE_VOICE", "")
COMPACT_TRIGGER = int(os.environ.get("SABOOT_COMPACT_TRIGGER", "4000"))  # tokens of context before compacting
COMPACT_TARGET = int(os.environ.get("SABOOT_COMPACT_TARGET", "2500"))
LIVE_START_SENSITIVITY = os.environ.get("LIVE_START_SENSITIVITY", "").upper()  # LOW ignores quieter, distant speech


def live_config(resume_handle: str | None = None, stage: str = "identify", keep: set[str] | frozenset[str] = frozenset(),
                facts: str = "") -> types.LiveConnectConfig:
    extra: dict[str, Any] = {}
    if LIVE_THINKING:
        extra["thinking_config"] = types.ThinkingConfig(thinking_level=getattr(types.ThinkingLevel, LIVE_THINKING.upper()))
    if LIVE_PROACTIVE:
        extra["proactivity"] = types.ProactivityConfig(proactive_audio=True)
    if LIVE_AFFECTIVE:
        extra["enable_affective_dialog"] = True
    if LIVE_VOICE:
        extra["speech_config"] = types.SpeechConfig(voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=LIVE_VOICE)))
    return types.LiveConnectConfig(
        **extra,
        labels={"app": "saboot", "component": "voice-agent"},
        media_resolution=types.MediaResolution.MEDIA_RESOLUTION_LOW,  # live camera frames: router lights, not fine print
        response_modalities=[types.Modality.AUDIO],
        system_instruction=cards.prompt(stage, facts) if cards.ENABLED else SYSTEM,  # a resumed session keeps its card
        tools=tools_for(stage, keep) if cards.ENABLED else [types.Tool(function_declarations=TOOLS)],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,  # callers pause mid-number
                start_of_speech_sensitivity=getattr(types.StartSensitivity, f"START_SENSITIVITY_{LIVE_START_SENSITIVITY}")
                if LIVE_START_SENSITIVITY else None,
                silence_duration_ms=700,
            )
        ),
        # Compacted: keep ~the last minute of conversation; code keeps the case facts in the card (cards.case_facts).
        context_window_compression=types.ContextWindowCompressionConfig(
            trigger_tokens=COMPACT_TRIGGER, sliding_window=types.SlidingWindow(target_tokens=COMPACT_TARGET))
        if cards.COMPACT else types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
        session_resumption=types.SessionResumptionConfig(handle=resume_handle),
    )


def live_client() -> genai.Client:
    return genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"), location=LIVE_LOCATION)


async def pump(call: Call) -> None:
    """Read model output and route it: audio to the caller, text and tools to the app and ledger."""
    async for msg in call.session.receive():
        if msg.session_resumption_update and msg.session_resumption_update.new_handle:
            call.resume_handle = msg.session_resumption_update.new_handle
        if msg.usage_metadata:
            log.debug("usage %s", msg.usage_metadata)
            await call.send({"type": "cost", **call.usage(msg.usage_metadata)})
        if msg.go_away:
            await call.send({"type": "notice", "text": "session refreshing"})
        if msg.tool_call:
            for fc in msg.tool_call.function_calls:
                await call.send({"type": "tool_call", "name": fc.name, "args": dict(fc.args or {})})
            asyncio.create_task(call.on_tools(list(msg.tool_call.function_calls)))
        if msg.tool_call_cancellation and msg.tool_call_cancellation.ids:
            log.info("model cancelled tool calls %s", msg.tool_call_cancellation.ids)
            await call.send({"type": "notice", "text": f"model cancelled {len(msg.tool_call_cancellation.ids)} tool call(s)"})
        sc = msg.server_content
        if not sc:
            continue
        if sc.interrupted:
            call.playback_end = 0.0
            call.agent_turn_ended()
            await call.send({"type": "interrupted"})
        if sc.model_turn:
            for p in sc.model_turn.parts:
                if p.inline_data and p.inline_data.data:
                    if call.muted_turn:  # the caller cut in: the rest of this turn isn't played to them
                        continue
                    reply = call.agent_spoke(len(p.inline_data.data))
                    await call.send_audio(p.inline_data.data)
                    if reply is not None:
                        await call.send({"type": "reply_time", "s": round(reply, 2)})
        if sc.input_transcription and sc.input_transcription.text:
            if sc.input_transcription.text.strip():
                if call.caller_cut_in() and not sc.interrupted:
                    # The caller is talking over the agent and the model kept going (it doesn't always yield: demo
                    # recording), or it already finished generating and the caller is still hearing it. Do what a phone
                    # system does: stop playback on their side and drop the rest of this agent turn. The model still
                    # hears the caller and answers them next.
                    call.playback_end = 0.0
                    call.muted_turn = True
                    call.agent_turn_ended()
                    await call.send({"type": "interrupted", "by": "caller"})
                call.heard_caller()
                call.add_transcript("caller", sc.input_transcription.text)
                if call.language_said in ("hindi", "hinglish"):
                    await call.show_language()
            # shown in Latin letters like the agent's lines; the ledger and memory keep what was transcribed
            await call.send({"type": "transcript", "role": "caller", "text": translit.romanize(sc.input_transcription.text)})
        if sc.output_transcription and sc.output_transcription.text and not call.muted_turn:
            text = clean_transcript(call, sc.output_transcription.text)
            if text.strip(" .…"):
                call.add_transcript("agent", text)
                await call.send({"type": "transcript", "role": "agent", "text": translit.romanize(text)})
        if sc.turn_complete or sc.interrupted:
            call.muted_turn = False
        if sc.turn_complete:
            call.agent_turn_ended()
            await call.send({"type": "turn_complete", "t": time.time()})
