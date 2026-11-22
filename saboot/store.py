"""Storage for the mock ISP systems and cases.

Firestore in the cloud; an in-memory store for tests and offline development
(SABOOT_STORE=memory). Both expose the same tiny document API.
"""
from __future__ import annotations

import copy
import os
import threading
from typing import Any


class MemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, dict[str, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def get(self, col: str, doc: str) -> dict[str, Any] | None:
        with self._lock:
            v = self._data.get(col, {}).get(doc)
            return copy.deepcopy(v) if v is not None else None

    def set(self, col: str, doc: str, value: dict[str, Any]) -> None:
        with self._lock:
            self._data.setdefault(col, {})[doc] = copy.deepcopy(value)

    def update(self, col: str, doc: str, fields: dict[str, Any]) -> None:
        with self._lock:
            cur = self._data.setdefault(col, {}).setdefault(doc, {})
            cur.update(copy.deepcopy(fields))

    def list(self, col: str) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(copy.deepcopy(v), id=k) for k, v in self._data.get(col, {}).items()]


class FirestoreStore:
    def __init__(self) -> None:
        from google.cloud import firestore

        self._db = firestore.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT"))

    def get(self, col: str, doc: str) -> dict[str, Any] | None:
        snap = self._db.collection(col).document(doc).get()
        return snap.to_dict() if snap.exists else None

    def set(self, col: str, doc: str, value: dict[str, Any]) -> None:
        self._db.collection(col).document(doc).set(value)

    def update(self, col: str, doc: str, fields: dict[str, Any]) -> None:
        self._db.collection(col).document(doc).set(fields, merge=True)

    def list(self, col: str) -> list[dict[str, Any]]:
        return [dict(d.to_dict(), id=d.id) for d in self._db.collection(col).stream()]


_store: MemoryStore | FirestoreStore | None = None


def store() -> MemoryStore | FirestoreStore:
    global _store
    if _store is None:
        _store = MemoryStore() if os.environ.get("SABOOT_STORE", "firestore") == "memory" else FirestoreStore()
    return _store


def use_memory_store() -> MemoryStore:
    """For tests: switch to a fresh in-memory store."""
    global _store
    _store = MemoryStore()
    return _store
