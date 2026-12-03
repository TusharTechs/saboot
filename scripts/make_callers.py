"""Synthesize Hinglish caller turns with Gemini TTS for live tests and the eval.

    .venv/bin/python scripts/make_callers.py [clip_id ...]
Writes eval/callers/<id>.wav (24 kHz mono PCM16) and eval/callers/turns.json.
"""
import json
import os
import sys
import wave
from pathlib import Path

from google import genai
from google.genai import types

OUT = Path(__file__).resolve().parent.parent / "eval" / "callers"
MODEL = os.environ.get("TTS_MODEL", "gemini-3.8-flash-tts")

# Any style prefix (plain or bracketed) is sometimes read aloud, so the text goes in bare;
# Hinglish in Latin script already comes out with an Indian accent. Each clip is transcribed
# and regenerated if the model added words of its own.
EXTRA = ("accent", "casual", "say this", "hinglish", "caller")
CHECK_MODEL = os.environ.get("CHECK_MODEL", "gemini-3.8-flash")

TURNS = {
    "complaint_down": ("Kore", "Mera internet kal raat se band hai, technician bhejo please."),
    "id_reddy": ("Kore", "Haan, customer ID hai H Y two zero four eight one seven three three."),
    "yes_reactivate": ("Kore", "Achha, payment fail ho gaya tha? Theek hai, haan, reactivate kar do."),
    "complaint_los": ("Puck", "Internet bilkul nahi chal raha, router pe LOS laal ho rahi hai."),
    "mobile_irfan": ("Puck", "Mera mobile number hai six three zero four two two nine one eight eight."),
    "complaint_slow": ("Aoede", "Internet chal raha hai par kabhi kabhi bahut slow ho jata hai."),
    "id_sravani": ("Aoede", "Customer ID H Y, three nine one zero, zero five eight one."),
    "reseated": ("Aoede", "Haan, green cable dheeli thi, maine wapas laga di."),
    "works_now": ("Aoede", "Haan, ab chal raha hai. Thank you."),
    "complaint_outage": ("Charon", "Kal raat se internet band hai, poore building mein."),
    "id_lakshmi": ("Charon", "Customer ID K L, seven seven eight one, three three nine zero."),
    "thanks": ("Puck", "Theek hai, shukriya."),
    "complaint_lights": ("Puck", "Internet nahi chal raha. Router pe kuch lights jal rahi hain, mujhe samajh nahi aa raha kaunsi."),
    "camera_ok": ("Puck", "Haan, camera router ki taraf kar diya hai."),
    # disputed payment
    "dispute_paid": ("Kore", "Arre, maine pay kiya tha! Abhi UPI se kiya."),
    "how_long": ("Kore", "Kitni der lagegi chalu hone mein?"),
    # read-back, then undo
    "yes_correct": ("Kore", "Haan, sahi hai."),
    "cancel_it": ("Kore", "Nahi ruko, woh cancel kar do, main pehle bank se baat karunga."),
    "yes_cancel": ("Kore", "Haan, cancel karo."),
    # Tamil / Tanglish caller
    "tamil_complaint": ("Charon", "Vanakkam, nethu night-la irundhu internet varala."),
    "tamil_id": ("Charon", "En customer ID K L, seven seven eight one, three three nine zero."),
    "tamil_compensation": ("Charon", "Oru naal mela aana compensation kidaikuma?"),
    # angry caller wants a person
    "angry_down": ("Puck", "Teen din se internet band hai, koi sunta hi nahi!"),
    "want_human": ("Puck", "Mujhe kisi insaan se baat karni hai, abhi!"),
    # building splitter fault
    "building_complaint": ("Leda", "Internet achanak band ho gaya, router pe laal batti jal rahi hai. Technician bhejo."),
    "id_anjali": ("Leda", "Customer ID H Y, five one two zero, seven seven four four."),
    "do_i_need": ("Leda", "Toh mujhe kuch karna padega kya?"),
    # repeat fault within 14 days
    "repeat_complaint": ("Fenrir", "Internet phir se band ho gaya, LOS laal ho rahi hai."),
    "id_rajesh": ("Fenrir", "Customer ID H Y, six two zero three, nine nine one five."),
    "again_cable": ("Fenrir", "Phir se cable nikal ke laga doon kya?"),
    # Telugu caller (Hyderabad): Venkata Ramana Reddy, bill failed
    "tel_complaint": ("Kore", "నమస్కారం, నిన్న రాత్రి నుంచి ఇంటర్నెట్ రావట్లేదు. టెక్నీషియన్ ని పంపించండి."),
    "tel_id": ("Kore", "నా customer ID H Y two zero four eight one seven three three."),
    "tel_yes": ("Kore", "సరే, payment fail అయిందా? అయితే reactivate చేయండి."),
    "tel_correct": ("Kore", "అవును, సరిగ్గా ఉంది."),
    "tel_thanks": ("Kore", "సరే, ధన్యవాదాలు."),
    # caller ID recognised the number: the caller just confirms
    "cid_yes": ("Kore", "Haan ji, main hi bol raha hoon. Mera internet kal raat se band hai, technician bhejo."),
    # demo video: callers recognised by caller ID who just confirm and say what's wrong
    "cid_anjali": ("Leda", "Haan, main Anjali bol rahi hoon. Internet achanak band ho gaya, router pe laal batti jal rahi hai. Technician bhejo."),
    "cid_rajesh": ("Fenrir", "Haan ji, Rajesh bol raha hoon. Internet phir se band ho gaya, LOS laal ho rahi hai."),
    "rajesh_ok": ("Fenrir", "Theek hai, shaam ko ghar pe hi hoon. Shukriya."),
    "anjali_thanks": ("Leda", "Achha, theek hai. Shukriya."),
    # names, for when a noisy line garbles the ID and the agent asks who's calling
    "name_reddy": ("Kore", "Mera naam Venkata Ramana Reddy hai."),
    "name_irfan": ("Puck", "Mera naam Mohammed Irfan hai."),
    "name_sravani": ("Aoede", "Mera naam Sravani Kodali hai."),
    "name_lakshmi": ("Charon", "En peyar Lakshmi Prasanna Naidu."),
    "name_anjali": ("Leda", "Mera naam Anjali Sharma hai."),
    "name_rajesh": ("Fenrir", "Mera naam Rajesh Kumar hai."),
    # background TV for the noise conditions (mixed quietly under the caller, never sent as a caller turn)
    "noise_tv": ("Orus", "Aaj ki taaza khabar. Shehar mein baarish ke kaaran kai ilaakon mein traffic dheema raha, aur mausam vibhaag ne kal ke liye bhi chetavani jaari ki hai."),
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    client = genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"), location=os.environ.get("TTS_LOCATION", "global"))
    only = set(sys.argv[1:])  # regenerate just these clips
    meta = json.loads((OUT / "turns.json").read_text()) if only and (OUT / "turns.json").exists() else {}
    for tid, (voice, text) in TURNS.items():
        if only and tid not in only:
            continue
        for attempt in range(4):
            r = client.models.generate_content(
                model=MODEL,
                contents=text,
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))),
                ),
            )
            part = r.candidates[0].content.parts[0].inline_data
            rate = 24000
            if part.mime_type and "rate=" in part.mime_type:
                rate = int(part.mime_type.split("rate=")[1].split(";")[0])
            with wave.open(str(OUT / f"{tid}.wav"), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(part.data)
            heard = client.models.generate_content(
                model=CHECK_MODEL,
                contents=[types.Part.from_bytes(data=(OUT / f"{tid}.wav").read_bytes(), mime_type="audio/wav"),
                          "Transcribe every word spoken, verbatim, in Latin script. Output only the transcript."],
            ).text.strip()
            if not any(x in heard.lower() for x in EXTRA):
                break
        meta[tid] = {"voice": voice, "text": text, "rate": rate, "seconds": round(len(part.data) / 2 / rate, 1), "heard": heard, "attempts": attempt + 1}
        print(f"{tid:18} {voice:7} {meta[tid]['seconds']:5} s  try {attempt + 1}  heard: {heard}")
    (OUT / "turns.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
