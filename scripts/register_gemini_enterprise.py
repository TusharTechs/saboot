"""Register Saboot's back-office agents (Network Ops, Dispatch) in a Gemini Enterprise app, over A2A.

    .venv/bin/python scripts/register_gemini_enterprise.py [--app saboot-ops] [--dry-run]

Staff then talk to the same ADK agents the voice agent uses, inside Gemini Enterprise. Gemini Enterprise speaks A2A
v0.3; the agents serve v1.0 with the SDK's v0.3 compatibility on the same endpoint, so the cards below are v0.3.

Gemini Enterprise calls a .run.app agent with an ID token for its Discovery Engine service agent, so the private ops
service only needs that one account as an invoker (no public access, no OAuth):

    gcloud run services add-iam-policy-binding saboot-ops --project saboot-gemini-2611 --region us-east4 \\
      --member serviceAccount:service-<PROJECT_NUMBER>@gcp-sa-discoveryengine.iam.gserviceaccount.com \\
      --role roles/run.invoker

Re-running updates the agents in place.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys

import httpx

PROJECT = "saboot-gemini-2611"
NUMBER = "120836375950"
OPS = f"https://saboot-ops-{NUMBER}.us-east4.run.app"
API = "https://discoveryengine.googleapis.com/v1alpha"

AGENTS = {
    "saboot-network-ops": {
        "displayName": "Saboot Network Ops",
        "path": "network-ops",
        "description": "LineOne Fibre's network agent: which buildings and splitters are down, files outage proposals, "
                       "and declares an outage once a named NOC engineer confirms.",
        "skills": [
            ("fleet_health", "Fleet health", "Every building: splitter, lines down, declared outages, proposals waiting.",
             ["Which buildings have two or more lines down right now?"]),
            ("building_detail", "Building detail", "One building's lines and splitter, and what the voice agent reported.",
             ["What's happening at Sri Sai Towers, Kondapur?"]),
            ("file_outage_proposal", "File an outage proposal", "Propose an outage for NOC approval with the evidence.",
             ["File an outage proposal for Sri Sai Towers: 5 of 8 lines down on one splitter."]),
            ("declare_outage", "Declare an outage", "Declare an outage; needs the name of the NOC engineer approving it.",
             ["I'm Priya from the NOC. Declare the Sri Sai Towers outage, fix by 6 PM."]),
        ],
    },
    "saboot-dispatch": {
        "displayName": "Saboot Dispatch",
        "path": "dispatch",
        "description": "LineOne Fibre's dispatch agent: technician visits waiting for approval, the evidence pack behind "
                       "each, a policy check against SOP-02, and the dispatcher's decision, which reaches the caller "
                       "while they are still on the line.",
        "skills": [
            ("list_cases", "Cases waiting", "Cases waiting for a technician decision, with status and area filters.",
             ["What visits are waiting for approval?"]),
            ("evidence_pack", "Evidence pack", "Everything the voice agent found on a call: claims, line, bill, photo, verdict.",
             ["Show me the evidence for the latest case."]),
            ("dispatch_policy_check", "Policy check", "Does the evidence meet SOP-02 for a technician visit?",
             ["Does SOP-02 allow a visit for this case?"]),
            ("decide_visit", "Approve or decline", "Approve or decline a visit; needs the dispatcher's name.",
             ["I'm Ravi. Approve the visit for today 4-6 PM."]),
        ],
    },
}


def card(agent_id: str, a: dict) -> dict:
    return {
        "protocolVersion": "0.3.0",
        "name": a["displayName"],
        "description": a["description"],
        "url": f"{OPS}/{a['path']}",
        "preferredTransport": "JSONRPC",
        "version": "1.0.0",
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "capabilities": {"streaming": False, "pushNotifications": False},
        "skills": [{"id": sid, "name": name, "description": desc, "tags": ["lineone", "saboot"], "examples": ex}
                   for sid, name, desc, ex in a["skills"]],
    }


def token() -> str:
    return subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True, text=True, check=True).stdout.strip()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default="saboot-ops")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    base = f"{API}/projects/{PROJECT}/locations/global/collections/default_collection/engines/{args.app}/assistants/default_assistant/agents"
    head = {"Authorization": f"Bearer {token()}", "x-goog-user-project": PROJECT, "Content-Type": "application/json"}
    existing = {a.get("displayName"): a["name"] for a in httpx.get(base, headers=head, timeout=30).json().get("agents", [])}
    for agent_id, a in AGENTS.items():
        body = {"displayName": a["displayName"], "description": a["description"],
                "a2aAgentDefinition": {"jsonAgentCard": json.dumps(card(agent_id, a))}}
        if args.dry_run:
            print(json.dumps(body, indent=2)[:600])
            continue
        if a["displayName"] in existing:
            r = httpx.patch(f"{API}/{existing[a['displayName']]}", headers=head, json=body, timeout=30)
        else:
            r = httpx.post(base, headers=head, json=body, timeout=30)
        if r.status_code >= 300:
            sys.exit(f"{a['displayName']}: {r.status_code} {r.text[:400]}")
        out = r.json()
        print(f"{a['displayName']}: {out.get('name')} {out.get('state', '')}")


if __name__ == "__main__":
    main()
