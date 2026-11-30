"""Insights: the counts, the clusters and the ROI maths are deterministic; only the themes paragraph is Gemini."""
from datetime import datetime, timedelta, timezone

from saboot import insights, isp, ledger
from saboot.store import store


def test_synthetic_week_is_seeded_once_and_kept_out_of_live_cases():
    isp.seed()
    n = len(store().list("case_archive"))
    isp.seed()
    assert len(store().list("case_archive")) == n
    assert not any(c.get("seeded") for c in store().list("cases"))  # the dispatcher list and repeat rule never see it
    s = insights.summary()
    assert s["seeded_calls"] == s["calls"] and s["live_calls"] == 0  # Rajesh's prior case isn't a live call


def test_planted_clusters_are_flagged_and_the_wave_is_not_double_counted():
    isp.seed()
    cl = insights.summary()["clusters"]
    assert any(c["kind"] == "place" and c["where"] == "Sri Sai Towers, Kondapur" and c["fault"] == "suspected_area_fault"
               and c["calls"] >= 6 for c in cl), cl
    waves = [c for c in cl if c["kind"] == "citywide"]
    assert len(waves) == 1 and waves[0]["fault"] == "account_billing" and waves[0]["calls"] >= 9
    assert not any(c["kind"] == "place" and c["fault"] == "account_billing" for c in cl)


def test_roi_follows_the_assumptions():
    isp.seed()
    base = insights.summary()
    double = insights.summary({"truck_roll_inr": base["assumptions"]["truck_roll_inr"] * 2})
    assert double["saved_visits_inr"] == 2 * base["saved_visits_inr"]
    zero = insights.summary({"dispatch_rate_before": 0, "agent_inr_per_min": 0})
    assert zero["net_saved_inr"] == round(-zero["ai_cost_inr"])  # with no baseline the AI is pure cost: say so
    assert insights.summary({"bogus": 5})["assumptions"] == insights.DEFAULTS


def test_a_live_call_counts_with_its_measured_cost():
    isp.seed()
    cid = ledger.open_case("HY20481733")
    ledger.add(cid, "claim", "internet band hai", "caller")
    ledger.update(cid, verdict={"fault_class": "account_billing"}, status="closed", language="hinglish",
                  cost={"inr": 3.5, "minutes": 1.5})
    s = insights.summary()
    assert s["live_calls"] == 1 and s["by_fault"]["account_billing"] >= 1


def test_clusters_need_calls_bunched_in_time():
    t = datetime(2026, 11, 1, tzinfo=timezone.utc)
    spread = [{"opened": (t + timedelta(hours=5 * i)).isoformat(), "area": "uppal", "verdict": {"fault_class": "area_outage"}} for i in range(6)]
    assert insights.clusters(spread) == []
    bunched = [{"opened": (t + timedelta(minutes=10 * i)).isoformat(), "area": "uppal", "verdict": {"fault_class": "area_outage"}} for i in range(4)]
    assert insights.clusters(bunched)[0]["calls"] == 4
