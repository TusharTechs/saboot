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
