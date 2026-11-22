"""Score the router-light reader against the labelled photos in eval/router.

    .venv/bin/python eval/vision_eval.py
Writes eval/results/vision.json.
"""
import asyncio
import json
import time
from pathlib import Path

from saboot.vision import VISION_MODEL, read_router

ROOT = Path(__file__).resolve().parent
LIGHTS = ["power", "pon", "los", "internet"]


async def main() -> None:
    labels = json.loads((ROOT / "router" / "labels.json").read_text())
    rows = []
    for fname, truth in labels.items():
        t0 = time.monotonic()
        try:
            got = await read_router((ROOT / "router" / fname).read_bytes())
        except Exception as e:  # keep scoring the rest
            got = {"error": str(e)[:200]}
        ms = int((time.monotonic() - t0) * 1000)
        per = {k: got.get(k) == truth[k] for k in LIGHTS}
        rows.append({"image": fname, "variant": truth["variant"], "truth": {k: truth[k] for k in LIGHTS}, "got": got, "correct": per, "all_correct": all(per.values()), "ms": ms})
        print(f"{fname:26} {'OK ' if all(per.values()) else 'MISS'} conf={got.get('confidence', 0):.2f} {ms} ms  got={ {k: got.get(k) for k in LIGHTS} }")
    total = len(rows)
    lights_right = sum(sum(r["correct"].values()) for r in rows)
    summary = {
        "model": VISION_MODEL,
        "images": total,
        "all_lights_correct": sum(r["all_correct"] for r in rows),
        "light_accuracy": round(lights_right / (total * len(LIGHTS)), 3),
        "by_variant": {v: sum(r["all_correct"] for r in rows if r["variant"] == v) for v in ["clean", "glare", "blur"]},
        "median_ms": sorted(r["ms"] for r in rows)[total // 2],
        "rows": rows,
    }
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    (out / "vision.json").write_text(json.dumps(summary, indent=2))
    print(f"\n{summary['all_lights_correct']}/{total} photos fully right · light accuracy {summary['light_accuracy']:.1%} · by variant {summary['by_variant']} · median {summary['median_ms']} ms")


asyncio.run(main())
