"""Deterministic fault classification from the evidence ledger.

Gemini listens, asks, looks and explains; this code decides the fault class, so the
same evidence always gives the same answer and every verdict can be audited.

Classes:
  area_outage            known outage in the caller's area: no visit, give the ETA
  account_billing        line is fine but the account is suspended (e.g. failed payment)
  customer_side          something the caller can fix: patch cord, power, router restart, Wi-Fi
  device_or_fibre        weak or no light even after the caller's fix: needs a technician
  suspected_area_fault   the caller's line and 2+ neighbours on the same splitter dropped together, with no
                         outage declared yet: not the caller's cable, no visit for their flat; alert Network Ops
  insufficient_evidence  sources disagree or are missing: ask, look again, or hand to a human
"""
from __future__ import annotations

from typing import Any

LOW_OPTICAL_DBM = -27.0
BUILDING_FAULT_MIN_NEIGHBOURS = 2  # other lines on the caller's splitter down at the same time
REPEAT_WINDOW_DAYS = 14  # a reseat-fixed fault that returns within this many days needs a technician (SOP-02 §1)


def _test_failed(tests: list[dict[str, Any]], name: str) -> bool:
    return any(t.get("name") == name and t.get("result") == "fail" for t in tests)


def _test_passed(tests: list[dict[str, Any]], name: str) -> bool:
    return any(t.get("name") == name and t.get("result") == "pass" for t in tests)


def conflicts(ev: dict[str, Any]) -> list[str]:
    net, cam = ev.get("network"), ev.get("camera")
    out: list[str] = []
    if not net or not cam or cam.get("confidence", 1) < 0.6:
        return out
    los_seen = cam.get("los") in ("red", "red_blinking")
    if los_seen and net.get("port") == "up" and net.get("optical_power") == "normal":
        out.append("camera shows LOS red but the network sees a healthy line")
    if cam.get("los") == "off" and cam.get("pon") == "on" and net.get("port") == "down":
        out.append("camera shows the router connected but the network sees the port down")
    return out


def classify(ev: dict[str, Any]) -> dict[str, Any]:
    net, bill, outage, cam, tests = ev.get("network"), ev.get("billing"), ev.get("outage"), ev.get("camera"), ev.get("tests") or []
    reasons: list[str] = []

    if outage and outage.get("active"):
        return {
            "fault_class": "area_outage", "confidence": "high",
            "reasons": [f"active outage in {outage.get('area')}: {outage.get('cause')}"],
            "next_step": f"Tell the caller it's an area outage, expected fix {outage.get('eta')}. No technician visit.",
            "needs_human": False,
        }

    if net is None:
        return {"fault_class": "insufficient_evidence", "confidence": "low", "reasons": ["line not checked yet"],
                "next_step": "Check the line status first.", "needs_human": False}

    nb = ev.get("neighbourhood")
    if nb and nb.get("others_down", 0) >= BUILDING_FAULT_MIN_NEIGHBOURS and (net.get("port") == "down" or net.get("loss_of_signal")):
        return {"fault_class": "suspected_area_fault", "confidence": "high",
                "reasons": ["the caller's line is down",
                            f"{nb['others_down']} of {nb['others']} other lines on the same splitter at {nb.get('building')} are down too",
                            "no outage declared yet"],
                "next_step": "Tell the caller several connections in their building went down together, so it is a building-level fault: "
                             "nothing to fix at home and no technician for their flat. Report it with report_to_network_ops, then tell "
                             "them the network team has it and they will hear the fix time.",
                "needs_human": True}

    found = conflicts(ev)
    if found:
        return {"fault_class": "insufficient_evidence", "confidence": "low", "reasons": found,
                "next_step": "Say the sources disagree. Ask for a fresh, closer photo of the router lights; if they still disagree, hand to a dispatcher.",
                "needs_human": True}

    if bill and bill.get("status") == "suspended":
        reasons.append("account suspended")
        lp = bill.get("last_payment") or {}
        if lp.get("status") == "processing":
            reasons += [f"payment of ₹{lp.get('amount_inr')} received today and still processing"]
            if net.get("port") == "up":
                reasons.append("line is up with normal light")
            return {"fault_class": "account_billing", "confidence": "high", "reasons": reasons,
                    "next_step": "Tell the caller the payment has reached LineOne and is processing; service restores automatically within 30 minutes of settlement (SOP-03 §2). No new payment, no visit.",
                    "needs_human": False}
        if lp.get("status") == "failed":
            reasons.append(f"last payment of ₹{lp.get('amount_inr')} on {lp.get('date')} failed")
        if net.get("port") == "up":
            reasons.append("line is up with normal light")
        return {"fault_class": "account_billing", "confidence": "high" if net.get("port") == "up" else "medium", "reasons": reasons,
                "next_step": "Explain the bill is pending. With the caller's yes, raise a reactivation that completes on payment. No visit.",
                "needs_human": False}

    line_down = net.get("port") == "down" or net.get("loss_of_signal")
    if line_down:
        if net.get("optical_power") == "low":
            return {"fault_class": "device_or_fibre", "confidence": "high",
                    "reasons": [f"weak light at the line ({net.get('optical_power_dbm')} dBm, below {LOW_OPTICAL_DBM} dBm)"],
                    "next_step": "Explain a technician is needed. Prepare a field visit for dispatcher approval with the evidence.",
                    "needs_human": True}
        prior = [h for h in (ev.get("history") or {}).get("cases", [])
                 if h.get("fault_class") == "customer_side" and "reseat_patch_cord" in (h.get("fixed_by") or [])
                 and h.get("days_ago", 99) <= REPEAT_WINDOW_DAYS]
        if prior:
            return {"fault_class": "device_or_fibre", "confidence": "medium",
                    "reasons": ["no light from the router",
                                f"the same fault was fixed by a reseat {prior[0]['days_ago']} days ago (case {prior[0]['case_id']}) and is back"],
                    "next_step": "Tell the caller this came back after the last fix, so the patch cord or connector needs replacing: no "
                                 "more home fixes. Prepare a field visit for dispatcher approval (SOP-02 §1, repeat fault).",
                    "needs_human": True}
        if _test_failed(tests, "reseat_patch_cord"):
            return {"fault_class": "device_or_fibre", "confidence": "medium",
                    "reasons": ["no light from the router", "reseating the patch cord did not bring the line back"],
                    "next_step": "Prepare a field visit for dispatcher approval with the evidence.", "needs_human": True}
        reasons = ["no light reaching the network from the router"]
        if cam and cam.get("los") in ("red", "red_blinking"):
            reasons.append("camera shows LOS red")
        if cam and cam.get("power") == "off":
            reasons.append("router looks powered off")
        return {"fault_class": "customer_side", "confidence": "medium", "reasons": reasons,
                "next_step": "Guide the caller to check router power and firmly reseat the green fibre patch cord (never look into the cable end), then re-check the line.",
                "needs_human": False}

    # line up, account fine, no outage
    if _test_passed(tests, "reseat_patch_cord") or _test_passed(tests, "router_restart"):
        return {"fault_class": "customer_side", "confidence": "high", "reasons": ["line is up again after the caller's fix"],
                "next_step": "Confirm the internet works for the caller, then close the ticket.", "needs_human": False}
    return {"fault_class": "customer_side", "confidence": "low",
            "reasons": ["line, account and area are all fine"],
            "next_step": "Likely Wi-Fi or a device: guide a router restart and test on another device.",
            "needs_human": False}
