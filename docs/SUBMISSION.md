# Saboot: submission answers (PS 03, Customer & Frontline Voice Agents)

Copy-ready text for the hack2skill form. Numbers marked *measured* come from `eval/results/voice.json`; numbers marked
*assumption* are inputs an ISP would replace with its own (they are editable on the Insights page).

## One line
Saboot is a voice agent for broadband support that finds out why a home's internet is down, in the caller's own
language, before anyone sends a technician: it checks the line, the bill, the outage feed and the neighbours while it
talks, lets code (not the model) decide the fault, and only books a visit or declares an outage with a human's approval.

## Target user and setting
- **Callers:** home broadband customers of Indian ISPs (fibre and fixed wireless), many in Tier-2 and Tier-3 towns, who
  call in Hinglish, Telugu, Tamil and other Indian languages, often from a noisy home with the TV on.
- **Frontline staff:** the dispatcher who approves technician visits and the NOC engineer who declares outages. Saboot
  hands them an evidence pack and asks for a decision while the caller is still on the line.
- **Buyer:** the ISP's head of customer operations. India has about 48 million wireline broadband lines plus 12 million
  5G fixed-wireless homes, growing ~30% a year ([TRAI, 2026](https://telecomlead.com/broadband/india-wireline-market-grows-30-as-fiber-and-5g-fwa-reshape-fixed-broadband-competition-128023)).

## Operational friction
"Internet band hai, technician bhejo" is the most common support call, and the cheapest way to close it is to send
someone. Many of those visits find nothing the technician can fix: the UPI AutoPay failed and the account was
suspended, there is an area outage, a building splitter failed for every flat at once, or a patch cord is loose.
Industry studies put 25–30% of truck rolls as candidates for cancellation
([OnProcess via IQPC](https://www.iqpc.com/media/1004850/61779.pdf)). Each one costs a visit, a day of the customer's
time, and an agent's call. Agents can't see the network and billing state at once, and callers describe the same
fault in a dozen ways and languages.

## Action execution path (intent → knowledge → API action)
1. **Intent and sentiment.** Gemini Live (native audio, `gemini-3.8-live`) hears the complaint in the caller's language;
   `record_claim` stores what they say and their mood.
2. **Identity.** Caller ID if the number is registered; otherwise the spoken customer ID, with a code-checked name
   match when a noisy line garbles it.
3. **Evidence, in parallel while talking.** Non-blocking tools check the line (OLT), the account (billing), the
   outage feed and the neighbours on the same splitter, and watch the line for alarms. Live camera frames let the
   agent see the router; a still photo is read by Gemini Flash for the ledger.
4. **Decision in code.** A rules engine turns the evidence ledger into a fault class and next step (area outage,
   building fault, billing, home fix, fibre/device, repeat fault). Code then switches the agent's prompt card.
5. **Knowledge.** Answers about policy (payment settlement time, outage credits, safety) come only from cited passages
   retrieved from Agent Platform Search over the ISP's SOPs and router manuals ("SOP-03 §2").
6. **Action.** Raise or cancel a reactivation (after a spoken read-back and "haan"), file a building fault with the
   Network Ops agent over A2A, request a technician from the Dispatch agent, or hand off to a person with the case.
7. **Human oversight.** A dispatcher approves visits and a named NOC engineer declares outages, in a console or by
   chatting with the same ADK agents inside **Gemini Enterprise** (registered over A2A); the decision reaches the caller
   mid-call.
8. **Memory and insights.** Agent Engine Memory Bank remembers the caller for next time; the Insights page flags
   clusters (one building, or one cause across the city) and Gemini writes the week's recurring themes.

## Commercial viability
| | Value | Source |
|---|---|---|
| Model cost per resolved call | ₹3.87 quiet room, ₹4.50 with a TV on | *measured* (Live API token counts × list price) |
| Model cost per minute | ₹2.90–3.31 (14% lower with compaction, same-day A/B) | *measured* |
| Typical AI voice agent price in India | ₹3–6 per minute (range ₹2–12) | [Caller.Digital](https://caller.digital/voice-ai-pricing-india) |
| Human agent, fully loaded | ₹25–55 per minute; ₹40–120 per resolved contact | [Edesy](https://edesy.in/blog/ai-vs-human-call-center-cost-comparison-india-2026.md), [Caller.Digital](https://caller.digital/blog/ai-voice-agent-vs-human-india-cost-roi) |
| Technician visit | ₹1,000+ per visit (US benchmarks $600–1,000) | *assumption* / [RouteThis](https://blog.routethis.com/reducing-unnecessary-truck-rolls/) |

**Pricing model:** per resolved call (e.g. ₹15), so the ISP pays for outcomes, not minutes. An ISP with 1 million
lines and a 5% monthly call rate (*assumption*) has 50,000 calls a month: ₹7.5 lakh a month to Saboot, against
₹20–60 lakh for human handling, plus every avoided visit (at 25% avoidable and ₹1,000 a visit, every 1,000 "send a
technician" calls that Saboot closes save about ₹2.5 lakh).

## What the demo shows (PS 03 checklist)
| Must-show | Where |
|---|---|
| Live voice, turn-taking, at least one interruption | The caller cuts in ("maine pay kiya tha!"); the agent stops in ~1 s (*measured*) |
| Indian language / code-switched speech with background noise | Hinglish with a TV playing; Telugu and Tamil callers |
| Grounded in organisational knowledge | "SOP-03 §2: service restores within 30 minutes of settlement", cited in the ledger |
| Real backend action | Reactivation raised / cancelled, outage proposal filed over A2A, technician booked |
| Human oversight and hand-off | Dispatcher approval and NOC declaration mid-call; hand-off to a specialist |
| Channel readiness | Web app and a phone line (Twilio bridge into the same pipeline, caller ID from the call) |
| Visible latency | Reply-time meter on every turn (median 1.8 s quiet, 2.8 s with a TV, *measured*) |
| Measurable ROI | Call-cost meter per call; Insights & ROI page |
| Bonus: insights / recurring themes | Rule-flagged clusters + Gemini-written themes with actions |

## Results (voice eval, 5 Dec 2026, deployed settings)
13 scenarios × quiet room / TV at 10 dB / TV at 5 dB, with Gemini TTS callers streamed as live microphone audio:
**26 of 26 calls ended on the right verdict and action in a quiet room and with the TV at 10 dB, and 7 of 13 with the
TV at 5 dB, where the TV drowns out spoken customer numbers (caller ID avoids this). 0 unneeded technician visits in
any room.** A same-day A/B shows that context compaction cut the cost per call by 14% at the same accuracy. Full tables in the README.

## Google Cloud and Gemini used
Gemini Enterprise (the staff app, with Saboot's agents registered over A2A), Gemini Live API (native audio, NON_BLOCKING tools, `send_context_update` prompt cards, session resumption, context
compression, live video frames, `usage_metadata`), Gemini 3.8 Flash and 3.5 Flash-Lite (router photo), Gemini 4
Hydrogen (back-office agents, insights themes), Gemini TTS (eval callers), Agent Development Kit, A2A, Agent Engine
Memory Bank, Agent Platform Search (Discovery Engine), Cloud Run, Firestore, Cloud Build, IAM (private service with
ID-token auth). Phone: Twilio Media Streams.

## Links
- Live app: https://saboot-120836375950.us-east4.run.app (access code shared separately)
- Code: https://github.com/TusharTechs/saboot (README has the architecture, results and run instructions)
- Demo video: https://youtu.be/93VF2EGqRHU
- LinkedIn post: https://lnkd.in/p/g8WKc7zV
- Judge review pack: https://github.com/TusharTechs/saboot/blob/main/docs/JUDGE_PACK.md
