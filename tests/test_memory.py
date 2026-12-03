"""Remembering callers: case history drives the repeat-fault rule; remembered facts only personalise."""
import asyncio

from saboot import call, isp, knowledge, ledger, memory, rules
from saboot.store import use_memory_store

RAJESH = "HY62039915"  # had a loose patch cord reseated 10 days ago (seeded case C-HIST01)


def setup_function():
    use_memory_store()
    isp.seed()


def new_call():
    async def send(_):
        pass

    async def audio(_):
        pass

    return call.Call(send, audio)


def checks(c, cust):
    async def go():
        r = await c.run_tool("find_customer", {"customer_id": cust}, "1")
        for t in ("check_line", "check_account", "check_area_outage"):
            await c.run_tool(t, {}, t)
        return r, await c.run_tool("assess_case", {}, "a")
    return asyncio.run(go())


def test_history_finds_the_earlier_reseat():
    h = memory.case_history(RAJESH)
    assert h and h[0]["case_id"] == "C-HIST01" and h[0]["days_ago"] == 10 and h[0]["fixed_by"] == ["reseat_patch_cord"]


def test_repeat_fault_within_14_days_goes_to_a_technician():
    asyncio.run(isp.sim_unplug(RAJESH))
    c = new_call()
    found, v = checks(c, RAJESH)
    assert found["previous_cases"][0]["case_id"] == "C-HIST01"
    assert v["fault_class"] == "device_or_fibre" and v["needs_human"]
    assert "10 days ago" in " ".join(v["reasons"]) and "SOP-02 §1" in v["next_step"]


def test_first_time_cable_fault_is_still_a_home_fix():
    asyncio.run(isp.sim_unplug("HY51207744"))  # no history
    _, v = checks(new_call(), "HY51207744")
    assert v["fault_class"] == "customer_side"


def test_old_history_does_not_count():
    ev = {"network": {"port": "down", "loss_of_signal": True, "optical_power": "none"}, "billing": {"status": "active"},
          "outage": {"active": False}, "tests": [],
          "history": {"cases": [{"case_id": "X", "days_ago": 20, "fault_class": "customer_side", "fixed_by": ["reseat_patch_cord"]}]}}
    assert rules.classify(ev)["fault_class"] == "customer_side"


def test_remembered_facts_personalise_but_never_decide():
    c = new_call()
    found, v = checks(c, RAJESH)  # line healthy now: memory must not change the verdict
    assert any("hall" in f for f in found["remembered_about_caller"])
    assert v["fault_class"] == "customer_side" and v["confidence"] == "low"
    src = {e["source"] for e in ledger.get(c.case_id)["entries"]}
    assert {"memory", "history"} <= src


def test_remember_and_recall_locally():
    asyncio.run(memory.remember("HY51207744", ["Prefers Tamil-English mix; elderly father answers the landline."]))
    assert any("Tamil" in f for f in asyncio.run(memory.recall("HY51207744")))


def test_demo_reset_restores_exactly_the_demo_facts():
    """A technician booked on one demo take must not be "remembered" on the next."""
    asyncio.run(memory.remember("HY62039915", ["A technician visit was booked for 4-6 PM today."]))
    assert any("technician" in f for f in asyncio.run(memory.recall("HY62039915")))
    memory.reset_demo()
    assert asyncio.run(memory.recall("HY62039915")) == memory.DEMO_FACTS["HY62039915"]
    assert set(memory.DEMO_FACTS) == {"HY20481733", "HY39100581", "TS44661234", "KL77813390", "HY62039915", "HY51207744"}


def test_eval_and_test_calls_do_not_teach_memory_bank(monkeypatch):
    learned = []

    async def fake_learn(cust, transcript):
        learned.append(cust)
    monkeypatch.setattr(memory, "learn_from_call", fake_learn)
    c = new_call()
    c.customer_id, c.transcript, c.learn = "HY20481733", [("caller", "band hai")], False

    async def go():
        c.close()
        await asyncio.sleep(0)
    asyncio.run(go())
    assert learned == []


def test_transcript_turns_are_merged_for_memory():
    c = new_call()
    for role, t in (("caller", "Internet "), ("caller", "band hai"), ("agent", "Customer ID?"), ("caller", "HY39100581")):
        c.add_transcript(role, t)
    assert c.transcript == [("caller", "Internet band hai"), ("agent", "Customer ID?"), ("caller", "HY39100581")]


def test_dispatch_policy_lists_the_repeat_clause():
    assert "within 14 days" in knowledge.get("SOP-02 §1").text
