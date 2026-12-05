from types import SimpleNamespace as NS

from saboot import call as calls
from saboot import cards, cost


def test_every_stage_has_a_card_and_cards_are_smaller_than_the_full_prompt():
    assert set(cards.ORDER) == set(cards.CARDS)
    full = len(calls.SYSTEM)
    for stage in cards.CARDS:
        assert len(cards.prompt(stage)) < full, stage
    assert "identify" in cards.full() and "handoff" in cards.full()


def test_card_follows_the_verdict_not_the_model():
    pick = cards.stage_for_verdict
    assert pick({"fault_class": "account_billing"}, "diagnose") == "billing"
    assert pick({"fault_class": "area_outage"}, "diagnose") == "outage"
    assert pick({"fault_class": "suspected_area_fault"}, "diagnose") == "building"
    assert pick({"fault_class": "device_or_fibre"}, "home_fix") == "dispatch"
    assert pick({"fault_class": "customer_side", "confidence": "medium", "reasons": ["patch cord"]}, "diagnose") == "home_fix"
    assert pick({"fault_class": "customer_side", "confidence": "high", "reasons": ["line is up again after the caller's fix"]}, "home_fix") == "close"
    assert pick({"fault_class": "insufficient_evidence", "reasons": ["line not checked yet"]}, "diagnose") == "diagnose"
    assert pick({"fault_class": "insufficient_evidence", "reasons": ["photo shows LOS but the line is up"]}, "diagnose") == "home_fix"


def _usage(audio_in=0, text_in=0, audio_out=0, text_out=0, thoughts=0):
    d = lambda m, n: NS(modality=NS(name=m), token_count=n)  # noqa: E731
    return NS(prompt_tokens_details=[d("AUDIO", audio_in), d("TEXT", text_in)],
              response_tokens_details=[d("AUDIO", audio_out), d("TEXT", text_out)],
              tool_use_prompt_tokens_details=None, thoughts_token_count=thoughts,
              prompt_token_count=audio_in + text_in, response_token_count=audio_out + text_out)


def test_cost_prices_each_modality():
    m = cost.Meter()
    m.add(_usage(audio_in=1_000_000))
    m.add(_usage(audio_out=1_000_000, text_out=1_000_000))
    usd = cost.RATES[("in", "AUDIO")] + cost.RATES[("out", "AUDIO")] + cost.RATES[("out", "TEXT")]
    assert abs(m.usd() - usd) < 1e-9
    s = m.summary(120)
    assert s["turns"] == 2 and s["minutes"] == 2.0
    assert abs(s["inr"] - usd * cost.USD_INR) < 0.01
    assert abs(s["inr_per_min"] - s["inr"] / 2) < 0.01


def test_thinking_is_billed_as_output_and_missing_breakdowns_still_count():
    m = cost.Meter()
    m.add(_usage(text_in=100, thoughts=50))
    assert m.tokens["out:TEXT"] == 50 and m.thoughts == 50
    m.add(NS(prompt_tokens_details=None, response_tokens_details=None, tool_use_prompt_tokens_details=None,
             thoughts_token_count=0, prompt_token_count=200, response_token_count=300))
    assert m.tokens["in:TEXT"] == 300 and m.tokens["out:AUDIO"] == 300
    m.add(None)
    assert m.turns == 2


def test_stage_changes_swap_the_card_mid_call(monkeypatch):
    import asyncio
    from saboot import isp, ledger

    isp.seed()
    monkeypatch.setattr(cards, "ENABLED", True)
    updates, events = [], []

    class FakeSession:
        async def send_context_update(self, system_instruction=None, tools=None):
            updates.append(system_instruction)

        async def send_tool_response(self, function_responses):
            pass

        async def send_client_content(self, turns, turn_complete):
            pass

    async def send(ev):
        events.append(ev)

    async def go():
        c = calls.Call(send, lambda b: asyncio.sleep(0))
        c.session = FakeSession()
        await c.run_tool("find_customer", {"customer_id": "HY20481733"}, "1")
        for t in ("check_line", "check_account", "check_area_outage"):
            await c.run_tool(t, {}, t)
        await c._run_tool("assess_case", {}, "a")
        c.close()
        return c

    c = asyncio.run(go())
    assert c.stage == "billing"
    assert [cards.CARDS[s] in u for u, s in zip(updates, ("diagnose", "billing"))] == [True, True]  # compacted: facts follow the card
    assert [e["stage"] for e in events if e["type"] == "stage"] == ["diagnose", "billing"]
    assert ledger.get(c.case_id)["stage"] == "billing"


def test_every_tool_is_reachable_and_the_base_promises_hold_in_every_stage():
    names = {f.name for f in calls.TOOLS}
    staged = set(cards.ALWAYS).union(*cards.TOOLS.values())
    assert staged == names
    for stage in cards.CARDS:
        have = set(cards.tool_names(stage))
        assert {"search_knowledge", "handoff_to_human", "undo_last_action"} <= have, stage
        if stage != "identify":  # disputes: any system can be re-checked
            assert {"check_line", "check_account", "check_area_outage", "assess_case"} <= have, stage
    # the tools each card tells the model to call are declared in that stage
    for stage, card in cards.CARDS.items():
        for n in names:
            if n in card:
                assert n in cards.tool_names(stage), (stage, n)


def test_calls_made_together_are_answered_in_one_response():
    import asyncio
    from saboot import isp

    isp.seed()
    batches = []

    class FakeSession:
        async def send_context_update(self, system_instruction=None, tools=None):
            pass

        async def send_tool_response(self, function_responses):
            batches.append([r.name for r in function_responses])

        async def send_client_content(self, turns, turn_complete):
            pass

    class FC:
        def __init__(self, name, args=None):
            self.name, self.args, self.id = name, args or {}, name

    async def send(ev):
        pass

    async def go():
        c = calls.Call(send, lambda b: asyncio.sleep(0))
        c.session = FakeSession()
        await c.on_tools([FC("find_customer", {"customer_id": "HY20481733"})])
        await c.on_tools([FC("check_line"), FC("check_account"), FC("check_area_outage"), FC("watch_line")])
        c.close()

    asyncio.run(go())
    assert batches[0] == ["find_customer"]
    assert batches[1] == ["check_line", "check_account", "check_area_outage"]  # watch_line answers later, on an alarm


def test_a_tool_still_waiting_stays_declared_after_the_stage_changes():
    """The dispatcher's approval moves the call to the close card just before it answers request_field_visit."""
    close = {f.name for t in calls.tools_for("close") for f in t.function_declarations}
    assert "request_field_visit" not in close
    kept = {f.name for t in calls.tools_for("close", {"request_field_visit"}) for f in t.function_declarations}
    assert "request_field_visit" in kept and close < kept
    cfg = calls.live_config(None, "close", {"request_router_photo"})
    assert "request_router_photo" in {f.name for f in cfg.tools[0].function_declarations}



def test_case_facts_keep_what_compaction_would_lose(monkeypatch):
    import asyncio
    from saboot import isp, ledger

    isp.seed()
    monkeypatch.setattr(cards, "COMPACT", True)

    async def go():
        async def send(ev):
            pass
        c = calls.Call(send, lambda b: asyncio.sleep(0))
        await c.run_tool("find_customer", {"customer_id": "HY20481733"}, "1")
        await c.run_tool("set_language", {"language": "hinglish"}, "l")
        for t in ("check_line", "check_account", "check_area_outage"):
            await c.run_tool(t, {}, t)
        await c._run_tool("assess_case", {}, "a")
        c.close()
        return c

    c = asyncio.run(go())
    f = c.facts()
    assert "Venkata Ramana Reddy (HY20481733)" in f and "hinglish" in f and "account billing" in f and "Next step" in f
    assert "Case so far" in cards.prompt("billing", f) and "Case so far" not in cards.prompt("billing")
    cfg = calls.live_config(None, "billing", facts=f)
    assert "HY20481733" in cfg.system_instruction
