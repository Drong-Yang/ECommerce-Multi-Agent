"""Opt-in REST facade. Fixed targets, per-request MCP sessions and delegated bearer credentials."""
import os
import time
from uuid import uuid4

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from .mcp_tools import RecordId, _token_claims
from .remote_knowledge import NODE, ToolRejected, mcp_request

app = FastAPI(title="电商运营 HTTP → MCP 网关", version="1.0")
API = "http://127.0.0.1:" + str(int(os.getenv("FUSION_PORT", "8015")))
TOOLS = {
    "knowledge": ("search_knowledge", NODE + "/mcp/knowledge/"),
    "operations": ("create_wiki_draft", API + "/mcp/operations/"),
}


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=1000)
    sku: str | None = Field(default=None, min_length=1, max_length=64)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: RecordId
    evidence_ids: list[RecordId] = Field(min_length=1, max_length=8)


@app.middleware("http")
async def trace(request, call_next):
    start = time.monotonic()
    response = await call_next(request)
    response.headers["X-Trace-ID"] = uuid4().hex
    response.headers["Server-Timing"] = f"mcp;dur={(time.monotonic()-start)*1000:.1f}"
    response.headers["Cache-Control"] = "no-store"
    return response


def credential(request: Request, _=Depends(HTTPBearer(auto_error=False))):
    claims = _token_claims(request.headers)
    if not claims:
        raise HTTPException(401, "请使用 MCP 专用 Bearer 凭证", headers={"WWW-Authenticate": "Bearer"})
    if claims.get("scope") not in TOOLS:
        raise HTTPException(403, "该凭证不能使用此网关")
    return claims["scope"], request.headers["authorization"].split(" ", 1)[1].strip()


async def forward(auth, name=None, payload=None):
    scope, token = auth
    allowed, url = TOOLS[scope]
    if name and name != allowed:
        raise HTTPException(403, "此凭证没有对应工具权限")
    try:
        data = await mcp_request(url, token, name, payload, timeout=35 if name == "create_wiki_draft" else 8)
        if name is None:
            return {"tools": [allowed] if allowed in data else []}
        return data
    except TimeoutError:
        raise HTTPException(504, "MCP 请求超时，请核对任务状态") from None
    except ToolRejected:
        raise HTTPException(422, "工具调用未完成，请核对任务归属、证据及预算") from None
    except RuntimeError:
        raise HTTPException(502, "上游 MCP 暂不可用") from None


@app.get("/api/v1/tools")
async def discover(auth=Depends(credential)):
    return await forward(auth)


@app.post("/api/v1/tools/search_knowledge")
async def search(body: Search, auth=Depends(credential)):
    return await forward(auth, "search_knowledge", body.model_dump(exclude_none=True))


@app.post("/api/v1/tools/create_wiki_draft")
async def draft(body: Draft, auth=Depends(credential)):
    return await forward(auth, "create_wiki_draft", body.model_dump())


@app.get("/health")
async def health():
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            for base in (NODE, API):
                (await client.get(base + "/health")).raise_for_status()
        return {"service": "fusion-bridge", "status": "healthy"}
    except httpx.HTTPError:
        return JSONResponse({"service": "fusion-bridge", "status": "degraded"}, status_code=503)
