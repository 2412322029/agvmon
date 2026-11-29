"""AI 助手的 HTTP 接口。

    POST /api/ai/chat        对话（SSE 流式：delta / tool_call / tool_result / confirm_required）
    POST /api/ai/confirm     用户对危险接口的批准或拒绝（继续被挂起的那一轮）
    POST /api/ai/reset       清空一个会话
    POST /api/ai/test        连通性自检（设置页"测试"按钮）
    GET  /api/ai/config      读取 [ai] 配置（api_key 永不回传，只回 api_key_set）
    POST /api/ai/config      保存 [ai] 配置（仅本机）
    GET  /api/ai/capabilities 接口目录概览 / 关键词检索

鉴权沿用 用户脚本 的做法：默认只允许本机，远程要 ``allow_remote = true`` 且带
``X-API-Key``。带 X-Forwarded-For 的请求一律按远程处理。

注意一个隐含权限：进程内调用（ASGITransport）在自家接口看来就是本机请求，
``_is_localhost`` 这类闸门是直接放行的。所以"AI 能做什么"完全由于
``util/ai/invoke.py`` 的三档闸门决定，那一层必须收紧。
"""

from __future__ import annotations

import ipaddress
import json
import secrets
import time
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import StreamingResponse
from loguru import logger
from pydantic import BaseModel, Field

from util.ai import catalog as cat
from util.ai import loop as agent
from util.ai import upstream
from util.ai.errors import AiError
from util.ai.settings import DEFAULTS, ai_config

ai_router = APIRouter(prefix="/ai", tags=["AI 助手"])

_LOCAL_NAMES = {"127.0.0.1", "::1", "localhost", "testclient"}

# 允许从设置页写入的键（白名单，避免把任意配置段写花）
_WRITABLE = {
    "enabled", "base_url", "model", "api_key", "temperature", "timeout_s",
    "max_tool_rounds", "max_api_calls", "max_search_calls", "legacy_apis",
    "result_budget_bytes", "list_row_limit", "str_limit",
    "max_context_chars", "allow_write", "require_confirm", "allow_remote",
    "api_key_remote", "deny_apis", "allow_extra_apis", "system_hint",
    "upstream_probe", "probe_timeout_s",
}
_BOOL = {"enabled", "allow_write", "require_confirm", "allow_remote", "legacy_apis", "upstream_probe"}
_INT = {"timeout_s", "max_tool_rounds", "max_api_calls", "max_search_calls",
        "result_budget_bytes", "list_row_limit", "str_limit", "max_context_chars"}
_FLOAT = {"temperature", "probe_timeout_s"}


class ChatBody(BaseModel):
    message: str = Field(..., description="用户这句话")
    session_id: str | None = Field(None, description="会话 id，空则新建")
    history: list[dict] | None = Field(None, description="刷新页面后带回的历史（仅纯文本 user/assistant）")


class ConfirmBody(BaseModel):
    session_id: str = Field(..., description="chat 返回的会话 id")
    confirm_id: str = Field(..., description="confirm_required 事件里的 id")
    approve: bool = Field(True, description="true=执行，false=取消")


class ConfigBody(BaseModel):
    values: dict[str, Any] = Field(..., description="要写入的 [ai] 配置项")


# ────────────────────────────── 访问闸门 ──────────────────────────────


def _is_loopback(host: str) -> bool:
    if host in _LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def evaluate_access(host: str, headers, config) -> tuple[bool, str, int]:
    """纯函数版访问判定，便于单测。返回 ``(allowed, reason, status_code)``。"""
    if not config.enabled:
        return False, "AI 助手已禁用（config.toml [ai] enabled = false 或 设置 → AI 助手）", 403

    forwarded = bool(headers.get("x-forwarded-for") or headers.get("x-real-ip") or headers.get("forwarded"))
    if _is_loopback(host) and not forwarded:
        return True, "本机调用", 200

    if not config.allow_remote:
        return (
            False,
            f"AI 助手接口默认只允许本机调用（来源 {host or '未知'}）。"
            "若从别的电脑打开本页面，请在 config.toml [ai] 里设 allow_remote = true "
            "并配置 api_key_remote。",
            403,
        )
    key = config.api_key_remote
    if not key:
        return False, "已开启 allow_remote 但未配置 api_key_remote，为安全起见拒绝远程调用。", 403
    provided = headers.get("x-api-key") or ""
    if not provided or not secrets.compare_digest(provided, key):
        return False, "API Key 缺失或不正确（请求头 X-API-Key）", 401
    return True, "远程调用（API Key 校验通过）", 200


def require_access(request: Request):
    config = ai_config()
    host = request.client.host if request.client else ""
    allowed, reason, status = evaluate_access(host, request.headers, config)
    if not allowed:
        logger.warning(f"AI 接口拒绝访问: {reason}")
        raise HTTPException(status_code=status, detail=reason)
    return config


# ────────────────────────────── SSE ──────────────────────────────


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _stream(events) -> StreamingResponse:
    async def gen():
        try:
            async for ev in events:
                yield _sse(ev)
        except Exception as e:  # noqa: BLE001 流里抛异常会让前端只看到断流，必须转成事件
            logger.exception("AI 流式响应异常")
            yield _sse({"type": "error", "message": f"服务端异常: {e}"})
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@ai_router.post("/chat")
async def api_chat(request: Request, body: ChatBody):
    """对话主入口，SSE 流式返回。"""
    config = require_access(request)
    session = agent.get_session(body.session_id)
    return _stream(agent.run_turn(session, body.message, config=config, history=body.history))


@ai_router.post("/confirm")
async def api_confirm(request: Request, body: ConfirmBody):
    """危险接口的确认回传，继续输出。"""
    config = require_access(request)
    session = agent.find_session(body.session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="会话已过期，请重新提问")
    return _stream(agent.resume_confirm(session, body.confirm_id, body.approve, config=config))


@ai_router.post("/reset")
async def api_reset(request: Request, session_id: str = Body(..., embed=True)):
    require_access(request)
    agent.drop_session(session_id)
    return {"message": "success", "session_id": session_id}


@ai_router.post("/test")
async def api_test(request: Request):
    """最小一次模型往返，验证 base_url / api_key / model 是否可用。"""
    config = require_access(request)
    if not config.api_key:
        return {"message": "success", "ok": False, "error": "未配置 api_key"}
    started = time.monotonic()
    chunks: list[str] = []
    try:
        from util.ai import provider

        async for ev in provider.stream_chat(
            [{"role": "user", "content": "只回复两个字：正常"}], [], config=config
        ):
            if ev["type"] == "delta":
                chunks.append(ev["text"])
    except AiError as e:
        return {"message": "success", "ok": False, "error": str(e)[:400]}
    text = "".join(chunks).strip()
    return {
        "message": "success",
        "ok": bool(text),
        "reply": text[:120],
        "latency_ms": int((time.monotonic() - started) * 1000),
    }


# ────────────────────────────── 配置 / 目录 ──────────────────────────────


@ai_router.get("/config")
async def api_get_config(request: Request):
    require_access(request)
    return {
        "message": "success",
        "data": ai_config().public_dict(),
        "defaults": {k: v for k, v in DEFAULTS.items() if k not in ("api_key", "api_key_remote")},
    }


@ai_router.post("/config")
async def api_save_config(request: Request, body: ConfigBody):
    """保存 [ai] 配置 —— 仅本机，和 用户脚本 的 api_key 一样不回显明文。"""
    client_host = request.client.host if request.client else None
    if client_host not in _LOCAL_NAMES and not _is_loopback(client_host or ""):
        return {"message": "error", "errors": ["仅允许本机修改 AI 配置"]}

    from util.core.config import cfg

    payload = {k: v for k, v in (body.values or {}).items() if k in _WRITABLE}
    unknown = sorted(set((body.values or {}).keys()) - set(_WRITABLE))
    try:
        for key, value in payload.items():
            if key in _BOOL:
                value = bool(value)
            elif key in _INT:
                value = int(float(value))
            elif key in _FLOAT:
                value = float(value)
            cfg.set(f"ai.{key}", value)
        if payload:
            cfg.save()
        cfg.reload()
        cat.get_catalog(refresh=True)  # 权限规则可能变了，重建目录
    except Exception as e:  # noqa: BLE001
        return {"message": "error", "errors": [str(e)]}
    return {
        "message": "success",
        "data": ai_config().public_dict(),
        "ignored": unknown,
    }


@ai_router.get("/capabilities")
async def api_capabilities(
    request: Request,
    q: str = "",
    tag: str = "",
    limit: int = 30,
    tier: str = "",
    probe: bool = False,
):
    """目录概览；带 q 时按关键词检索。probe=true 时顺带探一次上游连通性。"""
    config = require_access(request)
    catalog = cat.get_catalog()
    tiers = {t: sum(1 for s in catalog.specs if s.tier == t) for t in (cat.TIER_READONLY, cat.TIER_WRITE, cat.TIER_DANGEROUS)}
    if probe:
        for item in upstream.snapshot():
            up = upstream.Upstream(item["name"], item["host"], item["port"])
            await upstream.probe(up, timeout=config.probe_timeout_s)
    return {
        "message": "success",
        "data": {
            "total": catalog.count,
            "tiers": tiers,
            "active_sessions": agent.session_count(),
            "upstreams": upstream.snapshot(),
            "limits": {
                "max_tool_rounds": config.max_tool_rounds,
                "max_api_calls": config.max_api_calls,
                "max_search_calls": config.max_search_calls,
            },
            "tags": [{"tag": t, "count": n} for t, n in catalog.tags_summary()],
            "matched": [s.one_line() for s in catalog.search(q, limit=min(60, max(1, limit)), tag=tag, tier=tier)] if q or tag or tier else [],
        },
    }
