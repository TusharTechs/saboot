"""LineOne organizational knowledge: router manuals, SOPs, safety and tariff.

The agent grounds answers in these documents and every passage it uses is cited
in the evidence ledger ("SOP-02 §1"). Two retrieval backends share one interface:

  local       BM25 over the sections in knowledge/*.md (default; tests, offline dev)
  rag_engine  Gemini Enterprise Agent Platform RAG Engine (Vertex AI) corpus built by
              scripts/build_corpus.py; set KNOWLEDGE_BACKEND=rag_engine and RAG_CORPUS.

Each section is one retrievable unit, so a hit always maps back to a citable section.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

DOCS = Path(__file__).resolve().parent.parent / "knowledge"
_SECTION = re.compile(r"^## (§\d+) (.+)$", re.M)
_WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)?")
# Words callers and the agent use that the manuals spell differently.
_SYNONYMS = {
    "red": ["los"], "lal": ["red", "los"], "laal": ["red", "los"], "batti": ["light"],
    "paid": ["payment"], "pay": ["payment"], "bill": ["payment", "account"], "band": ["down", "off"],
    "technician": ["visit", "dispatch"], "engineer": ["visit", "dispatch"], "cable": ["patch", "cord"],
    "wire": ["patch", "cord"], "slow": ["speed"], "wifi": ["wi-fi", "wlan"], "angry": ["sentiment", "hand"],
    "person": ["hand", "off"], "manager": ["hand", "off"], "outage": ["outage"], "refund": ["credit"],
    "compensation": ["credit", "outage"], "compensate": ["credit"], "downtime": ["outage"], "cut": ["outage"],
    "discount": ["credit"], "money": ["credit", "payment"], "upi": ["payment"], "settle": ["payment", "processing"],
    "reflect": ["processing"], "pending": ["processing", "payment"], "restore": ["reactivation"], "cancel": ["undo"],
}
_STOP = set("a an and are as at be by for from if in into is it its not of on or the then this to was when with you your do does".split())


@dataclass(frozen=True)
class Section:
    doc_id: str
    doc_title: str
    section: str
    heading: str
    text: str

    @property
    def cite(self) -> str:
        return f"{self.doc_id} {self.section}"


def _front_matter(raw: str) -> tuple[dict[str, str], str]:
    meta: dict[str, str] = {}
    if raw.startswith("---"):
        head, _, body = raw[3:].partition("\n---")
        for line in head.strip().splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
        return meta, body
    return meta, raw


@lru_cache(maxsize=1)
def sections() -> tuple[Section, ...]:
    out: list[Section] = []
    for path in sorted(DOCS.glob("*.md")):
        meta, body = _front_matter(path.read_text(encoding="utf-8"))
        doc_id, title = meta.get("id", path.stem), meta.get("title", path.stem)
        marks = list(_SECTION.finditer(body))
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
            text = body[m.end():end].strip()
            out.append(Section(doc_id, title, m.group(1), m.group(2).strip(), text))
    return tuple(out)


def _tokens(text: str) -> list[str]:
    words = [w for w in _WORD.findall(text.lower()) if w not in _STOP]
    extra = [s for w in words for s in _SYNONYMS.get(w, [])]
    return words + extra


@lru_cache(maxsize=1)
def _index() -> tuple[list[list[str]], dict[str, int], float]:
    docs = [_tokens(f"{s.doc_id} {s.doc_title} {s.heading} {s.heading} {s.text}") for s in sections()]
    df: dict[str, int] = {}
    for d in docs:
        for w in set(d):
            df[w] = df.get(w, 0) + 1
    avg = sum(len(d) for d in docs) / max(len(docs), 1)
    return docs, df, avg


def _bm25(query: str, k: int) -> list[tuple[Section, float]]:
    docs, df, avg = _index()
    n, q = len(docs), set(_tokens(query))
    scored: list[tuple[Section, float]] = []
    for sec, d in zip(sections(), docs):
        tf: dict[str, int] = {}
        for w in d:
            tf[w] = tf.get(w, 0) + 1
        s = 0.0
        for w in q:
            if w not in tf:
                continue
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            s += idf * tf[w] * 2.2 / (tf[w] + 1.2 * (0.25 + 0.75 * len(d) / avg))
        if s > 0:
            scored.append((sec, s))
    scored.sort(key=lambda x: -x[1])
    return scored[:k]


def _rag_engine(query: str, k: int) -> list[tuple[Section, float]]:
    """Retrieve from the Agent Platform RAG Engine corpus (one file per section, named by citation)."""
    import google.auth
    import google.auth.transport.requests
    import httpx

    corpus = os.environ["RAG_CORPUS"]  # projects/…/locations/…/ragCorpora/…
    project, location = corpus.split("/")[1], corpus.split("/")[3]
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(google.auth.transport.requests.Request())
    r = httpx.post(
        f"https://{location}-aiplatform.googleapis.com/v1/projects/{project}/locations/{location}:retrieveContexts",
        headers={"Authorization": f"Bearer {creds.token}"},
        json={"vertex_rag_store": {"rag_resources": [{"rag_corpus": corpus}]},
              "query": {"text": query, "rag_retrieval_config": {"top_k": k}}},
        timeout=8,
    )
    r.raise_for_status()
    by_cite = {s.cite: s for s in sections()}
    out: list[tuple[Section, float]] = []
    for ctx in r.json().get("contexts", {}).get("contexts", []):
        name = ctx.get("sourceDisplayName") or ctx.get("sourceUri", "")
        cite = name.rsplit("/", 1)[-1].removesuffix(".md").replace("_", " ")
        sec = by_cite.get(cite)
        if sec:
            out.append((sec, float(ctx.get("score", 0.0))))
    return out


_creds: Any = None
SEARCH_TIMEOUT_S = float(os.environ.get("SEARCH_TIMEOUT_S", "2.0"))  # measured ~1.1 s; a voice turn can't wait longer, local answers instantly


def _token() -> str:
    global _creds
    import google.auth
    import google.auth.transport.requests

    if _creds is None:
        _creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not _creds.valid:
        _creds.refresh(google.auth.transport.requests.Request())
    return _creds.token


def _agent_search(query: str, k: int) -> list[tuple[Section, float]]:
    """Agent Platform Search (Vertex AI Search) data store built by scripts/setup_search.py: one document per
    section with its citation in structData, so a hit maps straight back to the section text."""
    import httpx

    store = os.environ["SEARCH_DATASTORE"]  # projects/…/locations/global/collections/default_collection/dataStores/…
    r = httpx.post(f"https://discoveryengine.googleapis.com/v1/{store}/servingConfigs/default_search:search",
                   headers={"Authorization": f"Bearer {_token()}", "x-goog-user-project": store.split("/")[1]},
                   json={"query": query, "pageSize": k}, timeout=SEARCH_TIMEOUT_S)
    r.raise_for_status()
    by_cite = {s.cite: s for s in sections()}
    out: list[tuple[Section, float]] = []
    for i, res in enumerate(r.json().get("results", [])):
        cite = ((res.get("document") or {}).get("structData") or {}).get("cite")
        if cite in by_cite:
            out.append((by_cite[cite], round(1.0 - i * 0.1, 2)))  # rank order; the API returns no score here
    return out


def backend() -> str:
    want = os.environ.get("KNOWLEDGE_BACKEND", "local")
    if want == "agent_search" and os.environ.get("SEARCH_DATASTORE"):
        return "agent_search"
    if want == "rag_engine" and os.environ.get("RAG_CORPUS"):
        return "rag_engine"
    return "local"


def search(query: str, k: int = 3) -> dict[str, Any]:
    """Top passages for a query, each with a citation the agent must quote back."""
    used = backend()
    try:
        hits = {"agent_search": _agent_search, "rag_engine": _rag_engine}.get(used, _bm25)(query, k)
        if not hits and used != "local":  # e.g. index still building: don't leave the caller without an answer
            hits, used = _bm25(query, k), f"local ({used} had no hits)"
    except Exception as e:  # the call must go on: fall back to the local index
        hits, used = _bm25(query, k), f"local ({used} failed: {type(e).__name__})"
    return {
        "backend": used,
        "passages": [
            {"cite": s.cite, "title": f"{s.doc_title} — {s.heading}", "text": s.text[:900], "score": round(score, 3)}
            for s, score in hits
        ],
        "instruction": "Answer only from these passages and the systems; say the citation (e.g. 'SOP-02 §1') is the source. If none applies, say you will check with a specialist.",
    }


def get(cite: str) -> Section | None:
    return {s.cite: s for s in sections()}.get(cite)
