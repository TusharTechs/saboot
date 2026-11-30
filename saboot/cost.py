"""What a call costs, from the Live API's usage_metadata.

The Live API reports tokens by modality (audio, text, image) for what went in and what came out. We price
each with the per-million-token rates below and convert to rupees. The rates are config, not constants of
nature: check them against the Agent Platform pricing page and override with env vars if they change.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any


def _rate(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


# USD per 1M tokens for the Live model (gemini-3.8-live, paid tier).
RATES = {
    ("in", "AUDIO"): _rate("LIVE_USD_PER_M_AUDIO_IN", 3.00),
    ("in", "TEXT"): _rate("LIVE_USD_PER_M_TEXT_IN", 0.75),
    ("in", "IMAGE"): _rate("LIVE_USD_PER_M_IMAGE_IN", 1.00),
    ("in", "VIDEO"): _rate("LIVE_USD_PER_M_IMAGE_IN", 1.00),
    ("out", "AUDIO"): _rate("LIVE_USD_PER_M_AUDIO_OUT", 12.00),
    ("out", "TEXT"): _rate("LIVE_USD_PER_M_TEXT_OUT", 4.50),
}
USD_INR = _rate("USD_INR", 88.0)
TARGET_INR_PER_MIN = _rate("TARGET_INR_PER_MIN", 2.0)  # the Indian market price point for a voice minute


def _modality(m: Any) -> str:
    name = getattr(m, "name", None) or str(m or "TEXT")
    return name.rsplit(".", 1)[-1].upper()


@dataclass
class Meter:
    tokens: dict[str, int] = field(default_factory=dict)  # "in:AUDIO" -> tokens
    turns: int = 0
    thoughts: int = 0

    def add(self, usage: Any) -> None:
        """Add one usage_metadata report (the Live API sends one per model turn)."""
        if usage is None:
            return
        self.turns += 1
        seen_in = 0
        for d in getattr(usage, "prompt_tokens_details", None) or []:
            self._bump("in", _modality(d.modality), d.token_count or 0)
            seen_in += d.token_count or 0
        for d in getattr(usage, "tool_use_prompt_tokens_details", None) or []:
            self._bump("in", _modality(d.modality), d.token_count or 0)
        # Without a breakdown, count the prompt as text (the cheaper rate would understate audio, so say so in the UI).
        if not seen_in and getattr(usage, "prompt_token_count", None):
            self._bump("in", "TEXT", usage.prompt_token_count)
        seen_out = 0
        for d in getattr(usage, "response_tokens_details", None) or []:
            self._bump("out", _modality(d.modality), d.token_count or 0)
            seen_out += d.token_count or 0
        if not seen_out and getattr(usage, "response_token_count", None):
            self._bump("out", "AUDIO", usage.response_token_count)
        th = getattr(usage, "thoughts_token_count", None) or 0
        if th:  # thinking is billed at the output rate
            self.thoughts += th
            self._bump("out", "TEXT", th)

    def _bump(self, way: str, modality: str, n: int) -> None:
        k = f"{way}:{modality}"
        self.tokens[k] = self.tokens.get(k, 0) + int(n)

    def usd(self) -> float:
        total = 0.0
        for k, n in self.tokens.items():
            way, modality = k.split(":")
            total += n / 1e6 * RATES.get((way, modality), RATES[(way, "TEXT")])
        return total

    def summary(self, seconds: float) -> dict[str, Any]:
        inr = self.usd() * USD_INR
        minutes = max(seconds, 1.0) / 60
        return {
            "tokens": dict(sorted(self.tokens.items())),
            "turns": self.turns,
            "usd": round(self.usd(), 5),
            "inr": round(inr, 3),
            "minutes": round(minutes, 2),
            "inr_per_min": round(inr / minutes, 3),
            "target_inr_per_min": TARGET_INR_PER_MIN,
        }
