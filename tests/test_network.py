"""Building-level faults: neighbours on the same splitter, Network Ops proposals, NOC declarations."""
import asyncio

from saboot import call, isp, ledger, rules
from saboot.store import use_memory_store

CALLER = "HY51207744"  # Sri Sai Towers, Kondapur


def setup_function():
    use_memory_store()
    isp.seed()


def new_call():
    sent = []

    async def send(ev):
        sent.append(ev)

    async def audio(_):
        pass

    return call.Call(send, audio), sent


def evidence_after_checks(c):
    async def go():
        await c.run_tool("find_customer", {"customer_id": CALLER}, "1")
        for t in ("check_line", "check_account", "check_area_outage"):
            await c.run_tool(t, {}, t)
        return await c.run_tool("assess_case", {}, "a")
    return asyncio.run(go())


def test_every_demo_customer_has_a_building_with_healthy_neighbours():
    for cust in ("HY20481733", "HY39100581", "TS44661234", CALLER):
        nb = isp.neighbourhood(cust)
        assert nb["building"] and nb["others"] >= 4 and nb["others_down"] == 0, (cust, nb)
    assert isp.neighbourhood("KL77813390")["others_down"] == 6  # Uppal: declared outage, neighbours down too


def test_single_line_down_is_still_the_callers_fix():
    asyncio.run(isp.sim_unplug(CALLER))
    c, _ = new_call()
    v = evidence_after_checks(c)
    assert v["fault_class"] == "customer_side"


def test_building_fault_is_not_the_callers_cable():
    asyncio.run(isp.sim_building_fault("kdp-srisai"))
    c, sent = new_call()
    v = evidence_after_checks(c)
    assert v["fault_class"] == "suspected_area_fault" and v["needs_human"]
    assert "4 of 7" in " ".join(v["reasons"]) and "report_to_network_ops" in v["next_step"]
    nb = [e for e in ledger.get(c.case_id)["entries"] if e["source"] == "neighbourhood"]
    assert nb and nb[0]["data"]["others_down"] == 4


def test_declared_outage_beats_the_building_fault():
    asyncio.run(isp.sim_building_fault("kdp-srisai"))
    isp.declare_outage("kdp-srisai", approved_by="NOC: Ravi", cause="splitter KDP-OLT2-S11 failed", eta="today, 8 PM")
    c, _ = new_call()
    v = evidence_after_checks(c)
    assert v["fault_class"] == "area_outage" and "8 PM" in v["next_step"]


def test_report_files_a_proposal_when_no_ops_agent_is_configured(monkeypatch):
    monkeypatch.delenv("OPS_NETWORK_A2A_URL", raising=False)
    asyncio.run(isp.sim_building_fault("kdp-srisai"))
    c, _ = new_call()
    evidence_after_checks(c)
    r = asyncio.run(c.run_tool("report_to_network_ops", {"summary": "4 neighbours down"}, "r"))
    assert r["ok"] and r["status"] == "filed for NOC approval"
    row = next(x for x in isp.area_health() if x["building_id"] == "kdp-srisai")
    assert row["down"] == 5 and row["proposal"]["status"] == "pending_approval" and not row["outage_declared"]


def test_rules_need_two_neighbours():
    ev = {"network": {"port": "down", "loss_of_signal": True, "optical_power": "none"},
          "billing": {"status": "active"}, "outage": {"active": False},
          "neighbourhood": {"others": 7, "others_down": 1, "building": "X"}, "tests": []}
    assert rules.classify(ev)["fault_class"] == "customer_side"
    ev["neighbourhood"]["others_down"] = 2
    assert rules.classify(ev)["fault_class"] == "suspected_area_fault"


def test_a_second_visit_request_is_not_a_second_ticket():
    """Live test: the model fired request_field_visit twice; only one request may reach the dispatcher."""
    async def go():
        c, _ = new_call()
        await c.run_tool("find_customer", {"customer_id": "TS44661234"}, "1")
        assert await c.run_tool("request_field_visit", {"summary": "weak light"}, "v1") is None
        again = await c.run_tool("request_field_visit", {"summary": "weak light"}, "v2")
        assert again["already_requested"] and c.pending["dispatch"][0] == "v1"
        visits = [e for e in ledger.get(c.case_id)["entries"] if "field visit requested" in e["text"]]
        assert len(visits) == 1
    asyncio.run(go())


def test_a_building_verdict_files_the_ops_report_in_code_once():
    """Live eval: the agent told the caller it was a building fault but never called report_to_network_ops."""
    import asyncio

    from saboot import call, isp, ledger

    isp.seed()

    async def go():
        await isp.sim_building_fault("kdp-srisai")
        sent = []

        async def send(ev):
            sent.append(ev)

        c = call.Call(send, lambda b: asyncio.sleep(0))
        await c.run_tool("find_customer", {"customer_id": "HY51207744"}, "1")
        for t in ("check_line", "check_account", "check_area_outage"):
            await c.run_tool(t, {}, t)
        await c._run_tool("assess_case", {}, "a")
        assert c.stage == "building"
        await c._ops_report  # filed without the model asking
        again = await c.run_tool("report_to_network_ops", {"summary": "LOS red"}, "r")
        c.close()
        return c, again

    c, again = asyncio.run(go())
    reports = [e for e in ledger.get(c.case_id)["entries"] if e["kind"] == "action" and "Network Ops" in e["text"]]
    assert len(reports) == 1 and again["already_reported"]
    assert isp.area_health() and any((b.get("proposal") or {}).get("status") == "pending_approval" for b in isp.area_health())
