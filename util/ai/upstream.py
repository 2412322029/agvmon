"""调用接口前先探一下上游通不通。

现场常见的情形：agvmon 装在一台离线机器上，RCS/WCS 在另一个网段，根本连不上。
以前 AI 不知道这件事，会一个接一个地调 ``/api/rcs_web/*``，每个都卡到 HTTP 超时
（十几秒），把 max_api_calls 和 max_tool_rounds 全耗光，最后什么都没答出来。

所以这里做两件事：

1. **预检**：真正发请求之前，对目标主机做一次 TCP 连接（默认 2 秒），
   连不上就直接拒掉这次调用，并把"该系统不可达"写进给模型的结果里。
2. **记住结果**：同一个主机在 TTL 内不再重复探测；一旦判定不可达，本次提问里
   该系统的所有接口都直接短路，不再浪费轮次。

只探 TCP 端口，不发业务请求 —— 不登录、不改状态、不产生业务日志。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from urllib.parse import urlparse

from loguru import logger

# 路径前缀 → 配置里的上游地址。只列真正会出网的族；
# 本机接口（配置、日志库、地图文件、shell）不预检，探它们没有意义。
_SOURCES: tuple[tuple[str, str, str, int], ...] = (
    # (路径前缀, 上游名, 配置键, 该键缺省端口)
    ("/api/rcs_web/", "RCS", "rcms.host", 443),
    ("/api/wcs/", "WCS", "rcms.wcs_rest_api", 80),
)

_OK_TTL = 30.0      # 通的结论可以多用一会儿
_DOWN_TTL = 10.0    # 不通的结论要更快重试，现场可能刚把网连上


@dataclass(frozen=True)
class Upstream:
    name: str
    host: str
    port: int

    @property
    def key(self) -> tuple[str, int]:
        return (self.host, self.port)

    @property
    def label(self) -> str:
        return f"{self.name} {self.host}:{self.port}"


def target_for(path: str) -> Upstream | None:
    """这条路径依赖哪个外部系统；不依赖外部系统时返回 None。"""
    from util.core.config import cfg

    for prefix, name, cfg_key, default_port in _SOURCES:
        if not path.startswith(prefix):
            continue
        raw = str(cfg.get(cfg_key) or "").strip()
        if not raw:
            return None
        host, port = _split_host(raw, default_port)
        if not host:
            return None
        return Upstream(name=name, host=host, port=port)
    return None


def _split_host(raw: str, default_port: int) -> tuple[str, int]:
    text = raw if "://" in raw else f"//{raw}"
    parsed = urlparse(text)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else default_port)
    return host, int(port)


# key → (ok, 时间戳, 说明)
_cache: dict[tuple[str, int], tuple[bool, float, str]] = {}


def cached(up: Upstream) -> tuple[bool, str] | None:
    """TTL 内的既有结论；没有则 None。"""
    hit = _cache.get(up.key)
    if hit is None:
        return None
    ok, ts, detail = hit
    if time.monotonic() - ts > (_OK_TTL if ok else _DOWN_TTL):
        _cache.pop(up.key, None)
        return None
    return ok, detail


def mark(up: Upstream, ok: bool, detail: str = "") -> None:
    _cache[up.key] = (ok, time.monotonic(), detail)


def mark_down(up: Upstream, detail: str) -> None:
    """业务调用已经证明它不通（连接被拒/超时），直接记下，省掉下一次探测。"""
    mark(up, False, detail)


def forget() -> None:
    _cache.clear()


async def probe(up: Upstream, *, timeout: float = 2.0) -> tuple[bool, str]:
    """做一次 TCP 连接探测。"""
    started = time.monotonic()
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(up.host, up.port), timeout=max(0.2, timeout)
        )
    except asyncio.TimeoutError:
        detail = f"连接超时（{timeout:.1f}s 内未建立 TCP）"
        mark(up, False, detail)
        return False, detail
    except OSError as e:
        detail = f"连接失败：{e.__class__.__name__} {str(e)[:80]}"
        mark(up, False, detail)
        return False, detail
    except Exception as e:  # noqa: BLE001 DNS/参数异常同样按不可达处理
        detail = f"连接异常：{str(e)[:80]}"
        mark(up, False, detail)
        return False, detail
    writer.close()
    try:
        await writer.wait_closed()
    except Exception:  # noqa: BLE001 关闭失败不影响"连通"这个结论
        pass
    ms = int((time.monotonic() - started) * 1000)
    mark(up, True, f"TCP 可达（{ms}ms）")
    return True, f"TCP 可达（{ms}ms）"


async def ensure(path: str, *, timeout: float = 2.0, enabled: bool = True) -> tuple[Upstream | None, bool, str]:
    """返回 ``(上游, 是否可达, 说明)``；不依赖外部系统时 ``(None, True, "")``。"""
    up = target_for(path)
    if up is None or not enabled:
        return up, True, ""
    hit = cached(up)
    if hit is not None:
        return up, hit[0], hit[1]
    ok, detail = await probe(up, timeout=timeout)
    if not ok:
        logger.warning(f"AI 预检：{up.label} 不可达 —— {detail}")
    return up, ok, detail


def snapshot() -> list[dict]:
    """给设置页/诊断看的已知上游状态（只读缓存，不发起探测）。"""
    out = []
    for prefix, name, cfg_key, default_port in _SOURCES:
        from util.core.config import cfg

        raw = str(cfg.get(cfg_key) or "").strip()
        if not raw:
            continue
        host, port = _split_host(raw, default_port)
        if not host:
            continue
        hit = cached(Upstream(name, host, port))
        out.append({
            "name": name,
            "host": host,
            "port": port,
            "paths": prefix + "*",
            "ok": hit[0] if hit else None,
            "detail": hit[1] if hit else "未探测",
        })
    return out