"""The caller WebSocket bridge, end to end with a fake Live session: audio goes through the gate to Gemini."""
import asyncio
import contextlib
import array

from fastapi.testclient import TestClient

from saboot import call as calls
from saboot import server


class FakeSession:
    def __init__(self):
        self.audio = []
        self.video = []
        self.text = []

    async def send_realtime_input(self, audio=None, video=None, audio_stream_end=None):
        if audio is not None:
            self.audio.append(audio.data)
        if video is not None:
            self.video.append(video)

    async def send_client_content(self, turns, turn_complete=True):
        self.text.append(turns.parts[0].text)

    async def receive(self):
        await asyncio.sleep(3600)
        yield None


def test_caller_audio_goes_through_the_gate_to_gemini(monkeypatch):
    sess = FakeSession()

    class Live:
        @contextlib.asynccontextmanager
        async def connect(self, model, config):
            yield sess

    class Client:
        class aio:
            live = Live()

    monkeypatch.setattr(calls, "live_client", lambda: Client())
    monkeypatch.setattr(server, "DEMO_CODE", "")
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
    import voice_eval
    speech = voice_eval.load_clip("complaint_down")  # the caller talks from the very first moment
    with TestClient(server.app) as c, c.websocket_connect("/ws/call") as ws:
        assert ws.receive_json()["type"] == "case"
        for i in range(0, len(speech), 1280):  # 40 ms chunks, like the browser
            ws.send_bytes(speech[i:i + 1280])
        ws.send_text('{"type": "end"}')
    assert sess.text and "[call connected]" in sess.text[0]
    sent = b"".join(sess.audio)
    loud = sum(1 for i in range(0, len(sent) // 640 * 640, 640) if any(array.array("h", sent[i:i + 640])))
    assert loud / (len(sent) // 640) > 0.6  # most of the caller got through, though nothing was learned before they spoke


def test_a_registered_caller_number_skips_reading_out_the_id(monkeypatch):
    from saboot import isp
    isp.seed()
    sess = FakeSession()

    class Live:
        @contextlib.asynccontextmanager
        async def connect(self, model, config):
            yield sess

    class Client:
        class aio:
            live = Live()

    monkeypatch.setattr(calls, "live_client", lambda: Client())
    monkeypatch.setattr(server, "DEMO_CODE", "")
    with TestClient(server.app) as c, c.websocket_connect("/ws/call?from=%2B91-98490%2011327") as ws:
        ws.receive_json()
        ws.send_text('{"type": "end"}')
    assert "registered mobile of Venkata" in sess.text[0] and "find_customer with mobile 9849011327" in sess.text[0]
    assert "Reddy" not in sess.text[0]  # first name only
    assert "[call connected] Greet" in server._greeting("9000000000")  # unknown number: ask as usual


def test_the_case_list_survives_a_call_that_never_identified_the_caller(monkeypatch):
    """Production 500: Firestore rejected the empty customer ID of a case opened before the caller was identified."""
    from saboot import isp, ledger
    from saboot.store import store
    isp.seed()
    ledger.open_case()  # no customer yet
    monkeypatch.setattr(server, "DEMO_CODE", "")
    with TestClient(server.app) as c:
        r = c.get("/api/cases")
    assert r.status_code == 200 and any(x.get("customer_id") is None for x in r.json())
    assert store().get("customers", "") is None
    import pytest
    with pytest.raises(ValueError):
        store().set("customers", "", {})



def test_live_camera_frames_reach_gemini_at_most_once_a_second(monkeypatch):
    import base64
    import time
    sess = FakeSession()

    class Live:
        @contextlib.asynccontextmanager
        async def connect(self, model, config):
            yield sess

    class Client:
        class aio:
            live = Live()

    monkeypatch.setattr(calls, "live_client", lambda: Client())
    monkeypatch.setattr(server, "DEMO_CODE", "")
    jpeg = base64.b64encode(b"\xff\xd8fake-jpeg\xff\xd9").decode()
    with TestClient(server.app) as c, c.websocket_connect("/ws/call") as ws:
        ws.receive_json()
        time.sleep(0.2)
        for _ in range(5):  # a burst: only the first gets through
            ws.send_text('{"type": "frame", "data": "%s"}' % jpeg)
        time.sleep(1.0)
        ws.send_text('{"type": "frame", "data": "%s"}' % jpeg)  # a second later: through
        time.sleep(0.2)
        ws.send_text('{"type": "end"}')
    assert len(sess.video) == 2 and sess.video[0].mime_type == "image/jpeg"


def test_reset_clears_earlier_demo_calls_but_keeps_the_seeded_history(monkeypatch):
    from saboot import isp, ledger
    from saboot.store import store
    isp.seed()
    old = ledger.open_case("HY20481733")
    monkeypatch.setattr(server, "DEMO_CODE", "")
    with TestClient(server.app) as c:
        assert c.post("/api/reset").status_code == 200
    ids = {x["id"] for x in store().list("cases")}
    assert old not in ids and "C-HIST01" in ids


def test_a_declared_outage_reaches_callers_in_that_area_who_are_on_the_line(monkeypatch):
    """Anjali is still on the call when the NOC declares the Sri Sai Towers outage: she hears the fix time now."""
    from saboot import isp, ledger
    isp.seed()
    sess = FakeSession()
    async def nop(_):
        pass
    here, elsewhere = calls.Call(nop, nop), calls.Call(nop, nop)
    here.case_id, here.customer_id, here.session = ledger.open_case("HY51207744"), "HY51207744", sess  # Kondapur
    elsewhere.case_id, elsewhere.customer_id, elsewhere.session = ledger.open_case("HY62039915"), "HY62039915", FakeSession()
    monkeypatch.setattr(calls, "ACTIVE", {here.case_id: here, elsewhere.case_id: elsewhere})
    monkeypatch.setattr(server, "DEMO_CODE", "")
    with TestClient(server.app) as c:
        r = c.post("/api/network/outages", json={"building_id": "kdp-srisai", "approved_by": "Priya (NOC)", "eta": "today 8 PM"}).json()
    assert r["told_live_callers"] == 1
    assert sess.text and "today 8 PM" in sess.text[-1] and "not the caller" in sess.text[-1]
    assert not elsewhere.session.text
