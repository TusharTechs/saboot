"""Build the LineOne knowledge corpus for Agent Platform RAG Engine (Vertex AI).

One file per section, named by its citation ("SOP-02 §1.md"), so every retrieved
chunk maps back to a citable section in saboot/knowledge.py.

    .venv/bin/python scripts/build_corpus.py                 # dry run: write dist/kb/*.md only
    .venv/bin/python scripts/build_corpus.py --create \
        --project <id> --location us-central1 --bucket <gcs-bucket>   # creates a corpus and imports

--create makes billable Google Cloud resources (a RAG corpus, its vector store and
GCS objects). Afterwards set KNOWLEDGE_BACKEND=rag_engine and RAG_CORPUS=<name>.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from saboot import knowledge  # noqa: E402

OUT = ROOT / "dist" / "kb"


def export() -> list[Path]:
    OUT.mkdir(parents=True, exist_ok=True)
    paths = []
    for s in knowledge.sections():
        p = OUT / f"{s.cite.replace(' ', '_')}.md"
        p.write_text(f"# {s.cite} — {s.doc_title}: {s.heading}\n\n{s.text}\n", encoding="utf-8")
        paths.append(p)
    return paths


def _token() -> str:
    return subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()


def create(project: str, location: str, bucket: str) -> str:
    import httpx

    subprocess.check_call(["gcloud", "storage", "cp", "-r", str(OUT), f"gs://{bucket}/saboot-kb/", "--project", project])
    base = f"https://{location}-aiplatform.googleapis.com/v1/projects/{project}/locations/{location}"
    h = {"Authorization": f"Bearer {_token()}"}
    op = httpx.post(f"{base}/ragCorpora", headers=h, json={"display_name": "saboot-lineone-kb",
                                                          "description": "LineOne Fibre manuals, SOPs, safety and plans (fictional demo data)"}, timeout=30).json()
    name = None
    for _ in range(60):  # create is a long-running operation
        st = httpx.get(f"https://{location}-aiplatform.googleapis.com/v1/{op['name']}", headers=h, timeout=30).json()
        if st.get("done"):
            name = st["response"]["name"]
            break
        time.sleep(5)
    if not name:
        raise SystemExit(f"corpus creation did not finish: {json.dumps(op)[:300]}")
    imp = httpx.post(f"https://{location}-aiplatform.googleapis.com/v1/{name}/ragFiles:import", headers=h, json={
        "import_rag_files_config": {
            "gcs_source": {"uris": [f"gs://{bucket}/saboot-kb/kb/"]},
            "rag_file_chunking_config": {"chunk_size": 512, "chunk_overlap": 0},  # sections are short: one chunk each
        }}, timeout=30).json()
    print("import operation:", imp.get("name"))
    return name


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--create", action="store_true")
    ap.add_argument("--project")
    ap.add_argument("--location", default="us-central1")
    ap.add_argument("--bucket")
    args = ap.parse_args()
    files = export()
    print(f"wrote {len(files)} section files to {OUT}")
    if args.create:
        if not (args.project and args.bucket):
            raise SystemExit("--create needs --project and --bucket")
        corpus = create(args.project, args.location, args.bucket)
        print(f"\nRAG corpus: {corpus}\nSet KNOWLEDGE_BACKEND=rag_engine RAG_CORPUS={corpus}")
