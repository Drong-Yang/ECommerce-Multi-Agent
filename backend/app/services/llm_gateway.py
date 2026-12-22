"""DeepSeek-first text gateway shared by the raw HTTP and LangChain adapters."""
import asyncio
import json
import os

import httpx

from app.fusion.usage import meter

BASE = "https://api.deepseek.com"
MODEL = "deepseek-flash"
EFFORT = {
    "operation_plan": "high", "content_plan": "high", "replan": "high",
    "research_product": "low", "research_policy": "low",
    "debate_product": "high", "debate_strategy": "high", "debate_customer": "high", "debate_policy": "high",
    "intent": "off", "support": "off", "gap": "low", "topics": "off", "writer": "off",
    "wiki": "low", "reviewer": "low", "visual_points": "off",
}


def policy(role):
    default = EFFORT[role]
    if role in ("operation_plan", "content_plan", "replan") or role.startswith("debate_"):
        default = os.getenv("DEEPSEEK_SUPERVISOR_EFFORT", default)
    if role == "gap":
        default = os.getenv("DEEPSEEK_REASONING_EFFORT", default)
    effort = os.getenv("FUSION_EFFORT_" + role.upper(), default).strip().lower()
    if effort not in ("low", "high", "max", "off"):
        raise ValueError("不支持的推理强度")
    return effort


def options(effort):
    if effort == "off":
        return {"thinking": {"type": "disabled"}}
    return {"thinking": {"type": "enabled"}, "reasoning_effort": effort}


def api_key():
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not key or os.getenv("MOCK_MODE", "true").lower() != "false":
        raise ValueError("请在真实模式配置 DEEPSEEK_API_KEY")
    if os.getenv("DEEPSEEK_MODEL", MODEL).strip() != MODEL:
        raise ValueError("当前计价配置只支持 deepseek-flash")
    return key


async def complete(role, payload, *, deadline, read_timeout):
    key = api_key()
    effort = payload.get("reasoning_effort", "off")
    async with meter(role, MODEL, effort, payload["messages"], payload["max_tokens"]) as usage:
        async with asyncio.timeout(deadline), httpx.AsyncClient(
                timeout=httpx.Timeout(read_timeout, connect=5), trust_env=False) as client:
            response = await client.post(BASE + "/chat/completions",
                headers={"Authorization": "Bearer " + key}, json={**payload, "model": MODEL})
            response.raise_for_status()
            result = response.json()
            usage.update(result.get("usage") or {})
            choice = result["choices"][0]
            text = choice["message"]["content"]
            if choice["finish_reason"] != "stop" or not isinstance(text, str) or not text.strip():
                raise ValueError("模型未返回完整正文")
            return text


async def support_stream(messages):
    key = api_key()
    effort = policy("support")
    payload = dict(model=MODEL, messages=messages, stream=True, max_tokens=300,
                   stream_options={"include_usage": True}, **options(effort))
    async with meter("support", MODEL, effort, messages, 300) as usage:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=5), trust_env=False) as client:
            async with client.stream("POST", BASE + "/chat/completions", json=payload,
                                     headers={"Authorization": "Bearer " + key}) as resp:
                resp.raise_for_status()
                truncated = False
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    if line[5:].strip() == "[DONE]":
                        if truncated:
                            raise ValueError("客服回复超出输出上限")
                        return
                    item = json.loads(line[5:])
                    if item.get("error"):
                        raise RuntimeError("模型流中断")
                    usage.update(item.get("usage") or {})
                    for choice in item.get("choices", []):
                        truncated |= choice.get("finish_reason") == "length"
                        text = choice.get("delta", {}).get("content")
                        if text:
                            yield {"choices": [{"index": 0, "delta": {"content": text}}]}
                raise RuntimeError("未收到完整流")


def chat_client(callbacks):
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(model=MODEL, api_key=api_key(), base_url=BASE, callbacks=callbacks or None,
                      timeout=90, max_retries=0, stream_usage=True, use_responses_api=False,
                      http_async_client=httpx.AsyncClient(trust_env=False))


def collect(usage, response):
    raw = (getattr(response, "response_metadata", {}) or {}).get("token_usage")
    raw = raw or getattr(response, "usage_metadata", None)
    if raw:
        usage.update(raw)


async def invoke(client, role, messages, max_tokens, *, json_mode=False):
    effort = policy(role)
    args = {"max_tokens": max_tokens, "extra_body": options(effort)}
    if json_mode:
        args["response_format"] = {"type": "json_object"}
    async with meter(role, MODEL, effort, messages, max_tokens) as usage:
        response = await client.bind(**args).ainvoke(messages)
        collect(usage, response)
        if (getattr(response, "response_metadata", {}) or {}).get("finish_reason") == "length":
            raise ValueError("模型输出超出上限")
        return response


async def article_stream(client, messages, max_tokens, version_id):
    effort = policy("writer")
    async with meter("writer", MODEL, effort, messages, max_tokens) as usage:
        llm = client.bind(max_tokens=max_tokens, extra_body=options(effort))
        truncated = False
        async for chunk in llm.astream(messages, config={"metadata": {"article_version_id": version_id}}):
            collect(usage, chunk)
            truncated |= (getattr(chunk, "response_metadata", {}) or {}).get("finish_reason") == "length"
            yield chunk
        if truncated:
            raise ValueError("模型输出超出上限")
