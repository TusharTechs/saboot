"""Load the LineOne knowledge base into an Agent Platform Search (Vertex AI Search) data store.

One document per section, id derived from its citation, so every search hit maps back to a citable
section in saboot/knowledge.py. Pay-per-query; no standing cost.

    .venv/bin/python scripts/setup_search.py --project saboot-gemini-2611

Then set KNOWLEDGE_BACKEND=agent_search and SEARCH_DATASTORE=<printed name>.
"""
from __future__ import annotations

import argparse
import base64
import sys
import time
from pathlib import Path

import google.auth
import google.auth.transport.requests
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from saboot import knowledge  # noqa: E402

API = "https://discoveryengine.googleapis.com/v1"


def headers(project: str) -> dict[str, str]:
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(google.auth.transport.requests.Request())
    return {"Authorization": f"Bearer {creds.token}", "x-goog-user-project": project}


def doc_id(cite: str) -> str:
    return cite.lower().replace(" §", "-s").replace(" ", "-")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--store", default="saboot-lineone-kb")
    a = ap.parse_args()
    h = headers(a.project)
    parent = f"projects/{a.project}/locations/global/collections/default_collection"
    store = f"{parent}/dataStores/{a.store}"
    r = httpx.get(f"{API}/{store}", headers=h, timeout=30)
    if r.status_code == 404:
        r = httpx.post(f"{API}/{parent}/dataStores", params={"dataStoreId": a.store}, headers=h, timeout=60, json={
            "displayName": "LineOne Fibre knowledge (Saboot demo)", "industryVertical": "GENERIC",
            "solutionTypes": ["SOLUTION_TYPE_SEARCH"], "contentConfig": "CONTENT_REQUIRED"})
        r.raise_for_status()
        print("creating data store…")
        for _ in range(60):
            if httpx.get(f"{API}/{store}", headers=h, timeout=30).status_code == 200:
                break
            time.sleep(3)
    else:
        r.raise_for_status()
    docs = f"{store}/branches/default_branch/documents"
    for s in knowledge.sections():
        body = {"id": doc_id(s.cite), "structData": {"cite": s.cite, "title": f"{s.doc_title}: {s.heading}"},
                "content": {"mimeType": "text/plain",
                            "rawBytes": base64.b64encode(f"{s.cite} {s.doc_title}: {s.heading}\n\n{s.text}".encode()).decode()}}
        r = httpx.post(f"{API}/{docs}", params={"documentId": doc_id(s.cite)}, headers=h, json=body, timeout=30)
        if r.status_code == 409:  # already there: replace with the current text
            r = httpx.patch(f"{API}/{docs}/{doc_id(s.cite)}", headers=h, json=body, timeout=30)
        if r.status_code >= 400:
            raise SystemExit(f"{s.cite}: {r.status_code} {r.text[:300]}")
    print(f"loaded {len(knowledge.sections())} sections")
    print(f"\nSEARCH_DATASTORE={store}")


if __name__ == "__main__":
    main()
