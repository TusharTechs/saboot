"""Evidence ledger: every case keeps what the caller claimed, what was observed
(network, billing, outage feed, camera), the hypotheses, the tests and the verdict,
separately and in order. The agent reasons over it; the dispatcher reads it.
"""
from __future__ import annotations

import uuid
from typing import Any, Literal

from .isp import now
from .store import store

Kind = Literal["claim", "observation", "policy", "hypothesis", "test", "verdict", "action"]  # policy = cited company knowledge


def open_case(customer_id: str | None = None) -> str:
    case_id = "C-" + uuid.uuid4().hex[:6].upper()
    store().set("cases", case_id, {"customer_id": customer_id, "opened": now(), "status": "open", "entries": [], "verdict": None})
    return case_id


def get(case_id: str) -> dict[str, Any]:
    return store().get("cases", case_id) or {"entries": []}


def add(case_id: str, kind: Kind, text: str, source: str = "", data: dict[str, Any] | None = None) -> dict[str, Any]:
    entry = {"t": now(), "kind": kind, "source": source, "text": text, "data": data or {}}
    case = get(case_id)
    case.setdefault("entries", []).append(entry)
    store().update("cases", case_id, {"entries": case["entries"]})
    return entry


def update(case_id: str, **fields: Any) -> None:
    store().update("cases", case_id, fields)


def latest(case_id: str, source: str) -> dict[str, Any] | None:
    """Most recent observation data from a source (network, billing, outage, camera)."""
    for e in reversed(get(case_id).get("entries", [])):
        if e["kind"] == "observation" and e["source"] == source:
            return e["data"]
    return None


def tests(case_id: str) -> list[dict[str, Any]]:
    return [e["data"] for e in get(case_id).get("entries", []) if e["kind"] == "test"]


def evidence(case_id: str) -> dict[str, Any]:
    return {
        "network": latest(case_id, "network"),
        "billing": latest(case_id, "billing"),
        "outage": latest(case_id, "outage"),
        "camera": latest(case_id, "camera"),
        "neighbourhood": latest(case_id, "neighbourhood"),
        "history": latest(case_id, "history"),
        "tests": tests(case_id),
    }
