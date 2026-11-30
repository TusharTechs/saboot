# Saboot: demo video script (1:50)

Goal: every PS03 must-have is visible on screen at least once, in under two minutes, with no voice-over claims the
screen doesn't show. Record at 1080p: caller app on the left, dispatcher console (or the evidence ledger) on the right.
A TV plays news quietly in the room for the first call.

| PS03 must-have | Where it shows |
|---|---|
| Live voice, at least one interruption | Call 1, 0:22 (the caller talks over the agent; it stops mid-word) |
| Indian language / code-switching, background noise | Call 1 in Hinglish with the TV on; Call 3 opening in Tamil |
| Grounded in organisational knowledge | Call 1, 0:30: "SOP-03 §2" chip in the ledger, the agent says it |
| Real backend action | Reactivation / outage proposal / technician booking, each a ledger action |
| Human oversight and hand-off | Call 2: a named NOC engineer declares the outage; Call 3: the dispatcher approves |
| Visible latency | The "Reply time" meter on every turn |
| Measurable ROI | "Call cost" meter (₹, measured) and the Insights page |

---

**0:00–0:08 · Hook** (title card over the caller app)
> On-screen text: "Indian ISPs send a technician to 'no internet' calls that turn out to be a failed UPI payment,
> an outage, or a loose cable. Saboot checks first."

**0:08–0:35 · Call 1: billing, in Hinglish, TV on, with a barge-in** (customer HY20481733; set "Calling from" to
Venkata's number so caller ID recognises him and he only confirms; with the TV on, that's the realistic path)
- Caller: "Mera internet kal raat se band hai, technician bhejo please."
- The agent greets Venkata by name (caller ID); he confirms. The ledger fills: line up, ₹799 payment failed, no outage. Stage chip:
  `diagnose → billing`.
- While the agent explains the failed payment, the caller cuts in: "Arre, maine pay kiya tha! Abhi UPI se kiya."
  The agent stops mid-word. (Press "Customer pays (UPI)" just before.)
- Agent re-checks billing on its own: "Payment aa gaya hai, process ho raha hai; tees minute mein service apne aap
  chalu ho jayegi." Ledger: `policy SOP-03 §2`, verdict `account billing (high)`. **No technician.**
- Point at the meters: Reply time ~1–2 s, Call cost ₹x.xx.

**0:35–0:58 · Call 2: a building fault, two agents and a human** (HY51207744; press "Building fault" first)
- Caller: "Internet achanak band ho gaya, laal batti jal rahi hai. Technician bhejo."
- Ledger: `neighbours: 4 of 7 other lines at Sri Sai Towers are down` → verdict `suspected area fault`.
- Agent: "Aapke building ke kai connections ek saath gaye hain; yeh building ka fault hai, network team ko bhej diya."
- Cut to the dispatcher console: the **Network Ops agent (ADK, Gemini 4, over A2A)** has filed an outage proposal.
  The NOC engineer types their name and ETA and clicks **Declare outage**. Caption: "Agents propose. People declare."

**0:58–1:20 · Call 3: memory and a repeat fault** (HY62039915, Rajesh; press "unplug" first)
- Caller: "Internet phir se band ho gaya, LOS laal ho rahi hai."
- Ledger: `previous case 10 days ago: fixed by reseating the patch cord` and `remembered: …` (Memory Bank).
  Verdict: `device or fibre` (repeat within 14 days, SOP-02 §1). Agent: "Pichli baar cable reseat se theek hua tha;
  dobara hua hai, toh connector badalna padega. Technician ke liye approval le raha hoon."
- Caller: "Phir se cable nikal ke laga doon kya?" Agent: no, and why.
- Dispatcher chats with the **Dispatch agent**: "I'm Ravi. Show me the evidence for this case and approve if SOP-02
  allows." The agent checks policy and approves; on the call, the agent tells Rajesh the slot.

**1:20–1:38 · Insights & ROI** (`/insights`)
- Tiles: closed on the call, AI cost per minute (vs ₹2 target), cost per resolved call, net saved (assumptions
  editable). Flagged clusters: the UPI AutoPay wave, the Sri Sai Towers splitter. Gemini-written themes with actions.

**1:38–1:50 · How it's built** (one architecture slide)
> "Gemini Live talks; code decides what's true. Prompt cards switch per stage, background tools, a rules engine,
> Agent Platform Search for SOPs, Memory Bank for callers, ADK agents over A2A, Cloud Run. Saboot."

## Recording checklist
- `/api/reset` before each take; `?code=` on every URL.
- Close other tabs; turn off notifications; headphones off so the room noise is real.
- Keep the evidence ledger visible: judges read it.
- Shoot each call separately and cut; keep the real latency (no speed-ups on agent turns).
