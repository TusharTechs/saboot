"""The near-field gate passes the caller and turns a talking TV down (eval clips, mixed like the voice eval)."""
import array
import statistics
import sys
from pathlib import Path

import pytest

from saboot.audio import NearFieldGate, _db

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
voice_eval = pytest.importorskip("voice_eval")


def _frames(pcm: bytes):
    a = array.array("h", pcm)
    return [a[i:i + 320] for i in range(0, len(a) - 319, 320)]


@pytest.mark.parametrize("snr", [10.0, 5.0])
def test_tv_is_ducked_and_the_caller_passes(snr):
    speech = voice_eval.load_clip("complaint_down")
    room = voice_eval.Room(snr, voice_eval._rms(speech))
    silence = bytes(len(speech))
    tv_only = room.mix(silence[:16000 * 2 * 3])  # 3 s of TV before the caller talks
    mixed = room.mix(speech)
    tail = room.mix(silence[:16000 * 2 * 3])  # the caller stops; the TV goes on
    g = NearFieldGate()
    out = g.process(tv_only + mixed + tail)
    o = _frames(out)
    n1, n2 = len(_frames(tv_only)), len(_frames(mixed))
    # after the TV-only lead-in, the room is turned down by > 20 dB once the caller stops
    tv_in = statistics.mean(_db(f) for f in _frames(tail)[25:])
    tv_out = statistics.mean(_db(f) for f in o[n1 + n2 + 25:])
    assert tv_in - tv_out > 20
    # the caller's loud frames pass untouched
    loud = [i for i, f in enumerate(_frames(speech)) if _db(f) > -35]
    passed = sum(1 for i in loud if abs(_db(o[n1 + i]) - _db(_frames(mixed)[i])) < 1)
    assert passed / len(loud) > 0.8


def test_quiet_room_passes_everything_loud():
    speech = voice_eval.load_clip("id_reddy")
    g = NearFieldGate()
    out = g.process(bytes(16000) + speech)
    assert _db(array.array("h", out[16000:])) > _db(array.array("h", speech)) - 1


def test_a_short_word_over_the_agent_does_not_barge_in_but_a_sentence_does():
    import math
    g = NearFieldGate()
    quiet = array.array("h", [int(300 * math.sin(i / 3)) for i in range(16000)]).tobytes()  # room
    word = array.array("h", [int(8000 * math.sin(i / 3)) for i in range(16000 * 15 // 100)]).tobytes()  # 150 ms
    sentence = array.array("h", [int(8000 * math.sin(i / 3)) for i in range(16000)]).tobytes()  # 1 s
    g.process(quiet + quiet)  # the caller has been quiet for 2 s
    g.agent_talking = True
    assert not any(array.array("h", g.process(word)))  # a TV word while the agent talks: stays shut
    g.process(quiet)
    assert any(array.array("h", g.process(sentence)))  # the caller talking over the agent: opens
    g2 = NearFieldGate()
    g2.process(quiet)
    assert any(array.array("h", g2.process(word)))  # agent quiet: a short word gets through


def test_silence_between_utterances_is_not_streamed():
    from saboot.audio import StreamPauser
    p = StreamPauser(tail_s=0.3)
    chunk = bytes(1280)  # 40 ms
    assert p.step(chunk, True) == (chunk, False)  # caller talking
    sent = [p.step(chunk, False) for _ in range(20)]  # 800 ms of gate shut
    tail = [a for a, _ in sent if a]
    assert len(tail) == 7  # ~300 ms of trailing silence still goes
    assert sum(end for _, end in sent) == 1  # then one "mic paused"
    assert all(a is None for a, _ in sent[8:])  # and nothing after it
    assert p.step(chunk, True) == (chunk, False)  # the caller speaks again: streaming resumes



def test_a_caller_finishing_their_sentence_is_not_a_barge_in():
    """Live eval: the turn ended at the pause inside "HY2048 … 1733"; the agent started talking and the rest of the
    digits were gated as a weak barge-in."""
    import math
    g = NearFieldGate()
    quiet = array.array("h", [int(300 * math.sin(i / 3)) for i in range(16000)]).tobytes()
    word = array.array("h", [int(8000 * math.sin(i / 3)) for i in range(16000 * 15 // 100)]).tobytes()
    g.process(quiet)
    g.process(word)  # "…four eight"
    g.process(quiet[: 16000 * 2 * 8 // 10])  # 0.8 s pause; the agent starts talking
    g.agent_talking = True
    assert any(array.array("h", g.process(word)))  # "one seven…" still gets through


def test_a_tv_switched_on_mid_call_is_learned_as_the_room():
    """Demo recording: the TV came on 2 s into the call, after the gate had learned a silent room; the gate then
    treated the TV as the caller and Gemini never got a turn."""
    speech = voice_eval.load_clip("cid_yes")
    room = voice_eval.Room(12.0, voice_eval._rms(speech))
    silence = bytes(16000 * 2)  # 1 s of a silent room at the start of the call
    tv_on = room.mix(bytes(16000 * 2 * 25))  # then the TV, for 25 s
    g = NearFieldGate()
    o = _frames(g.process(silence + tv_on))
    late_tv = o[-250:]  # the last 5 s of TV alone
    assert sum(1 for f in late_tv if any(f)) / len(late_tv) < 0.1
    after = _frames(g.process(room.mix(speech)))
    loud = [i for i, f in enumerate(_frames(speech)) if _db(f) > -35]
    assert sum(1 for i in loud if i < len(after) and any(after[i])) / len(loud) > 0.8  # and the caller still gets through

