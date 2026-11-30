"""Create Saboot's Memory Bank (a standalone Agent Platform instance, no deployed code) and seed demo facts.

    .venv/bin/python scripts/setup_memory.py --project saboot-gemini-2611 [--location us-central1]

Prints MEMORY_ENGINE=… to put in .env / the Cloud Run service. Re-running with --engine <name> only re-seeds.
"""
from __future__ import annotations

import argparse
import time

import google.auth
import google.auth.transport.requests
import httpx

SEED = {
    "HY62039915": ["Rajesh prefers Hinglish and works from home; keep calls short.",
                   "His router is on a shelf in the hall; the green patch cord there was loose on his last call."],
    "HY39100581": ["Sravani prefers Hinglish and usually calls in the evening after work."],
    "KL77813390": ["Lakshmi prefers Tamil; switch to Tamil as soon as she speaks."],
    "TS44661234": ["Irfan works night shifts; technician visits suit him best after 4 PM."],
}


def token() -> str:
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(google.auth.transport.requests.Request())
    return creds.token


def wait(op_name: str, host: str) -> dict:
    for _ in range(90):
        op = httpx.get(f"https://{host}/v1beta1/{op_name}", headers={"Authorization": f"Bearer {token()}"}, timeout=30).json()
        if op.get("done"):
            if "error" in op:
                raise SystemExit(f"operation failed: {op['error']}")
            return op.get("response", {})
        time.sleep(2)
    raise SystemExit(f"timed out waiting for {op_name}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--location", default="us-central1")
    ap.add_argument("--engine", help="existing reasoningEngines resource name: only seed it")
    a = ap.parse_args()
    host = f"{a.location}-aiplatform.googleapis.com"
    engine = a.engine
    if not engine:
        r = httpx.post(f"https://{host}/v1beta1/projects/{a.project}/locations/{a.location}/reasoningEngines",
                       headers={"Authorization": f"Bearer {token()}"}, timeout=30,
                       json={"displayName": "saboot-memory-bank",
                             "description": "Saboot: what LineOne callers told us about themselves (demo data only)"})
        r.raise_for_status()
        engine = wait(r.json()["name"], host)["name"]
        print("created", engine)
    for cust, facts in SEED.items():
        r = httpx.post(f"https://{host}/v1beta1/{engine}/memories:generate", headers={"Authorization": f"Bearer {token()}"}, timeout=60,
                       json={"scope": {"customer_id": cust}, "directMemoriesSource": {"directMemories": [{"fact": f} for f in facts]}})
        r.raise_for_status()
        wait(r.json()["name"], host)
        print("seeded", cust)
    print(f"\nMEMORY_ENGINE={engine}")


if __name__ == "__main__":
    main()
