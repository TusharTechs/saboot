"""Insights and ROI for the ops lead: what the calls were about, what they cost, what they saved.

Numbers come from the cases (deterministic). The money saved depends on assumptions an ISP knows better than we do
(what a technician visit costs, how often a "no internet" call used to become one), so those are inputs, returned
with the result and editable in the UI. Gemini only writes the "recurring themes" paragraph, from the same cases.

The demo carries a synthetic week of earlier calls (collection case_archive, marked seeded) so the page has a week
to look at; live calls from the demo land in cases and are counted on top.
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from .store import store

DEFAULTS = {
    "truck_roll_inr": 1200.0,  # one technician visit, fully loaded
    "dispatch_rate_before": 0.6,  # share of "no internet" calls that became a visit before Saboot
    "agent_inr_per_min": 6.0,  # a human support agent minute, fully loaded
}
NO_VISIT = {"account_billing", "area_outage", "suspected_area_fault", "customer_side"}
THEMES_MODEL = os.environ.get("INSIGHTS_MODEL", "gemini-4-hydrogen")

# ---------- a synthetic week (demo only) ----------
_KINDS = [  # fault class, weight, claims, resolution, ₹ cost range, minutes range
    ("account_billing", 28, ["Internet band hai, bill to auto-pay pe tha", "Net nahi chal raha, payment ho gaya tha shayad"],
     "payment failed; reactivation raised on payment", (2.2, 3.6), (1.1, 2.2)),
    ("customer_side", 22, ["Router pe LOS laal hai", "WiFi chal raha hai par internet nahi"],
     "patch cord reseated by the caller; line up", (3.0, 4.8), (2.0, 3.6)),
    ("area_outage", 20, ["Poore area mein net band hai", "Kal raat se internet nahi"],
     "area outage; ETA given, credit policy explained", (1.4, 2.4), (0.8, 1.6)),
    ("device_or_fibre", 14, ["Light laal hai, cable bhi check kar li", "Signal weak hai, baar baar disconnect"],
     "technician visit approved by dispatcher", (2.8, 4.2), (1.8, 3.0)),
    ("suspected_area_fault", 8, ["Building mein sabka net gaya", "Achanak band ho gaya, laal batti"],
     "building splitter fault reported to Network Ops", (1.8, 2.8), (1.0, 2.0)),
    ("handoff", 8, ["Teen din se band hai, koi sunta nahi", "Mujhe manager se baat karni hai"],
     "handed to a specialist with the full case", (1.2, 2.2), (0.8, 1.5)),
]
_AREAS = [("kukatpally", 22), ("madhapur", 22), ("gachibowli", 18), ("uppal", 16), ("kondapur", 22)]
_LANGS = [("hinglish", 44), ("english", 16), ("telugu", 14), ("hindi", 10), ("tamil", 7), ("tanglish", 6), ("kannada", 3)]


def _pick(rnd: random.Random, pairs: list[tuple[Any, int]]) -> Any:
    return rnd.choices([p[0] for p in pairs], weights=[p[1] for p in pairs])[0]


def seed_archive(n: int = 84) -> None:
    s = store()
    if s.get("case_archive", "A-0000"):
        return
    rnd = random.Random(2611)
    now = datetime.now(timezone.utc)
    rows: list[tuple[str, dict[str, Any]]] = []
    for i in range(n):
        kind = rnd.choices(_KINDS, weights=[k[1] for k in _KINDS])[0]
        fc, _, claims, resolution, (c0, c1), (m0, m1) = kind
        area = _pick(rnd, _AREAS)
        opened = now - timedelta(days=rnd.uniform(0.2, 7), hours=0)
        rows.append((f"A-{i:04d}", _archived(rnd, fc, claims, resolution, area, opened, c0, c1, m0, m1)))
    # two clusters a NOC lead would want flagged: a building splitter failure and a UPI AutoPay failure wave
    t = now - timedelta(days=2, hours=3)
    for j in range(6):
        rows.append((f"A-B{j:03d}", _archived(rnd, "suspected_area_fault", ["Building mein sabka net gaya"],
                                              "building splitter fault reported to Network Ops", "kondapur",
                                              t + timedelta(minutes=9 * j), 1.8, 2.6, 0.9, 1.6, building="Sri Sai Towers, Kondapur")))
    t = now - timedelta(days=4, hours=6)
    for j in range(9):
        rows.append((f"A-U{j:03d}", _archived(rnd, "account_billing", ["Auto-pay se payment hota hai, phir bhi band hai"],
                                              "UPI AutoPay mandate failed; reactivation raised on payment",
                                              _pick(rnd, _AREAS), t + timedelta(minutes=20 * j), 2.2, 3.2, 1.0, 2.0)))
    for doc, row in rows:
        s.set("case_archive", doc, row)
    s.set("case_archive", "A-0000", {"marker": True, "seeded": True})


def _archived(rnd: random.Random, fc: str, claims: list[str], resolution: str, area: str, opened: datetime,
              c0: float, c1: float, m0: float, m1: float, building: str | None = None) -> dict[str, Any]:
    minutes = round(rnd.uniform(m0, m1), 2)
    handoff = fc == "handoff"
    return {
        "seeded": True, "opened": opened.isoformat(timespec="seconds"),
        "closed": (opened + timedelta(minutes=minutes)).isoformat(timespec="seconds"),
        "status": "handoff" if handoff else "dispatched" if fc == "device_or_fibre" else "closed",
        "language": _pick(rnd, _LANGS), "area": area, "building": building, "claim": rnd.choice(claims),
        "verdict": None if handoff else {"fault_class": fc}, "resolution": resolution,
        "handoff": {"reason": rnd.choice(["caller_asked", "upset"])} if handoff else None,
        "cost": {"inr": round(rnd.uniform(c0, c1), 2), "minutes": minutes},
    }


# ---------- numbers ----------
def _rows() -> list[dict[str, Any]]:
    out = [r for r in store().list("case_archive") if not r.get("marker")]
    for c in store().list("cases"):
        if str(c.get("id", "")).startswith("C-HIST"):  # seeded prior case for the repeat-fault demo
            continue
        if c.get("customer_id") and (c.get("verdict") or c.get("handoff")):  # a real call that got somewhere
            claim = next((e["text"] for e in c.get("entries", []) if e.get("kind") == "claim"), "")
            cust = store().get("customers", c["customer_id"]) or {}
            out.append({**c, "claim": claim, "area": cust.get("area"), "live": True})
    return out


def _fault(r: dict[str, Any]) -> str:
    if r.get("status") == "handoff" or r.get("handoff"):
        return "handoff"
    return (r.get("verdict") or {}).get("fault_class") or "unknown"


def summary(assume: dict[str, float] | None = None) -> dict[str, Any]:
    a = {**DEFAULTS, **{k: float(v) for k, v in (assume or {}).items() if k in DEFAULTS}}
    rows = _rows()
    n = len(rows)
    faults = Counter(_fault(r) for r in rows)
    dispatched = sum(1 for r in rows if r.get("status") == "dispatched" or (r.get("dispatch_decision") or {}).get("approved"))
    handoffs = faults.get("handoff", 0)
    resolved = sum(1 for r in rows if _fault(r) in NO_VISIT and r.get("status") != "handoff")
    no_visit = sum(faults.get(k, 0) for k in NO_VISIT)
    costed = [r["cost"] for r in rows if (r.get("cost") or {}).get("inr") is not None]
    ai_inr = sum(c["inr"] for c in costed)
    minutes = sum(c.get("minutes") or 0 for c in costed)
    visits_saved_inr = no_visit * a["dispatch_rate_before"] * a["truck_roll_inr"]
    agent_saved_inr = minutes * a["agent_inr_per_min"]
    days = Counter((r.get("opened") or "")[:10] for r in rows)
    return {
        "calls": n, "live_calls": sum(1 for r in rows if r.get("live")), "seeded_calls": sum(1 for r in rows if r.get("seeded")),
        "by_fault": dict(faults.most_common()),
        "by_language": dict(Counter(r.get("language") or "unknown" for r in rows).most_common()),
        "by_area": dict(Counter(r.get("area") or "unknown" for r in rows).most_common()),
        "by_day": dict(sorted(days.items())[-7:]),
        "clusters": clusters(rows),
        "resolved_on_call": resolved, "dispatched": dispatched, "handoffs": handoffs,
        "fcr": round(resolved / n, 3) if n else None,
        "visits_not_needed": no_visit,
        "ai_cost_inr": round(ai_inr, 2), "ai_minutes": round(minutes, 1),
        "ai_inr_per_call": round(ai_inr / len(costed), 2) if costed else None,
        "ai_inr_per_min": round(ai_inr / minutes, 2) if minutes else None,
        "ai_inr_per_resolved": round(ai_inr / resolved, 2) if resolved else None,
        "saved_visits_inr": round(visits_saved_inr), "saved_agent_inr": round(agent_saved_inr),
        "net_saved_inr": round(visits_saved_inr + agent_saved_inr - ai_inr),
        "assumptions": a,
    }


def _burst(times: list[datetime], window: timedelta) -> tuple[int, datetime | None]:
    best, at, j = 0, None, 0
    for i, t in enumerate(times):
        while t - times[j] > window:
            j += 1
        if i - j + 1 > best:
            best, at = i - j + 1, times[j]
    return best, at


def clusters(rows: list[dict[str, Any]], window_h: float = 3.0) -> list[dict[str, Any]]:
    """Calls bunched in time: one place with one fault (a splitter, a feeder), or one cause across the city
    (a payment rail). Deterministic, so the NOC can trust the flag; Gemini only names the themes."""
    w = timedelta(hours=window_h)
    when = lambda r: datetime.fromisoformat(r["opened"])  # noqa: E731
    out: list[dict[str, Any]] = []
    groups: dict[tuple[str, str], list[datetime]] = {}
    for r in rows:
        if r.get("opened"):
            groups.setdefault((r.get("building") or r.get("area") or "?", _fault(r)), []).append(when(r))
    for (where, fault), ts in groups.items():
        n, at = _burst(sorted(ts), w)
        if n >= 4:
            out.append({"kind": "place", "where": where, "fault": fault, "calls": n, "from": at.isoformat(timespec="minutes")})
    by_fault: dict[str, list[datetime]] = {}
    for r in rows:
        if r.get("opened"):
            by_fault.setdefault(_fault(r), []).append(when(r))
    for fault, ts in by_fault.items():
        n, at = _burst(sorted(ts), w)
        if n >= 6 and not any(c["fault"] == fault and c["calls"] >= n - 1 for c in out):
            out.append({"kind": "citywide", "where": "across areas", "fault": fault, "calls": n, "from": at.isoformat(timespec="minutes")})
    waves = [c for c in out if c["kind"] == "citywide"]
    out = [c for c in out if c["kind"] == "citywide" or not any(  # part of a citywide wave: report the wave only
        wave["fault"] == c["fault"] and abs(datetime.fromisoformat(wave["from"]) - datetime.fromisoformat(c["from"])) <= w
        for wave in waves)]
    return sorted(out, key=lambda c: -c["calls"])


# ---------- recurring themes (Gemini) ----------
_cache: dict[str, Any] = {}


_refreshing = threading.Lock()


def themes(wait: bool = False) -> dict[str, Any]:
    """Recurring themes, cached. When new calls have come in, the last themes are served while a fresh read runs
    in the background (it takes ~20 s), so the page never waits on Gemini once warmed."""
    rows = sorted(_rows(), key=lambda r: r.get("opened") or "")
    key = f"{len(rows)}:{rows[-1].get('opened') if rows else ''}"
    if _cache.get("key") == key and time.monotonic() - _cache.get("at", 0) < 3600:
        return _cache["value"]
    if "value" in _cache and not wait:
        if _refreshing.acquire(blocking=False):
            threading.Thread(target=_refresh_in_background, args=(rows, key), daemon=True).start()
        return {**_cache["value"], "refreshing": True}
    with _refreshing:
        return _read_themes(rows, key)


def _refresh_in_background(rows: list[dict[str, Any]], key: str) -> None:
    try:
        _read_themes(rows, key)
    finally:
        _refreshing.release()


def _read_themes(rows: list[dict[str, Any]], key: str) -> dict[str, Any]:
    lines = [f"{(r.get('opened') or '')[:16]} | {r.get('building') or r.get('area')} | {r.get('language')} | {_fault(r)} | "
             f"{(r.get('claim') or '')[:80]} | {(r.get('resolution') or '')[:80]}" for r in rows]
    prompt = ("You are the analyst for a broadband support team in Hyderabad. Below are this week's support calls, one per "
              "line: time | where | language | fault class (decided by rules) | what the caller said | outcome.\n"
              "Find the 3 to 4 recurring themes an operations lead should act on (clusters in time or place, repeat causes, "
              "avoidable calls). For each: a short title, how many calls (count them from the lines), and one concrete action. "
              "Use only these lines; don't invent numbers.\n\n" + "\n".join(lines))
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"), location="global")
        schema = types.Schema(type="OBJECT", properties={"themes": types.Schema(type="ARRAY", items=types.Schema(
            type="OBJECT", properties={"title": types.Schema(type="STRING"), "calls": types.Schema(type="INTEGER"),
                                       "action": types.Schema(type="STRING")}, required=["title", "calls", "action"]))},
            required=["themes"])
        r = client.models.generate_content(model=THEMES_MODEL, contents=prompt, config=types.GenerateContentConfig(
            response_mime_type="application/json", response_schema=schema, temperature=0.2,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW)))  # counting, not deep reasoning
        value = {"model": THEMES_MODEL, "themes": json.loads(r.text)["themes"], "calls": len(rows)}
    except Exception as e:  # the numbers still stand without the paragraph
        value = {"model": THEMES_MODEL, "themes": [], "error": f"{type(e).__name__}: {str(e)[:160]}", "calls": len(rows)}
    _cache.update(key=key, at=time.monotonic(), value=value)
    return value
