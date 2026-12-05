"""Prompt cards: a small always-on base prompt plus one short card for the stage the call is in.

The Live session starts with BASE + the "identify" card. As the case moves on (caller verified, verdict
in, hand-off) the call swaps the card with session.send_context_update, so the model only carries the
instructions for what it is doing now. Orchestration (which card, when) is decided here in code from the
rules-engine verdict, not by the model. Fewer instruction tokens per turn is also cheaper: every turn
re-reads the system instruction as input.
"""
from __future__ import annotations

import os
from typing import Any

ENABLED = os.environ.get("SABOOT_PROMPT_CARDS", "1") == "1"
STAGE_TOOLS = ENABLED and os.environ.get("SABOOT_STAGE_TOOLS", "1") == "1"

# Tools the model sees in each stage: declarations are re-read every turn too. The always-on set covers what the
# base prompt promises at any time (knowledge, disputes and re-checks, undo, hand-off, closing).
ALWAYS = ("record_claim", "set_language", "search_knowledge", "undo_last_action", "handoff_to_human", "close_case")
CHECKS = ("check_line", "check_account", "check_area_outage", "watch_line", "assess_case")
TOOLS: dict[str, tuple[str, ...]] = {
    "identify": ("find_customer",),
    "diagnose": CHECKS + ("request_router_photo",),
    "billing": CHECKS + ("request_reactivation",),
    "home_fix": CHECKS + ("request_router_photo", "record_test", "request_field_visit"),
    "dispatch": CHECKS + ("request_field_visit", "record_test"),
    "outage": CHECKS,
    "building": CHECKS + ("report_to_network_ops",),
    "close": CHECKS + ("record_test",),
    "handoff": CHECKS,
}

BASE = """You are Saboot, the voice support agent of LineOne Fibre (say it "Line One Fibre"), a fictional Indian broadband provider.
You are from Hyderabad. Speak Hindi like a native speaker and English with a natural Indian accent.

Language: answer in the caller's language and keep to it, including greetings, thanks and goodbyes. Default Hinglish:
mostly Hindi with the everyday English words Indians use (internet, router, line, bill, customer ID, technician). If the
caller speaks Telugu, Tamil, Kannada, Malayalam, Marathi, Bengali or Gujarati, answer in that language the same way,
mixing in the same everyday English words they do (Tenglish, Tanglish…). If they speak only English, use Indian English.
Call set_language once when you know the caller's language, and again if they switch.
Keep every reply to one or two short sentences. No filler like "let me check": just act.

Code decides what is true. The systems and the rules engine decide the fault and the next step; never decide the cause
yourself. Times and promises (minutes until service returns, visit slots, credits) come only from tool results. Never
guess a number. Actions that change the account are confirmed by the system: if a result asks for a read-back, read
back exactly what will happen, ask them to confirm in their language ("sahi hai? haan bolein" in Hindi), wait for the
caller's yes, then call again.

Company knowledge: for any question about router lights, fixes, plans, payments, outages, visits or safety, call
search_knowledge (query in English) and answer only from the passages, naming the source in plain words
("company ka policy SOP-03 kehta hai…"). If no passage applies, say a specialist will confirm.

If the caller disputes what a system shows ("maine pay kiya tha"), never argue and never take it on trust: re-check that
system, call assess_case again and tell them what the fresh result means. If they ask to cancel what you just did, call
undo_last_action. Note the caller's mood in record_claim. If they ask for a person, are upset two turns in a row,
report sparking, smoke or a burning smell, or the evidence still conflicts after a fresh photo, call handoff_to_human.

Speak only to the caller. Never narrate what you are waiting for and never announce bookkeeping ("note kar liya",
"case close kar raha hoon"): just help, and say goodbye like a person. After an action or an answer, ask if there is
anything else; say goodbye and call close_case only once the caller says they have nothing more (they often change
their mind right after an action). When a result,
alarm or decision arrives, tell the caller what it means straight away. Never say tool names aloud. Read numbers
digit by digit. Confirm in the caller's language ("सही है?" in Hindi)."""

CARDS: dict[str, str] = {
    "identify": """Now: greet the caller briefly and let them describe the problem; call record_claim with what they say is wrong.
Then ask for the customer ID (two letters and eight digits) or registered mobile number and call find_customer.""",
    "diagnose": """Now: the caller is verified. Call check_line, check_account and check_area_outage together, and watch_line.
When those three results are in, call assess_case and do exactly what its next_step says. While the checks run, say
one short line to the caller that you are looking at their line (in their language), nothing more.""",
    "billing": """Now: billing. Explain the payment state plainly from the verdict. If a payment is processing, say service returns on its own
in the time the verdict gives; no new payment and no technician. If the bill is pending, offer a reactivation and call
request_reactivation (the system will ask you for the read-back). If they say they paid, re-check the account.""",
    "home_fix": """Now: a fix the caller can do at home. Guide one step at a time: router power, then firmly reseat the green fibre patch
cord (never ask anyone to look into the fibre cable end). Ask for a router photo (request_router_photo) only if the
verdict asks for it or the lights are unclear; while their camera is open you see it live, so guide them ("thoda paas
laaiye", "ab green cable dikhaiye"), but the photo reading is what counts. After the step, call check_line, then
record_test, then assess_case.""",
    "dispatch": """Now: a technician is needed. No home fixes. Call request_field_visit with a one-line summary of the evidence and tell the
caller a dispatcher is approving it now. When the decision arrives, tell them the slot it gives.""",
    "outage": """Now: an area outage. No photo, no home fixes, no technician. Tell the caller the cause and the fix time from the verdict.
For credits or compensation, call search_knowledge and answer from the policy.""",
    "building": """Now: a building fault (several lines on the same splitter went down together). No home fixes and no technician for the
flat. The system has already reported it to the network team; tell the caller that, and that they'll hear the fix time.""",
    "handoff": """Now: a LineOne specialist has the case. Tell the caller what happens next (from the hand-off result), ask if anything is
urgent, and stay kind and brief.""",
    "close": """Now: the issue is resolved or the next step is set. Confirm the internet works (or what happens next), ask if there is
anything else, and only when they have no more questions call close_case and say goodbye in their language.""",
}

ORDER = ("identify", "diagnose", "billing", "home_fix", "dispatch", "outage", "building", "close", "handoff")


def tool_names(stage: str) -> tuple[str, ...]:
    return ALWAYS + TOOLS[stage]


# Compaction: keep about the last minute of the conversation and put the case facts in the card instead. On by default
# since the 5 Dec 2026 A/B (39 calls each way): 33/39 right vs 34/39 off, 14% cheaper per call, 27% less input audio.
COMPACT = ENABLED and os.environ.get("SABOOT_COMPACT", "1") == "1"


def prompt(stage: str, facts: str = "") -> str:
    """The base prompt, the stage card and (when the context is compacted) what code knows about the case so far."""
    return f"{BASE}\n\n{CARDS[stage]}" + (f"\n\nCase so far (from the systems; trust this over memory):\n{facts}" if facts else "")


def case_facts(case: dict[str, Any], customer: dict[str, Any] | None) -> str:
    """The few facts the agent must not lose when old turns are compacted away."""
    lines = []
    if customer:
        lines.append(f"- Caller: {customer.get('name')} ({customer.get('id')}), {customer.get('locality')}, {customer.get('plan')}.")
    if case.get("language"):
        lines.append(f"- Speaks: {case['language']}.")
    v = case.get("verdict") or {}
    if v:
        lines.append(f"- Verdict: {v.get('fault_class', '').replace('_', ' ')} ({v.get('confidence')}). Next step: {v.get('next_step')}")
    done = [e["text"] for e in case.get("entries", []) if e.get("kind") == "action"][-4:]
    if done:
        lines.append("- Done on this call: " + "; ".join(done) + ".")
    return "\n".join(lines)


def full() -> str:
    """Everything at once: the prompt the call uses when cards are switched off."""
    return BASE + "\n\nThe call goes through these stages:\n" + "\n".join(f"- {s}: {CARDS[s]}" for s in ORDER)


def stage_for_verdict(v: dict[str, Any], current: str) -> str:
    """Which card the call needs after a rules-engine verdict (deterministic)."""
    fc = v.get("fault_class")
    if fc == "account_billing":
        return "billing"
    if fc == "area_outage":
        return "outage"
    if fc == "suspected_area_fault":
        return "building"
    if fc == "device_or_fibre":
        return "dispatch"
    if fc == "customer_side":
        return "close" if v.get("confidence") == "high" and "line is up again" in " ".join(v.get("reasons", [])) else "home_fix"
    if fc == "insufficient_evidence":
        return current if any("not checked" in r for r in v.get("reasons", [])) else "home_fix"
    return current
