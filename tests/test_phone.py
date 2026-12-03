"""The Twilio phone bridge: signatures, audio conversion, and a whole call relayed with fakes."""
import asyncio
import base64
import json
import math
import array

from fastapi.testclient import TestClient

from saboot import phone, server


def test_signature_checks_url_and_every_param():
    params = {"CallSid": "CA1", "From": "+919849011327", "To": "+15550001111"}
    sig = phone.signature("https://x.run.app/twilio/voice", params, "secret")
    assert phone.valid_signature("https://x.run.app/twilio/voice", params, sig, "secret")
    assert not phone.valid_signature("https://x.run.app/twilio/voice", {**params, "From": "+910000000000"}, sig, "secret")
    assert not phone.valid_signature("https://evil.app/twilio/voice", params, sig, "secret")
    assert not phone.valid_signature("https://x.run.app/twilio/voice", params, sig, "")


def test_codec_rates():
    c = phone.Codec()
    ulaw = bytes([0xFF]) * 160  # 20 ms of phone audio
    assert abs(len(c.from_phone(ulaw)) - 640) <= 4  # 20 ms at 16 kHz, 16-bit
    tone = array.array("h", [int(8000 * math.sin(i / 5)) for i in range(480)]).tobytes()  # 20 ms at 24 kHz
    assert abs(len(c.to_phone(tone)) - 160) <= 2


def test_webhook_needs_twilios_signature(monkeypatch):
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tw-secret")
    monkeypatch.delenv("SABOOT_PUBLIC_URL", raising=False)
    form = {"CallSid": "CA42", "From": "+91 98490 11327"}
    with TestClient(server.app) as c:
        assert c.post("/twilio/voice", data=form).status_code == 403
        sig = phone.signature("https://testserver/twilio/voice", form, "tw-secret")
        r = c.post("/twilio/voice", data=form, headers={"x-twilio-signature": sig})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/xml")
    assert f"wss://testserver/twilio/media?sid=CA42&amp;t={phone.stream_token('CA42')}" in r.text
    assert '<Parameter name="from" value="9849011327"/>' in r.text


def test_phone_line_is_off_without_a_twilio_secret(monkeypatch):
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    with TestClient(server.app) as c:
        assert c.post("/twilio/voice", data={"CallSid": "CA1"}).status_code == 404


def test_media_socket_needs_the_calls_token(monkeypatch):
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tw-secret")
    import pytest
    from starlette.websockets import WebSocketDisconnect
    with TestClient(server.app) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/twilio/media?sid=CA42&t=wrong") as ws:
                ws.receive_text()


def test_bridge_relays_a_whole_call(monkeypatch):
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tw-secret")
    to_twilio, to_call, urls = [], [], []

    class FakeTwilio:
        def __init__(self):
            self.inbox = [
                {"event": "connected"},
                {"event": "start", "start": {"streamSid": "MZ1", "callSid": "CA42", "customParameters": {"from": "9849011327"}}},
                {"event": "media", "media": {"track": "inbound", "payload": base64.b64encode(bytes([0xFF]) * 160).decode()}},
            ]

        async def receive_text(self):
            if self.inbox:
                return json.dumps(self.inbox.pop(0))
            await asyncio.sleep(0.2)  # the caller hangs up once the agent has spoken
            return json.dumps({"event": "stop"})

        async def send_text(self, t):
            to_twilio.append(json.loads(t))

    class FakeCall:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def send(self, m):
            to_call.append(m)

        def __aiter__(self):
            async def gen():
                yield array.array("h", [1000] * 480).tobytes()  # 20 ms of agent audio
                yield json.dumps({"type": "interrupted", "by": "caller"})
                await asyncio.sleep(1)
            return gen()

    def connect(url, max_size=None):
        urls.append(url)
        return FakeCall()

    asyncio.run(phone.bridge(FakeTwilio(), "ws://127.0.0.1:8080/ws/call?code=x", connect=connect))
    assert urls == ["ws://127.0.0.1:8080/ws/call?code=x&from=9849011327"]  # caller ID rides along
    assert isinstance(to_call[0], bytes) and abs(len(to_call[0]) - 640) <= 4
    assert json.loads(to_call[-1]) == {"type": "end"}
    assert to_twilio[0]["event"] == "media" and to_twilio[0]["streamSid"] == "MZ1"
    assert {"event": "clear", "streamSid": "MZ1"} in to_twilio
