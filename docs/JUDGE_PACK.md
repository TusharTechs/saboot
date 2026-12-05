# Saboot: judge review pack

**Build with Google Gemini** (YourStory × Google Cloud × Hack2skill) · **PS 03: Customer & Frontline Voice Agents** ·
team *The Interrupters* (Tushar Agarwal)

This page has everything needed to judge Saboot end to end:
- what it is
- how to see it working, in 2 or 10 minutes
- where each judging criterion is met, with links to the code
- how the numbers were measured
- what isn't done yet

## 1. Links

| What | Where |
|---|---|
| Demo video (1:59) | https://youtu.be/93VF2EGqRHU |
| Live app | https://saboot-120836375950.us-east4.run.app (append `?code=<access code>`; the code is in the submission form) |
| Dispatcher + NOC console | https://saboot-120836375950.us-east4.run.app/dispatcher?code=… |
| Insights & ROI | https://saboot-120836375950.us-east4.run.app/insights?code=… |
| Code | https://github.com/TusharTechs/saboot |
| LinkedIn post | https://lnkd.in/p/g8WKc7zV |
| Submission answers | [SUBMISSION.md](SUBMISSION.md) |
| Architecture | [assets/architecture.png](assets/architecture.png) |
| Raw eval results | [../eval/results/voice.json](../eval/results/voice.json) |

## 2. Saboot in 30 seconds

Indian ISPs send a technician to many "no internet" calls that turn out to be a failed UPI payment, an area outage, a
building splitter or a loose cable. Saboot answers those calls on **Gemini Live**, in the caller's language and
over a noisy room. While it talks, it checks the line, the bill, the outage feed and the neighbours.

A **rules engine in code** decides the fault from an **evidence ledger**. Saboot then takes the action:
- raises a reactivation, after a spoken read-back and the caller's "haan";
- files a building fault with an **ADK Network Ops agent** over **A2A**;
- or requests a technician from an **ADK Dispatch agent**.

People make the costly decisions. A named NOC engineer declares outages, and a dispatcher approves visits, including
from **Gemini Enterprise**, where the same agents are registered. **The caller hears the decision while still on
the line.**

## 3. See it work

### In 2 minutes: the video
[youtu.be/93VF2EGqRHU](https://youtu.be/93VF2EGqRHU). Three real calls, recorded live against the deployed app. Only
the dispatcher's wait in Gemini Enterprise is sped up, and it's marked on screen. Chapters:

| Time | What you see | PS 03 must-have shown |
|---|---|---|
| 0:12 | **Call 1, billing.** A Hinglish caller with a TV and traffic in the room. The line, bill and outage checks run in parallel. He cuts in ("maine pay kiya!") and the agent stops mid-word and re-checks. Payment processing, so no technician. | Interruption, Hinglish, noise, action, grounding (SOP-03 §2) |
| 0:35 | **Call 2, building fault.** 4 of 7 neighbours on the same splitter are down. The Network Ops agent (ADK, A2A) files it, a named NOC engineer declares the outage in the console, and the caller hears the cause and the 8 PM fix time live. | Real action, human oversight, multi-agent |
| 1:07 | **Call 3, repeat fault, in Hindi.** Case history and Memory Bank show a reseat 10 days ago. SOP-02 sends a technician. | Memory, knowledge, sentiment, action |
| 1:34 | **Gemini Enterprise.** Dispatcher Ravi asks the Saboot Dispatch agent for the evidence, the SOP-02 check and an approval. Rajesh hears his 4–6 PM slot while still on the call. | **Gemini Enterprise**, human in the loop |
| 1:47 | **Insights & ROI**, then the architecture. | ROI, recurring themes |

### In 10 minutes: the live app (Chrome or Edge, headphones recommended)
1. Open the live app with `?code=<access code>`. Expand **Demo controls** and press **Reset demo data**.
2. **Billing with a barge-in:**
   - Set **Calling from** to *Venkata Ramana (bill failed)* and press the green call button.
   - Say *"Mera internet kal raat se band hai, technician bhejo."* (English works too.)
   - The ledger fills (line up, ₹799 payment failed, no outage), and the verdict *Account billing* appears.
   - While the agent explains, press **Customer pays (UPI)** and talk over it: *"Maine abhi pay kar diya!"*
   - It stops, re-checks and says the service restores within 30 minutes (SOP-03 §2). No technician.
3. **Building fault and NOC:**
   - Press **Building fault (Sri Sai Towers)**, set **Calling from** to *Anjali*, and call: *"Internet band hai,
     laal batti jal rahi hai."*
   - In a second tab, open `/dispatcher?code=…`. The Network Ops agent's proposal appears under *Network*.
   - Type a name and an ETA, then press **Declare outage**. The caller hears the cause and the fix time.
4. **Repeat fault and dispatcher:**
   - Press **Repeat fault (Rajesh)**, set **Calling from** to *Rajesh*, and call: *"Phir se band ho gaya, LOS laal
     hai."*
   - The agent requests a visit (SOP-02 §1). In `/dispatcher`, press **Approve visit**, or use **Ask an agent** →
     *Dispatch agent*: *"Show me the evidence and approve it for today 4–6 PM."*
   - The caller hears the slot.
5. Open **`/insights?code=…`** for calls, avoided visits, AI cost, rule-flagged clusters and Gemini-written themes.
6. While calling, watch the live meters on every turn: **Reply time**, **Language**, **Stage** and **Call cost
   (₹)**.

Gemini Enterprise runs in the author's own tenant, so it can't be opened from outside. The video (1:34) and
[assets/screen-gemini-enterprise.jpg](assets/screen-gemini-enterprise.jpg) show it, and
[`scripts/register_gemini_enterprise.py`](../scripts/register_gemini_enterprise.py) shows the registration. The same
agents answer in the console's **Ask an agent** box, over the same A2A endpoint.

## 4. Scoring map: evidence for each criterion

### Use case & business impact (20%)
- **A real, costly, frequent problem:**
  - "No internet → send a technician" is the most common broadband support call.
  - 25–30% of truck rolls are cancellation candidates ([OnProcess via IQPC](https://www.iqpc.com/media/1004850/61779.pdf)).
  - India has about 48 M wireline lines plus 12 M 5G fixed-wireless homes, growing ~30% a year (TRAI, 2026).
- **Measured economics:**
  - Model cost: ₹3.87 per resolved call in a quiet room, ₹4.50 with a TV on (5 Dec 2026 eval, deployed settings).
  - Compare ₹1,000+ per technician visit and ₹40–120 per contact handled by a person.
  - Suggested pricing is per resolved call, for example ₹15. The numbers are in [SUBMISSION.md](SUBMISSION.md#commercial-viability).
- **Adoption path:**
  - It plugs into an ISP's existing systems: CRM, OLT, billing and the outage feed. They're mocked in [`isp.py`](../saboot/isp.py) behind the same function interface.
  - It works over web and phone ([`phone.py`](../saboot/phone.py), Twilio).
  - People approve anything that costs money.
- **Callers it serves:** Tier-2 and Tier-3 callers in Hinglish, Hindi, Tamil, Telugu and other Indian languages.

### Gemini Enterprise capability and agentic design (25%)
- **Gemini Enterprise as the staff surface:**
  - The Network Ops and Dispatch agents are registered in a Gemini Enterprise app as A2A agents ([`register_gemini_enterprise.py`](../scripts/register_gemini_enterprise.py)).
  - A dispatcher reviews the evidence pack, checks SOP-02 and approves from inside Gemini Enterprise, and the caller hears it mid-call (video 1:34).
- **Agent design:**
  - The voice agent is Gemini Live with 17 tools. It delegates to two ADK `LlmAgent`s on Gemini 4 over A2A ([`ops/agents.py`](../ops/agents.py), [`ops/server.py`](../ops/server.py), [`ops_client.py`](../saboot/ops_client.py)).
  - The agents are private on Cloud Run, called with Google ID tokens.
  - Each has a clear job: Network Ops files outage proposals and fleet health, Dispatch handles evidence packs, the policy check and decisions.
- **Guardrails by design:**
  - The rules engine decides faults; the model can't ([`rules.py`](../saboot/rules.py)).
  - A read-back gate in code covers account changes ([`call.py`](../saboot/call.py)).
  - Agents can only propose. Outages and visits need a named human.
  - Policy answers must cite retrieved SOP passages (Agent Platform Search).
- **Memory and knowledge:** Agent Engine Memory Bank ([`memory.py`](../saboot/memory.py)) and Agent Platform Search
  with citations ([`knowledge.py`](../saboot/knowledge.py)).
- **Proactive:**
  - Line alarms make the agent speak first.
  - An outage declared by the NOC is relayed to every live caller in that area ([`server.py`](../saboot/server.py)).

### Product quality & execution (25%)
- **Deployed and working:** two Cloud Run services, Firestore, Memory Bank and Search. Watch the video or use the
  live app.
- **Voice quality engineering:**
  - a near-field noise gate (without it the agent never spoke with a TV on);
  - about 1 s barge-in;
  - non-blocking tools so there's no dead air;
  - batched tool replies;
  - caller ID so nobody reads out an ID in noise;
  - an interim answer while a human decides;
  - reply time measured on the server.
- **Measured quality:**
  - 26 of 26 eval calls ended right in a quiet room and with a TV at 10 dB. With the TV almost as loud as the
    caller (5 dB) it was 7 of 13. There were 0 unneeded visits in any room.
  - Median reply was 1.8 s quiet and 2.8 s with a TV.
  - A same-day A/B shows that context compaction made calls 14% cheaper at the same accuracy (README, Results).
  - **101 hermetic unit tests.**
- **Honest UI:** every number on screen is measured (reply time, ₹ cost), and every claim the agent makes is in the
  ledger with its source.

### Innovation & presentation (20%)
- **Prompt cards:** a small base prompt and one stage card with only that stage's tools, swapped mid-call with
  `send_context_update`. They cut the text re-read per call by 42%.
- **An evidence ledger as the contract** between the model, the rules and the humans.
- **Language handling:**
  - Hindi vs Hinglish is decided from the caller's words.
  - Devanagari is romanised for display ([`translit.py`](../saboot/translit.py)).
  - Tamil, Telugu and Tanglish are supported.
- **Vision:** two Gemini models read the router's lights in parallel and flag disagreement.
- **Eval harness:** TTS callers are streamed as live audio with calibrated TV noise and barge-in, and cost is
  measured per call ([`eval/voice_eval.py`](../eval/voice_eval.py)).
- **Video:** three calls, real latency, honest labelling.

### User-generated content (10%)
LinkedIn: https://lnkd.in/p/g8WKc7zV. It tags Google Cloud India, YourStory and Hack2skill, uses #BuildwithGemini,
and includes the demo video.

## 5. PS 03 requirements checklist

| Requirement | How Saboot meets it | Evidence |
|---|---|---|
| Native voice-to-voice Gemini (Live API on Google Cloud) | `gemini-3.8-live` on Vertex AI, native audio both ways | [`call.py`](../saboot/call.py), video |
| Action-oriented, not Q&A | Reactivation, cancel/undo, outage proposal, technician request, hand-off | ledger *action* entries; video calls 1–3 |
| Interruptions | Barge-in stops playback in ~1 s and the agent re-checks | video 0:25; eval barge-in row |
| Regional accents, Hinglish / Tanglish | Hinglish, Hindi, Tamil, Tanglish, Telugu; others prompted | eval `tamil` row; [`cards.py`](../saboot/cards.py) |
| Intent, context, **sentiment** | `record_claim` stores intent and mood; anger twice → hand-off | `handoff` scenario |
| Retrieve organisational knowledge | Agent Platform Search over SOPs and manuals, cited ("SOP-03 §2") | [`knowledge/`](../knowledge), ledger *policy* entries |
| Execute a real action | Ledger, reactivation, outage proposal, technician booking | [`isp.py`](../saboot/isp.py), [`ops/`](../ops) |
| Hand off to a human | Specialist hand-off with the case; dispatcher and NOC decisions | `handoff` scenario; console |
| Tier-2 / Tier-3, telecom | Indian broadband, caller ID, noisy homes, phone line | — |

## 6. How the numbers were measured
- **Voice eval** ([`eval/voice_eval.py`](../eval/voice_eval.py)):
  - Caller turns are pre-generated with **Gemini TTS** in Hinglish, Tamil and Telugu.
  - They are streamed into `/ws/call` as live 16 kHz microphone audio in real time, exactly like the browser.
  - A TV recording and pink noise are mixed under the caller at a set SNR, plus a pressure-cooker whistle.
  - 12 scenarios × 3 rooms (quiet, 10 dB, 5 dB), one run per cell, 30 Nov 2026.
- **Scoring:**
  - Pass/fail is read from the case's **ledger**: the final verdict and the action taken against the expected
    ones. Unneeded dispatches and closes without the action are counted separately.
  - Reply time runs from the end of caller speech to the first agent audio.
  - Cost comes from the Live API's `usage_metadata`, priced in [`cost.py`](../saboot/cost.py).
- **Results:** [README → Results](../README.md#results), with the misses explained. Raw data is in
  [`voice.json`](../eval/results/voice.json).
- **Vision eval:** [`eval/vision_eval.py`](../eval/vision_eval.py) on synthetic router photos, 11/12. The miss is
  flagged for the caller to confirm.

## 7. Honest notes and limits
- **Synthetic world:**
  - LineOne Fibre, its customers, SOPs and history are fictional.
  - The callers in the eval and the video are voiced by Gemini TTS, and the video narration is Google Cloud TTS.
  - The backend systems are mocks with realistic behaviour; nothing is scripted in the agent.
- **Cost per minute** (₹2.90–3.31 measured) is above the ₹1–2 Indian voice deployments aim for.
  - Per resolved call it's already far below a visit or a human contact.
  - Compaction (now on by default) took 14% off. A tighter window reached ₹2 a minute, but the agent started
    forgetting the caller's "haan".
  - What's left is mostly the prompt card and tool definitions re-read on every turn, so trimming that comes next.
- **Insights demo week:** the Insights page mixes a seeded synthetic week (98 cases) with live demo calls. The seeded
  cases carry illustrative costs. Measured costs are the ones in the eval table.
- **At 5 dB SNR** (a TV almost as loud as the caller), spoken IDs fail: 4 of the 6 misses were a customer number the
  TV drowned out. Caller ID solves this and passed in every room.
- **Gemini Enterprise** can't be opened by judges (author's tenant). The video, screenshot and registration script
  show it, and the same agents answer in the console.

## 8. Likely questions (Demo Day Q&A)

**Why not let the model decide the fault?**
Because a wrong "send a technician" costs ₹1,000+, and a wrong "it's your bill" loses a customer. The model is great
at talking and at choosing which checks to run. A deterministic rules engine over the ledger decides, so every
verdict is explainable and testable (101 tests).

**What stops the agent changing an account on a misheard "yes"?**
The read-back gate in code. The agent must read the change back, and the caller must answer in a later turn. The
model's own `caller_confirmed: true` is ignored; in testing it set that while still asking.

**How does it cope with a noisy home?**
- A near-field gate keeps far-field sound (TV, neighbours) away from Gemini's turn detection.
- Barge-in needs deliberate speech.
- Caller ID avoids reading numbers out.
- It's measured at 10 dB and 5 dB SNR.

**Where is Gemini Enterprise in this?**
It's the staff surface. The Dispatch and Network Ops ADK agents are registered there as A2A agents, so a dispatcher
can review the evidence and approve without leaving Gemini Enterprise, and the decision flows back into the live
call.

**What would production need?**
- the ISP's real CRM, OLT and billing APIs behind the same tool interfaces;
- SSO for staff;
- OTP for account changes;
- phone numbers (the Twilio bridge exists);
- per-tenant SOPs in Agent Platform Search.

**Latency?**
Median reply 1.8 s quiet and 2.8 s with a TV, measured end to end through Cloud Run. The agent starts talking
("checking your line") while the tools run.

**Cost?**
₹3.87 per resolved call in a quiet room (measured), against ₹1,000+ for a visit. Compaction took 14% off in a
same-day A/B. Per minute it's ₹2.90–3.31, still above the Indian ₹1–2 target. Trimming the text re-read on every
turn is the next step.
