# Saboot

**Evidence before engineers.** Saboot is a Hinglish voice agent for broadband support, built on Gemini Live. It finds out why a home's internet is down before anyone sends a technician.

Indian broadband providers send technicians to a large share of complaints that turn out to be:
- a failed payment
- a known area outage
- a loose patch cord the caller could have reseated in thirty seconds

Saboot takes the call in Hinglish. While it talks, it checks the line, the account and the outage feed, and it can read the router's lights through the phone camera. Each fact goes into an evidence ledger. A fixed set of rules turns that evidence into a fault class. A technician is booked only when the evidence points at the fibre or the device, and only after a human dispatcher approves.

> **Demo data only.** LineOne Fibre and all of its customers are fictional. No real customer data is used.

## What it does on a call

| Caller says | Systems show | Saboot does |
|---|---|---|
| "Kal se band hai, technician bhejo" | Line up, ₹799 payment failed, account suspended | Explains the failed payment. Raises a reactivation only after a clear "haan". **No visit.** |
| "LOS laal ho rahi hai" | Port down, light at -31.6 dBm | Has the caller reseat the patch cord, then re-tests from the network (still down). Asks the dispatcher and tells the caller once they approve. |
| "Kabhi kabhi slow ho jata hai" | Line healthy, then a loss-of-signal alarm mid-call | **Speaks first** when the alarm fires ("abhi aapki line par alarm aaya hai…"), walks the caller through the fix and confirms the line is back. **No visit.** |
| "Poore building mein band hai" | Area outage, ETA 6 PM | Gives the ETA and closes the case. **No visit.** |

The agent never decides the cause itself; the rules in [`saboot/rules.py`](saboot/rules.py) decide it from the ledger:
- An area outage wins over everything else.
- A camera reading that conflicts with the network sends the case to a human.
- A test passes only if the *network* shows the line up, never because the caller says so.

## Architecture

```
Browser (caller)                       Cloud Run (asia-south1)                       Vertex AI
 mic 16 kHz PCM ──WebSocket──▶  FastAPI bridge ──Live API──▶  gemini-3.8-live (us-central1)
 speaker 24 kHz ◀────────────   │  12 tools, 6 of them NON_BLOCKING                 native audio in/out,
 camera photo ─────────────▶    │  line alarms → INTERRUPT tool response            transcription, VAD
                                │  router photo ─────────────────────────────▶ gemini-3.8-flash  ┐ in parallel,
                                │                                              gemini-3.5-flash-lite┘ 6 s / 8 s limits
                                ├─ evidence ledger + cases ── Firestore (asia-south1)
Dispatcher console ◀── /api/cases ─┘  approve / decline → answers the agent's pending tool call mid-conversation
```

- **Background tools.** Line, account, outage, watch, photo and dispatch tools are `NON_BLOCKING`, so the agent keeps talking while they run. The results come back `WHEN_IDLE`.
- **Watching the line.** `watch_line` stays open for the whole call. When a line alarm fires, it is answered with `INTERRUPT`, so the agent breaks in and tells the caller.
- **Dispatcher approvals.** `request_field_visit` waits on the dispatcher's decision. The approval reaches the agent while the caller is still on the line.
- **Router-light reader.** Two Gemini models read the photo in parallel. The stronger reader wins if it answers within 6 s. Otherwise the fast reading is used, with its confidence capped and a note to confirm with the caller.
- **Long calls.** Session resumption and context-window compression keep calls going past the Live API's limits, and a dropped Live connection reconnects with its resume handle.
- **Locked down.** The Cloud Run service account has only `aiplatform.user` and `datastore.user`, and every API and WebSocket requires a demo access code.

## Results

See [Evaluation](#evaluation) below.

## Run it

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env            # set GOOGLE_CLOUD_PROJECT and a DEMO_CODE
gcloud auth application-default login
SABOOT_STORE=memory .venv/bin/uvicorn saboot.server:app --port 8090
```

Open `http://127.0.0.1:8090/?code=<DEMO_CODE>` for the caller and `/dispatcher?code=<DEMO_CODE>` for the dispatcher. Customer IDs to try:
- HY20481733 (billing)
- TS44661234 (fibre)
- HY39100581 (healthy line; use the "unplug" demo control)
- KL77813390 (outage)

Tests and evaluation:

```bash
SABOOT_STORE=memory .venv/bin/python -m pytest -q tests
DEMO_CODE=... .venv/bin/python eval/voice_eval.py ws://127.0.0.1:8090 --runs 3
.venv/bin/python eval/vision_eval.py
```

Deploy:

```bash
gcloud run deploy saboot --source . --region asia-south1 --service-account saboot-run@<project>.iam.gserviceaccount.com \
  --allow-unauthenticated --timeout 3600 --session-affinity --memory 1Gi \
  --set-env-vars GOOGLE_CLOUD_PROJECT=<project>,LIVE_LOCATION=us-central1,LIVE_MODEL=gemini-3.8-live,DEMO_CODE=<code>
```

## Layout

| Path | What |
|---|---|
| `saboot/call.py` | Live session, system prompt, tools, alarm/approval plumbing |
| `saboot/rules.py` | Deterministic fault classification and conflict checks |
| `saboot/ledger.py` | Evidence ledger (claim / observation / test / verdict / action) |
| `saboot/vision.py` | Two-reader router-light reader |
| `saboot/isp.py` | Mock LineOne Fibre back office (CRM, network, billing, outages, line alarms) |
| `saboot/server.py` | FastAPI: caller WebSocket, dispatcher API, demo controls |
| `web/` | Caller app (AudioWorklet mic, camera) and dispatcher console |
| `eval/` | Voice eval (TTS callers as live audio), vision eval, synthetic router photos |
