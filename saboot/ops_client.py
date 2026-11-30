"""Talking to Saboot's back-office agents over A2A.

The voice agent handles one caller. The Network Ops and Dispatch agents (ADK, in ops/) see the
whole fleet and the whole queue. Saboot reaches them with the A2A protocol:

  OPS_NETWORK_A2A_URL   e.g. http://localhost:8200/network-ops  (or the Cloud Run URL)
  OPS_DISPATCH_A2A_URL  e.g. http://localhost:8200/dispatch

If an agent isn't configured or doesn't answer in time, the call still goes on: the
suspected fault is filed straight into the NOC queue and the ledger says so.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from . import isp

log = logging.getLogger("saboot.ops")
TIMEOUT_S = float(os.environ.get("OPS_A2A_TIMEOUT_S", "20"))  # Gemini 4 Hydrogen answers in ~7 s; past this, file directly


def _auth_headers(agent_url: str) -> dict[str, str]:
    """On Cloud Run the ops service is private: call it with a Google ID token for its URL (the voice service's
    account holds run.invoker on it). Plain http (local dev) needs nothing."""
    from urllib.parse import urlparse

    u = urlparse(agent_url)
    if u.scheme != "https" or os.environ.get("OPS_A2A_AUTH", "id_token") == "none":
        return {}
    try:
        import google.auth.transport.requests
        from google.oauth2 import id_token

        return {"Authorization": "Bearer " + id_token.fetch_id_token(google.auth.transport.requests.Request(), f"{u.scheme}://{u.netloc}")}
    except Exception as e:  # e.g. user credentials locally: try without, the service will say if it needs one
        log.warning("no ID token for %s: %r", u.netloc, e)
        return {}


async def ask(agent_url: str, text: str, timeout_s: float = TIMEOUT_S) -> str:
    """Send one message to an A2A agent and return its final text answer."""
    from a2a.client import ClientConfig, create_client
    from a2a.helpers import get_stream_response_text, new_text_message
    from a2a.types import Role, SendMessageRequest

    async def run() -> str:
        import httpx

        # the agent may run several tools and a model turn: the SDK's default HTTP timeout is too short
        headers = await asyncio.to_thread(_auth_headers, agent_url)
        client = await create_client(agent_url, client_config=ClientConfig(
            streaming=False, httpx_client=httpx.AsyncClient(timeout=timeout_s, headers=headers)))
        texts: list[str] = []
        async for resp in client.send_message(SendMessageRequest(message=new_text_message(text, role=Role.ROLE_USER))):
            t = get_stream_response_text(resp).strip()
            if t:
                texts.append(t)
        return texts[-1] if texts else ""

    return await asyncio.wait_for(run(), timeout_s)


async def report_suspected_fault(building_id: str, summary: str, case_id: str) -> dict[str, Any]:
    url = os.environ.get("OPS_NETWORK_A2A_URL")
    if url:
        msg = (f"Report from the Saboot voice agent, case {case_id}: suspected building fault at building_id={building_id}. "
               f"{summary} Check that building's lines and, if it is a splitter-level fault, file an outage proposal for the NOC "
               f"to approve. Reply in one or two sentences with what you found and what you filed.")
        try:
            reply = await ask(url, msg)
            return {"status": "sent to the Network Ops agent", "agent": "network-ops", "reply": reply[:500]}
        except Exception as e:  # don't lose the report if the agent is down
            log.warning("network ops agent unreachable (%r); filing the proposal directly", e)
    prop = isp.propose_outage(building_id, summary, source=f"voice agent, case {case_id}")
    return {"status": "filed for NOC approval", "agent": None, "proposal": prop}
