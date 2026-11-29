"""OpenAI 兼容 ``/chat/completions`` 流式客户端。

只依赖已有的 ``httpx``，不引入 openai/anthropic SDK —— 少一个依赖，Nuitka 打包
和离线部署都省事。任何兼容端点（火山方舟、DeepSeek、Kimi、GLM、Qwen、本地
Ollama/vLLM）改 ``base_url`` + ``model`` 就能用。

流式解析要点：``tool_calls`` 的分片是按 ``index`` 陆续到达的，``id``/``name`` 通常
在首片，``arguments`` 是一串 JSON 片段，必须按 index 聚合，收尾时再一次性 ``json.loads``。
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx
from loguru import logger

from util.ai.errors import AiError, AiNotConfigured
from util.ai.settings import AiConfig, ai_config


def _endpoint(base_url: str) -> str:
    if base_url.endswith("/chat/completions"):
        return base_url
    return base_url + "/chat/completions"


def _headers(api_key: str) -> dict[str, str]:
    if not api_key:
        return {"content-type": "application/json"}
    return {"content-type": "application/json", "Authorization": f"Bearer {api_key}"}


async def stream_chat(
    messages: list[dict],
    tools: list[dict],
    *,
    config: AiConfig | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """产出 ``delta`` / ``tool_calls`` / ``usage`` / ``finish`` 事件。"""
    config = config or ai_config()
    if not config.api_key:
        raise AiNotConfigured(
            "还没有配置模型 API Key：设置 → AI 助手 → api_key（或 config.toml 的 [ai] api_key）"
        )
    if not config.model:
        raise AiNotConfigured("还没有配置模型名：设置 → AI 助手 → model")

    payload: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
        payload["parallel_tool_calls"] = True

    timeout = httpx.Timeout(config.timeout_s, connect=15.0, read=max(30.0, config.timeout_s))
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await _open(client, payload, config)
        try:
            async for event in _consume(resp):
                yield event
        finally:
            await resp.aclose()


async def _open(client: httpx.AsyncClient, payload: dict, config: AiConfig) -> httpx.Response:
    """建立流式响应；个别端点不认识 ``stream_options`` 时自动去掉重试一次。"""
    url = _endpoint(config.base_url)
    headers = _headers(config.api_key)
    resp = await client.send(
        client.build_request("POST", url, json=payload, headers=headers), stream=True
    )
    if resp.status_code >= 400:
        detail = (await resp.aread()).decode("utf-8", "replace")[:600]
        await resp.aclose()
        if "stream_options" in detail and payload.get("stream_options"):
            logger.info("模型端点不支持 stream_options，去掉后重试")
            payload.pop("stream_options")
            resp = await client.send(
                client.build_request("POST", url, json=payload, headers=headers), stream=True
            )
            if resp.status_code < 400:
                return resp
            detail = (await resp.aread()).decode("utf-8", "replace")[:600]
            await resp.aclose()
        raise AiError(f"模型接口返回 {resp.status_code}: {detail}")
    return resp


async def _consume(resp: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    text_parts: list[str] = []
    calls: dict[int, dict[str, Any]] = {}
    usage: dict[str, Any] = {}
    finish_reason = ""

    async for line in resp.aiter_lines():
        if not line:
            continue
        if not line.startswith("data:"):
            continue
        chunk = line[5:].strip()
        if chunk in ("", "[DONE]"):
            if chunk == "[DONE]":
                break
            continue
        try:
            obj = json.loads(chunk)
        except json.JSONDecodeError:
            continue

        if obj.get("usage"):
            usage = _usage_dict(obj["usage"])

        for choice in obj.get("choices") or []:
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]
            delta = choice.get("delta") or {}
            content = delta.get("content")
            if isinstance(content, str) and content:
                text_parts.append(content)
                yield {"type": "delta", "text": content}
            # DeepSeek-R1 / 豆包深度思考这类端点会单独流式返回思考内容，
            # 拿到的话正好可以在前端展示"模型过程"
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                yield {"type": "reasoning", "text": reasoning}
            for tc in delta.get("tool_calls") or []:
                slot = calls.setdefault(
                    int(tc.get("index") or 0), {"id": "", "name": "", "args": ""}
                )
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["args"] += fn["arguments"]

        # 有些端点把完整 tool_calls 直接放在 message 里（非增量）
        for choice in obj.get("choices") or []:
            msg = choice.get("message") or {}
            for i, tc in enumerate(msg.get("tool_calls") or []):
                fn = tc.get("function") or {}
                slot = calls.setdefault(
                    int(tc.get("index", i)), {"id": "", "name": "", "args": ""}
                )
                slot["id"] = tc.get("id") or slot["id"]
                slot["name"] = slot["name"] or (fn.get("name") or "")
                if fn.get("arguments") and not slot["args"]:
                    slot["args"] = fn["arguments"]

    parsed = []
    for index in sorted(calls):
        slot = calls[index]
        args = _loads_args(slot["args"])
        if not slot["name"]:
            continue
        parsed.append(
            {
                "id": slot["id"] or f"call_{index}",
                "name": slot["name"],
                "args": args,
            }
        )

    if parsed:
        yield {"type": "tool_calls", "calls": parsed}
    if usage:
        yield {"type": "usage", "usage": usage}
    yield {"type": "finish", "reason": finish_reason or ("tool_calls" if parsed else "stop")}


def _loads_args(raw: str) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {"value": value}
    except json.JSONDecodeError:
        logger.warning(f"工具参数不是合法 JSON，按空参数处理: {raw[:200]}")
        return {"_bad_arguments": raw[:400]}


def _usage_dict(usage: dict) -> dict[str, int]:
    """各家字段名不统一，统一成 prompt/completion/total/cached。"""
    prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    total = int(usage.get("total_tokens") or (prompt + completion))
    cached = 0
    details = usage.get("prompt_tokens_details") or {}
    if isinstance(details, dict):
        cached = int(details.get("cached_tokens") or 0)
    cache_read = usage.get("cache_read_input_tokens")
    if not cached and cache_read:
        cached = int(cache_read)
    out = {"prompt": prompt, "completion": completion, "total": total}
    if cached:
        out["cached"] = cached
    return out
