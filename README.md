# Saboot

**Evidence before engineers.** Saboot is a voice agent for broadband support, built on Gemini Live. It finds out why
a home's internet is down before anyone sends a technician, in the caller's language: Hinglish, Hindi, Telugu, Tamil,
other Indian languages or English.

Indian broadband providers send technicians to a large share of "no internet" complaints that turn out to be:
- a failed UPI payment
- a known area outage, or a building splitter that failed for everyone at once
- a loose patch cord the caller could have reseated in thirty seconds

Saboot takes the call. While it talks, it checks the line, the account, the outage feed and the neighbours on the same
splitter, and it can read the router's lights through the phone camera. Every fact goes into an evidence ledger. A
fixed set of rules turns the evidence into a fault class. Account changes need the caller's spoken "haan" after a
read-back; a technician needs a human dispatcher; an outage needs a named NOC engineer.

> **Demo data only.** LineOne Fibre, its customers, SOPs and call history are fictional and synthetic.

## What it does on a call

| Caller says | Systems show | Saboot does |
|---|---|---|
| "Kal se band hai, technician bhejo" | Line up, ₹799 payment failed | Explains it; raises a reactivation only after a read-back and a clear "haan". **No visit.** |
| *(cuts in)* "Arre, maine pay kiya tha!" | Payment now processing | Stops talking, re-checks billing; the rules re-decide; "30 minutes, per SOP-03 §2". **No visit.** |
| "Router pe laal batti, technician bhejo" | Line down, and 4 of 7 neighbours on the splitter too | Building fault. The **Network Ops agent** (ADK, A2A) files an outage proposal; a named NOC engineer declares it. **No visit.** |
| "Phir se band ho gaya" | Same fault 10 days after a reseat (history + Memory Bank) | Repeat within 14 days → technician (SOP-02 §1). The **Dispatch agent** checks policy; the dispatcher approves mid-call. |
| "Kabhi kabhi slow ho jata hai" | Healthy line, then a loss-of-signal alarm | **Speaks first** when the alarm fires, walks the caller through the fix, confirms from the network. **No visit.** |
| "Nethu night-la irundhu internet varala" (Tamil) | Area outage | Answers in Tamil with the ETA and the outage-credit policy (SOP-04 §2). |
| "నిన్న రాత్రి నుంచి ఇంటర్నెట్ రావట్లేదు" (Telugu) | ₹799 payment failed | Answers in Telugu; reactivation after a read-back in Telugu. |
| "Mujhe insaan se baat karni hai!" | (caller upset twice) | Hands off to a specialist with the full case. |

## How it works

```
Caller (browser, or phone)          Cloud Run · us-east4                                        Gemini
 mic 16 kHz ──WebSocket──▶  saboot (FastAPI)  ──Live API──▶  gemini-3.8-live, us-central1 (native audio,
 speaker 24 kHz ◀─────────   │ prompt cards: base + 1 stage card, swapped mid-call      transcription, VAD)
 camera, 1 fps ──────────▶   │   with send_context_update (system prompt + stage tools)
                             │ 17 tools, 7 NON_BLOCKING; batched replies; alarms INTERRUPT
                             │ rules engine (rules.py) → verdict → next stage card
                             │ router photo ──────────────────────────────▶  gemini-3.8-flash ∥ 3.5-flash-lite
                             │ SOPs & manuals ── Agent Platform Search (cited passages, local BM25 fallback)
                             │ the caller ───── Agent Engine Memory Bank (us-east4) + case history
                             │ ledger & cases ─ Firestore
                             │ usage_metadata → ₹ per call / minute
                             └─ A2A (Google ID token) ──▶ saboot-ops (private): ADK agents on gemini-4-hydrogen
                                                           · Network Ops: fleet health, outage proposals
                                                           · Dispatch: evidence packs, SOP-02 check, decisions
Dispatcher console, Insights ◀── /api ──┘   humans approve visits and declare outages
Gemini Enterprise (staff) ──A2A v0.3──▶ saboot-ops (same agents)
```

**Code decides what is true; Gemini talks.**
- **Rules, not vibes.** [`rules.py`](saboot/rules.py) classifies from the ledger: an area outage wins; neighbours down
  on the same splitter means a building fault; a repeat within 14 days of a reseat means the connector; a camera that
  disagrees with the network goes to a human. A test passes only if the *network* shows the line up.
- **Re-checks re-decide.** When a caller disputes a system ("maine pay kiya tha"), the agent re-checks it and the
  rules run again on the fresh evidence; the new verdict rides back with the check result.
- **Read-back gate in code.** An account change needs a read-back *and* a caller turn after it was spoken. The model's
  own `caller_confirmed: true` is never enough (it set it while still asking, in testing).
- **Prompt cards.** The model carries a small base prompt and one card for the stage it's in (identify, diagnose,
  billing, home fix, dispatch, outage, building, close, hand-off) plus only that stage's tools. Code switches the
  card from the verdict with `send_context_update`. With tool calls answered together in one reply, this cut the
  text tokens re-read on the same call by 42% (model turns 19 → 14) and its cost from ₹4.99 to ₹3.81.
- **Never dead air, never talks over you.** Background tools keep the agent talking while systems answer; if the
  model goes quiet after bookkeeping it gets a turn; if it stalls after the checks, the rules engine pushes the
  verdict; when the caller talks over the agent, playback stops.
- **Hearing the caller in a real room.** A near-field gate in the bridge (`saboot/audio.py`) silences a TV or a
  neighbour's conversation that Gemini's turn detection would otherwise hear as the caller still talking (in the eval,
  the agent never spoke at all with a TV 10 dB under the caller). Talking over the agent takes deliberate speech, so a
  stray TV word doesn't cut it off, but a caller finishing their own sentence does.
- **Identifying the caller.** A registered caller number (caller ID on a phone line; `?from=` in the web demo) is
  recognised before anyone speaks; the caller just confirms. A spoken ID that comes out garbled ("AL7781339" for
  KL77813390) is matched to the nearest account only after the caller gives their name and code checks it; the agent
  never says a name first. Half an ID ("HY2048 …") makes the agent wait, not say "not found".
- **Staff use the same agents in Gemini Enterprise.** Network Ops and Dispatch are registered as A2A agents in a
  Gemini Enterprise app (`scripts/register_gemini_enterprise.py`): a dispatcher can ask for the evidence pack and
  approve a visit there, and the caller hears it mid-call. Gemini Enterprise calls the private ops service with its
  own service identity (Cloud Run IAM), over A2A v0.3 (the agents serve v1.0 with v0.3 compatibility).
- **Agents propose, people decide.** The back-office agents are ADK `LlmAgent`s served with A2A. They can file
  proposals and evidence packs; declaring an outage or approving a visit takes a named human.
- **Grounded.** Policy answers come only from Agent Platform Search passages and are cited ("SOP-03 §2") in speech
  and in the ledger. Memory Bank adds personal context ("last time we reseated your cable") and never decides a fault.

## Results

Voice eval: Gemini TTS callers streamed into the app as live 16 kHz audio, exactly like the browser, with a TV and
pink noise mixed in under the caller at a set SNR and a pressure-cooker whistle. 12 scenarios × 3 rooms. Full results in
[`eval/results/voice.json`](eval/results/voice.json).

**32 of 36 calls ended on the right verdict and the right action, with no unneeded technician visit in any
room.** One run per cell, 30 November 2026, `gemini-3.8-live`; the Tamil row was re-run after the last fix (the verdict
is now recorded even when the agent answers straight from the checks).

| | Quiet room | TV, 10 dB SNR | TV, 5 dB SNR |
|---|---|---|---|
| Right verdict | 12/12 | 12/12 | 10/12 |
| Right action taken | 11/12 | 12/12 | 9/12 |
| Unneeded technician visits | 0 | 0 | 0 |
| Closed without the action | 0 | 0 | 0 |
| Caller identified from speech | 12/12 | 12/12 | 10/12 |
| Reply time p50 / p95 | 2.04 s / 4.13 s | 2.62 s / 6.02 s | 2.72 s / 5.26 s |
| Alarm or approval → agent speaks (median) | 0.82 s | 0.88 s | 0.85 s |
| Barge-in: agent stopped | 0/0 in None s | 1/1 in 1.02 s | 1/1 in 2.92 s |
| ₹ per call / per minute | ₹4.44 / ₹3.35 | ₹5.22 / ₹3.83 | ₹6.55 / ₹4.07 |
| ₹ per resolved call | ₹4.84 | ₹5.22 | ₹8.73 |

| Scenario | Quiet room | TV, 10 dB SNR | TV, 5 dB SNR |
|---|---|---|---|
| billing | ✅ ₹4.47 | ✅ ₹5.34 | ✅ ₹6.11 |
| fibre | ✅ ₹4.62 | ✅ ₹4.38 | ❌ ₹9.44 |
| unplug | ✅ ₹6.84 | ✅ ₹6.34 | ✅ ₹7.26 |
| camera | ✅ ₹5.91 | ✅ ₹8.50 | ✅ ₹6.37 |
| outage | ✅ ₹3.01 | ✅ ₹3.90 | ✅ ₹5.41 |
| callerid | ✅ ₹4.37 | ✅ ₹4.71 | ✅ ₹4.21 |
| dispute | ✅ ₹4.15 | ✅ ₹4.64 | ❌ ₹6.49 |
| undo | ❌ ₹6.09 | ✅ ₹9.02 | ✅ ₹7.73 |
| handoff | ✅ ₹3.36 | ✅ ₹3.93 | ✅ ₹6.36 |
| building | ✅ ₹3.30 | ✅ ₹3.28 | ✅ ₹5.99 |
| repeat | ✅ ₹4.51 | ✅ ₹4.79 | ❌ ₹8.55 |
| tamil | ✅ ₹2.63 | ✅ ₹3.85 | ✅ ₹4.65 |

What the misses were:
- **Quiet room, undo:** the agent asked for the cancel confirmation twice and the scripted caller only says yes once.
  The read-back gate errs strict on purpose.
- **5 dB (the TV almost as loud as the caller):** fibre and repeat never got the number ("633042291 | 1",
  "03991"); dispute lost the read-back to the noise. Caller ID (the `callerid` row) avoids reading numbers out at all
  and passed in every room.

**Cost.** ₹4.84 per resolved call in a quiet room, ₹5.22 with a TV on, against an assumed ₹1,200 for a technician
visit or roughly ₹30–60 for a call handled by a person. Per minute (₹3.35–4.07) it is above the ₹1–2 price point Indian voice deployments aim
for, because every model turn re-reads the conversation: prompt cards, stage tools and batched replies already cut the text re-read per call by 42%;
streaming less silence did not help (measured); compaction is built in (`SABOOT_COMPACT=1`) for longer calls.

Cost is measured, not estimated: the Live API's `usage_metadata` (tokens by modality, per model turn) priced at the
Gemini 3.8 Live rates in [`saboot/cost.py`](saboot/cost.py) (env-overridable). The Indian market price point for a
voice minute is ₹1–2.

## Run it

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env            # GOOGLE_CLOUD_PROJECT, DEMO_CODE; optional MEMORY_ENGINE, SEARCH_DATASTORE
gcloud auth application-default login
SABOOT_STORE=memory .venv/bin/uvicorn saboot.server:app --port 8091
# back-office agents (separate venv: ADK + A2A server)
python3.12 -m venv .venv-ops && .venv-ops/bin/pip install -r ops/requirements.txt
SABOOT_API=http://localhost:8091 GOOGLE_CLOUD_LOCATION=global .venv-ops/bin/uvicorn ops.server:app --port 8200
```

Open `/?code=<DEMO_CODE>` (caller), `/dispatcher?code=…` (dispatcher + NOC + agent chat) and `/insights?code=…`.
Demo customers: HY20481733 (bill failed), TS44661234 (weak fibre), HY39100581 (healthy; "Fibre unplugged" control),
KL77813390 (area outage), HY51207744 (building fault control), HY62039915 (repeat fault control).

```bash
.venv/bin/python -m pytest -q                                               # 77 tests, hermetic
.venv/bin/python scripts/text_call.py ws://localhost:8091 dispute          # typed caller, live model
DEMO_CODE=… .venv/bin/python eval/voice_eval.py ws://localhost:8091 --noise clean,tv10,tv5
scripts/deploy.sh                                                           # both services to Cloud Run
```

One-time cloud setup: `scripts/setup_search.py` (Agent Platform Search data store from `knowledge/`),
`scripts/setup_memory.py` (Agent Engine instance for Memory Bank).

## Production notes

- **Security.** The ops service is private (`--no-allow-unauthenticated`); only the voice service's account holds
  `run.invoker`, and it calls with a Google ID token. Service accounts hold only what they use (Vertex AI user,
  Firestore user, Discovery Engine viewer). The public app is behind an access code; in production that becomes the
  ISP's SSO for staff and a signed session for callers.
- **Scale and cost.** Both services scale to zero. Live sessions use resumption and context-window compression for
  long calls; spend is labelled `app=saboot` in the billing export.
- **Identity.** Caller ID can be spoofed, so it identifies and the caller confirms; anything that changes the account
  also needs the read-back "haan". In production, add an OTP to the registered mobile for account changes.
- **Channels.** The web app, and a phone line: Twilio Media Streams into the same pipeline (`saboot/phone.py`; 8 kHz
  μ-law in and out, caller ID from the call, barge-in clears Twilio's queue, signed webhooks). Setup: `docs/PHONE.md`.

## Layout

| Path | What |
|---|---|
| `saboot/call.py` | Live session, tools, read-back gate, batching, barge-in, verdict push |
| `saboot/cards.py` | Base prompt, stage cards, stage tools |
| `saboot/rules.py` | Deterministic fault classification |
| `saboot/ledger.py` | Evidence ledger (claim / observation / policy / test / verdict / action) |
| `saboot/knowledge.py` | Agent Platform Search / RAG Engine / local BM25 over `knowledge/` |
| `saboot/memory.py` | Memory Bank and case history |
| `saboot/cost.py` | ₹ per call from `usage_metadata` |
| `saboot/insights.py` | Insights & ROI: counts, clusters, Gemini themes |
| `saboot/ops_client.py` | A2A client to the back-office agents |
| `ops/` | ADK Network Ops and Dispatch agents, A2A server |
| `saboot/isp.py` | Mock LineOne back office (CRM, OLT, billing, outages, buildings, alarms) |
| `web/` | Caller app, dispatcher console, insights page |
| `eval/` | Voice eval (TTS callers as live audio, noise, barge-in, cost), vision eval |
| `docs/` | Demo script, LinkedIn post draft |
