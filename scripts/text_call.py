"""Drive a call over the app's WebSocket with typed caller turns (no microphone).

    .venv/bin/python scripts/text_call.py [base_url] [scenario]
Scenarios: billing, unplug, fibre, outage. Prints the agent's words, tool calls and the ledger.
"""
import asyncio
import json
import sys
import os
import time
import urllib.request

import websockets

BASE = sys.argv[1] if len(sys.argv) > 1 else "ws://localhost:8090"
SCENARIO = sys.argv[2] if len(sys.argv) > 2 else "billing"
CODE = os.environ.get("DEMO_CODE", "")
HTTP = BASE.replace("ws://", "http://").replace("wss://", "https://")
HEAD = {"Content-Type": "application/json", "x-demo-code": CODE}

TURNS = {
    "billing": ["Mera internet kal se band hai, technician bhejo.", "Customer ID H Y 2 0 4 8 1 7 3 3.", "Haan, maine UPI se pay kiya tha. Theek hai, reactivate kar do."],
    "fibre": ["Internet bilkul nahi chal raha, LOS laal ho rahi hai.", "Mera mobile number 6 3 0 4 2 2 9 1 8 8 hai.", "Haan, cable nikal ke wapas laga di, abhi bhi laal hai."],
    "unplug": ["Internet theek chal raha hai par kabhi kabhi slow ho jata hai.", "Customer ID H Y 3 9 1 0 0 5 8 1.", "!unplug", "!replug", "Haan, green cable dheeli thi, maine wapas laga di.", "Haan, ab chal raha hai."],
    "dispatch": ["Internet bilkul nahi chal raha, LOS laal ho rahi hai.", "Mera mobile number 6 3 0 4 2 2 9 1 8 8 hai.", "!approve", "Theek hai, shukriya."],
    "outage": ["Kal raat se internet band hai.", "Customer ID K L 7 7 8 1 3 3 9 0."],
}


async def main() -> None:
    async with websockets.connect(f"{BASE}/ws/call?code={CODE}", max_size=None) as ws:
        t0 = time.monotonic()
        audio = 0
        turns = list(TURNS[SCENARIO])
        agent = ""

        async def reader():
            nonlocal audio, agent
            async for m in ws:
                if isinstance(m, bytes):
                    audio += len(m)
                    continue
                ev = json.loads(m)
                t = f"{time.monotonic() - t0:5.1f}s"
                if ev["type"] == "transcript" and ev["role"] == "agent":
                    agent += ev["text"]
                elif ev["type"] == "turn_complete" and agent:
                    print(f"{t} AGENT: {agent.strip()}")
                    agent = ""
                elif ev["type"] == "tool_call":
                    print(f"{t}   tool {ev['name']}({ev['args']})")
                elif ev["type"] == "ledger":
                    e = ev["entry"]
                    print(f"{t}   [{e['kind']}/{e['source']}] {e['text']}")
                elif ev["type"] in ("error", "notice", "case"):
                    print(f"{t} {ev}")

        r = asyncio.create_task(reader())
        await asyncio.sleep(6)

        def post(path, body=None):
            req = urllib.request.Request(HTTP + path, data=json.dumps(body or {}).encode(), method="POST", headers=HEAD)
            return urllib.request.urlopen(req).read()

        def get(path):
            return urllib.request.urlopen(urllib.request.Request(HTTP + path, headers=HEAD)).read()

        for turn in turns:
            if turn.startswith("!"):
                cmd = turn[1:]
                print(f"{time.monotonic() - t0:5.1f}s ** {cmd}")
                if cmd in ("unplug", "replug"):
                    post(f"/api/sim/HY39100581/{cmd}")
                elif cmd == "approve":
                    for _ in range(40):  # wait for the agent to ask the dispatcher
                        cases = json.loads(get("/api/cases"))
                        waiting = [c for c in cases if c.get("status") == "awaiting_approval" and c.get("live")]
                        if waiting:
                            print(f"{time.monotonic() - t0:5.1f}s ** dispatcher approves {waiting[0]['id']}")
                            post(f"/api/cases/{waiting[0]['id']}/decision", {"approved": True, "note": "Ravi, today 4-6 PM"})
                            break
                        await asyncio.sleep(1)
                await asyncio.sleep(12)
                continue
            print(f"{time.monotonic() - t0:5.1f}s CALLER: {turn}")
            await ws.send(json.dumps({"type": "text", "text": turn}))
            await asyncio.sleep(14)
        await asyncio.sleep(4)
        print(f"audio received: {audio} bytes")
        await ws.send(json.dumps({"type": "end"}))
        r.cancel()


asyncio.run(main())
