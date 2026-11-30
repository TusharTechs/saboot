"""One A2A service for both back-office agents.

  GET  /network-ops/.well-known/agent-card.json   POST /network-ops/   (A2A JSON-RPC)
  GET  /dispatch/.well-known/agent-card.json      POST /dispatch/
  GET  /health   (Cloud Run reserves paths ending in "z", like /healthz)

    .venv-ops/bin/uvicorn ops.server:app --port 8200
Environment: SABOOT_API (the voice service URL), SABOOT_API_TOKEN, OPS_PUBLIC_URL (this service's
public base URL, advertised in the agent cards), GOOGLE_GENAI_USE_VERTEXAI=true, GOOGLE_CLOUD_PROJECT,
GOOGLE_CLOUD_LOCATION, OPS_MODEL.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from google.adk.a2a.utils.agent_to_a2a import to_a2a
from starlette.responses import JSONResponse
from starlette.routing import Route

from ops.agents import MODEL, dispatch, network_ops

os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "true")
_pub = urlparse(os.environ.get("OPS_PUBLIC_URL", "http://localhost:8200"))
_where = {"host": _pub.hostname or "localhost", "port": _pub.port or (443 if _pub.scheme == "https" else 80),
          "protocol": _pub.scheme or "http"}

# Each to_a2a app attaches its routes to whichever app its lifespan is given, so the dispatch
# agent's setup runs inside the network-ops app's lifespan and both are served together.
_dispatch_app = to_a2a(dispatch, rpc_path="dispatch", **_where)


@asynccontextmanager
async def _also_dispatch(app):
    async with _dispatch_app.router.lifespan_context(app):
        yield


app = to_a2a(network_ops, rpc_path="network-ops", lifespan=_also_dispatch, **_where)


async def healthz(_):
    return JSONResponse({"ok": True, "agents": ["network-ops", "dispatch"], "model": MODEL})


app.router.routes.append(Route("/health", healthz))
