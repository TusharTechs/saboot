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
]

DEMO_OUTAGES = {"uppal": {"active": True, "cause": "fibre cut on the main feeder near Uppal ring road", "eta": "today, 6 PM", "affected": 214}}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def seed() -> None:
    s = store()
    for c in DEMO_CUSTOMERS:
        c = dict(c)
        port, account = c.pop("port"), c.pop("account")
        s.set("customers", c["id"], c)
        s.set("ports", c["id"], {**port, "updated": now()})
        s.set("accounts", c["id"], account)
    for area in {c["area"] for c in DEMO_CUSTOMERS}:
        s.set("outages", area, DEMO_OUTAGES.get(area, {"active": False}))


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
           "reactivation_request", "cancel_reactivation", "sim_payment", "asyncio"]
