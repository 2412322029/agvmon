"""agent 循环：工具轮次、上下文压缩、确认中断、用量统计。

token 经济学的三条硬规则都在这里落地：

1. **静态前缀**：系统提示只写"有哪些接口分组 + 三档权限说明"（约 1k token，
   每次请求逐字节一致，吃满前缀缓存），150 条接口清单不进提示，靠 ``search_apis`` 现查；
2. **一轮多查**：``call_api`` 接受 ``calls`` 数组，一轮可并行查 6 个接口。
   每多一轮都要把整段历史重发一遍，减少轮次就是最直接地省 token；
3. **旧结果摘要化**：工具返回体只在"当轮"保留原文，往后被替换成一行摘要
   （``HTTP200 /api/x 12 行``），历史长度不再随轮次线性膨胀。

消息合法性约束：assistant 的每个 ``tool_calls[i].id`` 必须有且只有一条对应的
``role=tool`` 消息，所以一个工具调用里的多条 ``calls`` 结果会聚合成**一条**
tool 消息；需要用户确认的调用整批挂起，确认后再补写。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from loguru import logger

from util.ai import catalog as cat
from util.ai import invoke as api_invoke
from util.ai import provider
from util.ai import router
from util.ai import upstream
from util.ai.errors import AiError, AiUpstreamDown
from util.ai.settings import AiConfig, ai_config
from util.ai.shrink import ShrinkStats, shrink, to_tool_text

_MAX_CALLS_PER_ROUND = 6
_KEEP_RECENT_TOOL_ROUNDS = 1


# ────────────────────────────── 工具定义（固定、小） ──────────────────────────────

TOOLS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "search_apis",
            "description": (
                "按关键词检索本系统的 REST 接口，返回 `方法 路径 说明 参数` 一行一条的候选清单。"
                "不确定该调哪个接口时先搜，不要凭记忆猜路径。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "中文或英文关键词，例如 任务/机器人/日志/充电桩/地图/SSH。留空返回全部（受 limit 限制）",
                    },
                    "tag": {"type": "string", "description": "接口分组过滤，例如 rcs、rcms、agvlog"},
                    "limit": {"type": "integer", "description": "最多返回几条，默认 18，最大 40"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_api_schema",
            "description": "取某个接口的参数说明（query/body 字段、类型、是否必填、权限档位）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "api_id": {"type": "string", "description": "形如 'GET /api/rcs/robot_detail'"},
                },
                "required": ["api_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "call_api",
            "description": (
                "调用本系统接口并返回 JSON。一次最多 6 条 calls，相互独立的查询放在同一轮里"
                "（比如同时查 3 台车），不要分 3 轮查。"
                "请用 fields 只取本次判断需要的字段、用 row_limit 限制行数，避免结果过大被截断。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "calls": {
                        "type": "array",
                        "maxItems": _MAX_CALLS_PER_ROUND,
                        "description": "要调用的接口列表",
                        "items": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "以 /api/ 开头的路径"},
                                "why": {
                                    "type": "string",
                                    "description": "为什么需要这次调用（一句话）。写不出来就说明不该调",
                                },
                                "method": {
                                    "type": "string",
                                    "enum": ["GET", "POST", "PUT", "DELETE", "PATCH"],
                                },
                                "query": {"type": "object", "description": "URL 查询参数"},
                                "body": {"description": "请求体；接口标注 body(非对象) 时直接传值本身"},
                                "fields": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": '只保留这些字段名（任意层级），例如 ["carId","status","x","y"]',
                                },
                                "row_limit": {"type": "integer", "description": "列表最多返回多少行，默认 30"},
                            },
                            "required": ["path", "why"],
                        },
                    }
                },
                "required": ["calls"],
            },
        },
    },
]


# 闲聊态只留检索：模型一旦调它，就说明它认定这是本系统的问题，_loop 会当场
# 切回平台态。除此之外一个接口都调不到，这是"无关问题不乱调接口"的结构保证。
CHAT_TOOLS: list[dict] = [TOOLS[0]]


def system_prompt(config: AiConfig, mode: str = "platform") -> str:
    """静态前缀，按分流结果二选一。

    平台态必须**逐字节稳定**（吃满前缀缓存），所以 ``mode="platform"`` 走的还是
    原来那套字符串；闲聊态另给一小段，两者都不含时间、随机量、会话 id。
    默认值 ``platform`` 让老调用方（测试、脚本）行为不变。
    """
    if mode != "platform":
        return _chat_prompt(config)
    return _platform_prompt(config)


def _platform_prompt(config: AiConfig) -> str:
    """平台态前缀。内容变化会让整段前缀缓存失效，所以只在目录变化时重建。

    重点不是"告诉模型有哪些接口"（126 条塞不进提示），而是**给定常见问题的对口接口**
    和**不许到处试探的硬约束**：实测没有这份约束时，模型会拿 3.x 遗留接口、shell 会话
    列表这种跟问题无关的接口一路试下来，既慢又烧 token。
    """
    catalog = cat.get_catalog()
    visible = sum(1 for s in catalog.specs if not s.hidden)
    tags = "、".join(f"{t}({n})" for t, n in catalog.tags_summary())
    return (
        "你是 agvmon（AGV/AMR 调度监控系统的网页运维工具）的现场助手，通过工具调用本系统接口取真实数据。\n\n"
        "【怎么查】\n"
        "1. 先判断回答这个问题缺哪一份数据，只查那一份。多数问题 1-2 个接口就够，"
        "不要为了'了解全面'顺带查一圈无关接口。\n"
        "2. 常见问题对口接口，直接用，不要再检索：\n" + cat.api_docs.PLAYBOOK +
        "3. 上面没有的才用 search_apis（关键词写准，一次到位）；检索最多 "
        f"{config.max_search_calls} 次，还没有对口接口就如实告诉用户查不到，别换词反复试。\n"
        "4. 每次 call_api 的每条调用都要填 why（为什么需要这份数据）。填不出 why，就是不该调。\n"
        f"5. 本轮最多调 {config.max_api_calls} 次接口。用完后基于已有数据回答，"
        "并说明还有哪些没查。\n\n"
        "【底线】\n"
        "6. 绝不编造：结论必须来自接口返回；没查到就说没查到，参数不清楚用 get_api_schema 看，"
        "不要猜路径或字段名。\n"
        "7. 用 fields 只取需要的字段、row_limit 限制行数。结果里出现 _shrink/_truncated/"
        "_no_such_fields 时按提示纠正，别重复同样的调用。\n"
        "8. 默认只读。write/dangerous 接口会被拒绝或要求用户确认；被挡住就说明原因和办法"
        "（设置 → AI 助手 → allow_write），不要反复重试。\n"
        "9. 中文回答，结论先行，再列依据（注明接口），最后给下一步。多车/多任务对比用 markdown 表格，"
        "不要整段复述接口返回的 JSON。\n"
        "10. 结果里出现 _upstream_down 说明该系统当前连不上（离线/跨网），"
        "立刻停止调用它的所有接口，直接告诉用户连不上、需要接通网络，不要换接口重试。\n"
        f"（系统共 {catalog.count} 个接口，其中 {visible} 个可用；分组：{tags}）"
        + (
            "\n现场约定：" + config.system_hint
            if config.system_hint
            else ""
        )
    )


def _chat_prompt(config: AiConfig) -> str:
    """闲聊态前缀：不摆接口表、不灌查数规则，只留"别乱调、别编"。

    这一段很短，但作用不是省 token——是**不给模型查数的理由**。原来的长前缀里
    每条规则都在暗示"你得去查一份数据"，无关问题也被推着去调接口。
    """
    return (
        "你是 agvmon 的助手。当前这个问题看起来和本系统无关，直接回答就好。\n"
        "1. 中文、结论先行、简短；正常回答通用问题（闲聊、写法、概念），不用套现场术语。\n"
        "2. 不要编造本系统的数据或结论；要说到具体车辆、任务、接口时，没有数据就说没有。\n"
        "3. 只有当你判断这确实需要本系统的实时数据时，才用 search_apis 找对口接口——"
        "系统会自动切到查询模式，之后你就有完整的查询能力。\n"
        "4. 拿不准是不是本系统的问题：先按通用问题回答，并在结尾问一句要不要走系统查询。"
        + ("\n现场约定：" + config.system_hint if config.system_hint else "")
    )


# ────────────────────────────── 会话 ──────────────────────────────


@dataclass
class Session:
    """一次对话的上下文。只放进程内，重启即清空；历史消息由前端每次带回来。"""

    id: str
    messages: list[dict] = field(default_factory=list)
    created: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)
    rounds: int = 0
    api_calls: int = 0
    raw_bytes: int = 0
    out_bytes: int = 0
    usage: dict[str, int] = field(default_factory=lambda: {"prompt": 0, "completion": 0, "total": 0, "cached": 0})
    pending: dict[str, Any] | None = None
    turn_calls: int = 0       # 本次提问内的接口调用数，超上限就让它收敛
    turn_searches: int = 0    # 本次提问内的检索次数，防止换词反复试探
    # 本次提问里已确认连不上的外部系统：name → 说明。命中就直接短路，
    # 不再对同一个不可达的 RCS 反复发请求（离线现场最容易把轮次耗光的地方）
    down_upstreams: dict[str, str] = field(default_factory=dict)
    limit_hit: str = ""       # 本次提问是被哪个上限截断的，用于给用户一个说明
    mode: str = ""            # "platform" / "chat"，决定这一段对话暴露哪些工具
    _seen_calls: dict[str, int] = field(default_factory=dict)

    def touch(self) -> None:
        self.last_used = time.time()

    def est_chars(self) -> int:
        return sum(len(json.dumps(m, ensure_ascii=False)) for m in self.messages)


_SESSIONS: dict[str, Session] = {}
_SESSION_TTL = 2 * 3600.0


def get_session(session_id: str | None = None) -> Session:
    _gc_sessions()
    sid = session_id or new_id()
    sess = _SESSIONS.get(sid)
    if sess is None:
        sess = Session(id=sid)
        _SESSIONS[sid] = sess
    sess.touch()
    return sess


def find_session(session_id: str) -> Session | None:
    sess = _SESSIONS.get(session_id)
    if sess:
        sess.touch()
    return sess


def drop_session(session_id: str) -> None:
    _SESSIONS.pop(session_id, None)


def session_count() -> int:
    return len(_SESSIONS)


def new_id() -> str:
    return hashlib.sha1(f"{time.time_ns()}{id(object())}".encode()).hexdigest()[:16]


def _gc_sessions() -> None:
    now = time.time()
    for sid in [s for s, v in _SESSIONS.items() if now - v.last_used > _SESSION_TTL]:
        _SESSIONS.pop(sid, None)


# ────────────────────────────── 主循环 ──────────────────────────────


async def run_turn(
    session: Session,
    user_text: str,
    *,
    config: AiConfig | None = None,
    history: list[dict] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """处理用户一句话，流式产出事件。"""
    config = config or ai_config()
    if not user_text.strip():
        yield {"type": "error", "message": "消息为空"}
        return

    # 先分流：闲聊态不暴露 call_api，这是"无关问题不乱调接口"的结构保证
    mode = router.route(user_text, prev_mode=session.mode)
    system = system_prompt(config, mode)
    if not session.messages:
        session.messages.append({"role": "system", "content": system})
        session.messages.extend(_sanitize_history(history or []))
    elif session.messages[0].get("role") == "system" and session.messages[0].get("content") != system:
        # 分流结果变了就换前缀。平台态→闲聊态必须换，否则模型仍按查数规则行事
        session.messages[0] = {"role": "system", "content": system}
    session.mode = mode

    session.messages.append({"role": "user", "content": user_text})
    # 只在"这一次提问"内去重：车辆状态是实时的，跨轮复用会给模型过期数据
    session._seen_calls.clear()
    session.turn_calls = 0
    session.turn_searches = 0
    session.down_upstreams.clear()
    session.limit_hit = ""
    errored = None
    async for event in _loop(session, config):
        if event.get("type") == "error":
            errored = event.get("message")
        yield event
    yield _done(session, errored)


async def resume_confirm(
    session: Session,
    confirm_id: str,
    approve: bool,
    *,
    config: AiConfig | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """用户点"确认/取消"后继续被挂起的那批调用。"""
    config = config or ai_config()
    pending = session.pending
    if not pending or pending.get("confirm_id") != confirm_id:
        yield {"type": "error", "message": "确认请求已过期或会话已清理，请重新提问"}
        return
    session.pending = None

    for plan in pending["plans"]:
        if not approve:
            _append_tool(
                session,
                plan["tool_call_id"],
                {"cancelled": True, "reason": "用户拒绝了这次操作，未下发任何指令"},
            )
            yield {
                "type": "tool_result",
                "id": plan["tool_call_id"],
                "ok": False,
                "brief": "用户已取消",
            }
            continue
        for item in plan["items"]:
            yield _announce(item, session.rounds)
            payload, ev = await _run_one(session, item, config, confirmed=True)
            plan.setdefault("_payloads", []).append(payload)
            yield {**ev, "round": session.rounds, "confirmed": True}
        _append_tool(session, plan["tool_call_id"], plan.get("_payloads") or [{"skipped": True}])

    errored = None
    async for event in _loop(session, config):
        if event.get("type") == "error":
            errored = event.get("message")
        yield event
    yield _done(session, errored)


async def _wrap_up(session: Session, config: AiConfig) -> AsyncIterator[dict[str, Any]]:
    """轮次用尽时再要一次**不带工具**的回答，别让对话停在一堆工具调用上。

    用户看到的应该是"查到这些、还差这些、为什么停"，而不是一条没有结论的流水。
    这次调用不传 TOOLS，模型没法继续调接口，成本就是一次普通补全。
    """
    reason = session.limit_hit or "工具轮次上限"
    extra = ""
    if session.down_upstreams:
        extra = "另外，" + "、".join(session.down_upstreams.values())[:200] + " 当前连不上，相关数据查不到。"
    session.messages.append({
        "role": "user",
        "content": (
            f"[系统] 已达到{reason}，不能再调用任何接口。{extra}"
            "请立刻用中文收尾：1) 已经查到的结论（注明来自哪个接口）；"
            "2) 还没查到/被限制的部分，以及原因；3) 用户可以怎么做（接通网络、调大上限、换问法）。"
            "不要再输出工具调用。"
        ),
    })
    parts: list[str] = []
    try:
        async for ev in provider.stream_chat(session.messages, [], config=config):
            if ev["type"] == "delta":
                parts.append(ev["text"])
                yield {"type": "delta", "text": ev["text"]}
            elif ev["type"] == "reasoning":
                yield {"type": "reasoning", "text": ev["text"], "round": session.rounds}
            elif ev["type"] == "usage":
                _add_usage(session, ev["usage"])
                yield {"type": "usage", "usage": dict(session.usage)}
    except Exception as e:  # noqa: BLE001 收尾失败也要把"为什么停"说清楚
        logger.warning(f"AI 收尾回答失败: {e}")
    text = "".join(parts).strip()
    if not text:
        text = (
            f"\n\n> 已到达{reason}，本次提问停止取数。"
            "上面是已经查到的接口结果；把问题拆小一点再问，或在 设置 → AI 助手 调大 "
            "max_tool_rounds / max_api_calls。"
        )
        yield {"type": "delta", "text": text}
    session.messages.append({"role": "assistant", "content": text})


def _announce(item: dict, round_no: int = 0) -> dict:
    """执行前先告诉前端"正在调哪个接口、带什么参数"，长查询不至于一片空白。"""
    return {
        "type": "tool_call",
        "id": item["ui_id"],
        "name": "call_api",
        "method": item["method"],
        "path": item.get("path_clean") or item["path"],
        "tier": item.get("tier", "readonly"),
        "round": round_no,
        "why": item.get("why") or "",
        "query": item.get("query"),
        "body": _brief_body(item.get("body")),
        "fields": item.get("fields"),
    }


def _brief_body(body: Any, limit: int = 160) -> Any:
    """给前端看的参数摘要：标量原样，容器只给键名，避免把整个请求体回传一遍。"""
    if body is None or isinstance(body, (bool, int, float, str)):
        return body
    if isinstance(body, dict):
        return {k: _brief_body(v, 40) for k, v in list(body.items())[:12]}
    if isinstance(body, list):
        return body[:3] + (["…"] if len(body) > 3 else [])
    return str(body)[:limit]


def _args_brief(args: dict) -> str:
    try:
        text = json.dumps(args, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(args)
    return text[:200]


def _done(session: Session, error: str | None) -> dict:
    done = summary(session)
    done["type"] = "done"
    done["ok"] = error is None
    if error:
        done["error"] = error
    return done


async def _loop(session: Session, config: AiConfig) -> AsyncIterator[dict[str, Any]]:
    budget_noticed = False
    down_noticed = False
    while True:
        if session.rounds >= config.max_tool_rounds:
            session.limit_hit = f"工具轮次上限 {config.max_tool_rounds} 轮"
            yield {
                "type": "notice", "level": "warn",
                "message": (
                    f"本次提问已用满 {config.max_tool_rounds} 轮工具调用，不再继续查接口。"
                    "下面让模型基于已查到的数据收尾；要查得更深可在 设置 → AI 助手 里调大 "
                    "max_tool_rounds / max_api_calls。"
                ),
            }
            async for ev in _wrap_up(session, config):
                yield ev
            break

        session.rounds += 1
        _fit_context(session, config)
        text_parts: list[str] = []
        tool_calls: list[dict] = []
        # 闲聊态只给 search_apis，call_api 根本不在 payload 里 —— 想乱调也调不到
        tools = TOOLS if session.mode == "platform" else CHAT_TOOLS

        try:
            async for ev in provider.stream_chat(session.messages, tools, config=config):
                if ev["type"] == "delta":
                    text_parts.append(ev["text"])
                    yield {"type": "delta", "text": ev["text"]}
                elif ev["type"] == "reasoning":
                    yield {"type": "reasoning", "text": ev["text"], "round": session.rounds}
                elif ev["type"] == "tool_calls":
                    tool_calls = ev["calls"]
                elif ev["type"] == "usage":
                    _add_usage(session, ev["usage"])
                    yield {"type": "usage", "usage": dict(session.usage)}
        except AiError as e:
            yield {"type": "error", "message": str(e)}
            return
        except Exception as e:  # noqa: BLE001 网络/解析异常要变成事件，不能断流
            logger.exception("AI 请求失败")
            yield {"type": "error", "message": f"调用模型失败: {e}"}
            return

        if not tool_calls:
            session.messages.append({"role": "assistant", "content": "".join(text_parts) or "(无输出)"})
            break

        session.messages.append(
            {
                "role": "assistant",
                "content": "".join(text_parts) or None,
                "tool_calls": [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {"name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)},
                    }
                    for c in tool_calls
                ],
            }
        )

        plans, hold = _plan_round(tool_calls, config, session)
        round_no = session.rounds
        for plan in plans:
            if plan["kind"] == "api":
                payloads = []
                for item in plan["items"]:
                    yield _announce(item, round_no)
                    payload, ev = await _run_one(session, item, config)
                    payloads.append(payload)
                    yield {**ev, "round": round_no}
                _append_tool(session, plan["tool_call_id"], payloads)
            else:
                call = plan["call"]
                yield {
                    "type": "tool_call",
                    "id": call["id"],
                    "name": call["name"],
                    "args_brief": _args_brief(call.get("args") or {}),
                    "round": round_no,
                }
                started = time.monotonic()
                content, brief = _run_meta(plan["call"], config, session)
                _append_text(session, plan["tool_call_id"], content)
                yield {
                    "type": "tool_result", "id": plan["tool_call_id"], "ok": True,
                    "name": call["name"], "brief": brief, "round": round_no,
                    "ms": int((time.monotonic() - started) * 1000),
                }
                # 闲聊态下调了检索：说明模型认定这是本系统的问题，当场补齐工具与规则，
                # 本轮剩下的轮次就能正常查数，不用让用户重问一遍
                if session.mode != "platform" and call["name"] == "search_apis":
                    session.mode = "platform"
                    if session.messages and session.messages[0].get("role") == "system":
                        session.messages[0] = {"role": "system", "content": system_prompt(config)}
                    yield {
                        "type": "notice", "level": "info",
                        "message": "这看起来是本系统的问题，已切到查询模式。",
                    }

        # 上限/离线这类"为什么停了"必须让用户看见，不能只在工具结果里对模型说
        if session.down_upstreams and not down_noticed:
            down_noticed = True
            yield {
                "type": "notice", "level": "warn",
                "message": (
                    "当前环境连不上 "
                    + "、".join(session.down_upstreams.values())[:200]
                    + "。这些系统的接口本次不再调用（再调也只是超时），回答里会说明哪部分查不到。"
                ),
            }
        if session.turn_calls >= config.max_api_calls and not budget_noticed:
            budget_noticed = True
            session.limit_hit = f"接口调用上限 {config.max_api_calls} 次"
            yield {
                "type": "notice", "level": "info",
                "message": (
                    f"本次提问的接口调用已用满 {config.max_api_calls} 次，接下来只作结论不再取数。"
                    "需要查更多接口可在 设置 → AI 助手 里调大 max_api_calls。"
                ),
            }

        if hold:
            confirm_id = new_id()
            session.pending = {"confirm_id": confirm_id, "plans": hold}
            yield {
                "type": "confirm_required",
                "confirm_id": confirm_id,
                "calls": [
                    {
                        "method": i["method"],
                        "path": i["path"],
                        "query": i.get("query"),
                        "body": i.get("body"),
                        "tier": i.get("tier"),
                    }
                    for plan in hold
                    for i in plan["items"]
                ],
            }
            return


# ────────────────────────────── 单轮计划 ──────────────────────────────


def _plan_round(tool_calls: list[dict], config: AiConfig,
                session: Session | None = None) -> tuple[list[dict], list[dict]]:
    """拆成本轮要执行的计划，并挑出需要用户确认的整体挂起项。"""
    plans: list[dict] = []
    hold: list[dict] = []
    catalog = cat.get_catalog()

    for call in tool_calls:
        if call["name"] != "call_api":
            plans.append({"kind": "meta", "tool_call_id": call["id"], "call": call})
            continue
        items = _flatten_calls(call)
        for item in items:
            _attach_policy(item, catalog, config, session)
        if any(i.get("confirm") for i in items):
            hold.append({"kind": "api", "tool_call_id": call["id"], "items": items})
        else:
            plans.append({"kind": "api", "tool_call_id": call["id"], "items": items})
    return plans, hold


def _attach_policy(item: dict, catalog: cat.Catalog, config: AiConfig,
                   session: Session | None = None) -> None:
    try:
        path = api_invoke.normalize_path(item["path"])
    except AiError as e:
        item["path_clean"] = item["path"]
        item["deny"] = str(e)
        return
    item["path_clean"] = path
    spec = catalog.get(f"{item['method']} {path}")
    policy = api_invoke.check_policy(item["method"], path, spec, config)
    item["tier"] = policy["tier"]
    item["confirm"] = bool(policy["confirm"])
    if not policy["allow"]:
        item["deny"] = policy["reason"]
        return
    # 本次提问已经探明这个外部系统连不上：同族接口一律直接短路，连 TCP 都不再探。
    if session is not None and session.down_upstreams:
        up = upstream.target_for(path)
        if up is not None and up.name in session.down_upstreams:
            item["upstream_down"] = up.name
            item["deny"] = (
                f"{up.label} 本次提问已确认不可达（{session.down_upstreams[up.name]}），"
                "该系统的接口不要再调。请直接告诉用户当前环境连不上它。"
            )


def _flatten_calls(call: dict) -> list[dict]:
    args = call.get("args") or {}
    raw = args.get("calls")
    if not isinstance(raw, list) or not raw:
        raw = [args] if args.get("path") else []
    out = []
    for i, item in enumerate(raw[:_MAX_CALLS_PER_ROUND]):
        if not isinstance(item, dict):
            continue
        out.append(
            {
                "ui_id": f"{call['id']}#{i}",
                "why": str(item.get("why") or "")[:120],
                "method": str(item.get("method") or "GET").upper(),
                "path": str(item.get("path") or ""),
                "query": item.get("query") if isinstance(item.get("query"), dict) else None,
                "body": item.get("body"),
                "fields": item.get("fields") if isinstance(item.get("fields"), list) else None,
                "row_limit": item.get("row_limit"),
            }
        )
    if not out:
        out.append(
            {
                "ui_id": f"{call['id']}#0",
                "method": "GET",
                "path": "",
                "query": None,
                "body": None,
                "fields": None,
                "row_limit": None,
                "deny": "call_api 缺少 calls/参数，请给出 path",
            }
        )
    return out


async def _run_one(session: Session, item: dict, config: AiConfig, *, confirmed: bool = False) -> tuple[dict, dict]:
    """执行一条接口调用，返回 (给模型的结果, 给前端的事件)。不写消息。"""
    path = item.get("path_clean") or item["path"]
    method = item["method"]
    ui_id = item["ui_id"]

    if item.get("deny"):
        payload = {"blocked": True, "reason": item["deny"]}
        if item.get("upstream_down"):
            payload = {
                "_upstream_down": True,
                "upstream": item["upstream_down"],
                "note": item["deny"],
            }
        return payload, {
            "type": "tool_result", "id": ui_id, "ok": False, "method": method, "path": path,
            "skipped": bool(item.get("upstream_down")),
            "upstream_down": item.get("upstream_down") or None,
            "brief": f"被拒绝：{item['deny'][:90]}",
        }

    key = _call_key(method, path, item.get("query"), item.get("body"))
    if session.turn_calls >= config.max_api_calls:
        session.limit_hit = f"接口调用上限 {config.max_api_calls} 次"
        payload = {
            "_budget": True,
            "note": (
                f"本次提问的接口调用已达上限（{config.max_api_calls} 次），未再执行。"
                "请基于已有数据给出结论，并说明还有什么没查到；不要继续调用。"
            ),
        }
        return payload, {
            "type": "tool_result", "id": ui_id, "ok": False, "method": method, "path": path,
            "skipped": True, "brief": f"超出本轮调用上限（{config.max_api_calls}），已拦下",
        }

    if key in session._seen_calls:
        payload = {"duplicate": True, "note": "本次会话已用完全相同的参数调用过该接口，结果见上文，未重复返回"}
        return payload, {
            "type": "tool_result", "id": ui_id, "ok": True, "method": method, "path": path,
            "duplicate": True, "brief": "重复调用，省略返回",
        }

    session.api_calls += 1
    session.turn_calls += 1
    started = time.monotonic()
    try:
        result = await api_invoke.call_api(
            method, path, query=item.get("query"), body=item.get("body"),
            config=config, confirmed=confirmed,
        )
        # 先压缩 handler 自己的返回（顺带解包它的 {code,msg,data} 信封），
        # 再由我们套上 http/path —— 反过来做会被解包逻辑把状态码一起丢掉。
        compact, stats = shrink(
            result["data"],
            budget_bytes=config.result_budget_bytes,
            row_limit=_int_or(item.get("row_limit"), config.list_row_limit),
            str_limit=config.str_limit,
            fields=item.get("fields"),
        )
        compact = {
            "http": result["status"],
            "path": f"{method} {path}",
            "data": compact if isinstance(compact, (dict, list)) else {"value": compact},
        }
        ok = bool(result["ok"])
    except AiUpstreamDown as e:
        # 连不上不是模型的错，不该扣它的调用额度；记下这个系统，本次提问别再碰。
        session.turn_calls = max(0, session.turn_calls - 1)
        session.api_calls = max(0, session.api_calls - 1)
        session.down_upstreams[e.upstream or "?"] = f"{e.label}（{e.detail or '连不上'}）"
        compact = {
            "_upstream_down": True,
            "upstream": e.upstream,
            "target": e.label,
            "note": (
                f"{e} 本次提问不要再调用 {e.upstream} 的任何接口，"
                "也不要改用别的接口去绕 —— 它们走的是同一个上游。"
                "请基于本机已有的数据回答，并明确说明哪部分因为连不上而查不到。"
            ),
        }
        stats, ok = ShrinkStats(), False
        return compact, {
            "type": "tool_result", "id": ui_id, "ok": False, "method": method, "path": path,
            "skipped": True, "upstream_down": e.upstream or "?",
            "brief": f"上游不可达：{e.label}",
            "ms": int((time.monotonic() - started) * 1000),
        }
    except AiError as e:
        compact, stats, ok = {"error": str(e)}, ShrinkStats(), False
    except Exception as e:  # noqa: BLE001
        logger.exception("AI 调用接口异常")
        compact, stats, ok = {"error": f"调用 {method} {path} 异常: {e}"}, ShrinkStats(), False

    session.raw_bytes += stats.raw_bytes
    session.out_bytes += stats.out_bytes
    session._seen_calls[key] = session.api_calls
    return compact, {
        "type": "tool_result",
        "id": ui_id,
        "ok": ok,
        "method": method,
        "path": path,
        "brief": _result_brief(compact, ok),
        "ms": int((time.monotonic() - started) * 1000),
        "raw_bytes": stats.raw_bytes,
        "out_bytes": stats.out_bytes,
        "saved": max(0, stats.raw_bytes - stats.out_bytes),
        "stats": stats.as_dict(),
    }


def _run_meta(call: dict, config: AiConfig, session: Session | None = None) -> tuple[str, str]:
    name = call["name"]
    args = call.get("args") or {}
    catalog = cat.get_catalog()
    if name == "search_apis":
        if session is not None:
            session.turn_searches += 1
            if session.turn_searches > config.max_search_calls:
                return (
                    "检索次数已用完。请从之前给出的候选里选，或者直接回答"
                    "'这个数据我没有对口接口'，不要再换关键词试探。"
                ), "检索次数已达上限"
        limit = min(40, max(1, _int_or(args.get("limit"), 18)))
        content = catalog.index_text(
            str(args.get("keyword") or ""), limit=limit, tag=str(args.get("tag") or "")
        )
    elif name == "get_api_schema":
        spec = catalog.get(str(args.get("api_id") or ""))
        content = spec.detail() if spec else f"找不到接口 {args.get('api_id')}，先用 search_apis 搜关键词"
    else:
        content = json.dumps({"error": f"未知工具 {name}"}, ensure_ascii=False)
    return content, (content if len(content) < 200 else content[:200] + "…")


def _append_tool(session: Session, tool_call_id: str, payload: Any) -> None:
    """写回工具结果。

    OpenAI 要求 assistant 声明的每个 tool_call_id 有且只有一条 tool 消息，所以
    一次 call_api 里的多条 calls 会聚合；但只有一条时不必再套一层数组 —— 对模型
    更好读，也少几个 token。
    """
    if isinstance(payload, list) and len(payload) == 1:
        payload = payload[0]
    content = to_tool_text(payload) if not isinstance(payload, str) else payload
    session.messages.append({"role": "tool", "tool_call_id": tool_call_id, "content": content})


def _append_text(session: Session, tool_call_id: str, text: str) -> None:
    session.messages.append({"role": "tool", "tool_call_id": tool_call_id, "content": text})


# ────────────────────────────── 上下文压缩 ──────────────────────────────


def _fit_context(session: Session, config: AiConfig) -> None:
    """把过旧的工具结果换成一行摘要，保住 token。"""
    if session.est_chars() <= config.max_context_chars:
        return

    keep_from = _tail_round_index(session.messages, _KEEP_RECENT_TOOL_ROUNDS)
    changed = False
    for i, msg in enumerate(session.messages):
        if session.est_chars() <= config.max_context_chars:
            break
        if i >= keep_from or msg.get("role") != "tool":
            continue
        text = msg.get("content") or ""
        if len(text) < 260 or text.startswith("[旧结果]"):
            continue
        msg["content"] = f"[旧结果已摘要] {_digest(text)}"
        changed = True
    if changed:
        session._seen_calls.clear()  # 原文已不在上下文里，不能再用"重复调用"省略

    while session.est_chars() > config.max_context_chars and len(session.messages) > 6:
        idx = next((j for j in range(1, len(session.messages)) if session.messages[j].get("role") == "user"), None)
        if idx is None or idx + 1 >= len(session.messages):
            break
        del session.messages[idx : idx + 2]


def _tail_round_index(messages: list[dict], rounds: int) -> int:
    """返回"最后 rounds 个 assistant 轮"的起始下标。"""
    seen = 0
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get("role") == "assistant":
            seen += 1
            if seen > rounds:
                return i + 1
    return 0


def _digest(text: str) -> str:
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return f"{len(text)} 字符结果"
    if isinstance(obj, dict):
        return _digest_one(obj)
    if isinstance(obj, list):
        parts = [_digest_one(o) for o in obj[:3]]
        tail = f" 等{len(obj)}次调用" if len(obj) > 3 else ""
        return "; ".join(p for p in parts if p) + tail
    return f"{len(text)} 字符结果"


def _digest_one(obj: dict) -> str:
    """一条工具结果的摘要行：保住"查了哪个接口、拿到多少行、有没有被裁"。"""
    if not isinstance(obj, dict):
        return ""
    rows = _count_rows(obj.get("data"))
    bits = [
        f"HTTP{obj['http']}" if obj.get("http") else "",
        obj.get("path") or "",
        f"{rows} 行" if rows else "",
        "已省略" if obj.get("_truncated") or obj.get("_shrink") else "",
    ]
    joined = " ".join(b for b in bits if b)
    return joined or "一次调用结果"


def _count_rows(data: Any) -> int:
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, list):
                return len(value)
        return 1 if data else 0
    return 0 if data is None else 1


def _result_brief(compact: Any, ok: bool) -> str:
    if isinstance(compact, dict):
        if compact.get("blocked"):
            return f"被拒绝：{str(compact.get('reason', ''))[:80]}"
        if compact.get("error"):
            return f"失败：{str(compact['error'])[:80]}"
        data = compact.get("data")
        if isinstance(data, dict) and data.get("_no_such_fields"):
            return "fields 没命中，已把可用字段回给模型"
        if isinstance(data, dict) and data.get("cancelled"):
            return "用户已取消"
        return f"HTTP {compact.get('http')} · {_count_rows(data)} 行" + ("" if ok else " · 失败")
    return "已返回"


def _add_usage(session: Session, usage: dict) -> None:
    for k in ("prompt", "completion", "total", "cached"):
        session.usage[k] = session.usage.get(k, 0) + int(usage.get(k) or 0)


def _call_key(method: str, path: str, query: Any, body: Any) -> str:
    payload = json.dumps([method.upper(), path, query or {}, body], ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(payload.encode()).hexdigest()[:16]


def _int_or(value: Any, fallback: int) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return fallback


_ALLOWED_ROLES = ("user", "assistant")


def _sanitize_history(history: list[dict]) -> list[dict]:
    """前端带回的历史只接受纯文本 user/assistant，最多最近 20 条。"""
    out: list[dict] = []
    for item in history[-20:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in _ALLOWED_ROLES or not isinstance(content, str) or not content.strip():
            continue
        out.append({"role": role, "content": content[:4000]})
    return out


def summary(session: Session) -> dict:
    """给前端展示"这次省了多少 token"。"""
    return {
        "session_id": session.id,
        "rounds": session.rounds,
        "api_calls": session.api_calls,
        "raw_bytes": session.raw_bytes,
        "out_bytes": session.out_bytes,
        "saved_bytes": max(0, session.raw_bytes - session.out_bytes),
        "context_chars": session.est_chars(),
        "usage": dict(session.usage),
        "limit_hit": session.limit_hit,
        "upstreams_down": dict(session.down_upstreams),
        "mode": session.mode,
    }
