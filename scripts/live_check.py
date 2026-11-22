"""Smoke test: one Gemini Live session on Vertex AI with a background tool.

Sends a short Hinglish text turn, expects a function call to get_line_status,
answers it, and measures time to first audio. Run:
    .venv/bin/python scripts/live_check.py [model]
"""
import asyncio
import os
import sys
import time

from google import genai
from google.genai import types

PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT", "saboot-gemini-2611")
LOCATION = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
MODELS = sys.argv[1:] or ["gemini-live-2.5-flash-native-audio", "gemini-3.8-live"]

line_status = types.FunctionDeclaration(
    name="get_line_status",
    description="Check the customer's fibre line (OLT port, optical power) by customer ID.",
    parameters=types.Schema(type="OBJECT", properties={"customer_id": types.Schema(type="STRING")}, required=["customer_id"]),
    behavior=types.Behavior.NON_BLOCKING,
)


async def check(model: str) -> None:
    client = genai.Client(vertexai=True, project=PROJECT, location=LOCATION)
    config = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction="You are a broadband support agent in India. Reply in Hinglish. Use tools when needed.",
        tools=[types.Tool(function_declarations=[line_status])],
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )
    t0 = time.monotonic()
    first_audio = None
    audio_bytes = 0
    transcript = []
    tool_called = False
    try:
        async with client.aio.live.connect(model=model, config=config) as session:
            await session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text="Mera internet band hai, customer ID HY20481733 hai. Line check kar do.")]),
                turn_complete=True,
            )
            done = False
            while not done and time.monotonic() - t0 < 40:
                async for msg in session.receive():
                    if msg.tool_call:
                        tool_called = True
                        for fc in msg.tool_call.function_calls:
                            print(f"  tool call: {fc.name}({fc.args})")
                            await session.send_tool_response(function_responses=[types.FunctionResponse(
                                id=fc.id, name=fc.name,
                                response={"port": "up", "optical_power_dbm": -19.5, "area_outage": False},
                                scheduling=types.FunctionResponseScheduling.INTERRUPT,
                            )])
                    sc = msg.server_content
                    if sc and sc.model_turn:
                        for p in sc.model_turn.parts:
                            if p.inline_data and p.inline_data.data:
                                if first_audio is None:
                                    first_audio = time.monotonic() - t0
                                audio_bytes += len(p.inline_data.data)
                    if sc and sc.output_transcription and sc.output_transcription.text:
                        transcript.append(sc.output_transcription.text)
                    if sc and sc.turn_complete and tool_called and audio_bytes:
                        done = True
                        break
        print(f"OK {model}: first audio {first_audio and round(first_audio, 2)} s, {audio_bytes} bytes, tool called={tool_called}")
        print("  said:", "".join(transcript)[:300])
    except Exception as e:  # report and move on to the next candidate
        print(f"FAIL {model}: {type(e).__name__}: {str(e)[:300]}")


async def main() -> None:
    for m in MODELS:
        await check(m)


asyncio.run(main())
