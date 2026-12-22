"""Loopback MCP client. Clients never select an upstream URL or a service credential."""
import asyncio
from datetime import timedelta

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.core.security import create_access_token
from .privacy import sanitize

NODE = "http://127.0.0.1:9115"


class ToolRejected(Exception):
    pass


async def mcp_request(url, token, tool=None, arguments=None, *, timeout=8):
    try:
        async with asyncio.timeout(timeout), httpx.AsyncClient(
            headers={"Authorization": "Bearer " + token}, timeout=timeout, trust_env=False,
            follow_redirects=False,
        ) as http:
            async with streamable_http_client(url, http_client=http) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    if tool is None:
                        return [t.name for t in (await session.list_tools()).tools]
                    result = await session.call_tool(tool, arguments=arguments or {})
    except TimeoutError:
        raise
    except Exception:
        raise RuntimeError("MCP 服务不可用，请检查本机进程") from None
    if result.isError:
        raise ToolRejected("MCP 工具未完成，请核对参数、资源归属和服务状态")
    if not isinstance(result.structuredContent, dict):
        raise RuntimeError("MCP 返回格式无效")
    return result.structuredContent


async def retrieve(knowledge, snapshot, query, product_scope, purpose):
    sid = snapshot["knowledge_snapshot_id"]
    token = create_access_token({"sub": "fusion-backend", "aud": "commerce-ops-mcp",
                                 "token_use": "mcp", "scope": "retrieval"},
                                expires_delta=timedelta(seconds=30))
    params = {"query": sanitize(query), "snapshot_id": sid, "purpose": purpose,
              "product_scope": list(product_scope) if product_scope is not None else None}
    try:
        result = await mcp_request(NODE + "/mcp/retrieval/", token, "retrieve_snapshot", params)
        if result["knowledge_snapshot_id"] != sid or result["purpose"] != purpose:
            raise ValueError("快照不符")
        # Rehydrate from the local verified manifest. Do not trust remote context or headings.
        index = {c["id"]: c for c in snapshot["corpus"]["chunks"]}
        allowed = None if product_scope is None else {s.upper() for s in product_scope}
        refs = []
        for hit in result["sources"]:
            chunk = index[hit["chunk_id"]]
            if allowed is not None and chunk.get("sku") and chunk["sku"].upper() not in allowed:
                raise ValueError("超出商品范围")
            ref = knowledge._source(chunk, sid, hit["retrieval_route"], hit.get("score"))
            if hit["content_sha256"] != ref["content_sha256"]:
                raise ValueError("证据版本不符")
            refs.append(ref)
        context = "\n\n".join("[来源：" + s["source"] + "；章节：" + s["heading"] + "]\n"
                              + s["content"] for s in refs)
        return {"query": query, "version": snapshot["corpus"]["version"], "sources": refs,
                "context": context, "retrieved_context": context, "knowledge_snapshot_id": sid,
                "purpose": purpose, "knowledge_mode": snapshot["retrieval_profile"]["mode"],
                "retrieval_mode": result["retrieval_mode"], "transport": "mcp"}
    except (KeyError, TypeError, ValueError, ToolRejected) as exc:
        raise RuntimeError("知识 MCP 未返回可验证的证据") from exc
