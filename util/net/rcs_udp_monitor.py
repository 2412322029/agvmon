"""RCS 4.4 监控 UDP（``RCS$``）报文解析与两种接收模式。

现场 RCS 4.4 的封锁区不在 MQTT 中，而由监控服务通过 UDP ``RCS$`` 报文
（默认 8990）下发。本模块提供两种使用方式：

- 手动刷新：前端点“刷新封锁区”时注册一次接收端，短暂采集 ``type=300``
  的封锁区报文后关闭 socket；结果写入 Redis（不设过期）并缓存到
  ``projects/<项目 id>/cache/block_cells.json``，EXMQ 模式下不再定时采样。
- 常驻实时源（``[realtime] source = "udp"``）：``Udp_info_update`` 保持
  注册状态持续接收，把机器人状态/路径、有效车数、封锁区写入与 EXMQ /
  ZeroMQ 相同的 Redis key，作为不依赖 MQTT 的实时数据来源。

报文头按 4.4.2 实测 80 字节布局解析，并兼容 4.4.5 文档的 72 字节布局。
消息体是 protobuf，数值字段为 sint32/sint64（zigzag 编码），解码后坐标单位
即毫米、角度即度；负值必须按 zigzag 而非简单除以 2 还原。
只做接收和解析，不发送任何 RCS 控制指令。
"""

from __future__ import annotations

import logging
import os
import pathlib
import shutil
import socket
import struct
import threading
import time
import uuid
from datetime import datetime
from urllib.parse import urlsplit

import orjson

from util.codec.dataparse import AlarmType, AmrStatusType
from util.core.config import cfg, r
from util.core.projects import cache_root, project_data_dir
from util.core.process import pid_is_running
from util.core.realtime_keys import (
    clear_robot_map,
    get_robot_map,
    normalize_map,
    project_tag,
    set_robot_map,
)

logger = logging.getLogger(__name__)

BLOCK_CELL_MESSAGE_TYPE = 300
# RCS$ 报文不含车型（MonitorClient::ParseRobotStatus 也没有该字段），而地图监控
# 要按机型类别决定是否显示举升/放下。车型基本不变，直接复用 RCS 机器人列表
# 的磁盘缓存 projects/<项目 id>/cache/devicelist.json（与地图缓存同一套刷新：
# 只有在地图监控里点“重新获取当前拓扑地图”时才回源），实时进程只读本地文件。
ROBOT_TYPE_CACHE_NAME = "devicelist.json"
ROBOT_TYPE_CHECK_SECONDS = 5.0
_robot_types: dict[str, dict[str, str]] = {}
_robot_types_lock = threading.Lock()
_robot_types_mtime: float | None = None
_robot_types_checked_at = 0.0
# RCS 4.4 监控流中的其它消息类型（类型号来自抓包与 MonitorClient trace）
ROBOT_STATUS_MESSAGE_TYPE = 0
ROBOT_PATH_MESSAGE_TYPE = 1
VALID_ROBOT_MESSAGE_TYPE = 2
ROBOT_OFFLINE_MESSAGE_TYPE = 3
TRP_BLOCK_CELL_MESSAGE_TYPE = 5
RCS_TASK_MESSAGE_TYPE = 100
CHARGING_PILE_MESSAGE_TYPE = 200
AREA_INFO_MESSAGE_TYPE = 301
THROUGHPUT_MESSAGE_TYPE = 400

# 10 秒无状态更新判离线（与 MonitorClient 一致）
OFFLINE_TIMEOUT_SECONDS = 10.0
OFFLINE_SWEEP_INTERVAL_SECONDS = 2.0
# 任务/锁格/充电桩/流量的缓存时长
RCS_TASK_TTL_SECONDS = 10
TRP_BLOCK_TTL_SECONDS = 10
CHARGER_STATUS_TTL_SECONDS = 130
THROUGHPUT_TTL_SECONDS = 30
VALID_ROBOT_TTL_SECONDS = 30

DEFAULT_UDP_PORT = 8990
# 每次手动刷新时注册并接收的时长（秒）
POLL_WINDOW_SECONDS = 3.0
# 手动刷新结果的磁盘缓存（项目缓存目录）
BLOCK_CELL_CACHE_NAME = "block_cells.json"
# 采样窗口内重复注册的间隔（防止注册包丢失）
REGISTER_RETRY_SECONDS = 1.5
# 常驻实时源的重复注册间隔：保持监控服务持续向本端推送
SOURCE_REGISTER_INTERVAL_SECONDS = 10.0
REDIS_TTL_SECONDS = 8
# 常驻实时源：每个区域单独一个报文，需要在本端聚合；超过该时间未再出现
# 的区域视为已解除封锁。
BLOCK_CELL_STALE_SECONDS = 10.0
BLOCK_CELL_FLUSH_INTERVAL_SECONDS = 1.0
BLOCK_CELL_TTL_SECONDS = 15
ROBOT_PATH_TTL_SECONDS = 5
MAX_DATAGRAM = 65535
# RCS$ 报文中的坐标单位是 0.5 mm（MonitorClient 会除以 2 得到 mm）
UNITS_PER_METER = 2000.0
# 报文中几乎所有数值都是真实值的 2 倍，按 64 位补码解释后可得到负数
_UINT64_LIMIT = 1 << 64
_SIGN64_LIMIT = 1 << 63

_last_error_log = 0.0
# 复用同一个注册 ID，避免每轮采样在监控服务上堆积新的客户端
_instance_id = str(uuid.uuid4()).upper()


def get_rdstag() -> str:
    """实时数据 Redis 第一层前缀：当前项目 id。"""
    return project_tag()


def _config_target(require_enabled: bool = True) -> tuple[str, int] | None:
    """读取 UDP 监控服务地址；未启用或未配置时返回 None。

    ``require_enabled=False`` 供实时数据源使用：选择 ``source = "udp"`` 本身
    就表示要接收，``rcms.monitor_udp_enabled`` 只约束 EXMQ 模式下的手动刷新。
    """
    host = str(cfg.get_with_reload("rcms.monitor_udp_host") or "").strip()
    enabled = cfg.get_with_reload("rcms.monitor_udp_enabled")
    if enabled is None:
        # 没有显式开关时，只有配置了地址才启动，避免对其它部署产生无意义流量
        enabled = bool(host)
    if require_enabled and not bool(enabled):
        return None
    if not host:
        # 兼容只填 Portal 地址的部署：仍尝试向同一主机的 8990 注册
        host = str(cfg.get_with_reload("rcms.host") or "").strip()
        if "://" in host:
            host = host.split("://", 1)[1]
        host = host.split("/", 1)[0]
    if not host:
        return None
    try:
        port = int(cfg.get_with_reload("rcms.monitor_udp_port") or DEFAULT_UDP_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_UDP_PORT
    if not (0 < port < 65536):
        port = DEFAULT_UDP_PORT
    return host, port


MONITOR_TARGETS_CACHE_SECONDS = 60.0
# 解析失败后保持该时长，避免每个调用方都重新等一次 RCS 连接超时
MONITOR_TARGETS_FAIL_TTL_SECONDS = 60.0
# 自动解析使用短超时：RCS 不可达时不能拖住事件循环 / UDP 接收线程
MONITOR_TARGETS_TIMEOUT_SECONDS = 4.0
# 回源前先做 TCP 探测；端口不通时直接放弃，不再等登录握手超时
MONITOR_TARGETS_PROBE_TIMEOUT_SECONDS = 1.0

_all_targets_cache: tuple[float, dict[str, tuple[str, int]]] | None = None
_all_targets_failed_at = 0.0
_all_targets_lock = threading.Lock()
# 同一时刻只允许一个线程回源解析，其余调用方直接使用缓存
_targets_refresh_lock = threading.Lock()
_monitor_target_api = None
_monitor_target_api_lock = threading.Lock()


def _monitor_target_api_client():
    global _monitor_target_api
    if _monitor_target_api is None:
        with _monitor_target_api_lock:
            if _monitor_target_api is None:
                from util.net.rcs4_api import Rcs4Api

                _monitor_target_api = Rcs4Api(
                    timeout=MONITOR_TARGETS_TIMEOUT_SECONDS
                )
    return _monitor_target_api


def _portal_reachable() -> bool:
    """快速探测 RCS Portal 端口；不可达时跳过自动解析。"""
    host = str(cfg.get_with_reload("rcms.host") or "").strip()
    if not host:
        return False
    if "://" not in host:
        host = "https://" + host
    try:
        parts = urlsplit(host)
        port = parts.port
    except ValueError:
        return False
    if not parts.hostname:
        return False
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    try:
        with socket.create_connection(
            (parts.hostname, port), timeout=MONITOR_TARGETS_PROBE_TIMEOUT_SECONDS
        ):
            return True
    except OSError:
        return False


def _targets_after_failure() -> dict[str, tuple[str, int]]:
    global _all_targets_failed_at
    with _all_targets_lock:
        _all_targets_failed_at = time.monotonic()
        cached = _all_targets_cache
    return dict(cached[1]) if cached else {}


def _resolve_targets_locked() -> dict[str, tuple[str, int]]:
    """回源 RCS 解析 UDP 监控地址；调用方必须持有 _targets_refresh_lock。"""
    global _all_targets_cache, _all_targets_failed_at
    if not _portal_reachable():
        _log_error("RCS Portal 不可达，跳过 UDP 监控地址解析")
        return _targets_after_failure()
    try:
        targets = _monitor_target_api_client().find_map_monitor_targets(
            timeout=MONITOR_TARGETS_TIMEOUT_SECONDS
        )
    except Exception as exc:
        _log_error(f"解析 RCS 各地图 UDP 监控地址失败: {exc}")
        return _targets_after_failure()
    with _all_targets_lock:
        _all_targets_cache = (time.monotonic(), dict(targets))
        _all_targets_failed_at = 0.0
    return targets


def _refresh_targets_in_background() -> None:
    if not _targets_refresh_lock.acquire(blocking=False):
        return
    try:
        _resolve_targets_locked()
    finally:
        _targets_refresh_lock.release()


def resolve_all_monitor_targets(
    *, block: bool = True, force_refresh: bool = False
) -> dict[str, tuple[str, int]]:
    """解析所有 RCS 实例的 UDP 监控地址（地图代码 → host/port）。

    成功结果缓存 ``MONITOR_TARGETS_CACHE_SECONDS``；解析失败缓存
    ``MONITOR_TARGETS_FAIL_TTL_SECONDS``，失败期间不再回源。``block=False``
    时只返回当前缓存并在后台刷新，绝不阻塞调用方（事件循环、UDP 接收循环）。
    """
    now = time.monotonic()
    with _all_targets_lock:
        cached = _all_targets_cache
        failed_at = _all_targets_failed_at
    fresh = bool(cached) and now - cached[0] < MONITOR_TARGETS_CACHE_SECONDS
    failing = bool(failed_at) and now - failed_at < MONITOR_TARGETS_FAIL_TTL_SECONDS
    if not force_refresh and (fresh or failing):
        return dict(cached[1]) if cached else {}

    if not block:
        if _targets_refresh_lock.locked():
            # 已有线程在刷新，不重复起线程
            return dict(cached[1]) if cached else {}
        threading.Thread(
            target=_refresh_targets_in_background,
            name="rcs-udp-targets-refresh",
            daemon=True,
        ).start()
        return dict(cached[1]) if cached else {}

    with _targets_refresh_lock:
        # 等锁期间可能已有线程完成刷新，重新判断一次
        now = time.monotonic()
        with _all_targets_lock:
            cached = _all_targets_cache
            failed_at = _all_targets_failed_at
        if not force_refresh and (
            (cached and now - cached[0] < MONITOR_TARGETS_CACHE_SECONDS)
            or (failed_at and now - failed_at < MONITOR_TARGETS_FAIL_TTL_SECONDS)
        ):
            return dict(cached[1]) if cached else {}
        return _resolve_targets_locked()


def get_configured_targets(
    *, block: bool = True, force_refresh: bool = False
) -> dict[str, tuple[str, int]]:
    """所有需要同时监控的 UDP 地址：地图代码 → (host, port)。

    手工配置了 ``rcms.monitor_udp_host`` 时只监控该地址（键为空字符串），
    否则按 RCS「服务器」页自动解析每张地图对应 RCS 实例的地址。
    ``block=False`` 时自动解析只读缓存并在后台刷新，不会阻塞调用方。
    """
    host = str(cfg.get_with_reload("rcms.monitor_udp_host") or "").strip()
    port_value = cfg.get_with_reload("rcms.monitor_udp_port")
    if host:
        try:
            port = int(port_value) if port_value not in (None, "") else 8990
        except (TypeError, ValueError):
            port = 8990
        return {"": (host, port)}
    targets = resolve_all_monitor_targets(
        block=block, force_refresh=force_refresh
    )
    if targets:
        if port_value not in (None, ""):
            try:
                port = int(port_value)
                targets = {code: (addr[0], port) for code, addr in targets.items()}
            except (TypeError, ValueError):
                pass
        return targets
    fallback = _config_target(require_enabled=False)
    return {"": fallback} if fallback else {}


def _registration_packet(instance_id: str) -> bytes:
    """MonitorClient 同款 72 字节注册包：magic + UUID 字符串 + 0 填充。"""
    raw = b"\x07\x00\x00\x00" + instance_id.encode("ascii")
    return raw + b"\x00" * (72 - len(raw))


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while pos < len(buf):
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            raise ValueError("varint 过长")
    raise ValueError("varint 截断")


def _pb_fields(buf: bytes) -> list[tuple[int, int, object]]:
    """极简 protobuf 解码：只保留字段号、wire type 和值。"""
    fields: list[tuple[int, int, object]] = []
    pos = 0
    while pos < len(buf):
        key, pos = _read_varint(buf, pos)
        field_no = key >> 3
        wire = key & 0x07
        if field_no == 0:
            raise ValueError("非法字段号")
        if wire == 0:
            value, pos = _read_varint(buf, pos)
        elif wire == 1:
            if pos + 8 > len(buf):
                raise ValueError("fixed64 截断")
            value = buf[pos:pos + 8]
            pos += 8
        elif wire == 2:
            size, pos = _read_varint(buf, pos)
            if pos + size > len(buf):
                raise ValueError("length-delimited 截断")
            value = buf[pos:pos + size]
            pos += size
        elif wire == 5:
            if pos + 4 > len(buf):
                raise ValueError("fixed32 截断")
            value = buf[pos:pos + 4]
            pos += 4
        else:
            raise ValueError(f"不支持的 wire type {wire}")
        fields.append((field_no, wire, value))
    return fields


def _signed(value: int) -> int:
    """把 protobuf varint 的 64 位补码还原成有符号整数。"""
    value = int(value) & (_UINT64_LIMIT - 1)
    return value - _UINT64_LIMIT if value >= _SIGN64_LIMIT else value


def _zigzag(value) -> int:
    """protobuf sint32/sint64 zigzag 解码。

    正数 v 编码为 2v，负数 v 编码为 2|v|-1，因此必须用
    ``(v >> 1) ^ -(v & 1)`` 还原；负数角度、-1 的 robot_id 等都依赖它。
    """
    if value is None:
        return 0
    v = int(value) & (_UINT64_LIMIT - 1)
    return (v >> 1) ^ -(v & 1)


def _half(value) -> int:
    """兼容旧调用名：报文数值实际是 protobuf zigzag 编码，不是统一 2 倍。"""
    return _zigzag(value)


def _text(value) -> str:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "ignore").strip("\x00")
    return ""


def _flag(value) -> bool:
    """布尔字段：RCS 可能把 true 编码为 1 或 2，非零即真。"""
    return bool(_signed(int(value))) if value is not None else False


def _parse_rcs_packet(data: bytes) -> dict | None:
    """解析 RCS$ 包头，兼容 80 字节实测布局与 72 字节文档布局。

    80 字节布局偏移 32 起为 ``body_format + 7 个 0``、40 起为时间戳长度；
    72 字节布局偏移 28 为 body_format、32 起为时间戳、40 起为 UUID。
    ``len`` 字段（偏移 18）是整包长度（含包头），仅用于截断校验。
    """
    if len(data) < 72 or data[:4] != b"RCS$":
        return None
    if len(data) >= 80 and data[32] in (0, 1, 2, 3) and data[33:40] == b"\x00" * 7:
        body_format = data[32]
        name = data[48:64]
        body_offset = 80
    elif data[28] in (0, 1, 2, 3) and data[29:32] == b"\x00" * 3:
        body_format = data[28]
        name = data[40:72]
        body_offset = 72
    else:
        body_format = data[32] if len(data) >= 80 else data[28]
        name = data[48:64] if len(data) >= 80 else data[40:72]
        body_offset = 80 if len(data) >= 80 else 72
    msg_type = struct.unpack_from(">H", data, 16)[0]
    declared_len = struct.unpack_from(">H", data, 18)[0]
    end = len(data)
    if body_offset <= declared_len <= len(data):
        end = declared_len
    return {
        "type": msg_type,
        "map_code": _text(data[8:16]),
        "name": _text(name),
        "body_format": body_format,
        "body": data[body_offset:end],
    }


def _parse_block_message(body: bytes) -> tuple[str, list[dict]]:
    """解析 RcsBlockCellMsg，返回 (mapCode, blocks)。

    只保留 blockType == 1 的区域，其他类型的封锁区不参与展示。
    """
    map_code = ""
    blocks: list[dict] = []
    for field_no, wire, value in _pb_fields(body):
        if field_no == 1 and wire == 2:
            map_code = bytes(value).decode("utf-8", "ignore").strip("\x00")
        elif field_no == 4 and wire == 2:
            blocks.append(_parse_block(bytes(value)))
    return map_code, [
        block for block in blocks
        if block.get("areaName") and block.get("blockType") == 1
    ]


def _parse_block(buf: bytes) -> dict:
    raw: dict[str, object] = {}
    int_fields = {
        2: "leftUpPosX",
        3: "leftUpPosY",
        4: "rightDownPosX",
        5: "rightDownPosY",
        6: "blockType",
    }
    for field_no, wire, value in _pb_fields(buf):
        if field_no == 1 and wire == 2:
            raw["areaName"] = bytes(value).decode("utf-8", "ignore").strip("\x00")
        elif wire == 0 and field_no in int_fields:
            # sint32 zigzag 解码后即毫米，不再二次除 2
            raw[int_fields[field_no]] = _zigzag(value)
        elif field_no == 7 and wire == 2:
            raw["remark"] = bytes(value).decode("utf-8", "ignore").strip("\x00")

    x1 = int(raw.get("leftUpPosX") or 0)
    y1 = int(raw.get("leftUpPosY") or 0)
    x2 = int(raw.get("rightDownPosX") or 0)
    y2 = int(raw.get("rightDownPosY") or 0)
    if not any((x1, y1, x2, y2)):
        return {}
    # 对外保留 mm 字段（与 MonitorClient 日志一致），前端使用米制 min/max
    return {
        "areaName": str(raw.get("areaName") or ""),
        "minX": round(min(x1, x2) / 1000, 3),
        "minY": round(min(y1, y2) / 1000, 3),
        "maxX": round(max(x1, x2) / 1000, 3),
        "maxY": round(max(y1, y2) / 1000, 3),
        "leftUpPosX": x1,
        "leftUpPosY": y1,
        "rightDownPosX": x2,
        "rightDownPosY": y2,
        "blockType": int(raw.get("blockType") or 0),
        "remark": str(raw.get("remark") or ""),
    }


def _publish_snapshot(
    rdstag: str,
    map_code: str,
    blocks: list[dict],
    ttl: int | None = REDIS_TTL_SECONDS,
) -> None:
    """写单张地图的封锁区快照；地图之间互不覆盖。"""
    if not map_code:
        return
    map_code = normalize_map(map_code)
    payload = {
        "mapCode": map_code,
        "timestamp": time.time(),
        "blocks": blocks,
    }
    try:
        encoded = orjson.dumps(payload)
        key = f"{rdstag}:{map_code}:BLOCK_CELL"
        # 手动刷新用 ttl=None：结果持久保留，Redis 重启后还有磁盘缓存兜底
        if ttl is None:
            r.set(key, encoded)
        else:
            r.set(key, encoded, ex=ttl)
    except Exception as exc:  # Redis 不可用时不影响 UDP 接收
        _log_error(f"写入封锁区缓存失败: {exc}")


def _clear_snapshot(rdstag: str, map_code: str = "") -> None:
    try:
        if map_code:
            r.delete(f"{rdstag}:{normalize_map(map_code)}:BLOCK_CELL")
            return
        keys = r.keys(f"{rdstag}:*:BLOCK_CELL*")
        if keys:
            r.delete(*keys)
    except Exception:
        pass


def _block_cell_cache_path() -> pathlib.Path:
    target = cache_root() / BLOCK_CELL_CACHE_NAME
    legacy = project_data_dir() / BLOCK_CELL_CACHE_NAME
    # 旧版本把它放在 data/，首次读取时顺手迁到 cache/
    try:
        if legacy.exists() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(legacy), str(target))
    except Exception:
        pass
    return target


def migrate_block_cell_cache() -> None:
    """启动时把旧版本 data/block_cells.json 迁到 cache/。"""
    _block_cell_cache_path()


def _load_block_cell_cache() -> dict:
    try:
        data = orjson.loads(_block_cell_cache_path().read_bytes())
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _save_block_cell_cache(by_map: dict[str, dict]) -> None:
    payload: dict = {
        "updatedAt": time.time(),
        "byMap": by_map,
    }
    path = _block_cell_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(orjson.dumps(payload))
        tmp.replace(path)
    except Exception as exc:
        _log_error(f"写入封锁区磁盘缓存失败: {exc}")


def get_block_cells_all(rdstag: str | None = None) -> dict[str, dict]:
    """读取所有地图的封锁区快照：地图代码 → 快照。

    以磁盘缓存为底（手动刷新时按地图持久化），Redis 里的快照（常驻 UDP 源
    或较新的手动刷新结果）按地图覆盖上去；地图之间互不影响。
    """
    tag = rdstag or get_rdstag()
    result: dict[str, dict] = {}
    cached = _load_block_cell_cache().get("byMap")
    if isinstance(cached, dict):
        result = {
            str(code): snap for code, snap in cached.items()
            if isinstance(snap, dict)
        }
    try:
        for key in r.keys(f"{tag}:*:BLOCK_CELL*"):
            name = key.decode("utf-8") if isinstance(key, (bytes, bytearray)) else str(key)
            parts = name.split(":")
            # <项目 id>:<地图代码>:BLOCK_CELL；兼容旧格式 <tag>:BLOCK_CELL:<map>
            if len(parts) >= 3 and parts[2] == "BLOCK_CELL":
                map_code = parts[1]
            elif len(parts) >= 3 and parts[1] == "BLOCK_CELL":
                map_code = parts[2]
            else:
                map_code = parts[-1]
            if not map_code:
                continue
            raw = r.get(key)
            if not raw:
                continue
            data = orjson.loads(raw)
            if isinstance(data, dict):
                result[map_code] = data
    except Exception:
        pass
    return result


def _log_error(message: str) -> None:
    global _last_error_log
    now = time.time()
    if now - _last_error_log >= 30:
        _last_error_log = now
        logger.warning(message)


def _robot_type_cache_path() -> pathlib.Path:
    """当前项目缓存里的 devicelist（与 RcmsApi.cache_data 同一位置）。"""
    return cache_root() / ROBOT_TYPE_CACHE_NAME


def _load_robot_types(force: bool = False) -> None:
    """读取车型缓存；文件未变化时跳过，不产生 RCS 请求。"""
    global _robot_types_mtime, _robot_types_checked_at
    now = time.monotonic()
    if not force and now - _robot_types_checked_at < ROBOT_TYPE_CHECK_SECONDS:
        return
    _robot_types_checked_at = now
    path = _robot_type_cache_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return
    if not force and mtime == _robot_types_mtime:
        return
    try:
        items = orjson.loads(path.read_bytes())
    except Exception as exc:
        _log_error(f"读取车型缓存失败: {exc}")
        return
    mapping: dict[str, dict[str, str]] = {}
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code") or item.get("amrCode") or "").strip()
            if not code:
                continue
            mapping[code] = {
                "amr_name": str(item.get("name") or ""),
                "amr_type": str(item.get("typeCode") or ""),
                "amr_type_name": str(item.get("typeName") or ""),
                "amr_category": str(item.get("amrCategory") or ""),
            }
    with _robot_types_lock:
        _robot_types.clear()
        _robot_types.update(mapping)
    _robot_types_mtime = mtime


def _with_robot_type(record: dict) -> dict:
    """给机器人状态补上 amr_name / amr_type / amr_type_name / amr_category。"""
    robot_id = str(record.get("RobotId") or "")
    if not robot_id:
        return record
    _load_robot_types()
    with _robot_types_lock:
        info = dict(_robot_types.get(robot_id) or {})
    for key, value in info.items():
        if value and not record.get(key):
            record[key] = value
    return record


def _poll_once(host: str, port: int, window: float) -> dict[str, dict] | None:
    """注册一次接收端，采集 window 秒内的封锁区报文。

    同一地址可能承载多张地图，按报文里的地图代码分别成快照，返回
    ``{地图代码: 快照}``。窗口内没有收到任何 BlockCell 报文时返回 None
    （此时保留 Redis 中的旧快照，等待下一轮采样）。
    """
    packet = _registration_packet(_instance_id)
    snapshots: dict[str, dict[str, dict]] = {}
    map_code = ""
    saw_message = False
    deadline = time.monotonic() + max(window, 0.5)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
        except OSError:
            pass
        sock.bind(("0.0.0.0", 0))
        sock.settimeout(0.5)
        sock.sendto(packet, (host, port))
        last_register = time.monotonic()

        while time.monotonic() < deadline:
            now = time.monotonic()
            if now - last_register >= REGISTER_RETRY_SECONDS:
                sock.sendto(packet, (host, port))
                last_register = now
            try:
                data, _addr = sock.recvfrom(MAX_DATAGRAM)
            except socket.timeout:
                continue
            if len(data) < 72 or not data.startswith(b"RCS$"):
                continue
            packet = _parse_rcs_packet(data)
            if not packet or packet["type"] != BLOCK_CELL_MESSAGE_TYPE:
                continue
            header_map = packet["map_code"]
            try:
                body_map, blocks = _parse_block_message(packet["body"])
            except Exception as exc:
                _log_error(f"解析封锁区报文失败: {exc}")
                continue
            saw_message = True
            current_map = (body_map or header_map or "").strip().upper()
            if current_map:
                map_code = current_map
            for block in blocks:
                snapshots.setdefault(current_map, {})[block["areaName"]] = block
    finally:
        try:
            sock.close()
        except OSError:
            pass

    if not saw_message:
        return None
    if not snapshots:
        # 报文收到了但没有可见区域（例如只剩 _ctu 区域）：返回空快照覆盖旧数据
        snapshots[map_code] = {}
    timestamp = time.time()
    return {
        code: {
            "mapCode": code,
            "timestamp": timestamp,
            "blocks": [by_name[name] for name in sorted(by_name)],
        }
        for code, by_name in snapshots.items()
    }


def refresh_block_cells(*, force_refresh: bool = True) -> dict:
    """前端手动刷新：立即采样一次封锁区，写入 Redis 与项目磁盘缓存。

    EXMQ 模式的实时进程不再定时采样；前端触发本函数即可。采样失败时保留
    上一次的 Redis/磁盘快照，不清空。
    """
    enabled = cfg.get_with_reload("rcms.monitor_udp_enabled")
    if enabled is False:
        return {
            "success": False,
            "message": "封锁区手动刷新已关闭（rcms.monitor_udp_enabled）",
            "data": {},
        }

    targets = get_configured_targets(block=True, force_refresh=force_refresh)
    if not targets:
        return {
            "success": False,
            "message": "未配置或未解析到 RCS 封锁区 UDP 地址",
            "data": {},
        }

    # 多张地图可能共用同一台 RCS 实例，按地址去重
    unique: dict[tuple[str, int], str] = {}
    for code, address in sorted(targets.items()):
        unique.setdefault(address, code)

    rdstag = get_rdstag()
    by_map: dict[str, dict] = {}
    errors: list[str] = []
    for (host, port), map_code in unique.items():
        try:
            payloads = _poll_once(host, port, POLL_WINDOW_SECONDS)
        except Exception as exc:
            logger.warning("手动刷新封锁区失败 %s:%s: %s", host, port, exc)
            errors.append(f"{host}:{port} 采样失败")
            continue
        if payloads is None:
            errors.append(f"{host}:{port} 未收到封锁区报文")
            continue
        for sampled_code, payload in payloads.items():
            code = (sampled_code or str(map_code or "")).strip().upper()
            key = code or "__all__"
            payload["mapCode"] = key
            by_map[key] = payload
            _publish_snapshot(rdstag, key, payload.get("blocks") or [], ttl=None)

    if by_map:
        # 只替换本次采样到的地图，其他地图的缓存保持不变
        cached = _load_block_cell_cache().get("byMap")
        merged = dict(cached) if isinstance(cached, dict) else {}
        merged.update(by_map)
        _save_block_cell_cache(merged)
        message = "封锁区已刷新"
    else:
        message = "未收到封锁区报文，保留上次缓存"
    if errors:
        message += "；" + "；".join(errors)
    # 返回当前完整快照（含未参与本次采样的地图），避免前端只拿到部分地图
    current = get_block_cells_all() or by_map
    return {
        "success": bool(by_map),
        "message": message,
        "data": current,
        "sampled": len(unique),
    }


def get_block_cells(rdstag: str | None = None, map_code: str | None = None) -> dict:
    """读取指定地图（默认 rcms.map_code）的封锁区快照。"""
    code = str(map_code or cfg.get("rcms.map_code") or "").strip().upper()
    if not code:
        return {}
    for key, snapshot in get_block_cells_all(rdstag).items():
        if str(key).strip().upper() == code and isinstance(snapshot, dict):
            return snapshot
    return {}


# ---------------------------------------------------------------------------
# 常驻实时数据源（[realtime] source = "udp"）
# ---------------------------------------------------------------------------
OFFLINE_STATUS_TEXT = "离线"
# 同时监控多张地图时，旧地图会持续上报已切走车辆的离线；若该车在新地图
# 上仍是新鲜在线状态，忽略旧地图的离线报文。
OFFLINE_OVERRIDE_SECONDS = 10.0
# 离线归属冲突时查询 RCS 的缓存时间（秒）
OFFLINE_ROBOT_MAP_CACHE_SECONDS = 60.0
_offline_robot_map_cache: dict[str, tuple[float, str]] = {}
# 状态按 WebSocket 高频位置推送频率写入 Redis；路径变化较慢，保持每秒一次
STATUS_WRITE_INTERVAL_SECONDS = 0.2
PATH_WRITE_INTERVAL_SECONDS = 0.9

source_msg_dict = {
    "ROBOT_STATUS": 0,
    "ROBOT_OFFLINE": 0,
    "ROBOT_PATH": 0,
    "BLOCK_CELL": 0,
    "VALID_ROBOT_NUM": 0,
    "TRP_BLOCK_CELL": 0,
    "RCS_TASK": 0,
    "CHARGER_STATUS": 0,
    "AREA_INFO": 0,
    "THROUGHPUT": 0,
    "UDP_MESSAGES": 0,
    "UDP_ERRORS": 0,
}
_source_counter_lock = threading.Lock()


def _bump(key: str, count: int = 1) -> None:
    with _source_counter_lock:
        source_msg_dict[key] = source_msg_dict.get(key, 0) + count


def _parse_robot_status_msg(body: bytes) -> dict | None:
    """解析 type=0 的完整机器人状态（MonitorClient::ParseRobotStatus）。

    字段号与抓包一一对应；数值均为 protobuf sint32（zigzag），解码后即
    毫米 / 度 / 整数编号。
    """
    raw: dict[int, object] = {}
    for field_no, wire, value in _pb_fields(body):
        raw[field_no] = value

    robot_id = _half(raw.get(2))
    if robot_id <= 0:
        return None

    status_code = _half(raw.get(10))
    status_text, abnormal = AmrStatusType(str(status_code), "1")
    alarm_main = _half(raw.get(11))
    alarm_sub = _half(raw.get(12))
    alarm = (
        AlarmType(f"{alarm_main}-{alarm_sub}")
        if alarm_sub
        else AlarmType(str(alarm_main))
    )

    pod_id = ""
    pod = {
        "id": None,
        "bind": 0,
        "podDir": 0,
        "bindRobot": 0,
        "liftPodStatus": 0,
        "liftHeight": 0,
    }
    pod_raw = raw.get(34)
    if isinstance(pod_raw, (bytes, bytearray)):
        pod_fields: dict[int, object] = {}
        for pf, pw, pv in _pb_fields(bytes(pod_raw)):
            pod_fields[pf] = pv
        pod_id = _text(pod_fields.get(1))
        lift_status = _half(pod_fields.get(6))
        pod = {
            "id": pod_id or None,
            # 兼容旧字段：bind 取举升/绑定状态，前端据此判断是否背货
            "bind": lift_status,
            "podDir": _half(pod_fields.get(2)),
            "bindRobot": _half(pod_fields.get(4)),
            "liftPodStatus": lift_status,
            "liftHeight": _half(pod_fields.get(7)),
        }

    direction = _half(raw.get(7))
    now = time.time()
    return {
        "type": "ROBOT_STATUS",
        "source": "udp",
        "map_code": _text(raw.get(1)),
        "RobotId": str(robot_id),
        "ip": _text(raw.get(3)),
        "position": {
            "x": _half(raw.get(4)),
            "y": _half(raw.get(5)),
            "h": direction,
        },
        "load_status": 0,
        "direction": direction,
        "battery": _half(raw.get(22)),
        "soh": 0,
        "speed": _half(raw.get(9)),
        "status": status_text,
        "status_code": status_code,
        "abnormal": abnormal,
        "alarm": alarm,
        "stop": _flag(raw.get(13)),
        "stay": _flag(raw.get(14)),
        "tgt_distance": _half(raw.get(15)),
        "remove": _flag(raw.get(16)),
        "change": _flag(raw.get(17)),
        "version": _half(raw.get(18)),
        "roller_status_code": 0,
        "pod": pod,
        "time": now,
        "online": "1",
        # ---- UDP 额外字段（前端忽略未知字段） ----
        "height": _half(raw.get(6)),
        "weight": _half(raw.get(8)),
        "alarm_main": alarm_main,
        "alarm_sub": alarm_sub,
        "battery_voltage": _half(raw.get(23)),
        "battery_in_current": _half(raw.get(24)),
        "battery_out_current": _half(raw.get(25)),
        "battery_current": _half(raw.get(25)),
        "battery_temp": _half(raw.get(26)),
        "battery_min_cell_voltage": _half(raw.get(27)),
        "battery_max_cell_voltage": _half(raw.get(28)),
        "battery_capacity": _half(raw.get(29)),
        "shutdown_end": _half(raw.get(30)),
        "shutdown_status": _half(raw.get(31)),
        "task_uuid": _text(raw.get(32)),
        "actuator_index": _half(raw.get(33)),
        "tgt_x": _half(raw.get(38)),
        "tgt_y": _half(raw.get(39)),
        "tgt_id": _half(raw.get(40)),
        "tgt_offset_x": _half(raw.get(41)),
        "tgt_offset_y": _half(raw.get(42)),
        "congestion_root_amr_id": _half(raw.get(43)),
        "congestion_leaf_amr_count": _half(raw.get(44)),
        "union_bind_robot_id": _text(raw.get(46)),
        "union_bind_robot_status": _half(raw.get(47)),
        "tgt_height": _half(raw.get(48)),
        "source_protocol": "udp",
        "received_at": now,
    }


def _parse_robot_offline_msg(body: bytes) -> list[dict]:
    """解析 type=3 的机器人离线状态（MonitorClient::ParseRobotOffline）。"""
    map_code = ""
    entries: list[bytes] = []
    for field_no, wire, value in _pb_fields(body):
        if field_no == 1 and wire == 2:
            map_code = _text(value)
        elif field_no == 3 and wire == 2:
            entries.append(bytes(value))

    robots: list[dict] = []
    for entry in entries:
        info: dict[int, object] = {}
        for field_no, wire, value in _pb_fields(entry):
            info[field_no] = value
        robot_id = _half(info.get(1))
        if robot_id <= 0:
            continue
        robots.append(
            {
                "map_code": map_code,
                "robot_id": robot_id,
                "status_code": _half(info.get(2)),
                "position": {
                    "x": _half(info.get(3)),
                    "y": _half(info.get(4)),
                },
                "direction": _half(info.get(5)),
                "battery": _half(info.get(6)),
                "remove": _flag(info.get(7)),
                "never_online": _flag(info.get(8)),
            }
        )
    return robots


def _parse_robot_path_msg(body: bytes) -> tuple[str, int, int, list[dict]]:
    """解析 type=1 的机器人路径（MonitorClient::ParseRobotPath）。

    每段带贝塞尔控制点（f4）时按顺序展开控制点，否则使用段端点。
    """
    map_code = ""
    robot_id = 0
    path_num = 0
    points: list[dict] = []
    for field_no, wire, value in _pb_fields(body):
        if field_no == 1 and wire == 2:
            map_code = _text(value)
        elif field_no == 2 and wire == 0:
            robot_id = _half(value)
        elif field_no == 3 and wire == 0:
            path_num = _half(value)
        elif field_no == 4 and wire == 2:
            seg: dict[int, object] = {}
            ctrl: list[bytes] = []
            for pf, pw, pv in _pb_fields(bytes(value)):
                if pf == 4 and pw == 2:
                    ctrl.append(bytes(pv))
                else:
                    seg[pf] = pv
            end_x = _half(seg.get(1))
            end_y = _half(seg.get(2))
            end_th = _half(seg.get(3))
            if ctrl:
                for cbuf in ctrl:
                    point: dict = {}
                    for cf, cw, cv in _pb_fields(cbuf):
                        if cf == 1 and cw == 0:
                            point["@x"] = _half(cv)
                        elif cf == 2 and cw == 0:
                            point["@y"] = _half(cv)
                    if "@x" in point and "@y" in point:
                        points.append(point)
                if end_x or end_y:
                    last = points[-1] if points else {}
                    if last.get("@x") != end_x or last.get("@y") != end_y:
                        points.append({"@x": end_x, "@y": end_y, "@th": end_th})
                    else:
                        last["@th"] = end_th
            elif end_x or end_y:
                points.append({"@x": end_x, "@y": end_y, "@th": end_th})
    return map_code, robot_id, path_num, points


def _parse_valid_robot_msg(body: bytes) -> int:
    """解析 type=2 的有效机器人数量（MonitorClient 的 VALID_AMR）。"""
    for field_no, wire, value in _pb_fields(body):
        if field_no == 2 and wire == 0:
            return _half(value)
    return 0


def _parse_trp_block_msg(body: bytes) -> tuple[str, int, list[dict]]:
    """解析 type=5 的动态锁格/TRP 封锁（MonitorClient::ParseTrpBlockCell）。"""
    map_code = ""
    robot_id = 0
    blocks: list[dict] = []
    for field_no, wire, value in _pb_fields(body):
        if field_no == 1 and wire == 2:
            map_code = _text(value)
        elif field_no == 2 and wire == 0:
            robot_id = _half(value)
        elif field_no == 4 and wire == 2:
            raw: dict[int, object] = {}
            for bf, bw, bv in _pb_fields(bytes(value)):
                if bw == 0:
                    raw[bf] = bv
            if not raw:
                continue
            blocks.append(
                {
                    "@form": _half(raw.get(1)),
                    "@length": _half(raw.get(2)),
                    "@width": _half(raw.get(3)),
                    "@x": _half(raw.get(4)),
                    "@y": _half(raw.get(5)),
                    "@theta": _half(raw.get(6)),
                    "@reqType": _half(raw.get(7)),
                    "@thetaEnd": _half(raw.get(8)),
                }
            )
    return map_code, robot_id, blocks


_TASK_STATUS_LABELS = {
    "0": "未完成",
    "1": "完成",
    "2": "取消",
    "7": "挂起",
    "8": "挂起",
    "10": "非法",
}


def _parse_rcs_task_msg(body: bytes) -> dict | None:
    """解析 type=100 的 RCS 任务（MonitorClient::ParseRcsTask）。"""
    raw: dict[int, object] = {}
    for field_no, wire, value in _pb_fields(body):
        raw[field_no] = value
    robot_id = _half(raw.get(5))
    if robot_id <= 0:
        return None
    map_code = _text(raw.get(1))
    task_status = _half(raw.get(9))
    sub_action = _half(raw.get(11))
    action_text = AmrStatusType(str(sub_action), "2")[0]
    task_uuid = _text(raw.get(2))
    return {
        "type": "TASK_INFO_REQ",
        "source": "udp",
        "map_code": map_code,
        "RobotId": str(robot_id),
        "TaskId": task_uuid,
        "TaskUuid": task_uuid,
        "GroupId": _half(raw.get(3)),
        "RollerIndex": _half(raw.get(4)),
        "Battery": _half(raw.get(6)),
        "Mile": _half(raw.get(7)),
        "Weight": _half(raw.get(8)),
        "TaskStatus": task_status,
        "TaskStatusText": _TASK_STATUS_LABELS.get(str(task_status), str(task_status)),
        "SubTaskId": _half(raw.get(10)),
        "SubTaskType": sub_action,
        "TaskType": sub_action,
        "ActionType": sub_action,
        "ActionTypeText": action_text,
        "SubTargetX": _half(raw.get(12)),
        "SubTargetY": _half(raw.get(13)),
        "PodId": _text(raw.get(14)),
        "PodDir": _half(raw.get(15)),
        "Status": _half(raw.get(16)),
        "received_at": time.time(),
    }


def _parse_charger_msg(body: bytes) -> tuple[str, list[dict]]:
    """解析 type=200 的充电桩状态（MonitorClient::ParseChargingPileStatus）。"""
    map_code = ""
    entries: list[bytes] = []
    for field_no, wire, value in _pb_fields(body):
        if field_no == 1 and wire == 2:
            map_code = _text(value)
        elif field_no == 2 and wire == 0:
            pass
        elif field_no == 3 and wire == 2:
            entries.append(bytes(value))
    chargers: list[dict] = []
    for buf in entries:
        raw: dict[int, object] = {}
        strings: dict[int, str] = {}
        for field_no, wire, value in _pb_fields(buf):
            if wire == 2:
                strings[field_no] = _text(value)
            elif wire == 0:
                raw[field_no] = value
        charger_id = _half(raw.get(1))
        ip = strings.get(2, "")
        if not charger_id and not ip:
            continue
        chargers.append(
            {
                "chargerId": charger_id,
                "id": str(charger_id),
                "ip": ip,
                "chargerType": _half(raw.get(3)),
                "posX": _half(raw.get(4)),
                "posY": _half(raw.get(5)),
                "register": _flag(raw.get(6)),
                "online": _flag(raw.get(7)),
                "mode": _half(raw.get(8)),
                "fullCharge": _flag(raw.get(9)),
                "exclude": _flag(raw.get(10)),
                "robotId": _half(raw.get(11)),
                "voltage": _half(raw.get(12)),
                "amphere": _half(raw.get(13)),
                "ratedVoltage": _half(raw.get(14)),
                "singleChargeTime": _half(raw.get(15)),
                "singleChargeBattery": _half(raw.get(16)),
                "temperature": _half(raw.get(17)),
                "battery": _half(raw.get(18)),
                "capacity": _half(raw.get(19)),
                "status": _half(raw.get(20)),
                "wifiOnline": _flag(raw.get(21)),
                "taskUuid": strings.get(22, ""),
                "batCount": _half(raw.get(23)),
            }
        )
    return map_code, chargers


def _parse_throughput_msg(body: bytes) -> tuple[str, int]:
    """解析 type=400 的发布流量（MonitorClient::ParsePublishFlow）。"""
    map_code = ""
    throughput = 0
    for field_no, wire, value in _pb_fields(body):
        if field_no == 1 and wire == 2:
            map_code = _text(value)
        elif field_no == 2 and wire == 0:
            throughput = _half(value)
    return map_code, throughput


def _write_robot_status(rdstag: str, record: dict) -> None:
    record = _with_robot_type(record)
    robot_id = str(record.get("RobotId") or "-1")
    map_code = normalize_map(record.get("map_code"))
    try:
        previous_map = get_robot_map(robot_id, rdstag)
        if previous_map and previous_map != map_code:
            # 车辆切到新地图后清掉旧地图的同 id 记录，避免广播时两边的快照打架
            r.hdel(f"{rdstag}:{previous_map}:ROBOT_STATUS", robot_id)
        r.hset(
            f"{rdstag}:{map_code}:ROBOT_STATUS",
            robot_id,
            orjson.dumps(record),
        )
        set_robot_map(robot_id, map_code, rdstag)
    except Exception as exc:
        _log_error(f"写入机器人状态失败: {exc}")


def _read_robot_status(rdstag: str, robot_id: str, map_code: str | None = None) -> dict | None:
    """读取机器人状态；未指定地图时先查 ROBOT_MAP，再退回遍历所有地图。"""
    try:
        if map_code:
            raw = r.hget(f"{rdstag}:{normalize_map(map_code)}:ROBOT_STATUS", robot_id)
            return orjson.loads(raw) if raw else None
        current_map = get_robot_map(robot_id, rdstag)
        if current_map:
            raw = r.hget(f"{rdstag}:{current_map}:ROBOT_STATUS", robot_id)
            if raw:
                return orjson.loads(raw)
        for key in r.keys(f"{rdstag}:*:ROBOT_STATUS"):
            raw = r.hget(key, robot_id)
            if raw:
                return orjson.loads(raw)
    except Exception:
        pass
    return None


def _rcs_robot_map(robot_id: str) -> str:
    """RCS 中的车辆归属地图（离线报文冲突时用于判定，带缓存）。"""
    now = time.monotonic()
    cached = _offline_robot_map_cache.get(robot_id)
    if cached and now - cached[0] < OFFLINE_ROBOT_MAP_CACHE_SECONDS:
        return cached[1]
    map_code = ""
    try:
        robot = _monitor_target_api_client().query_robot(str(robot_id)) or {}
        map_code = str(robot.get("mapCode") or "").strip().upper()
    except Exception:
        map_code = ""
    _offline_robot_map_cache[robot_id] = (now, map_code)
    return map_code


def _write_robot_offline(rdstag: str, item: dict) -> None:
    robot_id = str(item["robot_id"])
    try:
        current = _read_robot_status(rdstag, robot_id)
        if isinstance(current, dict) and current:
            current_map = str(current.get("map_code") or "").strip().upper()
            offline_map = str(item.get("map_code") or "").strip().upper()
            if current_map and offline_map and current_map != offline_map:
                fresh = (
                    time.time() - float(current.get("received_at") or 0)
                    < OFFLINE_OVERRIDE_SECONDS
                )
                if str(current.get("online")) == "1" and fresh:
                    return
                # 两张地图同时上报离线时，以 RCS 中车辆归属的地图为准
                assigned = _rcs_robot_map(robot_id)
                if assigned and assigned != offline_map:
                    return
    except Exception:
        pass
    now = time.time()
    record = {
        "type": "ROBOT_STATUS",
        "source": "udp",
        "map_code": item.get("map_code") or "",
        "RobotId": str(item["robot_id"]),
        "ip": "",
        "position": {
            "x": item["position"]["x"],
            "y": item["position"]["y"],
            "h": item.get("direction", 0),
        },
        "load_status": 0,
        "direction": item.get("direction", 0),
        "battery": item.get("battery", 0),
        "soh": 0,
        "speed": 0,
        "status": OFFLINE_STATUS_TEXT,
        "status_code": item.get("status_code", 0),
        "abnormal": False,
        "alarm": AlarmType("0"),
        "stop": False,
        "stay": False,
        "tgt_distance": 0,
        "remove": item.get("remove", False),
        "change": False,
        "version": 0,
        "roller_status_code": 0,
        "pod": {"id": None, "bind": 0},
        "time": now,
        "online": "0",
        "never_online": item.get("never_online", False),
        "source_protocol": "udp",
        "received_at": now,
    }
    _write_robot_status(rdstag, record)


def _map_switch_hint(rdstag: str, robot_id: int) -> str:
    """读取切换地图后写入的目标地图。

    UDP 监控流只覆盖一张地图，切换地图后旧地图的离线列表会持续包含该车；
    有提示时忽略旧地图的离线报文，避免把新地图上的在线状态覆盖成离线。
    """
    try:
        raw = r.get(f"{rdstag}:MAP_SWITCH:{robot_id}")
        if not raw:
            return ""
        info = orjson.loads(raw)
        return str(info.get("map") or "").strip().upper()
    except Exception:
        return ""


def _cleanup_program_info(program_info_key: str, pid: int) -> None:
    try:
        raw = r.get(program_info_key)
        if not raw:
            return
        info = orjson.loads(raw)
        if info.get("pid") == pid:
            r.delete(program_info_key)
    except Exception:
        pass


def _write_trp_block_cells(
    rdstag: str, map_code: str, robot_id: int, blocks: list[dict]
) -> None:
    """写入单台车（或 -2 道路封锁）的动态锁格快照。"""
    key = f"{rdstag}:{normalize_map(map_code)}:TRP_BLOCK_CELL:{robot_id}"
    try:
        if not blocks:
            r.delete(key)
            return
        payload = {
            "type": "TRP_BLOCK_CELL",
            "RobotId": str(robot_id),
            "map_code": normalize_map(map_code),
            "Blocks": blocks,
            "received_at": time.time(),
        }
        r.set(key, orjson.dumps(payload), ex=TRP_BLOCK_TTL_SECONDS)
    except Exception as exc:
        _log_error(f"写入动态锁格失败: {exc}")


def _sweep_stale_robots(rdstag: str, now: float) -> None:
    """超过 10 秒未收到状态更新的 UDP 在线车判离线（与 MonitorClient 一致）。"""
    try:
        keys = r.keys(f"{rdstag}:*:ROBOT_STATUS")
    except Exception:
        return
    for key in keys:
        name = (
            key.decode("utf-8", "ignore")
            if isinstance(key, (bytes, bytearray))
            else str(key)
        )
        parts = name.split(":")
        map_code = parts[1] if len(parts) >= 3 and parts[2] == "ROBOT_STATUS" else ""
        try:
            entries = r.hgetall(key)
        except Exception:
            continue
        for robot_key, raw in entries.items():
            robot_id = (
                robot_key.decode("utf-8", "ignore")
                if isinstance(robot_key, (bytes, bytearray))
                else str(robot_key)
            )
            if not robot_id.isdigit():
                continue
            try:
                record = orjson.loads(raw)
            except Exception:
                continue
            if not isinstance(record, dict):
                continue
            if str(record.get("online")) != "1":
                continue
            if (
                str(record.get("source_protocol") or record.get("source") or "")
                != "udp"
            ):
                continue
            try:
                last = float(record.get("received_at") or record.get("time") or 0)
            except (TypeError, ValueError):
                last = 0.0
            if not last or now - last <= OFFLINE_TIMEOUT_SECONDS:
                continue
            current_map = str(record.get("map_code") or map_code or "").strip().upper()
            hint = _map_switch_hint(rdstag, int(robot_id))
            if hint and hint != current_map:
                continue
            pos = record.get("position") if isinstance(record.get("position"), dict) else {}
            try:
                item = {
                    "map_code": record.get("map_code") or map_code,
                    "robot_id": int(robot_id),
                    "status_code": record.get("status_code", 0),
                    "position": {
                        "x": pos.get("x", 0) or 0,
                        "y": pos.get("y", 0) or 0,
                    },
                    "direction": record.get("direction", 0) or 0,
                    "battery": record.get("battery", 0) or 0,
                    "remove": bool(record.get("remove")),
                    "never_online": False,
                }
            except (TypeError, ValueError):
                continue
            _write_robot_offline(rdstag, item)


def _run_udp_source(
    initial_targets: dict[str, tuple[str, int]],
    rdstag: str,
    stop_event: threading.Event,
) -> None:
    packet = _registration_packet(_instance_id)
    last_register = 0.0
    last_data = time.monotonic()
    # 首轮先攒满一个刷新周期再写，避免开局只推送第一个区域
    last_flush = time.monotonic()
    last_sweep = time.monotonic()
    last_write: dict[tuple[str, int], float] = {}
    # (mapCode, areaName) -> (最后出现时间, 区域)
    block_snapshot: dict[tuple[str, str], tuple[float, dict]] = {}

    def can_write(key: tuple[str, int], interval: float | None = None) -> bool:
        now = time.monotonic()
        if now - last_write.get(key, 0.0) < (
            STATUS_WRITE_INTERVAL_SECONDS if interval is None else interval
        ):
            return False
        last_write[key] = now
        return True

    def targets_text(items: dict[str, tuple[str, int]]) -> str:
        return ", ".join(
            f"{code or '默认'}={host}:{port}"
            for code, (host, port) in sorted(items.items())
        )

    def unique_addresses(items: dict[str, tuple[str, int]]) -> set[tuple[str, int]]:
        return set(items.values())

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    targets = dict(initial_targets)
    try:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        except OSError:
            pass
        sock.bind(("0.0.0.0", 0))
        sock.settimeout(1.0)
        for address in unique_addresses(targets):
            sock.sendto(packet, address)
        last_register = time.monotonic()
        logger.info(
            "RCS UDP 实时数据源启动: %s（本地端口 %s）",
            targets_text(targets),
            sock.getsockname()[1],
        )

        while not stop_event.is_set():
            now = time.monotonic()
            if now - last_sweep >= OFFLINE_SWEEP_INTERVAL_SECONDS:
                last_sweep = now
                _sweep_stale_robots(rdstag, time.time())
            if now - last_register >= SOURCE_REGISTER_INTERVAL_SECONDS:
                refreshed = get_configured_targets(block=False)
                if refreshed and refreshed != targets:
                    logger.info(
                        "RCS UDP 监控地址已更新: %s",
                        targets_text(refreshed),
                    )
                    targets = refreshed
                for address in unique_addresses(targets):
                    sock.sendto(packet, address)
                last_register = now
            try:
                data, _addr = sock.recvfrom(MAX_DATAGRAM)
            except socket.timeout:
                if time.monotonic() - last_data >= 60:
                    _log_error(
                        f"未收到 RCS$ 监控报文（{targets_text(targets)}），继续尝试注册"
                    )
                continue
            except OSError:
                break
            packet_info = _parse_rcs_packet(data)
            if not packet_info:
                continue

            last_data = time.monotonic()
            _bump("UDP_MESSAGES")
            msg_type = packet_info["type"]
            body = packet_info["body"]
            header_map = packet_info["map_code"]
            try:
                if msg_type == ROBOT_STATUS_MESSAGE_TYPE:
                    record = _parse_robot_status_msg(body)
                    if record and can_write(("status", int(record["RobotId"]))):
                        robot_id = int(record["RobotId"])
                        hint_map = _map_switch_hint(rdstag, robot_id)
                        record_map = str(record.get("map_code") or "").strip().upper()
                        if not hint_map or hint_map == record_map:
                            if hint_map:
                                # 实时流已在新地图上确认该车，切换提示不再需要
                                try:
                                    r.delete(f"{rdstag}:MAP_SWITCH:{robot_id}")
                                except Exception:
                                    pass
                            _write_robot_status(rdstag, record)
                    _bump("ROBOT_STATUS")
                elif msg_type == ROBOT_OFFLINE_MESSAGE_TYPE:
                    for item in _parse_robot_offline_msg(body):
                        robot_id = int(item["robot_id"])
                        if not can_write(("status", robot_id)):
                            continue
                        hint_map = _map_switch_hint(rdstag, robot_id)
                        if hint_map and hint_map != str(item.get("map_code") or "").strip().upper():
                            continue
                        _write_robot_offline(rdstag, item)
                        _bump("ROBOT_OFFLINE")
                elif msg_type == ROBOT_PATH_MESSAGE_TYPE:
                    path_map_code, robot_id, path_num, points = _parse_robot_path_msg(body)
                    if robot_id > 0:
                        path_map = normalize_map(
                            path_map_code
                            or header_map
                            or get_robot_map(robot_id, rdstag)
                        )
                        path_key = f"{rdstag}:{path_map}:ROBOT_PATH:{robot_id}"
                        if path_num <= 0 or not points:
                            r.delete(path_key)
                        elif can_write(("path", robot_id), PATH_WRITE_INTERVAL_SECONDS):
                            r.set(
                                path_key,
                                orjson.dumps(
                                    {
                                        "type": "ROBOT_PATH",
                                        "RobotId": str(robot_id),
                                        "Paths": {
                                            "@Count": str(len(points)),
                                            "Path": points,
                                        },
                                    }
                                ),
                                ex=ROBOT_PATH_TTL_SECONDS,
                            )
                        _bump("ROBOT_PATH")
                elif msg_type == VALID_ROBOT_MESSAGE_TYPE:
                    count = _parse_valid_robot_msg(body)
                    r.set(
                        f"{rdstag}:{normalize_map(header_map)}:VALID_ROBOT_NUM",
                        orjson.dumps({"ValidRobots": {"@Count": str(count)}}),
                        ex=VALID_ROBOT_TTL_SECONDS,
                    )
                    _bump("VALID_ROBOT_NUM")
                elif msg_type == BLOCK_CELL_MESSAGE_TYPE:
                    body_map, blocks = _parse_block_message(body)
                    block_map = str(body_map or header_map or "").strip().upper()
                    now_m = time.monotonic()
                    for block in blocks:
                        block_snapshot[(block_map, block["areaName"])] = (now_m, block)
                    if now_m - last_flush >= BLOCK_CELL_FLUSH_INTERVAL_SECONDS:
                        last_flush = now_m
                        stale = [
                            key
                            for key, (seen, _) in block_snapshot.items()
                            if now_m - seen > BLOCK_CELL_STALE_SECONDS
                        ]
                        for key in stale:
                            block_snapshot.pop(key, None)
                        by_map: dict[str, list[dict]] = {}
                        for (mcode, _), (_, block) in block_snapshot.items():
                            by_map.setdefault(mcode, []).append(block)
                        for mcode, map_blocks in by_map.items():
                            fresh = sorted(
                                map_blocks, key=lambda block: block["areaName"]
                            )
                            _publish_snapshot(
                                rdstag,
                                mcode or "__all__",
                                fresh,
                                ttl=BLOCK_CELL_TTL_SECONDS,
                            )
                    _bump("BLOCK_CELL")
                elif msg_type == TRP_BLOCK_CELL_MESSAGE_TYPE:
                    lock_map, lock_robot, lock_blocks = _parse_trp_block_msg(body)
                    if lock_robot != 0:
                        _write_trp_block_cells(
                            rdstag,
                            str(lock_map or header_map or "").strip().upper(),
                            lock_robot,
                            lock_blocks,
                        )
                    _bump("TRP_BLOCK_CELL")
                elif msg_type == RCS_TASK_MESSAGE_TYPE:
                    task = _parse_rcs_task_msg(body)
                    if task:
                        task_map = normalize_map(
                            task.get("map_code") or header_map or ""
                        )
                        task_key = f"{rdstag}:{task_map}:TASK_INFO_REQ:{task['RobotId']}"
                        if int(task.get("TaskStatus") or 0) in (1, 2):
                            # 任务完成/取消：清掉设备当前任务号（与 MonitorClient 一致）
                            r.delete(task_key)
                        else:
                            r.set(
                                task_key,
                                orjson.dumps(task),
                                ex=RCS_TASK_TTL_SECONDS,
                            )
                    _bump("RCS_TASK")
                elif msg_type == CHARGING_PILE_MESSAGE_TYPE:
                    charger_map, chargers = _parse_charger_msg(body)
                    cmap = normalize_map(charger_map or header_map or "")
                    r.set(
                        f"{rdstag}:{cmap}:CHARGER_STATUS",
                        orjson.dumps(
                            {
                                "mapCode": cmap,
                                "timestamp": time.time(),
                                "chargers": chargers,
                            }
                        ),
                        ex=CHARGER_STATUS_TTL_SECONDS,
                    )
                    _bump("CHARGER_STATUS")
                elif msg_type == THROUGHPUT_MESSAGE_TYPE:
                    flow_map, throughput = _parse_throughput_msg(body)
                    fmap = normalize_map(flow_map or header_map or "")
                    r.set(
                        f"{rdstag}:{fmap}:THROUGHPUT",
                        orjson.dumps(
                            {
                                "mapCode": fmap,
                                "throughput": throughput,
                                "timestamp": time.time(),
                            }
                        ),
                        ex=THROUGHPUT_TTL_SECONDS,
                    )
                    _bump("THROUGHPUT")
                elif msg_type == AREA_INFO_MESSAGE_TYPE:
                    _bump("AREA_INFO")
            except Exception as exc:
                _bump("UDP_ERRORS")
                _log_error(f"解析 RCS$ 报文(type={msg_type})失败: {exc}")
    finally:
        try:
            sock.close()
        except OSError:
            pass
        _clear_snapshot(rdstag)
        logger.info("RCS UDP 实时数据源已停止")


def Udp_info_update(
    stop_event: threading.Event | None = None,
    show_count: bool = True,
) -> None:
    """常驻订阅 RCS 监控 UDP 流并写入 Redis，直到 stop_event / Ctrl+C。"""
    rdstag = get_rdstag()
    program_info_key = f"{rdstag}:program_info"
    stop_event = stop_event or threading.Event()
    start_time = datetime.now()
    pid = os.getpid()

    targets = get_configured_targets()
    if not targets:
        logger.error(
            "RCS UDP 实时数据源未配置（无法从 RCS 服务器页解析，且 rcms.monitor_udp_host 为空）"
        )
        return

    # 与 EXMQ 实时进程相同的单实例保护
    existing = r.get(program_info_key)
    if existing:
        try:
            info = orjson.loads(existing)
        except Exception:
            info = {}
        existing_pid = info.get("pid")
        if existing_pid and pid_is_running(existing_pid):
            logger.info(
                "已有实时更新进程在运行（source=%s, PID=%s），UDP 源退出",
                info.get("source", "zeromq"),
                existing_pid,
            )
            return
        r.delete(program_info_key)
        logger.warning("清理僵尸 program_info（PID=%s）", existing_pid)

    host, port = next(iter(targets.values()))

    def update_program_info():
        while not stop_event.is_set():
            try:
                with _source_counter_lock:
                    counts = dict(source_msg_dict)
                current = get_configured_targets(block=False) or targets
                first = next(iter(current.values()))
                map_code = ",".join(code for code in sorted(current) if code)
                program_info = {
                    "pid": pid,
                    "source": "udp",
                    "hostname": socket.gethostname(),
                    "start_time": start_time.strftime("%Y-%m-%d %H:%M:%S"),
                    "last_update": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "msg_dict": counts,
                    "extra": {
                        "host": first[0],
                        "port": first[1],
                        "map_code": map_code,
                        "targets": [
                            {"map_code": code, "host": addr[0], "port": addr[1]}
                            for code, addr in sorted(current.items())
                        ],
                        "protocol": "RCS$ UDP",
                    },
                }
                r.set(program_info_key, orjson.dumps(program_info), ex=3)
                if show_count:
                    print(
                        " | ".join(f"{k}:{v}" for k, v in counts.items()) + " \r",
                        end="",
                        flush=True,
                    )
            except Exception as e:
                logger.error(f"更新程序信息到 Redis 时出错: {e}")
            stop_event.wait(2)

    info_thread = threading.Thread(target=update_program_info, daemon=True)
    info_thread.start()
    # 先读一次车型缓存，开局状态就带车型
    _load_robot_types(force=True)

    try:
        _run_udp_source(targets, rdstag, stop_event)
    except KeyboardInterrupt:
        logger.info("收到中断信号，UDP 实时数据源停止")
    except Exception as e:
        logger.error(f"UDP 实时数据源运行错误: {e}")
    finally:
        stop_event.set()
        info_thread.join(timeout=2)
        _cleanup_program_info(program_info_key, pid)
