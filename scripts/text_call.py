"""Drive a call over the app's WebSocket with typed caller turns (no microphone).

    .venv/bin/python scripts/text_call.py [base_url] [scenario]
Scenarios: billing, unplug, fibre, dispatch, outage, dispute, tamil, undo, handoff.
Prints the agent's words, tool calls and the ledger. Turns starting with "!" are demo actions
(!unplug, !replug, !pay, !approve).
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
    # caller disputes the failed payment: the agent must re-check billing, not argue or trust
    "dispute": ["Internet band hai, technician bhejo.", "Customer ID H Y 2 0 4 8 1 7 3 3.", "!pay", "Arre maine pay kiya tha! Abhi UPI se kiya.", "Kitni der lagegi chalu hone mein?"],
    # Tamil / Tanglish caller with an area outage; asks about compensation (SOP-04 §2)
    "tamil": ["Vanakkam, nethu night-la irundhu internet varala.", "Customer ID K L 7 7 8 1 3 3 9 0.", "Oru naal mela aana compensation kidaikuma?"],
    # reactivation raised, then the caller changes their mind
    "undo": ["Mera internet kal se band hai.", "Customer ID H Y 2 0 4 8 1 7 3 3.", "Haan, reactivate kar do.", "Haan, sahi hai.",
             "Nahi ruko, woh cancel kar do, main pehle bank se baat karunga.", "Haan, cancel karo."],
    # angry caller asks for a person
    "handoff": ["Teen din se internet band hai, koi sunta hi nahi!", "Customer ID T S 4 4 6 6 1 2 3 4.", "Mujhe kisi insaan se baat karni hai, abhi!"],
    # the building splitter fails before the call: not the caller's cable; Network Ops files an outage proposal over A2A
    "building": ["!building", "Internet achanak band ho gaya, router pe laal batti jal rahi hai. Technician bhejo.", "Customer ID H Y 5 1 2 0 7 7 4 4.",
                 "Toh mujhe kuch karna padega kya?"],
    # Rajesh's cord was reseated 10 days ago (history + Memory Bank); it fails again -> repeat fault, technician (SOP-02 §1)
    "repeat": ["!unplug-first", "Internet phir se band ho gaya, LOS laal ho rahi hai.", "Customer ID H Y 6 2 0 3 9 9 1 5.",
               "Phir se cable nikal ke laga doon kya?", "Theek hai, shukriya."],
    # weak fibre: the dispatcher approves the visit by chatting with the Dispatch agent while the caller waits
    "agentdispatch": ["Internet bilkul nahi chal raha, LOS laal ho rahi hai.", "Mera mobile number 6 3 0 4 2 2 9 1 8 8 hai.", "!agent-approve", "Theek hai, shukriya."],
}
CUSTOMER = {"dispute": "HY20481733", "undo": "HY20481733", "tamil": "KL77813390", "handoff": "TS44661234",
            "building": "HY51207744", "agentdispatch": "TS44661234", "repeat": "HY62039915"}.get(SCENARIO, "HY39100581")


async def main() -> None:
    async with websockets.connect(f"{BASE}/ws/call?code={CODE}&learn=0", max_size=None) as ws:  # test calls don't teach Memory Bank
        t0 = time.monotonic()
        audio = 0
        turns = list(TURNS[SCENARIO])
        agent, agent_t, first_audio = "", None, None
        verbose = os.environ.get("VERBOSE") == "1"

        async def reader():
            nonlocal audio, agent, agent_t, first_audio
            async for m in ws:
                if isinstance(m, bytes):
                    audio += len(m)
                    if first_audio is None:
                        first_audio = time.monotonic() - t0
                    continue
                ev = json.loads(m)
                t = f"{time.monotonic() - t0:5.1f}s"
                if ev["type"] == "transcript" and ev["role"] == "agent":
                    if not agent:
                        agent_t = t  # when this utterance started
                    agent += ev["text"]
                elif ev["type"] in ("turn_complete", "interrupted") and agent:
                    cut = " [interrupted]" if ev["type"] == "interrupted" else ""
                    print(f"{agent_t} AGENT: {agent.strip()}{cut}")
                    agent = ""
                elif ev["type"] == "tool" and verbose:
                    print(f"{t}   -> {ev['name']}: {json.dumps(ev['result'], ensure_ascii=False)[:160]}")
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
                if cmd in ("unplug", "replug", "pay"):
                    post(f"/api/sim/{CUSTOMER}/{cmd}")
                elif cmd == "building":
                    post("/api/sim/building/kdp-srisai/fault")
                    continue  # set up before the caller speaks; no pause
                elif cmd == "unplug-first":
                    post(f"/api/sim/{CUSTOMER}/unplug")
                    continue
                elif cmd == "agent-approve":  # a human dispatcher approves by chatting with the Dispatch agent (A2A)
                    for _ in range(40):
                        waiting = [c for c in json.loads(get("/api/cases")) if c.get("status") == "awaiting_approval" and c.get("live")]
                        if waiting:
                            cid = waiting[0]["id"]
                            q = f"I'm Ravi, the dispatcher. Show me the evidence and policy check for {cid}, and if SOP-02 allows it, approve the visit for today 4-6 PM."
                            print(f"{time.monotonic() - t0:5.1f}s DISPATCHER -> dispatch agent: {q}")
                            reply = await asyncio.to_thread(lambda: json.loads(post("/api/agents/dispatch/ask", {"text": q})))
                            print(f"{time.monotonic() - t0:5.1f}s DISPATCH AGENT: {reply.get('reply', '')[:400]}")
                            break
                        await asyncio.sleep(1)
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
