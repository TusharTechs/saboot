# YouTube upload: Saboot demo video

- **Video:** `saboot-demo.mp4` (1:59.9, 1920×1080, English subtitles burned in)
- **Thumbnail:** `saboot-thumbnail.jpg` (1280×720)
- **Settings:**
  - Visibility: Public, so the LinkedIn post and the jury can open it.
  - Audience: "No, it's not made for kids".
  - Category: Science & Technology.
  - Video language: English.
  - Leave paid promotion and altered content unticked.

The video shows real recorded calls. Its synthetic voices are disclosed in the description, so you don't need to tick altered content.

Numbers come from eval/results/voice.json, the 30 Nov 2026 run, as written up in the README.

---

## Title (93 characters)

Saboot: a Gemini Live voice agent that checks before it sends a technician | #BuildwithGemini

## Description

Saboot (सबूत, "proof" in Hindi) is a Gemini Live voice agent for India's broadband helplines. Callers say "Internet band hai, technician bhejo." While Saboot talks, it checks the line, the bill, the outage feed and the neighbours on the same splitter. It sends a technician only when the evidence says so.

Three live calls in two minutes:
• Call 1, billing: a Hinglish caller with a TV on cuts in mid-sentence. His payment is processing, so no technician.
• Call 2, building fault: 4 of 7 neighbours are down. The Network Ops agent files it, a named NOC engineer declares the outage, and the caller hears the fix time while still on the line.
• Call 3, repeat fault: case history and Memory Bank show the same fault came back. SOP-02 sends a technician, and the dispatcher approves it in Gemini Enterprise.

Chapters
0:00 The problem
0:12 Call 1: billing, Hinglish, barge-in
0:35 Call 2: building fault, NOC declares the outage
1:07 Call 3: repeat fault, SOP-02
1:34 Dispatcher approves in Gemini Enterprise
1:47 Insights and architecture

How it works
• Gemini Live (native audio) holds the conversation, in Hinglish, Hindi, Tamil, Tanglish or English, and you can cut in mid-sentence.
• Gemini talks; code decides what's true. A rules engine turns the evidence into a verdict, and every policy answer cites its SOP.
• Agents propose, people decide. A Network Ops agent and a Dispatch agent (Agent Development Kit, A2A) do the paperwork. A named person declares the outage or approves the visit, and staff talk to the same agents inside Gemini Enterprise.
• Agent Engine Memory Bank remembers callers. Agent Platform Search grounds answers in the SOPs. It runs on Cloud Run and Firestore.

Measured on 39 test calls (Gemini TTS callers in a quiet room and with a TV at 10 and 5 dB SNR):
• 26 of 26 right verdict and action in a quiet room and with the TV at 10 dB; 7 of 13 with the TV almost as loud as the caller
• 0 unneeded technician visits
• median reply 1.8 s in a quiet room, 2.8 s with the TV on
• ₹3.87 per resolved call, from the Live API's token counts (context compaction cut 14% off)

About this video:
• The calls were recorded in real time against the deployed app.
• Only the dispatcher's wait in Gemini Enterprise is sped up, and it's marked on screen.
• The ISP (LineOne Fibre) and its customers are fictional, with synthetic data.
• The callers are voiced by Gemini TTS, and the narration is Google Cloud Text-to-Speech.

Built for Build with Google Gemini by YourStory, Google Cloud and Hack2skill (PS 03: Customer & Frontline Voice Agents).

#BuildwithGemini #GeminiLive #GoogleCloud

## Tags (paste into the Tags box, comma-separated; 472 of YouTube's 500 characters, counting the quotes it adds to multi-word tags)

Saboot, Gemini Live, Gemini Live API, Google Gemini, BuildwithGemini, Build with Gemini, voice agent, AI voice agent, voice AI, conversational AI, Hinglish voice bot, multilingual voice agent, Indian languages AI, customer support AI, call centre AI, broadband customer support, ISP customer service, Gemini Enterprise, Agent Development Kit, ADK, A2A protocol, Memory Bank, Cloud Run, Google Cloud, agentic AI, Hack2skill, YourStory, AI hackathon India
