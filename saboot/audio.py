"""A near-field gate for caller audio, in front of Gemini Live.

Live eval: with a TV talking in the room (10 dB under the caller), Gemini's voice-activity detection heard speech
all the time, never saw the caller stop, and the agent never took a turn, not even to greet. Noise suppressors
(RNNoise, the browser's) remove hiss and hum, but a TV is *speech*, so they let it through.

What separates the caller from the TV is distance: the caller is at the mic, the TV is across the room, so the
caller is louder. The gate learns the room's background level from the audio that isn't the caller, opens when a
frame is clearly above it, holds open through the short dips inside words, and otherwise turns the room down to near
silence. Gemini then hears the caller, then quiet, and ends the turn. It runs on 16 kHz PCM16 in the bridge, so it
covers browser and phone (SIP) callers alike.
"""
from __future__ import annotations

import array
import math
import os
from collections import deque

ENABLED = os.environ.get("SABOOT_NOISE_GATE", "1") == "1"
FRAME = 320  # 20 ms at 16 kHz


def _db(frame: array.array) -> float:
    if not frame:
        return -120.0
    e = sum(x * x for x in frame) / len(frame)
    return 10 * math.log10(e / (32768.0 ** 2) + 1e-12)


class NearFieldGate:
    """Settings tuned offline on the voice-eval audio (7 caller clips, a TV at 10 and 5 dB SNR): passes 97% / 96% of
    the caller's speech frames, 95% / 94% of the soft ones (word endings), and 2% of TV-only frames. The hold bridges
    the pauses in a customer ID and its softer last digits (300 ms clipped "HY20 | 4817…"; 500 ms, on the deployed
    service, split off the final "3"). The first 40 ms of each utterance is clipped (ASR copes)."""

    def __init__(self, open_above_db: float = 4.0, sustain_ms: int = 60, hold_ms: int = 700, background_pct: float = 0.7,
                 floor_db: float = -62.0, history_s: float = 6.0, learn_s: float = 0.6, stuck_open_s: float = 6.0):
        self.open_above = open_above_db  # how far above the room's background a frame must be
        self.sustain = max(1, sustain_ms // 20)  # loud frames in a row before opening (a TV peak is short)
        self.hold = hold_ms // 20  # frames to stay open after the last loud frame (dips inside words)
        self.pct = background_pct  # which percentile of the background the margin sits on
        self.floor = floor_db  # quieter than this is silence anyway
        self.background: deque[float] = deque(maxlen=int(history_s * 50))
        self.recent: deque[float] = deque(maxlen=int(history_s * 50))  # every frame, for the quiet end of the room
        self.room_span_db = 15.0  # a frame this far above the quietest recent audio is someone talking up close
        self.learn = int(learn_s * 50)  # the first frames are the room before the caller talks (the agent greets first)
        self.stuck = int(stuck_open_s * 50)  # open this long without a break: it's the room getting louder, not a caller
        self.run = 0  # consecutive open frames
        # A TV switched on mid-call: open nearly all the time for 8 s is the room, not a caller (a caller pauses for
        # the agent). Its own pauses break any "open without a break" rule, so this looks at the share of time open.
        self.opens: deque[bool] = deque(maxlen=500)  # 10 s
        self.room_duty = 0.9
        self.above = 0  # consecutive loud frames
        self.left = 0  # hold frames left
        self.buf = b""
        self.open_frames = 0
        self.frames = 0
        # While the agent is talking, opening the gate is a barge-in: ask for deliberate speech (louder, longer), as
        # phone IVRs do. Live eval at 5 dB: single TV words cut the agent's read-back ten times in one call.
        self.agent_talking = False
        self.barge_extra_db = 3.0
        self.barge_sustain = 10  # 200 ms
        self.caller_gap = 75  # frames shut before talking over the agent counts as a barge-in (1.5 s): a caller still
        self.shut_run = 0  # finishing their sentence (an ID with a pause in it) isn't barging in

    def threshold(self) -> float:
        if not self.background:
            return self.floor + self.open_above
        xs = sorted(self.background)
        return max(self.floor, xs[int(self.pct * (len(xs) - 1))]) + self.open_above

    def _strict(self) -> bool:
        return self.agent_talking and self.left <= 0 and self.shut_run > self.caller_gap

    @property
    def is_open(self) -> bool:
        return self.left > 0

    def _learn(self, level: float, force: bool = False) -> None:
        """Learn a frame as room sound, unless it is far above the quiet end of what we've heard: a caller who talks
        from the first moment must not be learned as the room (their pauses drop to the room's floor; a TV's don't
        rise above it by much)."""
        xs = sorted(self.recent)
        quiet = xs[int(0.1 * (len(xs) - 1))] if xs else self.floor
        if force or level <= quiet + self.room_span_db:
            self.background.append(max(level, self.floor))

    def process(self, pcm: bytes) -> bytes:
        """Gate a chunk of 16 kHz mono PCM16. Returns whole 20 ms frames; a partial frame waits for the next chunk.
        Gated frames become true silence: Gemini hears even very quiet speech (a TV 30 dB down was still transcribed)."""
        data = self.buf + pcm
        n = len(data) // (FRAME * 2) * FRAME * 2
        self.buf = data[n:]
        out = array.array("h", data[:n])
        for i in range(0, len(out), FRAME):
            level = _db(out[i:i + FRAME])
            self.frames += 1
            self.recent.append(max(level, self.floor))
            if self.frames <= self.learn:
                self._learn(level)
            elif level > self.threshold() + (self.barge_extra_db if self._strict() else 0):
                self.above += 1
                if self.above >= (self.barge_sustain if self._strict() else self.sustain):
                    self.left = self.hold
            else:
                self.above = 0
                if self.left > 0:
                    self.left -= 1
                else:
                    self._learn(level)
            self.run = self.run + 1 if self.left > 0 else 0
            self.shut_run = 0 if self.left > 0 else self.shut_run + 1
            self.opens.append(self.left > 0)
            busy = len(self.opens) == self.opens.maxlen and sum(self.opens) > self.room_duty * len(self.opens)
            if busy:  # adapt: open 90% of 10 s is the room, even one with silent gaps (a TV between sentences)
                self._learn(level, force=True)
            elif self.run > self.stuck:  # adapt: the room itself got louder
                self._learn(level)
            if self.left > 0:
                self.open_frames += 1
                continue
            out[i:i + FRAME] = array.array("h", bytes(FRAME * 2))
        return out.tobytes()


PAUSE_STREAM = os.environ.get("SABOOT_PAUSE_STREAM", "0") == "1"


class StreamPauser:
    """Stop streaming silence to Gemini between the caller's utterances.

    Each model turn re-reads every second of input audio in the session, silence included: in the voice eval, input
    audio was 44% of the cost and ~4x the audio actually spoken. Once the gate has been shut for `tail_s`, send
    `audio_stream_end` (the Live API's "mic paused" signal) and send nothing until the gate opens again.
    """

    def __init__(self, tail_s: float = 0.3):
        self.tail_s = tail_s
        self.closed_for = 0.0
        self.streaming = True
        self.paused_s = 0.0  # audio not sent, for the record

    def step(self, pcm: bytes, gate_open: bool) -> tuple[bytes | None, bool]:
        """-> (audio to send or None, whether to send audio_stream_end now)."""
        secs = len(pcm) / 32000
        if gate_open:
            self.closed_for, self.streaming = 0.0, True
            return pcm, False
        self.closed_for += secs
        if not self.streaming:
            self.paused_s += secs
            return None, False
        if self.closed_for <= self.tail_s:
            return pcm, False  # a short tail of silence, like the end of a sentence
        self.streaming = False
        self.paused_s += secs
        return None, True
