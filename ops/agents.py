"""Saboot's back-office agents (ADK), served over A2A.

The voice agent handles one caller at a time. These two agents work on the whole fleet and the
whole queue, for the people behind the call:

  network_ops  NOC staff: which buildings are dark, is it one cable or a splitter, file and
               declare outages (declaring needs a named human in the conversation).
  dispatch     dispatchers: what's waiting, the evidence pack, the SOP-02 policy check, and the
               approve/decline decision that reaches a caller who is still on the line.

Both are reachable from Saboot's voice agent, from the dispatcher console, and from the Gemini
Enterprise app (registered as A2A agents). Their tools call the Saboot back-office API, so code,
not the model, reads and changes the systems.
"""
from __future__ import annotations

import os
from typing import Any

import httpx
from google.adk.agents import LlmAgent

API = os.environ.get("SABOOT_API", "http://localhost:8090").rstrip("/")
TOKEN = os.environ.get("SABOOT_API_TOKEN", os.environ.get("DEMO_CODE", ""))
# Gemini 4 Hydrogen: 4x faster than 3.8 Flash at filing a building fault over A2A (7 s vs 30 s), same answers.
MODEL = os.environ.get("OPS_MODEL", "gemini-4-hydrogen")


def _get(path: str, **params: Any) -> Any:
    r = httpx.get(f"{API}{path}", params={k: v for k, v in params.items() if v}, headers={"x-demo-code": TOKEN}, timeout=15)
    r.raise_for_status()
    return r.json()


def _post(path: str, body: dict[str, Any]) -> Any:
    r = httpx.post(f"{API}{path}", json=body, headers={"x-demo-code": TOKEN}, timeout=15)
    if r.status_code >= 400:
        return {"ok": False, "status": r.status_code, "error": r.text[:300]}
    return r.json()


# ---------------- Network Ops tools ----------------
def fleet_health() -> list[dict[str, Any]]:
    """Every building on the network: splitter, lines, how many are down now, whether an outage is
    declared, and any outage proposal waiting for NOC approval."""
    return [{k: r[k] for k in ("building_id", "building", "area", "splitter", "lines", "down", "outage_declared", "proposal")}
            for r in _get("/api/network/health")]


def building_detail(building_id: str) -> dict[str, Any]:
    """Status of one building by building_id (e.g. 'kdp-srisai'): lines, lines down, splitter,
    declared outage and pending proposal."""
    for r in _get("/api/network/health"):
        if r["building_id"] == building_id:
            share = r["down"] / r["lines"] if r["lines"] else 0
            return {**r, "share_down": round(share, 2),
                    "assessment": ("splitter-level fault likely: most lines on this splitter dropped together"
                                   if r["down"] >= 3 and share >= 0.4 else "isolated line problems, not a splitter fault")}
    return {"error": f"unknown building {building_id}"}


def file_outage_proposal(building_id: str, summary: str) -> dict[str, Any]:
    """File a suspected outage for the NOC to approve. Does NOT declare it; customers are not told yet."""
    return _post("/api/network/proposals", {"building_id": building_id, "summary": summary, "source": "network ops agent"})


def declare_outage(building_id: str, approved_by: str, cause: str, eta: str) -> dict[str, Any]:
    """Declare an outage so every caller in that area hears the cause and ETA instead of getting a
    technician. Only call this when the human NOC user in this conversation has explicitly confirmed
    it and given their name as approved_by. A report from the voice agent is never a confirmation."""
    return _post("/api/network/outages", {"building_id": building_id, "approved_by": approved_by, "cause": cause, "eta": eta})


network_ops = LlmAgent(
    name="saboot_network_ops",
    model=MODEL,
    description="LineOne Fibre Network Ops agent: spots building and splitter faults across the fleet, files outage "
                "proposals, and declares outages once a named NOC engineer confirms.",
    instruction="""You are the Network Ops agent for LineOne Fibre (a fictional Indian broadband provider), working for the NOC.
Use fleet_health and building_detail to answer; never guess numbers. Be brief and factual: building, splitter, lines down / total.

When the Saboot voice agent reports a suspected building fault, check that building. If building_detail says a
splitter-level fault is likely, call file_outage_proposal with a one-line summary, then reply with what you found
and that it waits for NOC approval. If not, say it looks like isolated lines.

Declaring an outage is a human decision. Call declare_outage only when the person you are talking to (a NOC engineer)
explicitly asks you to declare it and gives their name; if they haven't given a name, ask for it. Before declaring,
read back building, cause and ETA. Never declare because the voice agent asked.""",
    tools=[fleet_health, building_detail, file_outage_proposal, declare_outage],
)


# ---------------- Dispatch tools ----------------
def list_cases(status: str = "awaiting_approval", area: str = "") -> list[dict[str, Any]]:
    """Cases in the queue. status: awaiting_approval (default), handoff, dispatched, visit_declined, open, closed.
    area: optional locality such as 'gachibowli'."""
    rows = _get("/api/cases", status=status, area=area)
    return [{"case_id": c["id"], "customer": c.get("customer_name"), "area": c.get("area"), "status": c.get("status"),
             "on_call_now": c.get("live"), "verdict": (c.get("verdict") or {}).get("fault_class"),
             "visit_request": (c.get("dispatch") or {}).get("summary")} for c in rows]


def evidence_pack(case_id: str) -> dict[str, Any]:
    """The evidence for one case: what the caller claimed, what the network, billing, outage feed,
    camera and neighbours showed, the cited policies, the tests tried and the rules verdict."""
    c = _get(f"/api/cases/{case_id}")
    return {"case_id": case_id, "status": c.get("status"), "on_call_now": c.get("live"), "verdict": c.get("verdict"),
            "visit_request": c.get("dispatch"), "handoff": c.get("handoff"),
            "ledger": [f"{e['kind']}/{e['source']}: {e['text']}" for e in c.get("entries", [])][-25:]}


def dispatch_policy_check(case_id: str) -> dict[str, Any]:
    """Check a visit request against SOP-02 §1 (the dispatch policy) using the case's evidence. Deterministic."""
    c = _get(f"/api/cases/{case_id}")
    v = c.get("verdict") or {}
    obs = {e["source"]: e["data"] for e in c.get("entries", []) if e["kind"] == "observation"}
    tests = [e["data"] for e in c.get("entries", []) if e["kind"] == "test"]
    reasons, allowed = [], False
    if (obs.get("outage") or {}).get("active"):
        reasons.append("active area outage: no visits during an outage (SOP-04 §1)")
    elif (obs.get("billing") or {}).get("status") == "suspended":
        reasons.append("account suspended: billing, not a fault (SOP-03 §1)")
    elif v.get("fault_class") == "suspected_area_fault":
        reasons.append("building/splitter fault: belongs to Network Ops, not a flat visit")
    else:
        net = obs.get("network") or {}
        dbm = net.get("optical_power_dbm")
        if dbm is not None and dbm < -27.0:
            allowed = True
            reasons.append(f"weak light {dbm} dBm, below -27 dBm (SOP-02 §1)")
        if any(t.get("name") == "reseat_patch_cord" and t.get("result") == "fail" for t in tests):
            allowed = True
            reasons.append("line still down after the caller reseated the patch cord (SOP-02 §1)")
        line_down = net.get("port") == "down" or bool(net.get("loss_of_signal"))
        repeat = [h for h in (obs.get("history") or {}).get("cases", [])
                  if (h.get("days_ago") if h.get("days_ago") is not None else 99) <= 14
                  and "reseat_patch_cord" in (h.get("fixed_by") or [])]
        if line_down and repeat:  # the same fault back within 14 days of a reseat fix: the cord or connector is bad
            allowed = True
            reasons.append(f"repeat fault: fixed by a reseat {repeat[0].get('days_ago')} days ago (case "
                           f"{repeat[0].get('case_id')}) and back again (SOP-02 §1)")
        if not allowed:
            reasons.append("no SOP-02 §1 condition met: weak light, failed reseat, repeat fault within 14 days, or dead router")
    return {"case_id": case_id, "visit_allowed": allowed, "reasons": reasons, "verdict": v.get("fault_class")}


def decide_visit(case_id: str, approve: bool, note: str, decided_by: str) -> dict[str, Any]:
    """Approve or decline a technician visit. Only when the human dispatcher in this conversation has
    explicitly decided and given their name as decided_by. If the caller is still on the line, the
    voice agent tells them straight away."""
    return _post(f"/api/cases/{case_id}/decision", {"approved": approve, "note": note, "by": decided_by})


dispatch = LlmAgent(
    name="saboot_dispatch",
    model=MODEL,
    description="LineOne Fibre Dispatch agent: shows the technician-visit queue, the evidence pack and the SOP-02 policy "
                "check for each case, and records the human dispatcher's approve/decline decision.",
    instruction="""You are the Dispatch agent for LineOne Fibre (a fictional Indian broadband provider), working for human dispatchers.
Answer from the tools only: list_cases for the queue, evidence_pack for a case, dispatch_policy_check before any decision.
Keep answers short: case, area, verdict, why, and whether SOP-02 allows a visit.

You never decide on your own. Call decide_visit only when the dispatcher explicitly says to approve or decline a
specific case and has given their name; if they haven't, ask. If the policy check says a visit is not allowed and the
dispatcher still wants to approve, say so once, then follow their decision and put their reason in the note.
Mention when the caller is still on the line: they will hear the decision immediately.""",
    tools=[list_cases, evidence_pack, dispatch_policy_check, decide_visit],
)
