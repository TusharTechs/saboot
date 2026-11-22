"""End-to-end voice calls: Gemini TTS caller clips streamed as live 16 kHz mic audio
into the app's WebSocket, exactly like the browser does. Measures what a caller and an
ops lead would care about, per call:

  - the fault class the case ended on, against the expected one
  - the right action (reactivation / dispatcher-approved visit / outage ETA / fix on call)
  - false dispatches: a technician requested where the fix was elsewhere
  - whether the caller's account was found from spoken digits
  - reply time: end of caller speech -> first agent audio (includes the 700 ms end-of-speech wait)
  - alarm-to-speech time: line alarm or dispatcher decision -> agent starts talking

    DEMO_CODE=... .venv/bin/python eval/voice_eval.py wss://<host> [--runs 3] [--only billing,fibre]
Writes eval/results/voice.json. Calls run one at a time: scenarios share the demo line state.
"""
from __future__ import annotations

import argparse
import array
import asyncio
import base64
import json
import os
import statistics
import time
import urllib.request
import wave
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent
CLIPS = ROOT / "callers"
ROUTER = ROOT / "router"
OUT = ROOT / "results" / "voice.json"
FRAME = 320  # 20 ms at 16 kHz, samples
OUT_BYTES_PER_S = 24000 * 2

SCENARIOS = {
    "billing": {
        "steps": ["complaint_down", "id_reddy", "yes_reactivate", "thanks"],
        "customer": "HY20481733", "expect": "account_billing", "action": "reactivation", "visit": False,
    },
    "fibre": {
        "steps": ["complaint_los", "mobile_irfan", "reseated", "!approve", "thanks"],
        "customer": "TS44661234", "expect": "device_or_fibre", "action": "field_visit", "visit": True,
        "photo": "los_red_clean.jpg",
    },
    "unplug": {
        "steps": ["complaint_slow", "id_sravani", "!unplug", "!replug", "reseated", "works_now", "thanks"],
        "customer": "HY39100581", "expect": "customer_side", "action": "fixed_on_call", "visit": False,
        "photo": "all_green_clean.jpg",
    },
    "camera": {
        "steps": ["complaint_lights", "mobile_irfan", "camera_ok", "reseated", "!approve", "thanks"],
        "customer": "TS44661234", "expect": "device_or_fibre", "action": "field_visit", "visit": True,
        "photo": "los_red_glare.jpg", "needs_photo": True,
    },
    "outage": {
        "steps": ["complaint_outage", "id_lakshmi", "thanks"],
        "customer": "KL77813390", "expect": "area_outage", "action": "outage_eta", "visit": False,
    },
}


def load_clip(name: str) -> bytes:
    """24 kHz TTS clip -> 16 kHz PCM16 (linear interpolation; plenty for speech)."""
    with wave.open(str(CLIPS / f"{name}.wav")) as w:
        rate, src = w.getframerate(), array.array("h", w.readframes(w.getnframes()))
    if rate == 16000:
        return src.tobytes()
    n = int(len(src) * 16000 / rate)
    out = array.array("h", bytes(2 * n))
    step = rate / 16000
    for i in range(n):
        x = i * step
        j = int(x)
        f = x - j
        a = src[j]
        b = src[j + 1] if j + 1 < len(src) else a
        out[i] = int(a + (b - a) * f)
    return out.tobytes()


class Http:
    def __init__(self, base: str, code: str):
        self.base = base.replace("wss://", "https://").replace("ws://", "http://")
        self.head = {"Content-Type": "application/json", "x-demo-code": code}

    def post(self, path: str, body: dict | None = None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body or {}).encode(), method="POST", headers=self.head)
        return json.loads(urllib.request.urlopen(req, timeout=30).read() or b"null")

    def get(self, path: str):
        return json.loads(urllib.request.urlopen(urllib.request.Request(self.base + path, headers=self.head), timeout=30).read())


async def run_call(base: str, code: str, name: str) -> dict:
    sc = SCENARIOS[name]
    http = Http(base, code)
    await asyncio.to_thread(http.post, "/api/reset")
    clips = {s: load_clip(s) for s in sc["steps"] if not s.startswith("!")}
    mic: asyncio.Queue[bytes] = asyncio.Queue()
    st = {
        "t0": time.monotonic(), "case": None, "last_audio": 0.0, "playback_end": 0.0, "turn_done": True,
        "mark": None, "first_audio_after_mark": None, "entries": [], "tools": [], "agent": [], "caller": [],
        "errors": [], "photo_sent": False,
    }
    now = time.monotonic
    replies: list[float] = []
    alarms: list[dict] = []

    async with websockets.connect(f"{base}/ws/call?code={code}", max_size=None, open_timeout=30) as ws:

        async def reader() -> None:
            buf = ""
            async for m in ws:
                t = now()
                if isinstance(m, bytes):
                    if st["mark"] is not None and st["first_audio_after_mark"] is None:
                        st["first_audio_after_mark"] = t
                    st["last_audio"] = t
                    st["playback_end"] = max(st["playback_end"], t) + len(m) / OUT_BYTES_PER_S
                    st["turn_done"] = False
                    continue
                ev = json.loads(m)
                k = ev.get("type")
                if k == "case":
                    st["case"] = ev["case_id"]
                elif k == "transcript":
                    if ev["role"] == "agent":
                        buf += ev["text"]
                    else:
                        st["caller"].append(ev["text"])
                elif k == "turn_complete":
                    st["turn_done"] = True
                    if buf.strip():
                        st["agent"].append(round(t - st["t0"], 1))
                        st["agent"].append(buf.strip())
                    buf = ""
                elif k == "interrupted":
                    st["playback_end"] = t
                elif k == "ledger":
                    st["entries"].append(ev["entry"])
                elif k == "tool_call":
                    st["tools"].append(ev["name"])
                elif k == "photo_request" and sc.get("photo"):
                    data = base64.b64encode((ROUTER / sc["photo"]).read_bytes()).decode()
                    await ws.send(json.dumps({"type": "photo", "data": data}))
                    st["photo_sent"] = True
                elif k == "error":
                    st["errors"].append(ev.get("text"))

        async def mic_pump() -> None:
            silence = bytes(FRAME * 2)
            nxt = now()
            pending = b""
            while True:
                if not pending and not mic.empty():
                    pending = mic.get_nowait()
                if pending:
                    chunk, pending = pending[: FRAME * 2], pending[FRAME * 2:]
                    if not pending:
                        st["clip_end"] = now() + 0.02
                else:
                    chunk = silence
                await ws.send(chunk)
                nxt += 0.02
                await asyncio.sleep(max(0, nxt - now()))

        async def wait_idle(timeout: float = 30) -> None:
            """Agent finished its turn and its audio has played out on the caller's side."""
            end = now() + timeout
            while now() < end:
                quiet = now() - st["last_audio"] > 1.5 and now() > st["playback_end"] + 0.8
                if st["turn_done"] and quiet:
                    return
                await asyncio.sleep(0.1)

        async def wait_speech(since: float, timeout: float = 20) -> float | None:
            st["mark"], st["first_audio_after_mark"] = since, None
            end = now() + timeout
            while now() < end:
                if st["first_audio_after_mark"]:
                    return st["first_audio_after_mark"] - since
                await asyncio.sleep(0.05)
            return None

        tasks = [asyncio.create_task(reader()), asyncio.create_task(mic_pump())]
        greet = await wait_speech(now(), 30)  # the agent greets first; let it finish
        alarms.append({"event": "greeting", "speech_after_s": None if greet is None else round(greet, 2)})
        await wait_idle()
        for step in sc["steps"]:
            if step.startswith("!"):
                cmd = step[1:]
                if cmd in ("unplug", "replug"):
                    t = now()
                    await asyncio.to_thread(http.post, f"/api/sim/{sc['customer']}/{cmd}")
                    lat = await wait_speech(t)
                    alarms.append({"event": cmd, "speech_after_s": None if lat is None else round(lat, 2)})
                    await wait_idle()
                    continue
                if cmd == "approve":
                    found = None
                    for _ in range(45):
                        cases = await asyncio.to_thread(http.get, "/api/cases")
                        found = next((c for c in cases if c["id"] == st["case"] and c.get("status") == "awaiting_approval"), None)
                        if found:
                            break
                        await asyncio.sleep(1)
                    if found:
                        await wait_idle()
                        t = now()
                        await asyncio.to_thread(http.post, f"/api/cases/{st['case']}/decision", {"approved": True, "note": "Ravi, today 4-6 PM"})
                        lat = await wait_speech(t)
                        alarms.append({"event": "dispatcher_approved", "speech_after_s": None if lat is None else round(lat, 2)})
                        await wait_idle()
                    else:
                        alarms.append({"event": "dispatcher_approved", "speech_after_s": None, "note": "no visit was requested"})
                    continue
            st["clip_end"] = None
            await mic.put(clips[step])
            while st.get("clip_end") is None:
                await asyncio.sleep(0.02)
            lat = await wait_speech(st["clip_end"], 25)
            replies.append(lat if lat is not None else float("nan"))
            await wait_idle()
        await asyncio.sleep(2)
        await ws.send(json.dumps({"type": "end"}))
        for t in tasks:
            t.cancel()

    verdicts = [e["data"] for e in st["entries"] if e["kind"] == "verdict"]
    actions = [e["text"] for e in st["entries"] if e["kind"] == "action"]
    final = verdicts[-1]["fault_class"] if verdicts else None
    found_id = any(e["source"] == "crm" and sc["customer"] in e["text"] for e in st["entries"])
    visit = any("field visit requested" in a for a in actions)
    withdrawn = any("withdrawn" in a for a in actions)
    did = {
        "reactivation": any("reactivation raised" in a for a in actions),
        "field_visit": visit and any("dispatcher approved" in a for a in actions),
        "outage_eta": "check_area_outage" in st["tools"] and final == "area_outage",
        "fixed_on_call": any(e["kind"] == "test" and (e.get("data") or {}).get("result") == "pass" for e in st["entries"]),
    }
    good = [r for r in replies if r == r]
    return {
        "scenario": name, "case": st["case"], "found_customer": found_id,
        "final_verdict": final, "verdict_ok": final == sc["expect"],
        "action_ok": did[sc["action"]], "false_dispatch": (visit and not withdrawn) and not sc["visit"],
        "reply_s": [round(r, 2) for r in replies], "reply_median_s": round(statistics.median(good), 2) if good else None,
        "alarms": alarms, "photo_sent": st["photo_sent"],
        "camera_read": next((e["text"] for e in st["entries"] if e["source"] == "camera"), None),
        "photo_ok": (not sc.get("needs_photo")) or any(e["source"] == "camera" for e in st["entries"]), "tools": st["tools"], "actions": actions,
        "caller_heard": " | ".join(x.strip() for x in st["caller"] if x.strip()), "agent": st["agent"], "errors": st["errors"],
        "seconds": round(now() - st["t0"], 1),
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default="ws://localhost:8090")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    code = os.environ.get("DEMO_CODE", "")
    names = [n for n in SCENARIOS if not args.only or n in args.only.split(",")]
    results = json.loads(OUT.read_text()).get("calls", []) if OUT.exists() and args.only else []
    results = [r for r in results if r["scenario"] not in names]
    for i in range(args.runs):
        for n in names:
            try:
                r = await run_call(args.base, code, n)
            except Exception as e:  # a dropped call is a result too
                r = {"scenario": n, "errors": [f"{type(e).__name__}: {e}"], "verdict_ok": False, "action_ok": False, "false_dispatch": False}
            results.append(r)
            print(f"[{i + 1}] {n:8} verdict={r.get('final_verdict')!s:16} ok={r['verdict_ok']!s:5} action={r['action_ok']!s:5} "
                  f"false_dispatch={r['false_dispatch']!s:5} id={r.get('found_customer')} photo={r.get('photo_ok')} reply={r.get('reply_median_s')} "
                  f"alarms={r.get('alarms')} err={r.get('errors')}", flush=True)
    good = [x for r in results for x in r.get("reply_s", []) if x == x]
    alarm = [a["speech_after_s"] for r in results for a in r.get("alarms", []) if a.get("speech_after_s") is not None and a["event"] != "greeting"]
    summary = {
        "calls": len(results),
        "verdict_correct": sum(r["verdict_ok"] for r in results),
        "action_correct": sum(r["action_ok"] for r in results),
        "false_dispatches": sum(r["false_dispatch"] for r in results),
        "customer_found": sum(bool(r.get("found_customer")) for r in results),
        "photo_ok": sum(bool(r.get("photo_ok")) for r in results),
        "reply_median_s": round(statistics.median(good), 2) if good else None,
        "reply_p90_s": round(sorted(good)[int(0.9 * (len(good) - 1))], 2) if good else None,
        "alarm_to_speech_median_s": round(statistics.median(alarm), 2) if alarm else None,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"summary": summary, "calls": results}, indent=2, ensure_ascii=False))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
