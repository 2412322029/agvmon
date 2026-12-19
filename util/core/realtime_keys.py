"""实时数据 Redis key 约定：``<项目 id>:<地图代码>:<数据类型>[:<机器人 id>]``。

- 项目 id 作为第一层，天然隔离不同项目；同一 RCS 下的多个项目不会共用快照。
- 地图代码作为第二层，隔离同一项目下的多张地图。
- 进程信息、地图切换提示等非地图数据用 ``<项目 id>:<数据类型>``。

所有读写实时数据的模块都应通过本模块拼 key，避免前缀不一致。
"""

from __future__ import annotations

import time

from util.core.config import cfg, r
from util.core.projects import current_project_id

FALLBACK_MAP = "__all__"
_TAG_TTL_SECONDS = 5.0
_project_tag_cache: str | None = None
_project_tag_at = 0.0


def project_tag(force: bool = False) -> str:
    """当前项目 id（带短时缓存，切换项目后调用 refresh_project_tag）。"""
    global _project_tag_cache, _project_tag_at
    now = time.monotonic()
    if force or not _project_tag_cache or now - _project_tag_at > _TAG_TTL_SECONDS:
        _project_tag_cache = current_project_id() or "default"
        _project_tag_at = now
    return _project_tag_cache


def refresh_project_tag() -> str:
    """切换项目后立即刷新缓存。"""
    return project_tag(force=True)


def normalize_map(map_code=None) -> str:
    """地图代码统一成大写；缺失时回退到 rcms.map_code，再回退 __all__。"""
    code = str(map_code or "").strip()
    if code.lower() == FALLBACK_MAP:
        return FALLBACK_MAP
    if code:
        return code.upper()
    default = str(cfg.get("rcms.map_code") or "").strip()
    if default.lower() == FALLBACK_MAP:
        return FALLBACK_MAP
    return default.upper() if default else FALLBACK_MAP


def map_key(data_type: str, map_code=None, suffix=None) -> str:
    """地图级 key：``<项目 id>:<地图代码>:<类型>[:<机器人 id>]``。"""
    parts = [project_tag(), normalize_map(map_code), str(data_type)]
    if suffix is not None:
        parts.append(str(suffix))
    return ":".join(parts)


def project_key(data_type: str, suffix=None) -> str:
    """项目级 key：``<项目 id>:<类型>[:<机器人 id>]``。"""
    parts = [project_tag(), str(data_type)]
    if suffix is not None:
        parts.append(str(suffix))
    return ":".join(parts)


def robot_map_key(tag: str | None = None) -> str:
    return f"{tag or project_tag()}:ROBOT_MAP"


def set_robot_map(robot_id, map_code, tag: str | None = None) -> None:
    """记录机器人当前所属地图，供跨地图读取时定位。"""
    try:
        r.hset(robot_map_key(tag), str(robot_id), normalize_map(map_code))
    except Exception:
        pass


def get_robot_map(robot_id, tag: str | None = None) -> str:
    try:
        value = r.hget(robot_map_key(tag), str(robot_id))
    except Exception:
        return ""
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "ignore")
    return str(value or "").strip().upper()


def clear_robot_map(robot_id, tag: str | None = None) -> None:
    try:
        r.hdel(robot_map_key(tag), str(robot_id))
    except Exception:
        pass


# 项目/地图级实时数据的所有 key 形态；切换项目时按这些模式清理。
# 同时包含旧版（按 RCS 地址做前缀、没有地图层）的形态，便于升级后一次性清理。
_REALTIME_PATTERNS = (
    "{tag}:*:ROBOT_STATUS",
    "{tag}:ROBOT_STATUS",
    "{tag}:ROBOT_MAP",
    "{tag}:*:ROBOT_PATH:*",
    "{tag}:ROBOT_PATH*",
    "{tag}:*:TASK_INFO_REQ:*",
    "{tag}:TASK_INFO_REQ*",
    "{tag}:*:TRP_BLOCK_CELL:*",
    "{tag}:TRP_BLOCK_CELL*",
    "{tag}:*:BLOCK_CELL*",
    "{tag}:BLOCK_CELL*",
    "{tag}:*:VALID_ROBOT_NUM",
    "{tag}:VALID_ROBOT_NUM",
    "{tag}:*:THROUGHPUT",
    "{tag}:*:AREA_INFO",
    "{tag}:*:CHARGER_STATUS",
    "{tag}:CHARGER_STATUS",
    "{tag}:MAP_SWITCH:*",
    "{tag}:CHARGE_INFO",
    "{tag}:MOVE_TASK",
)


def clear_project_realtime(tag: str | None = None) -> None:
    """删除某个项目的实时快照，不碰 ``<项目 id>:program_info``。"""
    tag = tag or project_tag()
    try:
        keys: set = set()
        for pattern in _REALTIME_PATTERNS:
            keys.update(r.keys(pattern.format(tag=tag)))
        if keys:
            r.delete(*keys)
    except Exception:
        pass


def clear_all_project_keys(tag: str | None = None) -> int:
    """删除某个项目在 Redis 里的全部数据（含 program_info），返回删除数量。"""
    tag = tag or project_tag()
    deleted = 0
    try:
        keys = list(r.scan_iter(match=f"{tag}:*", count=500))
    except Exception:
        try:
            keys = list(r.keys(f"{tag}:*"))
        except Exception:
            return 0
    try:
        if keys:
            deleted = int(r.delete(*keys) or 0)
    except Exception:
        return 0
    return deleted


def stop_project_source(tag: str | None = None) -> bool:
    """停掉某个项目 program_info 里记录的实时数据进程（仅本机、且 PID 仍存活）。"""
    import json
    import socket

    from util.core.process import pid_is_running, terminate_pid

    tag = tag or project_tag()
    try:
        raw = r.get(f"{tag}:program_info")
        if not raw:
            return False
        info = json.loads(raw)
    except Exception:
        return False
    try:
        pid = int(info.get("pid") or 0)
    except (TypeError, ValueError):
        return False
    if not pid or not pid_is_running(pid):
        return False
    hostname = str(info.get("hostname") or "")
    if hostname and hostname != socket.gethostname():
        return False
    return bool(terminate_pid(pid))