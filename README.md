<p align="center"><img src="docs/assets/banner.png" alt="Saboot: evidence before engineers. A Gemini Live voice agent for India's broadband helplines" width="100%"></p>

<p align="center">
  <a href="https://youtu.be/93VF2EGqRHU"><img alt="Demo video" src="https://img.shields.io/badge/demo-2%20min%20video-FF0000?logo=youtube&logoColor=white"></a>
  <a href="https://saboot-120836375950.us-east4.run.app"><img alt="Live app" src="https://img.shields.io/badge/live-Cloud%20Run-4285F4?logo=googlecloud&logoColor=white"></a>
  <img alt="Gemini Live" src="https://img.shields.io/badge/Gemini%20Live-native%20audio-8E75B2?logo=googlegemini&logoColor=white">
  <img alt="Gemini Enterprise" src="https://img.shields.io/badge/Gemini%20Enterprise-A2A%20agents-8E75B2?logo=googlegemini&logoColor=white">
  <img alt="ADK + A2A" src="https://img.shields.io/badge/ADK-A2A-34A853">
  <img alt="Tests" src="https://img.shields.io/badge/tests-101%20passing-19b892">
  <img alt="Python" src="https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="License" src="https://img.shields.io/badge/license-all%20rights%20reserved-lightgrey">
</p>

<p align="center"><b>Build with Google Gemini</b> (YourStory × Google Cloud × Hack2skill) · <b>PS 03: Customer & Frontline Voice Agents</b></p>

**Saboot** (सबूत, "proof") is a voice agent for broadband support. A caller says *"Internet band hai, technician
bhejo"*. While Saboot talks to them in Hinglish, Hindi, Tamil, Telugu or English, it checks four things:
- the line
- the bill
- the outage feed
- the neighbours on the same splitter

Code, not the model, decides what is wrong. A technician goes out only when the evidence says so and a human approves.

> **Judges:** start with the [**judge review pack**](docs/JUDGE_PACK.md). It covers a 10-minute evaluation path, a
> scoring map with evidence for every criterion, and the eval method. The access code for the live app is in the
> submission form.

## Links

| What | Where |
|---|---|
| 🎥 Demo video (1:59, three live calls) | **https://youtu.be/93VF2EGqRHU** |
| 🌐 Live app (Cloud Run, us-east4) | **https://saboot-120836375950.us-east4.run.app**: caller `/`, dispatcher and NOC `/dispatcher`, Insights `/insights` (access code in the submission form) |
| 🧑‍⚖️ Judge review pack | [`docs/JUDGE_PACK.md`](docs/JUDGE_PACK.md) |
| 📝 Submission answers (PS 03 form) | [`docs/SUBMISSION.md`](docs/SUBMISSION.md) |
| 💼 LinkedIn post (#BuildwithGemini) | https://lnkd.in/p/g8WKc7zV |
| 🏗️ Architecture diagram | [`docs/assets/architecture.png`](docs/assets/architecture.png) ([SVG](docs/assets/architecture.svg)) |
| 📊 Voice eval results (raw) | [`eval/results/voice.json`](eval/results/voice.json) |
| 🎬 Demo script | [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md) |
| ☎️ Phone line setup (Twilio) | [`docs/PHONE.md`](docs/PHONE.md) |

[![Watch the 2-minute demo](docs/assets/thumbnail.jpg)](https://youtu.be/93VF2EGqRHU)

## The problem

"No internet" is the most common broadband support call in India, and the easy way to close it is to send a
technician. Many of those visits find nothing to fix:
- a UPI AutoPay that failed and suspended the account
- a known area outage
- a building splitter that failed for every flat at once
- a patch cord the caller could have reseated in thirty seconds

Industry studies put 25–30% of truck rolls as avoidable. Each visit costs the ISP ₹1,000+ and costs the customer a
day. The phone agent can't see the network, billing and outage state at once, and callers describe the same fault
in a dozen ways and languages, usually with the TV on.

## What makes Saboot stand out

1. **It acts, it doesn't just answer.** Saboot raises and cancels reactivations, files building faults, requests
   technician visits and hands off to a person. Every action is written to an **evidence ledger** that cites what
   the caller said, what the systems showed and which SOP applied.
2. **Gemini talks; code decides what's true.** A deterministic rules engine ([`rules.py`](saboot/rules.py)) turns
   the evidence into a verdict, so the model can't invent a fault or skip a policy. An account change needs a spoken
   read-back and a "haan" from the caller, enforced in code. The model's own `caller_confirmed: true` is never
   enough.
3. **Agents propose, people decide, in Gemini Enterprise.** Two **ADK** agents on Gemini 4 (Network Ops and
   Dispatch) run behind a private Cloud Run service over **A2A**. They are registered in a **Gemini Enterprise** app,
   where a dispatcher asks for the evidence, checks SOP-02 and approves the visit. **The caller hears the decision
   while still on the line.**
4. **Built for real Indian calls.** Saboot handles Hinglish, Hindi, Tamil, Tanglish, Telugu and English.
   - A near-field **noise gate** keeps a TV from being heard as the caller.
   - **Barge-in** stops the agent within about a second.
   - **Caller ID** spares the caller from reading out a 10-digit ID over a noisy line.
   - Devanagari transcripts are shown in Hinglish, so the conversation panel reads one way.
5. **Measured, not claimed.** A voice eval streams Gemini TTS callers into the app as live microphone audio: 13
   scenarios in 3 rooms (quiet, TV at 10 dB, TV at 5 dB).
   - **In a quiet room and with the TV at 10 dB, all 26 calls ended on the right verdict and the right action.**
     With the TV almost as loud as the caller (5 dB) it was 7 of 13. There were **0 unneeded technician visits** in
     any room.
   - Median reply time was **1.8 s** in a quiet room and **2.8 s** with the TV on.
   - Cost was **₹3.87 per resolved call** in a quiet room and **₹4.50** with the TV on, computed from the Live API's
     token counts.
6. **Engineered for cost.**
   - The agent carries a small base prompt and one card for its current stage, with only that stage's tools. Code
     swaps the card mid-call with `send_context_update`. Together with batched tool replies, this cut the text the
     model re-reads on a call by **42%**.
   - Context compaction keeps about the last minute of the conversation and puts the case facts in the card. In an
     A/B on the same day it cut **14%** off the cost of a call.
7. **Speaks first when the network does.** After a loss-of-signal alarm or a human's decision, the agent speaks
   within a median 0.82–0.88 s, unprompted. An outage declared by the NOC is relayed to every caller in that area
   who is already on the line.

## What it does on a call

| Caller says | Systems show | Saboot does |
|---|---|---|
| "Kal se band hai, technician bhejo" | Line up, ₹799 payment failed | Explains it, then raises a reactivation only after a read-back and a clear "haan". **No visit.** |
| *(cuts in)* "Arre, maine pay kiya tha!" | Payment now processing | Stops talking and re-checks billing; the rules re-decide. "30 minutes, per SOP-03 §2." **No visit.** |
| "Router pe laal batti, technician bhejo" | Line down, and 4 of 7 neighbours on the splitter too | Building fault. The **Network Ops agent** files an outage proposal and a named NOC engineer declares it. The caller hears the ETA live. **No visit.** |
| "Phir se band ho gaya" | Same fault 10 days after a reseat (history + Memory Bank) | Repeat within 14 days, so a technician (SOP-02 §1). The **Dispatch agent** checks policy and the dispatcher approves in **Gemini Enterprise** mid-call. |
| "Kabhi kabhi slow ho jata hai" | Healthy line, then a loss-of-signal alarm | **Speaks first** when the alarm fires, walks the caller through the fix and confirms it from the network. **No visit.** |
| "Nethu night-la irundhu internet varala" (Tanglish) | Area outage | Answers in Tamil with the ETA and the outage-credit policy (SOP-04 §2). |
| "నిన్న రాత్రి నుంచి ఇంటర్నెట్ రావట్లేదు" (Telugu) | ₹799 payment failed | Answers in Telugu; reactivation after a read-back in Telugu. |
| "Mujhe insaan se baat karni hai!" | Caller upset twice | Hands off to a specialist with the full case. |

## Screenshots

| Caller app: evidence ledger, verdict, live meters | NOC console: a named engineer declares the outage |
|---|---|
| ![Caller app](docs/assets/screen-caller.jpg) | ![NOC console](docs/assets/screen-noc.jpg) |
| **Gemini Enterprise: the dispatcher approves over A2A** | **Insights & ROI: clusters and Gemini-written themes** |
| ![Gemini Enterprise](docs/assets/screen-gemini-enterprise.jpg) | ![Insights](docs/assets/screen-insights.jpg) |

## Architecture

![Saboot architecture](docs/assets/architecture.png)

### A call, end to end (Call 3 from the video: a repeat fault approved in Gemini Enterprise)

```mermaid
sequenceDiagram
    autonumber
    actor C as Caller (Rajesh)
    participant S as saboot (Cloud Run)
    participant G as Gemini Live
    participant R as Rules engine
    participant M as Memory Bank + history
    participant D as Dispatch agent (ADK, A2A)
    actor H as Dispatcher (Gemini Enterprise)
    C->>S: "Internet phir se band hai, LOS laal hai" (16 kHz audio)
    S->>G: audio through the near-field gate
    Note over S: caller ID recognises Rajesh before he speaks
    G->>S: check_line, check_account, check_area_outage (NON_BLOCKING)
    G-->>C: "Main aapki line abhi check kar raha hoon"
    S->>M: past cases: reseated 10 days ago
    S->>R: ledger: no light, neighbours fine, bill paid, repeat
    R-->>S: verdict device_or_fibre, SOP-02 §1 allows a visit
    S->>G: send_context_update: "dispatch" card + its tools
    G->>S: request_field_visit
    S->>D: evidence pack over A2A (Google ID token)
    G-->>C: "Dispatcher ko bhej diya hai, decision aate hi bataunga"
    H->>D: "Show me the evidence… approve today 4–6 PM"
    D->>S: decision recorded (named human)
    S->>G: system update: visit approved 4–6 PM
    G-->>C: "Rajesh ji, technician aaj 4 se 6 ke beech aayega"
```

## Technical implementation

### Voice: Gemini Live, native audio ([`saboot/call.py`](saboot/call.py), [`saboot/audio.py`](saboot/audio.py))
- **`gemini-3.8-live` on Vertex AI**, native audio in and out, with input and output transcription, session
  resumption and context-window compression for long calls, and live camera frames at 1 fps.
- **17 function tools, 9 of them `NON_BLOCKING`.** The agent keeps talking while the line, billing and outage
  checks run. Results come back with `FunctionResponseScheduling` set to **SILENT** (bookkeeping) or **WHEN_IDLE**
  (results the caller should hear), and parallel tool calls are answered in one batched reply.
- **Never dead air:**
  - If the model goes quiet after bookkeeping, it gets a turn.
  - If it stalls after the checks, the rules engine pushes the verdict.
  - A technician request gets an immediate interim answer ("with the dispatcher, decision pending"), and the human
    decision arrives later as a system update. (Interim `will_continue` responses were measured to hang the session,
    so they aren't used.)
- **Barge-in:** when the caller talks over the agent, playback stops in the browser (or Twilio's queue is cleared)
  in about 1 s.
- **Near-field noise gate:** without it, Gemini's turn detection heard a TV 10 dB under the caller as the caller
  still talking, and the agent never spoke. The gate silences far-field sound and needs deliberate speech to
  interrupt.
- **Reply time is measured on the server** from the moment the gate hears the caller stop, not estimated in the
  browser. It's shown on every turn.
- **Caller ID:** a registered number is recognised before anyone speaks and the caller only confirms. A spoken ID
  that comes out garbled ("AL7781339" for KL77813390) is matched to an account only after the caller gives a name
  and code confirms it. The agent never says a name first.

### Decisions in code ([`saboot/rules.py`](saboot/rules.py), [`saboot/ledger.py`](saboot/ledger.py))
- **Evidence ledger:** typed entries (claim, observation, policy, test, verdict, action), each with its source and
  time. The ledger is the case record and what the UI shows.
- **Rules engine,** in priority order:
  - an area outage wins;
  - neighbours down on the same splitter mean a building fault;
  - a repeat within 14 days of a reseat means the connector;
  - a camera reading that disagrees with the network goes to a human.
  A test passes only if the **network** shows the line up. When a caller disputes a system ("maine pay kiya tha"),
  the agent re-checks and the rules run again on the fresh evidence.
- **Read-back gate:** an account change needs a read-back *and* a caller turn after it was spoken.

### Prompt cards ([`saboot/cards.py`](saboot/cards.py))
- A small base prompt plus one card for the current stage, with only that stage's tools. The stages are identify,
  diagnose, billing, home fix, dispatch, outage, building, hand-off and close.
- Code switches the card from the verdict with `send_context_update`.
- Measured effect: **42%** less text re-read per call (model turns 19 → 14), and cost per call from ₹4.99 to ₹3.81
  on the same scenario.
- **Compaction** (on by default, `SABOOT_COMPACT`): the Live session keeps a sliding window of about the last
  minute, and code writes the case so far (caller, language, verdict, actions taken) into the card, so nothing the
  call depends on is lost. Each model turn then re-reads 27% less input audio (see the A/B under Results).

### Back-office agents and Gemini Enterprise ([`ops/`](ops), [`scripts/register_gemini_enterprise.py`](scripts/register_gemini_enterprise.py))
- **Network Ops** and **Dispatch** are ADK `LlmAgent`s on Gemini 4 Hydrogen, served with the A2A SDK from a
  **private** Cloud Run service (`--no-allow-unauthenticated`).
  - The voice service calls them with a **Google ID token**; only its service account holds `run.invoker`.
  - They serve A2A v1.0 with v0.3 compatibility.
- Both are **registered in a Gemini Enterprise app**. Staff chat with the same agents there: ask for the evidence
  pack, check SOP-02 and approve. Gemini Enterprise calls the private service with its own service identity (Cloud
  Run IAM).
- Agents can only **propose**. Declaring an outage or approving a visit takes a named person, from the console or
  from Gemini Enterprise.
- A decision reaches the live call as a `[system update]` and the agent speaks it. An outage declared by the NOC is
  also relayed to every live caller in that area.

### Knowledge, memory, language
- **Agent Platform Search** (Discovery Engine) over the ISP's SOPs and router manuals in
  [`knowledge/`](knowledge). Policy answers come only from retrieved passages and are cited in speech and in the
  ledger ("SOP-03 §2"). If search is slow, a local BM25 index answers within a 2 s budget.
- **Agent Engine Memory Bank** remembers the caller across calls ("last time we reseated your cable"). It adds
  context and never decides a fault. Eval and test calls don't write to it.
- **Language:**
  - Hindi vs Hinglish is decided from the caller's actual words (English loanwords in Latin or Devanagari), not
    from the model's guess.
  - Devanagari transcripts are romanised for display ([`translit.py`](saboot/translit.py): loanwords, schwa
    deletion, nasals), while the ledger keeps the original.
- **Vision:** a router photo is read by Gemini 3.8 Flash and 3.5 Flash-Lite in parallel, each with a time limit;
  disagreements are flagged.

### Cost, insights, channels
- **Cost is metered, not estimated:** the Live API's `usage_metadata` (tokens by modality, per model turn) is priced
  in [`cost.py`](saboot/cost.py) and shown live in ₹ on every call.
- **Insights & ROI:**
  - Rules flag clusters, either one building or one cause across the city.
  - Gemini 4 writes the week's recurring themes with suggested actions.
  - Avoided visits are priced with inputs the ISP can edit.
- **Phone line:** Twilio Media Streams feed the same pipeline ([`phone.py`](saboot/phone.py)). Audio is 8 kHz μ-law
  in and out, with caller ID from the call, signed webhooks, and barge-in that clears Twilio's queue.

## Results

The voice eval streams Gemini TTS callers into the app as live 16 kHz audio, exactly like the browser. A TV and pink
noise are mixed under the caller at a set SNR, plus a pressure-cooker whistle. 13 scenarios × 3 rooms, one run per
cell, 5 December 2026, `gemini-3.8-live`, with the deployed settings (compaction on). Raw results are in
[`eval/results/voice.json`](eval/results/voice.json).

**Quiet room and TV at 10 dB: 26 of 26 calls ended on the right verdict and the right action. TV at 5 dB: 7 of 13.
No unneeded technician visit in any room.**

| | Quiet room | TV, 10 dB SNR | TV, 5 dB SNR |
|---|---|---|---|
| Right verdict | 13/13 | 13/13 | 9/13 |
| Right action taken | 13/13 | 13/13 | 7/13 |
| Unneeded technician visits | 0 | 0 | 0 |
| Closed without the action | 0 | 0 | 0 |
| Caller identified from speech | 13/13 | 13/13 | 9/13 |
| Reply time p50 / p95 | 1.81 s / 4.92 s | 2.83 s / 4.53 s | 2.59 s / 4.51 s |
| Alarm or approval → agent speaks (median) | 0.80 s | 0.83 s | 0.83 s |
| Barge-in: agent stopped | (none in script) | 1/1 in 1.00 s | 0/1 |
| ₹ per call / per minute | ₹3.87 / ₹2.90 | ₹4.50 / ₹3.31 | ₹5.14 / ₹3.30 |
| ₹ per resolved call | ₹3.87 | ₹4.50 | ₹9.55 |

| Scenario | Quiet room | TV, 10 dB SNR | TV, 5 dB SNR |
|---|---|---|---|
| billing | ✅ ₹4.53 | ✅ ₹5.37 | ✅ ₹4.53 |
| fibre | ✅ ₹3.25 | ✅ ₹4.60 | ❌ ₹7.29 |
| unplug | ✅ ₹5.98 | ✅ ₹5.45 | ❌ ₹4.92 |
| camera | ✅ ₹4.46 | ✅ ₹6.27 | ✅ ₹5.73 |
| outage | ✅ ₹2.11 | ✅ ₹2.12 | ❌ ₹2.91 |
| callerid | ✅ ₹4.01 | ✅ ₹5.42 | ✅ ₹3.25 |
| dispute | ✅ ₹3.67 | ✅ ₹5.68 | ❌ ₹4.79 |
| undo | ✅ ₹4.96 | ✅ ₹5.12 | ❌ ₹5.40 |
| handoff | ✅ ₹3.40 | ✅ ₹3.05 | ✅ ₹4.69 |
| building | ✅ ₹2.79 | ✅ ₹3.72 | ✅ ₹4.24 |
| repeat | ✅ ₹3.48 | ✅ ₹3.85 | ❌ ₹8.22 |
| tamil | ✅ ₹2.67 | ✅ ₹3.10 | ✅ ₹5.29 |
| telugu | ✅ ₹4.98 | ✅ ₹4.79 | ✅ ₹5.63 |

**What the misses were (all at 5 dB, where the TV is almost as loud as the caller):**
- **fibre, outage, undo, repeat:** the customer number never came through. The TV news was transcribed in its place
  ("Aaj ki taaza khabar"), so the agent kept asking and nothing was changed for an unverified caller.
- **unplug:** the caller's "it works now" was lost, so the case wasn't closed as fixed on the call.
- **dispute:** the caller's "haan" to the read-back was lost, so no request was raised.

Caller ID (the `callerid` row) avoids reading numbers out at all and passed in every room.

**Cost A/B: compaction on vs off.** We ran all 39 calls twice on the same day, once with compaction off
([`voice_compaction_off.json`](eval/results/voice_compaction_off.json)):

| | Compaction off | Compaction on (deployed) |
|---|---|---|
| Right verdict and action, all rooms | 34/39 | 33/39 |
| Quiet room + TV at 10 dB | 24/26 | **26/26** |
| TV at 5 dB | 10/13 | 7/13 |
| Unneeded technician visits | 0 | 0 |
| ₹ per call | ₹5.22 | **₹4.50 (−14%)** |
| ₹ per minute | ₹3.74 | **₹3.18 (−15%)** |
| Input audio tokens per call | 9,370 | **6,875 (−27%)** |
| Reply time p50 | 2.55 s | 2.62 s |

- Most of the saving is input audio: each model turn re-reads less of the call.
- Accuracy is the same within the run-to-run noise of one run per cell.
  - At 5 dB both versions mostly lose the spoken customer number to the TV.
  - Compaction was better at 10 dB and worse at 5 dB.
- Two other ideas didn't help:
  - Pausing the audio stream during silence gave no saving and slower replies.
  - A tighter compaction window (2,500 tokens) reached ₹2.02 a minute but got 19 of 26 right, because the agent
    forgot the caller's "haan".

**Cost:**
- ₹3.87 per resolved call in a quiet room and ₹4.50 with a TV on.
- That compares with ₹1,000+ for a technician visit, or ₹40–120 for a contact handled by a person.
- Per minute (₹2.90–3.31) it's still above the ₹1–2 Indian voice deployments aim for.
  - About 1,600 tokens of prompt card and tool definitions are re-read on every turn.
  - Trimming that text and taking fewer model turns per call are the next steps.

**Unit tests:** 101 hermetic tests (`pytest`) cover the rules, the ledger, the read-back gate, the noise gate, tool
batching, A2A bridging, caller ID, language detection, transliteration, cost and insights. They need no cloud access.

## Run it locally

Saboot runs on **macOS, Linux and Windows**. The tests and the dispatcher and Insights pages work offline. A live
voice call needs a Google Cloud project with Vertex AI, because the voice is Gemini Live.

**You need:**
- [Python 3.12](https://www.python.org/downloads/)
- [Google Cloud CLI](https://cloud.google.com/sdk/docs/install) (`gcloud`)
- a project with the **Vertex AI API** enabled
- Chrome or Edge, for the microphone

Optional extras:
- Agent Platform Search, Memory Bank and Firestore (each falls back to a local or in-memory version)
- Docker

### 1. Configure (all systems)

```bash
git clone https://github.com/TusharTechs/saboot.git && cd saboot
cp .env.example .env        # Windows PowerShell: Copy-Item .env.example .env
```

Edit `.env`:
- set `GOOGLE_CLOUD_PROJECT`;
- add `SABOOT_STORE=memory` (no Firestore needed) and `KNOWLEDGE_BACKEND=local` (BM25 over `knowledge/`);
- leave `DEMO_CODE` empty locally for no access code.

Then sign in once:

```bash
gcloud auth application-default login
```

### 2a. macOS / Linux

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m pytest -q                                   # 101 tests, no cloud needed
.venv/bin/uvicorn saboot.server:app --port 8091 --env-file .env
```

### 2b. Windows (PowerShell)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
.venv\Scripts\uvicorn saboot.server:app --port 8091 --env-file .env
```

### 2c. Docker (any system)

```bash
docker build -t saboot .
docker run --rm -p 8091:8080 --env-file .env \
  -e GOOGLE_APPLICATION_CREDENTIALS=/creds/adc.json \
  -v "$HOME/.config/gcloud/application_default_credentials.json:/creds/adc.json:ro" saboot
```

On Windows, the credentials file is `%APPDATA%\gcloud\application_default_credentials.json`.

### 3. Open it

- **http://localhost:8091/**: the caller app. Press the call button and speak, or pick a caller under *Calling
  from* so caller ID recognises them.
- **http://localhost:8091/dispatcher**: approve visits, declare outages, chat with the agents.
- **http://localhost:8091/insights**: Insights & ROI.

The demo buttons on the caller page set up each scenario: *Building fault*, *Repeat fault*, *Fibre unplugged*,
*Customer pays (UPI)* and *Reset demo data*.

**Demo customers:**

| Customer | ID | Situation |
|---|---|---|
| Venkata Ramana | HY20481733 | Payment failed |
| Irfan | TS44661234 | Weak fibre |
| Sravani | HY39100581 | Healthy line; use *Fibre unplugged* |
| Lakshmi | KL77813390 | Area outage |
| Anjali | HY51207744 | Building fault |
| Rajesh | HY62039915 | Repeat fault |

### 4. Optional: the back-office agents (ADK + A2A), locally

```bash
python3.12 -m venv .venv-ops && .venv-ops/bin/pip install -r ops/requirements.txt
SABOOT_API=http://localhost:8091 GOOGLE_CLOUD_PROJECT=<your-project> GOOGLE_CLOUD_LOCATION=global \
  .venv-ops/bin/uvicorn ops.server:app --port 8200
```

Then add these to `.env` and restart the voice service:
- `OPS_NETWORK_A2A_URL=http://localhost:8200/network-ops`
- `OPS_DISPATCH_A2A_URL=http://localhost:8200/dispatch`

On Windows, use `.venv-ops\Scripts\…` and set the variables with `$env:NAME="value"`.

### More

```bash
.venv/bin/python scripts/text_call.py ws://localhost:8091 dispute                 # typed caller, live model
.venv/bin/python eval/voice_eval.py ws://localhost:8091 --noise clean,tv10,tv5   # the voice eval
scripts/deploy.sh                                                                  # both services to Cloud Run
```

One-time cloud setup:
- `scripts/setup_search.py`: the Agent Platform Search data store from `knowledge/`
- `scripts/setup_memory.py`: the Agent Engine instance for Memory Bank
- `scripts/register_gemini_enterprise.py`: registers the A2A agents in a Gemini Enterprise app

## Project structure

```
saboot/
├── saboot/                  voice service (FastAPI, Cloud Run)
│   ├── server.py            HTTP + WebSocket API, pages, demo controls, outage relay to live callers
│   ├── call.py              Gemini Live session: tools, batching, barge-in, read-back gate, verdict push
│   ├── audio.py             near-field noise gate, resampling
│   ├── cards.py             base prompt, stage cards and stage tools
│   ├── rules.py             deterministic fault classification
│   ├── ledger.py            evidence ledger (claim · observation · policy · test · verdict · action)
│   ├── knowledge.py         Agent Platform Search / RAG Engine / local BM25 over knowledge/
│   ├── memory.py            Agent Engine Memory Bank + case history
│   ├── ops_client.py        A2A client to the back-office agents (Google ID token)
│   ├── isp.py               mock LineOne Fibre back office (CRM, OLT, billing, outages, splitters, alarms)
│   ├── vision.py            router-light reader (two Gemini models in parallel)
│   ├── translit.py          Devanagari → Hinglish for display
│   ├── cost.py              ₹ per call from usage_metadata
│   ├── insights.py          counts, clusters, Gemini-written themes
│   ├── phone.py             Twilio Media Streams bridge
│   └── store.py             Firestore or in-memory store
├── ops/                     back-office agents: ADK LlmAgents served over A2A (private Cloud Run)
├── web/                     caller app, dispatcher + NOC console, Insights page (vanilla JS, AudioWorklet)
├── knowledge/               SOPs, router manuals and the 2026 plan for a fictional ISP (grounding corpus)
├── eval/                    voice eval (TTS callers as live audio, TV noise, barge-in, cost) + vision eval
├── tests/                   101 hermetic unit tests
├── scripts/                 deploy, Search / Memory Bank setup, Gemini Enterprise registration, TTS callers
└── docs/                    judge pack, submission answers, demo script, phone setup, assets
```

## Technologies and AI used

| Area | Used |
|---|---|
| Voice | **Gemini Live API** (`gemini-3.8-live`, native audio, Vertex AI) |
| Agents | **Gemini Enterprise** (staff app), **Agent Development Kit**, **A2A** protocol, Gemini 4 Hydrogen |
| Knowledge and memory | **Agent Platform Search** (Discovery Engine), **Agent Engine Memory Bank** |
| Vision | Gemini 3.8 Flash + Gemini 3.5 Flash-Lite |
| Eval | Gemini TTS (synthetic callers) |
| Cloud | Cloud Run (two services), Firestore, Cloud Build, IAM (private service, ID-token auth) |
| App | Python 3.12, FastAPI, WebSockets, google-genai SDK, vanilla JS + AudioWorklet |
| Phone | Twilio Media Streams |

## Production notes

- **Security:**
  - The ops service is private, and only the voice service and Gemini Enterprise can invoke it.
  - Service accounts hold only what they use (Vertex AI user, Firestore user, Discovery Engine viewer).
  - The public app sits behind an access code. In production that becomes the ISP's SSO for staff and a signed
    session for callers.
- **Identity:** caller ID can be spoofed, so it only identifies and the caller confirms. Account changes also need
  the spoken read-back. In production, add an OTP to the registered mobile.
- **Scale and cost:** both services scale to zero. Spend is labelled `app=saboot` in the billing export.
- **Data:** LineOne Fibre, its customers, SOPs and call history are **fictional and synthetic**. No real customer
  data is used anywhere.

## License

Copyright © 2026 Tushar Agarwal. **All rights reserved.** The source is published for review by the hackathon judges
and readers; no licence to use, copy, modify or distribute it is granted. See [LICENSE](LICENSE).
