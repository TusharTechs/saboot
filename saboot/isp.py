"""Mock ISP back office for a fictional fibre provider, "LineOne Fibre".

Customers, OLT ports (the operator side of each fibre line), area outages and
billing accounts. All data is synthetic. `seed()` writes the demo customers;
`sim_unplug`/`sim_replug` change a port the way a pulled patch cord would, and
notify anyone watching that line.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from .store import store

LOW_OPTICAL_DBM = -27.0  # below this the light reaching the customer is too weak

DEMO_CUSTOMERS: list[dict[str, Any]] = [
    {   # lights green, line healthy, account suspended -> "bill pending hai"
        "id": "HY20481733", "name": "Venkata Ramana Reddy", "mobile": "9849011327", "locality": "Kukatpally",
        "area": "kukatpally", "plan": "Fibre 100 Mbps", "router": "LineOne ONT-G4",
        "port": {"status": "up", "los": False, "optical_power_dbm": -19.4},
        "account": {"status": "suspended", "due_inr": 799, "last_payment": {"status": "failed", "amount_inr": 799, "date": "2026-11-18", "method": "UPI"}},
    },
    {   # healthy until the patch cord is pulled during the demo -> alarm, reseat, verified fix
        "id": "HY39100581", "name": "Sravani Kodali", "mobile": "7032685541", "locality": "Madhapur",
        "area": "madhapur", "plan": "Fibre 200 Mbps", "router": "LineOne ONT-G4",
        "port": {"status": "up", "los": False, "optical_power_dbm": -18.1},
        "account": {"status": "active", "due_inr": 0, "last_payment": {"status": "success", "amount_inr": 999, "date": "2026-11-05", "method": "UPI"}},
    },
    {   # weak light at the building: reseating won't help -> field visit with approval
        "id": "TS44661234", "name": "Mohammed Irfan", "mobile": "6304229188", "locality": "Gachibowli",
        "area": "gachibowli", "plan": "Fibre 100 Mbps", "router": "LineOne ONT-G4",
        "port": {"status": "down", "los": True, "optical_power_dbm": -31.6},
        "account": {"status": "active", "due_inr": 0, "last_payment": {"status": "success", "amount_inr": 799, "date": "2026-11-02", "method": "card"}},
    },
    {   # area outage already being fixed: no visit, give the ETA
        "id": "KL77813390", "name": "Lakshmi Prasanna Naidu", "mobile": "9550123456", "locality": "Uppal",
        "area": "uppal", "plan": "Fibre 50 Mbps", "router": "LineOne ONT-G2",
        "port": {"status": "down", "los": True, "optical_power_dbm": None},
        "account": {"status": "active", "due_inr": 0, "last_payment": {"status": "success", "amount_inr": 599, "date": "2026-11-10", "method": "UPI"}},
    },
    {   # a loose patch cord was reseated on a call 10 days ago (seeded history); unplug it again -> repeat fault, technician
        "id": "HY62039915", "name": "Rajesh Kumar", "mobile": "9866203391", "locality": "Madhapur",
        "area": "madhapur", "plan": "Fibre 100 Mbps", "router": "LineOne ONT-G4",
        "port": {"status": "up", "los": False, "optical_power_dbm": -20.6},
        "account": {"status": "active", "due_inr": 0, "last_payment": {"status": "success", "amount_inr": 799, "date": "2026-11-04", "method": "UPI"}},
    },
    {   # healthy until the building splitter fails (demo control): neighbours drop together -> no home fix, NOC alerted
        "id": "HY51207744", "name": "Anjali Sharma", "mobile": "9701144220", "locality": "Kondapur",
        "area": "kondapur", "plan": "Fibre 200 Mbps", "router": "LineOne ONT-G4",
        "port": {"status": "up", "los": False, "optical_power_dbm": -17.9},
        "account": {"status": "active", "due_inr": 0, "last_payment": {"status": "success", "amount_inr": 999, "date": "2026-11-08", "method": "UPI"}},
    },
]

# Each demo customer lives in a building fed by one splitter; neighbours are synthetic background lines.
BUILDINGS: dict[str, dict[str, Any]] = {
    "kph-lakeview": {"name": "Lakeview Residency, Kukatpally", "area": "kukatpally", "splitter": "KPH-OLT2-S14", "customers": ["HY20481733"], "neighbours": 6},
    "mdp-ayyappa": {"name": "Ayyappa Society Block C, Madhapur", "area": "madhapur", "splitter": "MDP-OLT1-S07", "customers": ["HY39100581", "HY62039915"], "neighbours": 5},
    "gcb-orchid": {"name": "Orchid Enclave, Gachibowli", "area": "gachibowli", "splitter": "GCB-OLT3-S22", "customers": ["TS44661234"], "neighbours": 4},
    "upl-ringroad": {"name": "Ring Road Apartments, Uppal", "area": "uppal", "splitter": "UPL-OLT1-S03", "customers": ["KL77813390"], "neighbours": 6},
    "kdp-srisai": {"name": "Sri Sai Towers, Kondapur", "area": "kondapur", "splitter": "KDP-OLT2-S11", "customers": ["HY51207744"], "neighbours": 7},
}

DEMO_OUTAGES = {"uppal": {"active": True, "cause": "fibre cut on the main feeder near Uppal ring road", "eta": "today, 6 PM", "affected": 214}}


def _neighbour_ids(building_id: str) -> list[str]:
    b = BUILDINGS[building_id]
    return [f"NB-{b['splitter']}-{i:02d}" for i in range(1, b["neighbours"] + 1)]


def building_of(customer_id: str) -> str | None:
    for bid, b in BUILDINGS.items():
        if customer_id in b["customers"] or customer_id in _neighbour_ids(bid):
            return bid
    return None


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def seed() -> None:
    s = store()
    for c in DEMO_CUSTOMERS:
        c = dict(c)
        port, account = c.pop("port"), c.pop("account")
        c["building"] = building_of(c["id"])
        s.set("customers", c["id"], c)
        s.set("ports", c["id"], {**port, "updated": now()})
        s.set("accounts", c["id"], account)
    for bid, b in BUILDINGS.items():  # background lines on the same splitter
        in_outage = DEMO_OUTAGES.get(b["area"], {}).get("active", False)
        for i, nid in enumerate(_neighbour_ids(bid)):
            down = in_outage
            s.set("ports", nid, {"status": "down" if down else "up", "los": down,
                                 "optical_power_dbm": None if down else round(-18.0 - (i % 4) * 0.7, 1), "updated": now()})
    for area in {c["area"] for c in DEMO_CUSTOMERS}:
        s.set("outages", area, DEMO_OUTAGES.get(area, {"active": False}))
    _seed_history(s)
    from . import insights
    insights.seed_archive()  # a synthetic week of earlier calls for the insights page


def _seed_history(s: Any) -> None:
    """One earlier call for Rajesh (Madhapur): a loose patch cord fixed by a reseat, 10 days ago. Plus remembered facts."""
    from datetime import timedelta
    t = datetime.now(timezone.utc) - timedelta(days=10)
    at = t.isoformat(timespec="seconds")
    s.set("cases", "C-HIST01", {
        "customer_id": "HY62039915", "opened": at, "closed": at, "status": "closed", "language": "hinglish",
        "resolution": "loose patch cord reseated by the caller; line verified up; no visit",
        "verdict": {"fault_class": "customer_side", "confidence": "high", "reasons": ["line is up again after the caller's fix"]},
        "entries": [
            {"t": at, "kind": "claim", "source": "caller", "text": "internet band hai, LOS laal", "data": {}},
            {"t": at, "kind": "test", "source": "network", "text": "reseat patch cord: pass", "data": {"name": "reseat_patch_cord", "result": "pass"}},
        ]})
    s.set("memories", "HY62039915", {"facts": [
        {"fact": "Rajesh prefers Hinglish and works from home; keep calls short."},
        {"fact": "His router is on a shelf in the hall; the green patch cord there was loose on his last call."},
    ]})
    s.set("memories", "HY39100581", {"facts": [{"fact": "Sravani prefers Hinglish and usually calls in the evening after work."}]})


def _is_down(port: dict[str, Any] | None) -> bool:
    return bool(port) and (port.get("status") == "down" or bool(port.get("los")))


def neighbourhood(customer_id: str) -> dict[str, Any]:
    """Other lines on the caller's building splitter: how many are down right now."""
    bid = building_of(customer_id)
    if not bid:
        return {"building": None, "others": 0, "others_down": 0}
    b, s = BUILDINGS[bid], store()
    others = [x for x in b["customers"] if x != customer_id] + _neighbour_ids(bid)
    down = [x for x in others if _is_down(s.get("ports", x))]
    return {"building": b["name"], "building_id": bid, "area": b["area"], "splitter": b["splitter"],
            "others": len(others), "others_down": len(down), "checked_at": now()}


def area_health() -> list[dict[str, Any]]:
    """Fleet view for Network Ops: every building, lines down, declared outage."""
    s, rows = store(), []
    for bid, b in BUILDINGS.items():
        lines = b["customers"] + _neighbour_ids(bid)
        down = sum(_is_down(s.get("ports", x)) for x in lines)
        o = s.get("outages", b["area"]) or {"active": False}
        rows.append({"building_id": bid, "building": b["name"], "area": b["area"], "splitter": b["splitter"],
                     "lines": len(lines), "down": down, "outage_declared": bool(o.get("active")),
                     "outage": o if o.get("active") else None, "proposal": s.get("outage_proposals", bid)})
    return rows


async def sim_building_fault(building_id: str) -> dict[str, Any]:
    """The building splitter fails: the demo customer and most neighbours lose light together."""
    b, s = BUILDINGS[building_id], store()
    hit = b["customers"] + _neighbour_ids(building_id)[:4]
    for x in hit:
        s.update("ports", x, {"status": "down", "los": True, "optical_power_dbm": None, "updated": now()})
    for x in b["customers"]:
        await _notify(x, {"alarm": "loss_of_signal", "port": "down", "at": now()})
    return {"ok": True, "building": b["name"], "lines_down": len(hit)}


def propose_outage(building_id: str, summary: str, source: str) -> dict[str, Any]:
    """Network Ops records a suspected building fault for a human (NOC) to confirm."""
    b = BUILDINGS[building_id]
    prop = {"building_id": building_id, "building": b["name"], "area": b["area"], "splitter": b["splitter"],
            "summary": summary, "source": source, "status": "pending_approval", "at": now()}
    store().set("outage_proposals", building_id, prop)
    return prop


def declare_outage(building_id: str, approved_by: str, cause: str, eta: str) -> dict[str, Any]:
    """A human approved: declare the outage so every caller in that area gets the ETA, not a technician."""
    b, s = BUILDINGS[building_id], store()
    lines = b["customers"] + _neighbour_ids(building_id)
    down = sum(_is_down(s.get("ports", x)) for x in lines)
    o = {"active": True, "cause": cause, "eta": eta, "affected": down, "building": b["name"], "approved_by": approved_by, "declared": now()}
    s.set("outages", b["area"], o)
    s.update("outage_proposals", building_id, {"status": "declared", "approved_by": approved_by})
    return o


def find_customer(customer_id: str | None = None, mobile: str | None = None) -> dict[str, Any] | None:
    s = store()
    if customer_id:
        c = s.get("customers", customer_id.upper().replace(" ", ""))
        if c:
            return c
    if mobile:
        digits = "".join(ch for ch in mobile if ch.isdigit())[-10:]
        for c in s.list("customers"):
            if c.get("mobile") == digits:
                return c
    return None


def _edits(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def near_customers(customer_id: str | None = None, mobile: str | None = None) -> list[dict[str, Any]]:
    """Accounts whose ID or mobile is within two characters of what was heard, or starts with it (6+ characters).
    For a spoken number in a noisy room ("AL7781339" for KL77813390); the caller must still prove who they are."""
    cid = "".join(ch for ch in (customer_id or "").upper() if ch.isalnum())
    mob = "".join(ch for ch in (mobile or "") if ch.isdigit())[-10:]
    out = []
    for c in store().list("customers"):
        for heard, real in ((cid, c.get("id", "")), (mob, c.get("mobile", ""))):
            if len(heard) >= 6 and real and (_edits(heard, real) <= 2 or real.startswith(heard)):
                out.append(c)
                break
    return out


def name_matches(said: str, name: str) -> bool:
    """Does the name the caller gave match the account? Any name word (3+ letters) close to one of the account's."""
    from difflib import SequenceMatcher

    words = lambda t: [w for w in "".join(ch.lower() if ch.isalpha() else " " for ch in t).split() if len(w) >= 3]  # noqa: E731
    return any(SequenceMatcher(None, a, b).ratio() >= 0.8 for a in words(said) for b in words(name))


def line_status(customer_id: str) -> dict[str, Any]:
    p = store().get("ports", customer_id) or {}
    power = p.get("optical_power_dbm")
    return {
        "port": p.get("status", "unknown"),
        "loss_of_signal": p.get("los"),
        "optical_power_dbm": power,
        "optical_power": "none" if power is None else ("low" if power < LOW_OPTICAL_DBM else "normal"),
        "checked_at": now(),
    }


def area_outage(customer_id: str) -> dict[str, Any]:
    c = store().get("customers", customer_id) or {}
    o = store().get("outages", c.get("area", "")) or {"active": False}
    return {"area": c.get("locality"), **o}


def account(customer_id: str) -> dict[str, Any]:
    return store().get("accounts", customer_id) or {"status": "unknown"}


# ---- line watchers: the live agent subscribes, the simulated OLT notifies ----
Watcher = Callable[[dict[str, Any]], Awaitable[None]]
_watchers: dict[str, list[Watcher]] = {}


def watch(customer_id: str, cb: Watcher) -> Callable[[], None]:
    _watchers.setdefault(customer_id, []).append(cb)
    return lambda: _watchers.get(customer_id, []).remove(cb) if cb in _watchers.get(customer_id, []) else None


async def _notify(customer_id: str, event: dict[str, Any]) -> None:
    for cb in list(_watchers.get(customer_id, [])):
        try:
            await cb(event)
        except Exception:  # a dead listener must not stop the alarm reaching others
            pass


async def sim_unplug(customer_id: str) -> dict[str, Any]:
    """The customer's patch cord is pulled: the OLT sees the line drop."""
    store().update("ports", customer_id, {"status": "down", "los": True, "optical_power_dbm": None, "updated": now()})
    event = {"alarm": "loss_of_signal", "port": "down", "at": now()}
    await _notify(customer_id, event)
    return event


async def sim_replug(customer_id: str, optical_power_dbm: float = -18.3) -> dict[str, Any]:
    store().update("ports", customer_id, {"status": "up", "los": False, "optical_power_dbm": optical_power_dbm, "updated": now()})
    event = {"alarm": "cleared", "port": "up", "optical_power_dbm": optical_power_dbm, "at": now()}
    await _notify(customer_id, event)
    return event


def reactivation_request(customer_id: str) -> dict[str, Any]:
    """Raise a reactivation once payment is made (the payment itself happens in the customer's UPI app)."""
    store().update("accounts", customer_id, {"reactivation": {"requested": now(), "on_payment": True}})
    return {"ok": True, "message": "service restores automatically within 15 minutes of the ₹ payment"}


def cancel_reactivation(customer_id: str) -> dict[str, Any]:
    """Undo a reactivation request raised on this call (SOP-03 §4)."""
    store().update("accounts", customer_id, {"reactivation": {"cancelled": now()}})
    return {"ok": True}


def sim_payment(customer_id: str) -> dict[str, Any]:
    """The caller pays in their UPI app during the call: billing shows it as processing until it settles (SOP-03 §2)."""
    acc = account(customer_id)
    amount = acc.get("due_inr") or (acc.get("last_payment") or {}).get("amount_inr")
    payment = {"status": "processing", "amount_inr": amount, "date": now()[:10], "method": "UPI", "received": now()}
    store().update("accounts", customer_id, {"last_payment": payment})
    return {"ok": True, "last_payment": payment}


# allow `asyncio.run(sim_unplug(...))` from scripts
__all__ = ["seed", "find_customer", "line_status", "area_outage", "account", "watch", "sim_unplug", "sim_replug",
           "reactivation_request", "cancel_reactivation", "sim_payment", "neighbourhood", "area_health",
           "sim_building_fault", "propose_outage", "declare_outage", "building_of", "BUILDINGS", "asyncio"]
