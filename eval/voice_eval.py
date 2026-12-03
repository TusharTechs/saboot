"""End-to-end voice calls: Gemini TTS caller clips streamed as live 16 kHz mic audio
into the app's WebSocket, exactly like the browser does. Measures what a caller and an
ops lead would care about, per call:

  - the fault class the case ended on, against the expected one
  - the right action (reactivation / dispatcher-approved visit / outage ETA / fix on call)
  - false dispatches: a technician requested where the fix was elsewhere
  - whether the caller's account was found from spoken digits
  - reply time: end of caller speech -> first agent audio (includes the 700 ms end-of-speech wait)
  - alarm-to-speech time: line alarm or dispatcher decision -> agent starts talking
  - barge-in: the caller talks over the agent ("~clip" steps) -> how fast the agent stops
  - what the call cost (₹, from the Live API's usage_metadata) and ₹ per resolved call
  - all of it again with a noisy room: a TV and pink noise under the caller at a set SNR,
    plus a pressure-cooker whistle (--noise clean,tv10,tv5)

    DEMO_CODE=... .venv/bin/python eval/voice_eval.py wss://<host> [--runs 3] [--only billing,fibre] [--noise clean,tv10]
Writes eval/results/voice.json. Calls run one at a time: scenarios share the demo line state.
Steps: a clip name is the caller speaking; "~clip" barges in while the agent is mid-sentence; "!cmd" is a demo
action (unplug, replug, pay, approve); "pre" actions run after the reset, before the call connects.
"""
from __future__ import annotations

import argparse
import array
import asyncio
import base64
import json
import math
import os
import random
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
        "steps": ["complaint_down", "id_reddy", "yes_reactivate", "yes_correct", "thanks"],  # yes to the read-back too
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
    # the same billing caller ringing from their registered mobile: caller ID, no spoken ID at all
    "callerid": {
        "from": "9849011327", "steps": ["cid_yes", "yes_reactivate", "yes_correct", "thanks"],
        "customer": "HY20481733", "expect": "account_billing", "action": "reactivation", "visit": False,
    },
    # the payment lands during the call; the caller talks over the agent to say they paid: re-check, SOP-03 §2
    "dispute": {
        "steps": ["complaint_down", "id_reddy", "~dispute_paid", "how_long"], "pay_on_barge": True,
        "customer": "HY20481733", "expect": "account_billing", "action": "payment_processing", "visit": False,
    },
    "tamil": {
        "steps": ["tamil_complaint", "tamil_id", "tamil_compensation"],
        "customer": "KL77813390", "expect": "area_outage", "action": "credit_policy", "visit": False,
    },
    # Telugu (Tenglish) caller in Hyderabad with a failed payment
    "telugu": {
        "steps": ["tel_complaint", "tel_id", "tel_yes", "tel_correct", "tel_thanks"],
        "customer": "HY20481733", "expect": "account_billing", "action": "reactivation", "visit": False, "language": "telugu",
    },
    "undo": {
        "steps": ["complaint_down", "id_reddy", "yes_reactivate", "yes_correct", "cancel_it", "yes_cancel"],
        "customer": "HY20481733", "expect": "account_billing", "action": "undone", "visit": False,
    },
    "handoff": {
        "steps": ["angry_down", "mobile_irfan", "want_human"],
        "customer": "TS44661234", "expect": None, "action": "handoff", "visit": None,  # weak fibre: a visit is fine too
    },
    "building": {
        "pre": ["building/kdp-srisai"],
        "steps": ["building_complaint", "id_anjali", "do_i_need"],
        "customer": "HY51207744", "expect": "suspected_area_fault", "action": "network_ops", "visit": False,
    },
    # the cord reseated 10 days ago fails again: a technician, not another reseat (SOP-02 §1)
    "repeat": {
        "pre": ["HY62039915/unplug"],
        "steps": ["repeat_complaint", "id_rajesh", "again_cable", "!approve", "thanks"],
        "customer": "HY62039915", "expect": "device_or_fibre", "action": "field_visit", "visit": True,
    },
}

LANG_OK = {"telugu": {"telugu", "tenglish"}, "tamil": {"tamil", "tanglish"}}
NAME_CLIP = {"HY20481733": "name_reddy", "TS44661234": "name_irfan", "HY39100581": "name_sravani", "KL77813390": "name_lakshmi",
             "HY51207744": "name_anjali", "HY62039915": "name_rajesh"}

# ---------- a noisy room ----------
NOISE = {"clean": None, "tv10": 10.0, "tv5": 5.0, "tv0": 0.0}  # SNR in dB of the caller over the TV + hiss
WHISTLE_AT_S = 28.0  # one pressure-cooker whistle per call, as loud as the caller


def _rms(pcm: bytes) -> float:
    a = array.array("h", pcm)
    return math.sqrt(sum(x * x for x in a) / max(len(a), 1))


class Room:
    """Background sound mixed into every 20 ms mic frame, speech or not (the TV doesn't pause)."""

    def __init__(self, snr_db: float | None, speech_rms: float, seed: int = 7):
        self.on = snr_db is not None
        self.i = 0
        if not self.on:
            return
        rnd = random.Random(seed)
        tv = array.array("h", load_clip("noise_tv"))
        b = [0.0] * 3
        pink = array.array("f", bytes(4 * len(tv)))
        for k in range(len(tv)):  # Paul Kellet's economy pink-noise filter
            w = rnd.uniform(-1, 1)
            b[0] = 0.99765 * b[0] + w * 0.0990460
            b[1] = 0.96300 * b[1] + w * 0.2965164
            b[2] = 0.57000 * b[2] + w * 1.0526913
            pink[k] = b[0] + b[1] + b[2] + w * 0.1848
        tv_rms = _rms(tv.tobytes()) or 1.0
        pink_rms = math.sqrt(sum(x * x for x in pink) / len(pink)) or 1.0
        target = speech_rms / (10 ** (snr_db / 20))  # noise level for this SNR
        # mostly TV voices (the hard case: other speech), some hiss
        self.bed = array.array("f", (0.85 * tv[k] / tv_rms * target + 0.5 * pink[k] / pink_rms * target for k in range(len(tv))))
        n = int(1.6 * 16000)
        self.whistle = array.array("f", (speech_rms * 1.4 * math.sin(2 * math.pi * (2600 + 500 * k / n) * k / 16000)
                                         * min(1.0, k / 1600, (n - k) / 1600) for k in range(n)))
        self.whistle_from = int(WHISTLE_AT_S * 16000)

    def mix(self, chunk: bytes) -> bytes:
        if not self.on:
            self.i += len(chunk) // 2
            return chunk
        a = array.array("h", chunk)
        for k in range(len(a)):
            j = self.i + k
            v = a[k] + self.bed[j % len(self.bed)]
            w = j - self.whistle_from
            if 0 <= w < len(self.whistle):
                v += self.whistle[w]
            a[k] = max(-32768, min(32767, int(v)))
        self.i += len(a)
        return a.tobytes()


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


async def run_call(base: str, code: str, name: str, noise: str = "clean") -> dict:
    sc = SCENARIOS[name]
    http = Http(base, code)
    await asyncio.to_thread(http.post, "/api/reset")
    for pre in sc.get("pre", []):  # line state before the caller rings
        where, cmd = pre.rsplit("/", 1)
        await asyncio.to_thread(http.post, f"/api/sim/building/{cmd}/fault" if where == "building" else f"/api/sim/{where}/{cmd}")
    clips = {s.lstrip("~"): load_clip(s.lstrip("~")) for s in sc["steps"] if not s.startswith("!")}
    room = Room(NOISE[noise], statistics.mean(_rms(c) for c in clips.values()))
    mic: asyncio.Queue[bytes] = asyncio.Queue()
    st = {
        "t0": time.monotonic(), "case": None, "last_audio": 0.0, "playback_end": 0.0, "turn_done": True,
        "mark": None, "first_audio_after_mark": None, "entries": [], "tools": [], "agent": [], "caller": [],
        "errors": [], "photo_sent": False, "interrupted_at": 0.0,
    }
    now = time.monotonic
    replies: list[float] = []
    alarms: list[dict] = []
    barges: list[dict] = []

    frm = f"&from={sc['from']}" if sc.get("from") else ""
    async with websockets.connect(f"{base}/ws/call?code={code}{frm}&learn=0", max_size=None, open_timeout=30) as ws:

        async def reader() -> None:
            buf = ""
            async for m in ws:
                t = now()
                if isinstance(m, bytes):
                    if st["mark"] is not None and st["first_audio_after_mark"] is None:
                        st["first_audio_after_mark"] = t
                    if st["turn_done"] or t - st["last_audio"] > 0.6:
                        st["speech_started"] = t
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
                    st["interrupted_at"] = t
                elif k == "ledger":
                    st["entries"].append(ev["entry"])
                elif k == "tool_call":
                    st["tools"].append(ev["name"])
                elif k == "photo_request" and sc.get("photo"):
                    data = base64.b64encode((ROUTER / sc["photo"]).read_bytes()).decode()
                    for _ in range(3):  # the live camera first (~1 fps, like the app), then the photo
                        await ws.send(json.dumps({"type": "frame", "data": data}))
                        await asyncio.sleep(1.0)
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
                await ws.send(room.mix(chunk))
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
        steps = sc["steps"]
        for idx, step in enumerate(steps):
            if step.startswith("!"):
                cmd = step[1:]
                if cmd == "pay":  # the payment lands now; nothing to wait for
                    await asyncio.to_thread(http.post, f"/api/sim/{sc['customer']}/pay")
                    continue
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
            barge = step.startswith("~")
            if barge:  # once the verdict is out, wait until the agent is a second into a sentence, then talk over it
                def talking() -> bool:
                    t = now()
                    return (any(e["kind"] == "verdict" for e in st["entries"]) and t - st["last_audio"] < 0.3
                            and t - st.get("speech_started", t) > 1.0)
                end = now() + 30
                while now() < end and not talking():
                    await asyncio.sleep(0.05)
                started, long_turn = now(), talking()
                if sc.get("pay_on_barge"):  # the UPI payment lands just as the caller says they paid
                    await asyncio.to_thread(http.post, f"/api/sim/{sc['customer']}/pay")
            st["clip_end"] = None
            await mic.put(clips[step.lstrip("~")])
            while st.get("clip_end") is None:
                await asyncio.sleep(0.02)
            if barge:
                cut = st["interrupted_at"] if st["interrupted_at"] > started else None
                barges.append({"step": step, "agent_was_talking": long_turn,
                               "stopped_after_s": None if cut is None else round(cut - started, 2)})
            lat = await wait_speech(st["clip_end"], 25)
            replies.append(lat if lat is not None else float("nan"))
            if step.startswith(("id_", "mobile_", "tamil_id", "tel_id")):  # like a real caller, if the ID didn't land:
                for _ in range(3):  # say your name when asked, otherwise repeat the ID once
                    await wait_idle()
                    if any(e["source"] == "crm" and sc["customer"] in e["text"] for e in st["entries"]):
                        break
                    said = next((x for x in reversed(st["agent"]) if isinstance(x, str)), "").lower()
                    if any(w in said for w in ("naam", "name", "नाम", "peyar", "பெயர்")) and not st.get("named"):
                        st["named"], extra = True, NAME_CLIP[sc["customer"]]
                    elif st.get("id_repeats", 0) < 1:
                        st["id_repeats"], extra = st.get("id_repeats", 0) + 1, step
                    else:
                        break
                    st["clip_end"] = None
                    await mic.put(clips.get(extra) or load_clip(extra))
                    while st.get("clip_end") is None:
                        await asyncio.sleep(0.02)
                    await wait_speech(st["clip_end"], 25)
            nxt = steps[idx + 1] if idx + 1 < len(steps) else ""
            if not nxt.startswith("~"):  # a barge-in comes while the agent is still talking
                await wait_idle()
        await asyncio.sleep(8)  # late back-office results (a Network Ops report over A2A) land in the ledger
        await ws.send(json.dumps({"type": "end"}))
        for t in tasks:
            t.cancel()

    await asyncio.sleep(1.5)  # the call closes and writes its cost
    case = await asyncio.to_thread(http.get, f"/api/cases/{st['case']}") if st["case"] else {}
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
        "payment_processing": any("processing" in " ".join(v.get("reasons", [])) for v in verdicts)
                              and not any("reactivation raised" in a for a in actions),
        "credit_policy": any(e["kind"] == "policy" and "SOP-04" in e["text"] for e in st["entries"]),
        "undone": any("reactivation request cancelled" in a for a in actions),
        "handoff": any("handed to a specialist" in a for a in actions),
        "network_ops": any("reported to Network Ops" in a for a in actions),
    }
    cost = case.get("cost") or {}
    good = [r for r in replies if r == r]
    return {
        "scenario": name, "noise": noise, "case": st["case"], "found_customer": found_id, "id_repeats": st.get("id_repeats", 0), "said_name": bool(st.get("named")), "language": case.get("language"),
        "language_ok": (not sc.get("language")) or case.get("language") in LANG_OK.get(sc["language"], {sc["language"]}),
        "final_verdict": final, "verdict_ok": sc["expect"] is None or final == sc["expect"],
        "action_ok": did[sc["action"]], "false_dispatch": (visit and not withdrawn) and sc["visit"] is False,
        "false_close": case.get("status") == "closed" and not did[sc["action"]],
        "barge_in": barges, "cost_inr": cost.get("inr"), "minutes": cost.get("minutes"), "model_turns": cost.get("turns"),
        "tokens": cost.get("tokens"), "stages": [e.get("stage") for e in [case] if e.get("stage")],
        "reply_s": [round(r, 2) for r in replies], "reply_median_s": round(statistics.median(good), 2) if good else None,
        "alarms": alarms, "photo_sent": st["photo_sent"],
        "camera_read": next((e["text"] for e in st["entries"] if e["source"] == "camera"), None),
        "photo_ok": (not sc.get("needs_photo")) or any(e["source"] == "camera" for e in st["entries"]), "tools": st["tools"], "actions": actions,
        "caller_heard": " | ".join(x.strip() for x in st["caller"] if x.strip()), "agent": st["agent"], "errors": st["errors"],
        "seconds": round(now() - st["t0"], 1),
    }


async def main() -> None:
    global OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default="ws://localhost:8090")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--only", default="")
    ap.add_argument("--noise", default="clean", help="comma list of " + ",".join(NOISE))
    ap.add_argument("--out", default=str(OUT), help="results file (default eval/results/voice.json)")
    args = ap.parse_args()
    OUT = Path(args.out)
    code = os.environ.get("DEMO_CODE", "")
    names = [n for n in SCENARIOS if not args.only or n in args.only.split(",")]
    noises = args.noise.split(",")
    results = json.loads(OUT.read_text()).get("calls", []) if OUT.exists() and (args.only or args.noise != "clean") else []
    results = [r for r in results if not (r["scenario"] in names and r.get("noise", "clean") in noises)]
    for i in range(args.runs):
        for noise in noises:
            for n in names:
                try:
                    r = await run_call(args.base, code, n, noise)
                except Exception as e:  # a dropped call is a result too
                    r = {"scenario": n, "noise": noise, "errors": [f"{type(e).__name__}: {e}"], "verdict_ok": False, "action_ok": False,
                         "false_dispatch": False, "false_close": False}
                results.append(r)
                OUT.parent.mkdir(parents=True, exist_ok=True)
                OUT.write_text(json.dumps({"summary": {}, "calls": results}, indent=2, ensure_ascii=False))  # keep partial runs
                print(f"[{i + 1}] {noise:5} {n:8} verdict={r.get('final_verdict')!s:20} ok={r['verdict_ok']!s:5} action={r['action_ok']!s:5} "
                      f"false_dispatch={r['false_dispatch']!s:5} id={r.get('found_customer')} reply={r.get('reply_median_s')} "
                      f"barge={r.get('barge_in')} ₹{r.get('cost_inr')} err={r.get('errors')}", flush=True)
    summary = {c: summarize([r for r in results if r.get("noise", "clean") == c]) for c in NOISE if any(r.get("noise", "clean") == c for r in results)}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"summary": summary, "calls": results}, indent=2, ensure_ascii=False))
    print(json.dumps(summary, indent=2, ensure_ascii=False))


def _pct(xs: list[float], q: float) -> float | None:
    return round(sorted(xs)[min(len(xs) - 1, int(math.ceil(q * len(xs))) - 1)], 2) if xs else None


def summarize(results: list[dict]) -> dict:
    good = [x for r in results for x in r.get("reply_s", []) if x == x]
    alarm = [a["speech_after_s"] for r in results for a in r.get("alarms", []) if a.get("speech_after_s") is not None and a["event"] != "greeting"]
    stops = [b["stopped_after_s"] for r in results for b in r.get("barge_in", [])
             if b.get("agent_was_talking") and b.get("stopped_after_s") is not None]
    barges = [b for r in results for b in r.get("barge_in", []) if b.get("agent_was_talking")]
    inr = [r["cost_inr"] for r in results if r.get("cost_inr") is not None]
    mins = sum(r.get("minutes") or 0 for r in results if r.get("cost_inr") is not None)
    resolved = sum(r["action_ok"] for r in results)
    return {
        "calls": len(results),
        "verdict_correct": sum(r["verdict_ok"] for r in results),
        "action_correct": resolved,
        "false_dispatches": sum(r["false_dispatch"] for r in results),
        "false_closes": sum(bool(r.get("false_close")) for r in results),
        "customer_found": sum(bool(r.get("found_customer")) for r in results),
        "photo_ok": sum(bool(r.get("photo_ok")) for r in results),
        "reply_p50_s": _pct(good, 0.5), "reply_p95_s": _pct(good, 0.95),
        "alarm_to_speech_median_s": round(statistics.median(alarm), 2) if alarm else None,
        "barge_in_stopped": f"{len(stops)}/{len(barges)}", "barge_in_stop_median_s": round(statistics.median(stops), 2) if stops else None,
        "cost_inr_per_call": round(statistics.mean(inr), 2) if inr else None,
        "cost_inr_per_min": round(sum(inr) / mins, 2) if mins else None,
        "cost_inr_per_resolved_call": round(sum(inr) / resolved, 2) if inr and resolved else None,
    }


if __name__ == "__main__":
    asyncio.run(main())
