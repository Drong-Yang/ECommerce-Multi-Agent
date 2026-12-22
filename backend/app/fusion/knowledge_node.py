"""Separate read-only FastMCP service. No task workers, migrations or index mutations."""
import asyncio
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy.engine import make_url

from app.core.config import settings
from .knowledge import KnowledgeService
from .mcp_tools import _Endpoint, _READ_ONLY, _call, mcp_lifespan
from .repository import Repository


class ReadOnlyKnowledge:
    def __init__(self, repo, knowledge):
        self.repo, self.knowledge = repo, knowledge

    async def db(self, name):
        if name != "get_active_snapshot":
            raise ValueError("仅支持读取当前快照")
        row = await asyncio.to_thread(self.repo.get_active_snapshot)
        if row:
            self.restore(row)
        return row

    def restore(self, row):
        manifest = row["payload"]
        if manifest.get("status") != "ready" or manifest.get("knowledge_snapshot_id") != row["id"]:
            raise RuntimeError("数据库快照不可用")
        if row["id"] not in self.knowledge._snapshots:
            self.knowledge.restore_snapshot(manifest)

    async def retrieve(self, query, snapshot_id, product_scope, purpose):
        row = await asyncio.to_thread(self.repo.get, snapshot_id, "system", "knowledge_snapshot")
        self.restore(row)
        result = await self.knowledge.retrieve(query, snapshot_id, product_scope, purpose)
        return {"knowledge_snapshot_id": snapshot_id, "purpose": purpose,
                "retrieval_mode": result["retrieval_mode"], "sources": [
                    {k: ref[k] for k in ("chunk_id", "content_sha256", "score", "retrieval_route")}
                    for ref in result["sources"]]}


class InternalEndpoint(_Endpoint):
    def _server(self):
        server = super()._server()

        @server.tool(name="retrieve_snapshot", annotations=_READ_ONLY, structured_output=True)
        async def retrieve_snapshot(
            query: Annotated[str, Field(min_length=1, max_length=6000)],
            snapshot_id: Annotated[str, Field(pattern=r"^ks_[0-9a-f]{32}$")],
            purpose: Literal["consultation", "topic", "writing", "fact_check"],
            product_scope: list[str] | None = None,
        ) -> dict[str, Any]:
            """内部检索，只返回指定快照的引用标识与摘要。"""
            return await _call(self.app.state.fusion.retrieve, query, snapshot_id, product_scope, purpose)

        return server


@asynccontextmanager
async def lifespan(app):
    url = make_url(settings.database_url)
    if "fusion" not in (url.database or "").lower():
        raise RuntimeError("必须使用独立的 fusion 数据库")
    repo = Repository(settings.database_url.replace("postgresql+asyncpg://", "postgresql+psycopg://"))
    try:
        app.state.fusion = ReadOnlyKnowledge(repo, KnowledgeService())
        async with mcp_lifespan(endpoints):
            yield
    finally:
        repo.close()


app = FastAPI(title="运营知识 MCP", lifespan=lifespan)
endpoints = (_Endpoint(app, "knowledge"), InternalEndpoint(app, "retrieval"))
for endpoint in endpoints:
    app.mount("/mcp/" + endpoint.scope, endpoint)


@app.get("/health")
async def health():
    try:
        active = await app.state.fusion.db("get_active_snapshot")
        if active:
            return {"service": "fusion-knowledge", "status": "healthy", "snapshot": active["id"]}
    except Exception:
        pass
    return JSONResponse({"service": "fusion-knowledge", "status": "unavailable"}, status_code=503)
