"""Tests are hermetic: never reach Memory Bank, Agent Platform Search, RAG Engine or the A2A agents,
even when the shell has the cloud settings from .env exported."""
import pytest

CLOUD_VARS = ("MEMORY_ENGINE", "SEARCH_DATASTORE", "KNOWLEDGE_BACKEND", "RAG_CORPUS",
              "OPS_NETWORK_A2A_URL", "OPS_DISPATCH_A2A_URL")


@pytest.fixture(autouse=True)
def _no_cloud(monkeypatch):
    for v in CLOUD_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("SABOOT_WARM_INSIGHTS", "0")  # app startup in bridge tests must not call Gemini
    from saboot.store import use_memory_store
    use_memory_store()  # never Firestore from a test
    from saboot import call
    monkeypatch.setattr(call, "READBACK_MIN_HEARD_S", 0.0)  # tests don't wait for audio to play
