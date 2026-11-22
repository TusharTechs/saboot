import asyncio

from saboot import isp, ledger, rules
from saboot.store import use_memory_store


def setup_function():
    use_memory_store()
    isp.seed()


def case_with(customer_id):
    cid = ledger.open_case(customer_id)
    ledger.add(cid, "observation", "line", "network", isp.line_status(customer_id))
    ledger.add(cid, "observation", "billing", "billing", isp.account(customer_id))
    ledger.add(cid, "observation", "outage", "outage", isp.area_outage(customer_id))
    return cid


def test_billing_suspended_with_healthy_line():
    v = rules.classify(ledger.evidence(case_with("HY20481733")))
    assert v["fault_class"] == "account_billing"
    assert v["confidence"] == "high"
    assert any("failed" in r for r in v["reasons"])


def test_area_outage_wins():
    v = rules.classify(ledger.evidence(case_with("KL77813390")))
    assert v["fault_class"] == "area_outage"
    assert "6 PM" in v["next_step"]


def test_weak_light_needs_a_technician():
    v = rules.classify(ledger.evidence(case_with("TS44661234")))
    assert v["fault_class"] == "device_or_fibre"
    assert v["needs_human"]


def test_unplugged_is_customer_side_until_reseat_fails():
    asyncio.run(isp.sim_unplug("HY39100581"))
    cid = case_with("HY39100581")
    assert rules.classify(ledger.evidence(cid))["fault_class"] == "customer_side"
    ledger.add(cid, "test", "reseat", "caller", {"name": "reseat_patch_cord", "result": "fail"})
    assert rules.classify(ledger.evidence(cid))["fault_class"] == "device_or_fibre"


def test_conflicting_camera_and_network_is_insufficient_evidence():
    cid = case_with("HY39100581")
    ledger.add(cid, "observation", "camera", "camera", {"pon": "on", "los": "red", "internet": "off", "confidence": 0.9})
    v = rules.classify(ledger.evidence(cid))
    assert v["fault_class"] == "insufficient_evidence"
    assert v["needs_human"]


def test_low_confidence_photo_is_not_a_conflict():
    cid = case_with("HY39100581")
    ledger.add(cid, "observation", "camera", "camera", {"pon": "on", "los": "red", "confidence": 0.3})
    assert rules.classify(ledger.evidence(cid))["fault_class"] == "customer_side"


def test_watchers_hear_the_alarm():
    heard = []

    async def cb(e):
        heard.append(e)

    stop = isp.watch("HY39100581", cb)
    asyncio.run(isp.sim_unplug("HY39100581"))
    stop()
    asyncio.run(isp.sim_replug("HY39100581"))
    assert len(heard) == 1 and heard[0]["alarm"] == "loss_of_signal"


def test_find_customer_by_mobile():
    assert isp.find_customer(mobile="+91 98490 11327")["id"] == "HY20481733"


def test_tools_use_verified_customer_not_model_typed_id():
    import asyncio
    from saboot import call, ledger

    sent = []

    async def send(ev):
        sent.append(ev)

    async def audio(_):
        pass

    async def run():
        c = call.Call(send, audio)
        c.case_id = ledger.open_case()
        early = await c.run_tool("check_account", {"customer_id": "HY20481733"}, "1")
        assert early["ok"] is False  # not verified yet
        await c.run_tool("find_customer", {"customer_id": "HY20481733"}, "2")
        acc = await c.run_tool("check_account", {"customer_id": "HY2041733"}, "3")  # digit dropped
        assert acc["status"] == "suspended"

    asyncio.run(run())


def test_markers_split_across_transcript_chunks_are_dropped():
    from saboot.call import clean_transcript

    class C:
        pass

    c = C()
    out = "".join(clean_transcript(c, x) for x in ["Theek hai. <no", " speech>", " Aur {pa", "use} batao."])
    assert out == "Theek hai.  Aur  batao."
