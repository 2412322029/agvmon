"""进程内调用自家接口 + 三档读写闸门。

用 ``httpx.ASGITransport`` 直接把请求递给 ``backend.app.app``：不走网卡、不受
127.0.0.1/端口/CORS/反向代理影响，Nuitka 打包后同样可用，而且**完全复用现有
handler 的鉴权、异常处理与序列化**，不需要为 AI 再写一层壳。

权限分三档（见 catalog.ApiSpec.tier）：

    readonly   GET / 明确的查询类 POST → 直接放行
    write      其它 POST/PUT → 需要 [ai] allow_write = true
    dangerous  动车、取消任务、改配置、清日志、重启 → 需要 allow_write
               且默认每次都要用户在前端点确认

``check_policy`` 是纯函数，方便单测（和 用户脚本 的 evaluate_access 一个路子）。
"""

from __future__ import annotations

import posixpath
import re
from typing import Any

import httpx
from loguru import logger

from util.ai import catalog as cat
from util.ai import upstream
from util.ai.errors import AiError, AiPolicyBlocked, AiUpstreamDown
from util.ai.settings import AiConfig, ai_config

_INTERNAL_BASE = "http://agvmon.internal"

# 只允许调用自家 /api/ 前缀，杜绝 /ws/、静态资源与 /docs
_PATH_RE = re.compile(r"^/api/[A-Za-z0-9_\-./%{}]+$")


def normalize_path(path: str) -> str:
    text = (path or "").strip()
    if not text:
        raise AiError("path 不能为空")
    # 只接受本站相对路径。绝对 URL 一律拒绝 —— 否则一次拼错 host 就变成往外网发请求
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", text):
        raise AiPolicyBlocked(f"只接受 /api/ 开头的相对路径，收到绝对地址 {text[:80]}")
    if not text.startswith("/"):
        text = "/" + text
    text = posixpath.normpath(text)
    if not text.startswith("/api/"):
        raise AiPolicyBlocked(f"只允许调用 /api/ 下的接口，收到 {text}")
    if ".." in text:
        raise AiPolicyBlocked(f"路径含 ..: {text}")
    if not _PATH_RE.match(text):
        raise AiPolicyBlocked(f"路径含非法字符: {text}")
    return text


def check_policy(
    method: str,
    path: str,
    spec: cat.ApiSpec | None,
    config: AiConfig,
) -> dict[str, Any]:
    """返回 ``{"allow": bool, "confirm": bool, "tier": str, "reason": str}``。

    **目录就是白名单**：不在目录里（流式/二进制/超大接口）或者被标成 hidden
    （前端管线接口、3.x 遗留接口）的路径，一律拒绝 —— 不看方法名、不猜档位。
    理由很直白：路径是公开的（/docs、/openapi.json 全写着），如果"藏起来"不等于
    "调不动"，那 hidden 就只是把接口从模型眼前挪开，安全边界形同虚设。
    """
    method = (method or "GET").upper()
    if path in cat.DENY_ALWAYS:
        return {"allow": False, "confirm": False, "tier": "denied",
                "reason": f"{path} 涉及凭据或进程生命周期，AI 永久不可调用（见 util/ai/catalog.py DENY_ALWAYS）"}
    if path in config.deny_apis:
        return {"allow": False, "confirm": False, "tier": "denied",
                "reason": f"{path} 已被 [ai] deny_apis 禁用"}

    if not cat.is_offered(spec, allow_extra=config.allow_extra_apis):
        if spec is None:
            why = "该路径不在 AI 可调用目录里（文件下载 / 流式 / 非 JSON 接口）"
        else:
            why = f"该接口被标记为不对 AI 开放（hidden：前端管线或 3.x 遗留，档位 {spec.tier}）"
        return {
            "allow": False, "confirm": False, "tier": "not_offered",
            "reason": (
                f"{method} {path} 不可调用：{why}。"
                "确有需要时让用户在 [ai] allow_extra_apis 里加该路径的 glob，"
                "或开启 legacy_apis；不要绕过。"
            ),
        }

    tier = spec.tier
    if tier == cat.TIER_READONLY:
        return {"allow": True, "confirm": False, "tier": tier, "reason": "只读查询"}

    if not config.allow_write:
        return {
            "allow": False,
            "confirm": False,
            "tier": tier,
            "reason": (
                f"{method} {path} 属于{('危险' if tier == cat.TIER_DANGEROUS else '写操作')}接口，"
                "当前 [ai] allow_write = false，只能查询不能下发。"
                "请把这一限制告知用户，不要反复重试。"
            ),
        }

    if tier == cat.TIER_DANGEROUS and config.require_confirm:
        return {"allow": True, "confirm": True, "tier": tier, "reason": "危险接口，需用户确认"}

    return {"allow": True, "confirm": False, "tier": tier, "reason": "已允许写操作"}


async def call_api(
    method: str,
    path: str,
    *,
    query: dict | None = None,
    body: Any = None,
    config: AiConfig | None = None,
    timeout: float | None = None,
    confirmed: bool = False,
) -> dict[str, Any]:
    """调用自家接口，返回 ``{status, ok, data}``；``data`` 为解析后的 JSON。

    HTTP 4xx/5xx 不抛异常，而是原样带回状态码与 detail，让模型自己纠正参数。

    ``confirmed`` 是纵深防御：危险接口正常只能由 loop 在用户点确认后带
    ``confirmed=True`` 进来。别指望调用方自觉 —— 这里不确认就直接拒绝，
    以后谁新加一条调用路径忘记过确认流程，也不会把动车指令漏出去。
    """
    config = config or ai_config()
    method = (method or "GET").upper()
    clean = normalize_path(path)
    spec = cat.get_catalog().get(f"{method} {clean}")
    if spec and spec.path.rstrip("/") != clean.rstrip("/"):
        spec = None
    policy = check_policy(method, clean, spec, config)
    if not policy["allow"]:
        raise AiPolicyBlocked(policy["reason"])
    if policy["confirm"] and not confirmed:
        raise AiPolicyBlocked(f"{method} {clean} 需要用户确认后才能执行（未带 confirmed）")
    if spec and spec.binary:
        logger.debug(f"AI 调用流式接口 {method} {clean}，结果会被截断")

    # 预检：离线现场 RCS/WCS 常常根本连不上。先花 2 秒探 TCP，比让每个接口
    # 各自卡到 HTTP 超时（十几秒 × 6 次）划算得多，也不会把轮次白白耗光。
    up, reachable, detail = await upstream.ensure(
        clean, timeout=config.probe_timeout_s, enabled=config.upstream_probe
    )
    if up is not None and not reachable:
        raise AiUpstreamDown(
            f"{up.label} 不可达（{detail}）。依赖它的接口（{up.name} 相关）本次都不要调用，"
            "请如实告诉用户：当前环境连不上该系统，需要接通网络或换到能访问它的机器上。",
            upstream=up.name, label=up.label, detail=detail,
        )

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_get_app()),
        base_url=_INTERNAL_BASE,
        timeout=timeout or config.timeout_s,
    )
    try:
        resp = await client.request(method, clean, params=query or None, json=body)
    except httpx.HTTPError as e:
        if up is not None:
            upstream.mark_down(up, f"请求失败：{str(e)[:80]}")
        raise AiError(f"调用 {method} {clean} 失败: {e}") from e
    finally:
        await client.aclose()

    return {"status": resp.status_code, "ok": resp.is_success, **_parse_body(resp)}


def _parse_body(resp: httpx.Response) -> dict[str, Any]:
    ctype = resp.headers.get("content-type", "")
    raw = resp.content or b""
    if "json" not in ctype:
        return {
            "data": {"_non_json": True, "content_type": ctype, "size": len(raw),
                     "preview": raw[:300].decode("utf-8", "replace")},
        }
    try:
        return {"data": resp.json()}
    except ValueError:
        return {"data": {"_unparsable": True, "preview": raw[:300].decode("utf-8", "replace")}}


_app = None


def _get_app():
    """延迟导入，避免 backend.app ↔ util.ai.* 的循环导入。"""
    global _app
    if _app is None:
        from backend.app import app

        _app = app
    return _app
