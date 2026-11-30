"""Print the voice eval as markdown tables for the README (no numbers typed by hand).

    .venv/bin/python eval/report.py [eval/results/voice.json]
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAMES = {"clean": "Quiet room", "tv10": "TV, 10 dB SNR", "tv5": "TV, 5 dB SNR", "tv0": "TV, 0 dB SNR"}


def main() -> None:
    data = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "results" / "voice.json").read_text())
    calls = data["calls"]
    conds = [c for c in NAMES if any(r.get("noise", "clean") == c for r in calls)]
    sys.path.insert(0, str(ROOT))
    from voice_eval import summarize

    s = {c: summarize([r for r in calls if r.get("noise", "clean") == c]) for c in conds}
    rows = [
        ("Right verdict", lambda x: f"{x['verdict_correct']}/{x['calls']}"),
        ("Right action taken", lambda x: f"{x['action_correct']}/{x['calls']}"),
        ("Unneeded technician visits", lambda x: str(x["false_dispatches"])),
        ("Closed without the action", lambda x: str(x["false_closes"])),
        ("Caller identified from speech", lambda x: f"{x['customer_found']}/{x['calls']}"),
        ("Reply time p50 / p95", lambda x: f"{x['reply_p50_s']} s / {x['reply_p95_s']} s"),
        ("Alarm or approval → agent speaks (median)", lambda x: f"{x['alarm_to_speech_median_s']} s"),
        ("Barge-in: agent stopped", lambda x: f"{x['barge_in_stopped']} in {x['barge_in_stop_median_s']} s"),
        ("₹ per call / per minute", lambda x: f"₹{x['cost_inr_per_call']} / ₹{x['cost_inr_per_min']}"),
        ("₹ per resolved call", lambda x: f"₹{x['cost_inr_per_resolved_call']}"),
    ]
    print("| | " + " | ".join(NAMES[c] for c in conds) + " |")
    print("|---|" + "---|" * len(conds))
    for label, f in rows:
        print(f"| {label} | " + " | ".join(f(s[c]) for c in conds) + " |")
    print()
    print("| Scenario | " + " | ".join(NAMES[c] for c in conds) + " |")
    print("|---|" + "---|" * len(conds))
    for name in dict.fromkeys(r["scenario"] for r in calls):
        cells = []
        for c in conds:
            rs = [r for r in calls if r["scenario"] == name and r.get("noise", "clean") == c]
            cells.append(" ".join(("✅" if r["verdict_ok"] and r["action_ok"] and not r["false_dispatch"] else "❌")
                                  + (f" ₹{r['cost_inr']:.2f}" if r.get("cost_inr") is not None else "") for r in rs) or "–")
        print(f"| {name} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
