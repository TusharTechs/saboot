"""Knowledge grounding, disputed payments, undo, and hand-off to a person."""
import asyncio
import json

from saboot import call, isp, knowledge, ledger, rules
from saboot.store import use_memory_store


def setup_function():
    use_memory_store()
    isp.seed()


def new_call():
    sent = []

    async def send(ev):
        sent.append(ev)

    async def audio(_):
        pass

    c = call.Call(send, audio)
    return c, sent


def run(coro):
    return asyncio.run(coro)


# ---------- knowledge ----------
def test_every_document_section_is_citable():
    secs = knowledge.sections()
    assert len(secs) >= 25
    cites = [s.cite for s in secs]
    assert len(cites) == len(set(cites))
    assert all(s.text for s in secs)


def test_search_finds_the_policy_that_decides():
    cases = {
        "LOS red after reseating the patch cord, can we send a technician": "SOP-02 §1",
        "customer says I already paid but account is suspended": "SOP-03 §2",
        "customer is angry and wants a manager": "SOP-05 §1",
        "can the customer look into the fibre cable end": "SAFE-01 §1",
        "ONT-G2 fibre light red": "RM-G2",
        "outage lasted more than a day, refund": "SOP-04 §2",
    }
    for q, want in cases.items():
        got = [p["cite"] for p in knowledge.search(q)["passages"]]
        assert any(c.startswith(want) for c in got), (q, got)


def test_search_tool_writes_a_cited_policy_entry():
    async def go():
        c, sent = new_call()
        r = await c.run_tool("search_knowledge", {"query": "payment made but not reflected"}, "1")
        assert r["backend"] == "local" and r["passages"]
        entry = ledger.get(c.case_id)["entries"][-1]
        assert entry["kind"] == "policy" and "SOP-03" in entry["text"]
        assert entry["data"]["passages"][0]["cite"]
    run(go())


def test_rag_engine_failure_falls_back_to_local(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "rag_engine")
    monkeypatch.setenv("RAG_CORPUS", "projects/p/locations/us-central1/ragCorpora/1")

    def boom(*_):
        raise RuntimeError("no network")

    monkeypatch.setattr(knowledge, "_rag_engine", boom)
    r = knowledge.search("LOS red")
    assert r["backend"].startswith("local (rag_engine failed") and r["passages"]


# ---------- "maine pay kiya tha" ----------
def test_payment_processing_is_billing_with_no_visit():
    isp.sim_payment("HY20481733")
    cid = ledger.open_case("HY20481733")
    for src, data in (("network", isp.line_status("HY20481733")), ("billing", isp.account("HY20481733")), ("outage", isp.area_outage("HY20481733"))):
        ledger.add(cid, "observation", src, src, data)
    v = rules.classify(ledger.evidence(cid))
    assert v["fault_class"] == "account_billing" and not v["needs_human"]
    assert "SOP-03 §2" in v["next_step"] and "processing" in " ".join(v["reasons"])


def test_recheck_after_dispute_uses_the_fresh_billing_record():
    async def go():
        c, _ = new_call()
        await c.run_tool("find_customer", {"customer_id": "HY20481733"}, "1")
        first = await c.run_tool("check_account", {}, "2")
        assert first["last_payment"]["status"] == "failed"
        isp.sim_payment("HY20481733")  # caller pays in UPI, then says "maine pay kiya tha"
        burst = await c.run_tool("check_account", {}, "2b")  # model re-fires the check before the caller speaks
        assert burst["last_payment"]["status"] == "failed"  # served from the last result, no new ledger entry
        c.heard_caller()
        await c.run_tool("record_claim", {"text": "maine pay kiya tha", "mood": "frustrated"}, "3")
        again = await c.run_tool("check_account", {}, "4")  # re-check after the caller spoke: fresh
        assert again["last_payment"]["status"] == "processing"
        await c.run_tool("check_line", {}, "5")
        await c.run_tool("check_area_outage", {}, "6")
        v = await c.run_tool("assess_case", {}, "7")
        assert v["fault_class"] == "account_billing" and "processing" in " ".join(v["reasons"])
    run(go())


# ---------- read-back, then the caller's yes (enforced in code) ----------
async def billing_call():
    c, _ = new_call()
    await c.run_tool("find_customer", {"customer_id": "HY20481733"}, "1")
    for t in ("check_line", "check_account", "check_area_outage", "assess_case"):
        await c.run_tool(t, {}, t)
    return c


def test_model_cannot_confirm_for_the_caller():
    """Live test bug: the model set caller_confirmed=true while still asking. The flag alone must not act."""
    async def go():
        c = await billing_call()
        r = await c.run_tool("request_reactivation", {"caller_confirmed": True}, "2")
        assert r["ok"] is False and r["readback_required"]
        again = await c.run_tool("request_reactivation", {"caller_confirmed": True}, "3")  # no caller turn in between
        assert again["ok"] is False and "reactivation" not in isp.account("HY20481733")
    run(go())


def test_reactivation_after_readback_and_yes():
    async def go():
        c = await billing_call()
        assert (await c.run_tool("request_reactivation", {}, "2"))["readback_required"]
        c.agent_spoke()  # agent reads it back
        c.heard_caller()  # caller: "haan"
        r = await c.run_tool("request_reactivation", {"caller_confirmed": True}, "3")
        assert r["ok"] and isp.account("HY20481733")["reactivation"]["on_payment"]
    run(go())


def test_a_yes_before_the_readback_is_spoken_does_not_count():
    """Live run: the caller's "reactivate kar do" landed while the read-back was still being generated."""
    async def go():
        c = await billing_call()
        assert (await c.run_tool("request_reactivation", {}, "2"))["readback_required"]
        c.heard_caller()  # "haan" to the earlier question, before hearing the read-back
        r = await c.run_tool("request_reactivation", {"caller_confirmed": True}, "3")
        assert r["ok"] is False and r["readback_required"]
        c.agent_spoke(); c.agent_turn_ended()
        c.heard_caller()
        assert (await c.run_tool("request_reactivation", {"caller_confirmed": True}, "4"))["ok"]
    run(go())


def test_no_reactivation_while_a_payment_is_processing():
    async def go():
        c = await billing_call()
        isp.sim_payment("HY20481733")
        r = await c.run_tool("request_reactivation", {"caller_confirmed": True}, "2")
        assert r["ok"] is False and "SOP-03 §2" in r["problem"]
    run(go())


def test_undo_needs_a_readback_then_cancels_the_reactivation():
    async def go():
        c = await billing_call()
        await c.run_tool("request_reactivation", {}, "2")
        c.agent_spoke(); c.agent_turn_ended()
        c.heard_caller()
        assert (await c.run_tool("request_reactivation", {"caller_confirmed": True}, "3"))["ok"]
        first = await c.run_tool("undo_last_action", {"caller_confirmed": True}, "4")  # caller asked, agent must read back
        assert first["readback_required"] and first["will_undo"] == "the reactivation request"
        c.agent_spoke(); c.agent_turn_ended()
        c.heard_caller()  # caller: "haan, cancel karo"
        u = await c.run_tool("undo_last_action", {"caller_confirmed": True}, "5")
        assert u == {"ok": True, "undone": "reactivation request"}
        assert "cancelled" in isp.account("HY20481733")["reactivation"]
        assert (await c.run_tool("undo_last_action", {"caller_confirmed": True}, "6"))["ok"] is False  # nothing left
    run(go())


def test_undo_withdraws_a_pending_field_visit():
    async def go():
        c, _ = new_call()
        await c.run_tool("find_customer", {"customer_id": "TS44661234"}, "1")
        assert await c.run_tool("request_field_visit", {"summary": "weak light"}, "2") is None  # waits for dispatcher
        assert ledger.get(c.case_id)["status"] == "awaiting_approval"
        assert (await c.run_tool("undo_last_action", {"caller_confirmed": True}, "3"))["readback_required"]
        c.agent_spoke(); c.agent_turn_ended()
        c.heard_caller()
        u = await c.run_tool("undo_last_action", {"caller_confirmed": True}, "4")
        assert u["undone"] == "field visit request"
        case = ledger.get(c.case_id)
        assert case["status"] == "open" and case["dispatch_decision"]["cancelled"]
        assert "dispatch" not in c.pending
    run(go())


# ---------- hand-off and mood ----------
def test_two_upset_turns_prompt_a_handoff():
    async def go():
        c, _ = new_call()
        assert "note" not in await c.run_tool("record_claim", {"text": "teen din se band hai", "mood": "frustrated"}, "1")
        r = await c.run_tool("record_claim", {"text": "koi sunta hi nahi", "mood": "angry"}, "2")
        assert "SOP-05" in r["note"]
    run(go())


def test_handoff_marks_the_case_for_a_person():
    async def go():
        c, sent = new_call()
        r = await c.run_tool("handoff_to_human", {"reason": "caller_asked", "mood": "angry", "summary": "wants a manager"}, "1")
        assert r["ok"]
        case = ledger.get(c.case_id)
        assert case["status"] == "handoff" and case["handoff"]["reason"] == "caller_asked"
        assert any(e["type"] == "handoff" for e in sent)
    run(go())


def test_language_is_recorded():
    async def go():
        c, sent = new_call()
        await c.run_tool("set_language", {"language": "tanglish"}, "1")
        assert ledger.get(c.case_id)["language"] == "tanglish"
        assert {"type": "language", "language": "tanglish"} in sent
    run(go())


def test_new_tools_are_declared_to_the_model():
    names = {t.name for t in call.TOOLS}
    assert {"search_knowledge", "undo_last_action", "handoff_to_human", "set_language"} <= names
    assert "Tamil" in call.SYSTEM and "search_knowledge" in call.SYSTEM


def test_compensation_question_finds_the_outage_credit_policy():
    """Live test miss: 'compensation for downtime' found nothing; the policy says 'credit' and 'outage'."""
    assert knowledge.search("compensation for downtime")["passages"][0]["cite"] == "SOP-04 §2"


def test_bookkeeping_tools_do_not_make_the_agent_talk():
    """Live test bug: the agent narrated ('waiting for the customer ID') after record_claim/set_language returned."""
    sent = []

    class FakeSession:
        async def send_tool_response(self, function_responses):
            sent.extend(function_responses)

    class FC:
        def __init__(self, name, args):
            self.name, self.args, self.id = name, args, name

    async def go():
        c, _ = new_call()
        c.session = FakeSession()
        c.agent_spoke(4800)  # the agent is already answering the caller
        await c.on_tool(FC("set_language", {"language": "tamil"}))
        await c.on_tool(FC("record_claim", {"text": "band hai", "mood": "angry"}))
        await c.on_tool(FC("record_claim", {"text": "koi sunta nahi", "mood": "angry"}))  # upset twice: agent must act
    run(go())
    from google.genai import types
    assert sent[0].scheduling == types.FunctionResponseScheduling.SILENT
    assert sent[1].scheduling == types.FunctionResponseScheduling.SILENT
    assert sent[2].scheduling == types.FunctionResponseScheduling.WHEN_IDLE


def test_bookkeeping_before_speaking_still_gives_the_agent_a_turn(monkeypatch):
    """Live eval: the model filed record_claim + set_language right after the complaint and, with SILENT answers,
    never asked for the customer ID."""
    monkeypatch.setattr(call, "MUTE_WAIT_S", 0.2)
    sent = []

    class FakeSession:
        async def send_tool_response(self, function_responses):
            sent.extend(function_responses)

    class FC:
        def __init__(self, name, args):
            self.name, self.args, self.id = name, args, name

    async def go():
        c, _ = new_call()
        c.session = FakeSession()
        await c.on_tools([FC("set_language", {"language": "hinglish"}), FC("record_claim", {"text": "band hai"})])
    run(go())
    from google.genai import types
    assert [r.scheduling for r in sent] == [types.FunctionResponseScheduling.WHEN_IDLE] * 2


def test_rules_engine_pushes_the_verdict_when_the_model_stalls(monkeypatch):
    """Live test bug: after the three background checks the model sometimes never called assess_case and went silent."""
    monkeypatch.setattr(call, "AUTO_ASSESS_AFTER_S", 0.01)
    injected = []

    class FakeSession:
        async def send_tool_response(self, function_responses):
            pass

        async def send_context_update(self, system_instruction=None, tools=None):
            pass

        async def send_client_content(self, turns, turn_complete):
            injected.append(turns.parts[0].text)

    async def go():
        c, _ = new_call()
        c.session = FakeSession()
        await c.run_tool("find_customer", {"customer_id": "HY20481733"}, "1")
        for t in ("check_line", "check_account", "check_area_outage"):
            await c.run_tool(t, {}, t)
        await asyncio.sleep(0.1)
        return c

    c = run(go())
    assert len(injected) == 1 and "account_billing" in injected[0] and "Tell the caller now" in injected[0]
    assert ledger.get(c.case_id)["verdict"]["fault_class"] == "account_billing"


def test_no_verdict_push_when_the_agent_is_already_speaking(monkeypatch):
    monkeypatch.setattr(call, "AUTO_ASSESS_AFTER_S", 0.05)
    injected = []

    class FakeSession:
        async def send_tool_response(self, function_responses):
            pass

        async def send_context_update(self, system_instruction=None, tools=None):
            pass

        async def send_client_content(self, turns, turn_complete):
            injected.append(turns)

    async def go():
        import time as _t
        c, _ = new_call()
        c.session = FakeSession()
        await c.run_tool("find_customer", {"customer_id": "HY20481733"}, "1")
        for t in ("check_line", "check_account", "check_area_outage"):
            await c.run_tool(t, {}, t)
        c.last_agent_audio_at = _t.monotonic() + 0.01  # agent starts explaining by itself
        await asyncio.sleep(0.2)

    run(go())
    assert injected == []


def test_a_recheck_that_changes_the_evidence_carries_the_new_verdict():
    """Live eval: after "maine pay kiya tha" the model re-checked billing but never re-assessed, so it couldn't
    give the SOP-03 time. A re-check after a verdict now runs the rules again and hands back the new verdict."""
    async def go():
        c = await billing_call()
        assert ledger.get(c.case_id)["verdict"]["fault_class"] == "account_billing"
        isp.sim_payment("HY20481733")
        c.heard_caller()  # "maine pay kiya tha"
        r = await c.run_tool("check_account", {}, "again")
        assert "processing" in " ".join(r["verdict_now"]["reasons"]) and "30 minutes" in r["verdict_now"]["next_step"]
        same = await c.run_tool("check_line", {}, "line")  # nothing new on the line: no verdict attached
        assert "verdict_now" not in same
    run(go())


def test_a_readback_that_continues_the_agents_sentence_still_counts():
    """Live eval (undo): the agent was already saying "Theek hai, main cancel kar raha hoon…" when the system asked
    for the read-back; the caller's "haan, cancel karo" was refused and the agent asked again."""
    async def go():
        c = await billing_call()
        c.agent_spoke(4800)  # the agent starts talking…
        assert (await c.run_tool("request_reactivation", {}, "2"))["readback_required"]
        c.agent_spoke(4800)  # …and reads it back in the same breath (no new turn)
        c.heard_caller()  # "haan, sahi hai"
        assert (await c.run_tool("request_reactivation", {"caller_confirmed": True}, "3"))["ok"]
    run(go())



def test_half_an_id_makes_the_agent_wait_not_say_not_found():
    async def go():
        c, _ = new_call()
        r = await c.run_tool("find_customer", {"customer_id": "HY 2048"}, "1")
        assert r["incomplete"] and r["heard"] == "HY2048" and "ji" in r["say"]
        assert (await c.run_tool("find_customer", {"mobile": "63042"}, "2"))["incomplete"]
        bad = await c.run_tool("find_customer", {"customer_id": "HY99999999"}, "3")  # complete but wrong: say so
        assert bad["found"] is False and "incomplete" not in bad
        assert (await c.run_tool("find_customer", {"customer_id": "HY20481733"}, "4"))["found"]
    run(go())


def test_a_noisy_near_miss_needs_the_callers_name_and_code_checks_it():
    """Live eval at 5 dB TV: "AL7781339" for KL77813390, "H56203991" for HY62039915."""
    assert [c["id"] for c in isp.near_customers("AL7781339")] == ["KL77813390"]
    assert [c["id"] for c in isp.near_customers("H56203991")] == ["HY62039915"]
    assert [c["id"] for c in isp.near_customers(mobile="6304229100")] == ["TS44661234"]
    assert isp.near_customers("ZZ00000000") == []
    assert isp.name_matches("Lakshmi", "Lakshmi Narayanan") and isp.name_matches("lakshmi narayan", "Lakshmi Narayanan")
    assert not isp.name_matches("Rahul Verma", "Lakshmi Narayanan")

    async def go():
        c, _ = new_call()
        first = await c.run_tool("find_customer", {"customer_id": "AL7781339"}, "1")  # looks unfinished: wait first
        assert first.get("incomplete")
        ask = await c.run_tool("find_customer", {"customer_id": "AL7781339"}, "2")
        assert ask["name_check"] and "Lakshmi" not in json.dumps(ask)  # never leaks the account's name
        wrong = await c.run_tool("find_customer", {"customer_id": "AL7781339", "caller_name": "Rahul"}, "3")
        assert wrong["found"] is False and c.customer_id is None
        ok = await c.run_tool("find_customer", {"customer_id": "AL7781339", "caller_name": "Lakshmi"}, "4")
        assert ok["found"] and c.customer_id == "KL77813390"
    run(go())


def test_a_readback_spoken_with_the_tool_call_counts_but_an_earlier_yes_does_not():
    """Live eval (undo): the agent said "cancel kar raha hoon, sahi hai?" in the same breath as calling the tool, then
    asked a second time; the caller's "haan, cancel karo" in between should have been enough."""
    async def go():
        c = await billing_call()
        c.heard_caller()  # "haan, reactivate kar do" (a yes to the offer, before any read-back)
        c.agent_spoke(4800)  # the agent reads back while calling the tool
        r = await c.run_tool("request_reactivation", {"caller_confirmed": True}, "2")
        assert r["readback_required"]  # the earlier yes doesn't count
        await asyncio.sleep(0.01)
        c.heard_caller()  # "haan, sahi hai"
        assert (await c.run_tool("request_reactivation", {"caller_confirmed": True}, "3"))["ok"]
    run(go())


def test_closing_a_home_fix_needs_the_network_to_show_the_line_up():
    async def go():
        c, _ = new_call()
        await c.run_tool("find_customer", {"customer_id": "HY39100581"}, "1")
        ledger.update(c.case_id, verdict={"fault_class": "customer_side", "confidence": "medium", "reasons": []})
        await isp.sim_unplug("HY39100581")
        refused = await c.run_tool("close_case", {"resolution": "fixed"}, "2")
        assert refused["ok"] is False and ledger.get(c.case_id)["status"] != "closed"
        await isp.sim_replug("HY39100581")
        assert (await c.run_tool("close_case", {"resolution": "fixed"}, "3"))["ok"]
        tests = [e for e in ledger.get(c.case_id)["entries"] if e["kind"] == "test"]
        assert [t["data"]["result"] for t in tests] == ["fail", "pass"]
    run(go())


def test_the_verdict_is_recorded_when_the_checks_are_in_even_if_the_model_never_asks():
    """Live eval (Tamil): the agent told the caller about the outage straight from the checks and never called
    assess_case, so the ledger had no verdict."""
    async def go():
        c, _ = new_call()
        await c.run_tool("find_customer", {"customer_id": "KL77813390"}, "1")
        for t in ("check_line", "check_account", "check_area_outage"):
            await c.run_tool(t, {}, t)
        case = ledger.get(c.case_id)
        assert case["verdict"]["fault_class"] == "area_outage" and c.stage == "outage"
        assert sum(e["kind"] == "verdict" for e in case["entries"]) == 1
        await c.run_tool("assess_case", {}, "2")  # the model asking afterwards doesn't add a second verdict
        assert sum(e["kind"] == "verdict" for e in ledger.get(c.case_id)["entries"]) == 1
    run(go())


def test_only_a_real_yes_confirms_in_any_language():
    yes = ["Haan, sahi hai.", "haan ji", "Theek hai, kar do", "yes please", "అవును, సరిగ్గా ఉంది.", "Aamaa, sari", "हाँ, सही है", "ok"]
    no = ["Nahi ruko", "बारिश के", "Aaj ki taaza khabar.", "no wait", "వద్దు", "illai", "haan... nahi nahi ruko"]
    assert all(call.said_yes(t) for t in yes), [t for t in yes if not call.said_yes(t)]
    assert not any(call.said_yes(t) for t in no), [t for t in no if call.said_yes(t)]


def test_a_tv_fragment_after_the_readback_does_not_confirm():
    """Demo recording: "बारिश के" from the TV, after the read-back, raised the reactivation."""
    async def go():
        c = await billing_call()
        assert (await c.run_tool("request_reactivation", {}, "2"))["readback_required"]
        c.agent_spoke(4800); c.agent_turn_ended()
        c.add_transcript("caller", "बारिश के"); c.heard_caller()
        r = await c.run_tool("request_reactivation", {"caller_confirmed": True}, "3")
        assert r["ok"] is False and "hasn't clearly said yes" in r["note"]
        c.add_transcript("caller", " Haan, sahi hai."); c.heard_caller()
        assert (await c.run_tool("request_reactivation", {"caller_confirmed": True}, "4"))["ok"]
    run(go())


def test_caller_id_waits_for_the_caller_to_confirm(monkeypatch):
    async def go():
        c, _ = new_call()
        c.caller_number = "9849011327"
        monkeypatch.setattr(call, "CALLER_ID_HOLD_S", 0.3)  # nobody answers: after the hold, tell the model to wait
        r = await c.run_tool("find_customer", {"mobile": "9849011327"}, "1")
        assert r["found"] is False and "confirm" in r["wait"] and c.customer_id is None
        c.add_transcript("caller", "Haan ji, main hi bol raha hoon."); c.heard_caller()
        assert (await c.run_tool("find_customer", {"mobile": "9849011327"}, "2"))["found"]
    run(go())


def test_caller_id_lookup_is_held_until_the_caller_answers(monkeypatch):
    """Answering "wait" at once made the agent greet a second time over the caller; the lookup waits instead."""
    async def go():
        c, _ = new_call()
        c.caller_number = "9849011327"
        lookup = asyncio.create_task(c.run_tool("find_customer", {"mobile": "9849011327"}, "1"))
        await asyncio.sleep(0.3)
        assert not lookup.done()  # silent: the model is still waiting on the tool
        c.add_transcript("caller", "Haan, Rajesh bol raha hun."); c.heard_caller()
        r = await asyncio.wait_for(lookup, 3)
        assert r["found"] and c.customer_id
    run(go())


def test_barge_in_only_for_fresh_speech_over_a_talking_agent():
    import time as _t
    now = _t.monotonic()
    c, _ = new_call()
    c.last_caller_at = now - 3.0  # the caller finished their sentence 3 s ago
    c.agent_turns, c.last_agent_audio_at, c._agent_turn_open = [now - 2.0], now - 0.1, True  # agent talking for 2 s
    assert c.caller_cut_in()  # new caller speech now is a barge-in
    c.muted_turn = True
    assert not c.caller_cut_in()  # once per agent turn
    c2, _ = new_call()
    c2.last_caller_at = now - 1.0  # the caller was still talking when the agent began…
    c2.agent_turns, c2.last_agent_audio_at, c2._agent_turn_open = [now - 1.2], now - 0.1, True
    assert not c2.caller_cut_in()  # …so this is a lagging transcript of that, not a barge-in
    c3, _ = new_call()
    c3.last_caller_at = now - 3.0
    c3.agent_turns, c3.last_agent_audio_at, c3._agent_turn_open = [now - 0.5], now - 0.1, True  # agent only just started
    assert not c3.caller_cut_in()


def test_a_visit_request_is_answered_at_once_and_the_decision_follows_as_an_update(monkeypatch):
    """Demo take: the visit request had no answer until the dispatcher decided, and the agent sat silent for 15 s.
    Now it is answered at once, and the decision arrives later as a system update."""
    from google.genai import types
    monkeypatch.setattr(call, "MUTE_WAIT_S", 0.2)
    sent = []

    class FakeSession:
        async def send_tool_response(self, function_responses):
            sent.extend(function_responses)

        async def send_context_update(self, **_):
            pass

        async def send_client_content(self, turns=None, **_):
            told.append(turns.parts[0].text)

    told = []

    async def go():
        isp.seed()
        c, _ = new_call()
        c.session = FakeSession()
        c.customer_id = "HY62039915"
        c.case_id = ledger.open_case("HY62039915")
        assert await c.run_tool("request_field_visit", {"summary": "LOS red again, reseated 10 days ago"}, "v1") is None
        await asyncio.sleep(0.5)
        assert len(sent) == 1 and sent[0].id == "v1" and not sent[0].will_continue  # will_continue hung the session live
        assert sent[0].scheduling == types.FunctionResponseScheduling.WHEN_IDLE  # the agent was quiet: give it a turn
        await c.on_decision(True, "today 4-6 PM")
        assert len(sent) == 1 and "approved" in told[-1] and "not the caller" in told[-1]  # the decision: a system update
    run(go())


def test_reply_time_runs_from_the_end_of_caller_speech_and_skips_late_updates():
    """Demo take: the browser's meter read 0.03 s with a TV on (the room counted as the caller) and 44 s when a
    dispatcher's decision came in a minute later. The server times replies from the noise gate instead."""
    import time as _t
    c, _ = new_call()
    c.caller_voice_at = _t.monotonic() - 1.4  # the caller stopped 1.4 s ago
    r = c.agent_spoke(4800)
    assert r is not None and 1.3 < r < 1.6
    assert c.agent_spoke(4800) is None  # the same turn, not a new reply
    c.agent_turn_ended()
    c.agent_turns[-1] -= 30; c.last_agent_audio_at -= 30  # half a minute later, with the caller silent since
    c.caller_voice_at = _t.monotonic() - 20
    assert c.agent_spoke(4800) is None  # an update the agent brings on its own is not a reply


def test_hindi_or_hinglish_is_decided_from_the_callers_words():
    """The model labelled the same Hinglish caller 'hindi' in one take and 'hinglish' in another."""
    assert call.hindi_or_hinglish("हां, मैं अंजली बोल रही हूं। इंटरनेट अचानक बंद हो गया। राउटर पर लाल बत्ती जल रही है।") == "hinglish"
    assert call.hindi_or_hinglish("Haan ji, main hi bol raha hoon. Mera internet kal raat se band hai, technician bhejo.") == "hinglish"
    assert call.hindi_or_hinglish("हां जी, मैं ही बोल रहा हूं, कल रात से कुछ नहीं चल रहा।") == "hindi"
    assert call.hindi_or_hinglish("haan ji main hi bol raha hoon") == "hindi"
    assert call.hindi_or_hinglish("बिल्कुल, मेज़ पे रखा है") == "hindi"  # "bilkul" isn't "bill"; "pe" is Hindi for "on"
    assert call.hindi_or_hinglish("") is None

    async def go():
        c, sent = new_call()
        c.add_transcript("caller", "Internet band hai, router pe laal batti.")
        await c.run_tool("set_language", {"language": "hindi"}, "1")
        assert [e for e in sent if e.get("type") == "language"][-1]["language"] == "hinglish"
        await c.run_tool("set_language", {"language": "tamil"}, "2")  # other languages are the model's call
        assert [e for e in sent if e.get("type") == "language"][-1]["language"] == "tamil"
    run(go())


def test_the_language_label_is_corrected_when_the_callers_words_arrive():
    """Demo take: the model called set_language('hindi') on hearing the caller, before their transcript came in, so the
    rule had nothing to read and the screen said 'hindi' for a Hinglish caller."""
    async def go():
        c, sent = new_call()
        await c.run_tool("set_language", {"language": "hindi"}, "1")
        assert [e for e in sent if e.get("type") == "language"][-1]["language"] == "hindi"
        c.add_transcript("caller", "Haan, main Anjali bol rahi hoon. Internet achanak band ho gaya.")
        await c.show_language()
        assert [e for e in sent if e.get("type") == "language"][-1]["language"] == "hinglish"
        n = len(sent)
        await c.show_language()  # unchanged: nothing new is sent
        assert len(sent) == n
    run(go())
