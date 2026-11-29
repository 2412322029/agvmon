"""``config.toml [ai]`` 的读取与默认值。

老安装里没有 ``[ai]`` 段也能直接跑：所有键都有内置默认值，缺失即用默认，
不需要用户先改配置。真正必须用户填的只有 ``api_key``（以及按需的 ``base_url``/``model``）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    # 任何 OpenAI 兼容端点都行：火山方舟 / DeepSeek / Kimi / GLM / Qwen / 本地 Ollama
    "base_url": "https://ark.cn-beijing.volces.com/api/v3",
    "model": "doubao-seed-1-6-flash-250715",
    "api_key": "",
    "temperature": 0.2,
    "timeout_s": 120,
    # 工具轮次上限：一次提问最多允许 AI 查几轮接口，防止无限打转烧 token
    "max_tool_rounds": 8,
    # 单个接口返回交给模型的字节预算
    "result_budget_bytes": 6000,
    "list_row_limit": 30,
    "str_limit": 220,
    # 整个会话（含历史与工具结果）的字符上限，超出就压缩最早的轮次
    "max_context_chars": 60000,
    # 非只读接口：false = 只能查，true = 允许下单子（危险接口仍需前端确认）
    "allow_write": False,
    # 危险接口（动车/取消任务/改配置）是否必须用户点确认
    "require_confirm": True,
    # AI 接口自身是否允许远程调用（默认仅本机，和 用户脚本 一致）
    "allow_remote": False,
    "api_key_remote": "",
    # 每个问题允许的接口调用总数 / 接口检索次数上限（防止模型到处乱调烧 token）
    "max_api_calls": 6,
    "max_search_calls": 2,
    # 现场是 RCS 4.x 时，3.x 遗留接口（XML 地图、ZeroMQ、build_from_raw…）不给模型检索
    "legacy_apis": False,
    # 目录里额外禁掉的路径（DENY_ALWAYS 之外）
    "deny_apis": [],
    # 调接口前先探上游 TCP 是否可达：离线现场 RCS/WCS 连不上时立刻告知，
    # 而不是每个接口都卡到 HTTP 超时、把调用次数耗光
    "upstream_probe": True,
    "probe_timeout_s": 2.0,
    # hidden / 未进目录的接口默认也调不动；确实需要时用 glob 显式加回
    "allow_extra_apis": [],
    # 权限分档规则覆盖（glob 列表）
    "readonly_post": [],
    "dangerous": [],
    # 追加到系统提示后面的一句话，用于写死现场约定（如"只关注 BB 厂区"）
    "system_hint": "",
}


@dataclass
class AiConfig:
    raw: dict[str, Any] = field(default_factory=dict)

    def __getattr__(self, item: str) -> Any:  # 读不到就走默认
        if item in DEFAULTS:
            return DEFAULTS[item]
        raise AttributeError(item)

    def get(self, key: str, fallback: Any = None) -> Any:
        value = self.raw.get(key)
        if value is None or value == "":
            return DEFAULTS.get(key, fallback)
        return value

    # ---- 常用强类型视图 ----
    @property
    def enabled(self) -> bool:
        return bool(self.get("enabled"))

    @property
    def base_url(self) -> str:
        return str(self.get("base_url")).rstrip("/")

    @property
    def model(self) -> str:
        return str(self.get("model"))

    @property
    def api_key(self) -> str:
        return str(self.raw.get("api_key") or "")

    @property
    def temperature(self) -> float:
        return float(self.get("temperature"))

    @property
    def timeout_s(self) -> float:
        return float(self.get("timeout_s"))

    @property
    def max_tool_rounds(self) -> int:
        return max(1, int(self.get("max_tool_rounds")))

    @property
    def result_budget_bytes(self) -> int:
        return max(500, int(self.get("result_budget_bytes")))

    @property
    def list_row_limit(self) -> int:
        return max(1, int(self.get("list_row_limit")))

    @property
    def str_limit(self) -> int:
        return max(20, int(self.get("str_limit")))

    @property
    def max_context_chars(self) -> int:
        return max(4000, int(self.get("max_context_chars")))

    @property
    def allow_write(self) -> bool:
        return bool(self.get("allow_write"))

    @property
    def require_confirm(self) -> bool:
        return bool(self.get("require_confirm"))

    @property
    def allow_remote(self) -> bool:
        return bool(self.get("allow_remote"))

    @property
    def api_key_remote(self) -> str:
        return str(self.raw.get("api_key_remote") or "")

    @property
    def max_api_calls(self) -> int:
        return max(1, int(self.get("max_api_calls")))

    @property
    def max_search_calls(self) -> int:
        return max(1, int(self.get("max_search_calls")))

    @property
    def legacy_apis(self) -> bool:
        return bool(self.get("legacy_apis"))

    @property
    def upstream_probe(self) -> bool:
        return bool(self.get("upstream_probe"))

    @property
    def probe_timeout_s(self) -> float:
        return max(0.2, float(self.get("probe_timeout_s")))

    @property
    def system_hint(self) -> str:
        return str(self.get("system_hint"))

    @property
    def deny_apis(self) -> tuple[str, ...]:
        return tuple(self.raw.get("deny_apis") or ())

    @property
    def allow_extra_apis(self) -> tuple[str, ...]:
        return tuple(self.raw.get("allow_extra_apis") or ())

    @property
    def tool_rules(self) -> dict[str, tuple[str, ...]]:
        rules: dict[str, tuple[str, ...]] = {}
        if self.raw.get("readonly_post"):
            rules["readonly_post"] = tuple(self.raw["readonly_post"])
        if self.raw.get("dangerous"):
            rules["dangerous"] = tuple(self.raw["dangerous"])
        return rules

    def public_dict(self) -> dict[str, Any]:
        """给前端看的样子：api_key 永不回传，只回"配没配"。"""
        out = {
            "enabled": self.enabled,
            "base_url": self.base_url,
            "model": self.model,
            "temperature": self.temperature,
            "timeout_s": self.timeout_s,
            "max_tool_rounds": self.max_tool_rounds,
            "result_budget_bytes": self.result_budget_bytes,
            "list_row_limit": self.list_row_limit,
            "max_context_chars": self.max_context_chars,
            "allow_write": self.allow_write,
            "require_confirm": self.require_confirm,
            "allow_remote": self.allow_remote,
            "max_api_calls": self.max_api_calls,
            "max_search_calls": self.max_search_calls,
            "legacy_apis": self.legacy_apis,
            "upstream_probe": self.upstream_probe,
            "probe_timeout_s": self.probe_timeout_s,
            "system_hint": self.system_hint,
            "deny_apis": list(self.deny_apis),
            "allow_extra_apis": list(self.allow_extra_apis),
            "api_key_set": bool(self.api_key),
            "api_key_remote_set": bool(self.api_key_remote),
        }
        return out


_cfg_cache: tuple[float, dict] | None = None


def _disk_mtime() -> float:
    from util.core.config import CFG_PATH

    try:
        return os.path.getmtime(CFG_PATH)
    except OSError:
        return 0.0


def ai_config(*, force: bool = False) -> AiConfig:
    """读取 ``[ai]`` 配置，按 config.toml 的修改时间缓存。

    为什么不直接用 ``cfg.get``：``cfg`` 只在启动和点"保存"时 reload，而现场经常是
    **手改 config.toml**（关 allow_remote、换 key）。那样运行中的进程还拿着旧值，
    会出现"文件里明明关了远程调用，接口照样被远程调"这种要命的不一致。

    这里自己按 mtime 重读文件，不去动全局 ``cfg`` —— 别的模块也在用那份数据，
    AI 顺手 reload 会把它们的内存态一起刷掉。
    """
    from util.core.config import cfg

    global _cfg_cache
    mtime = _disk_mtime()
    if _cfg_cache is None or force or _cfg_cache[0] != mtime:
        data: dict | None = None
        try:
            import toml

            from util.core.config import CFG_PATH

            with open(CFG_PATH, "r", encoding="utf-8") as f:
                data = toml.load(f).get("ai")
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict):
            data = cfg.get("ai") or {}  # 文件读不到时退回进程内配置
        _cfg_cache = (mtime, dict(data))
    return AiConfig(raw=dict(_cfg_cache[1]))


def ensure_ai_section() -> bool:
    """把缺失的 [ai] 配置项补进 config.toml，返回是否写了盘。

    设置页的分区是按 config.toml 里**实际存在**的段渲染的，而首次安装只在
    config.toml 不存在时复制一次模板 —— 后续新增的配置段不会自动出现在老机器上。
    不补这一步，现场升级完打开设置就完全看不到「AI 助手」，只能手改文件。
    """
    from util.core.config import cfg

    current = cfg.get("ai")
    merged = dict(DEFAULTS)
    if isinstance(current, dict):
        merged.update(current)  # 用户已写的值优先，只补缺
    if merged == current:
        return False

    cfg.set("ai", merged)
    cfg.save()
    cfg.reload()
    return True
