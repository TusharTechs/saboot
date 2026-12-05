# LinkedIn post draft (#BuildwithGemini)

Post from your own account.
- **Video:** upload saboot-demo.mp4 natively, not as a YouTube link, because LinkedIn plays native video inline and shows it to more people. Use saboot-thumbnail.jpg as the cover.
- **YouTube link:** https://youtu.be/93VF2EGqRHU, now in the post body. Still upload the video natively as well.
- **Tags:** the contest's content score (10%) needs Google Cloud, YourStory and Hack2skill tagged, plus #BuildwithGemini. Where the post says @Google Cloud India, @YourStory and @Hack2skill, type "@" and pick each company page from the list, so they become real tags.
- Numbers are from eval/results/voice.json (30 Nov 2026 run), the same ones as the README and the YouTube description.
- LinkedIn's limit is 3,000 characters. This post is about 2,500.

---

"Internet band hai, technician bhejo."

Every Indian broadband support team hears this a thousand times a day. And a lot of those technician visits turn out to be a failed UPI payment, an area outage, or a loose cable the customer could have fixed in thirty seconds.

For #BuildwithGemini I built Saboot ("proof" in Hindi): a voice agent that checks before it sends anyone.

🎥 The 2-minute demo below has three real calls, recorded live on the deployed app. Only one marked wait is sped up. With chapters on YouTube: https://youtu.be/93VF2EGqRHU

📞 It talks the way callers talk: Hinglish, Hindi, Tamil, Tanglish, English, with the TV on in the background, and you can cut it off mid-sentence.
🔎 While it talks, it checks the line, the bill, the outage feed and the neighbours on the same splitter, in parallel.
⚖️ Gemini talks; code decides what's true. A rules engine turns the evidence into a verdict, and every answer about policy cites the SOP it came from.
🧑‍🔧 Agents propose, people decide: a Network Ops agent and a Dispatch agent (ADK, over A2A) file the paperwork, and a named human declares the outage or approves the technician, while the caller is still on the line. Staff talk to those same agents inside Gemini Enterprise.
🧠 It remembers the caller (Memory Bank): "last time we reseated your cable; it's back, so this time it's the connector."

What I measured, not claimed:
• 26 of 26 test calls ended on the right verdict and action, in a quiet room and with a TV playing in the background; 0 unnecessary technician visits
• median reply 1.8 s in a quiet room, 2.8 s with the TV on; it stops talking about a second after you cut in
• ₹3.87 per resolved call, measured from the Live API's token counts (a technician visit costs an ISP roughly ₹1,000+). Context compaction took 14% off in an A/B. Per minute it's still above the ₹1–2 the Indian market aims for, so I'm still working on it.

The trick that surprised me most: swapping small "prompt cards" mid-call as the case moves on (identify → diagnose → billing / outage / dispatch), with only that stage's tools, cut the text the model re-reads on a call by 42%.

Built with Gemini Enterprise, Gemini Live (native audio), Gemini 4, Agent Development Kit, A2A, Agent Engine Memory Bank, Agent Platform Search and Cloud Run, on a fictional ISP with synthetic data.

Thank you @Google Cloud India, @YourStory and @Hack2skill for the hackathon. 🙏

#BuildwithGemini #GeminiLive #GoogleCloud #VoiceAI #AgenticAI #MadeInIndia
