"""RCS 4.4 监控 UDP（``RCS$``）报文解析与两种接收模式。

现场 RCS 4.4 的封锁区不在 MQTT 中，而由监控服务通过 UDP ``RCS$`` 报文
（默认 8990）下发。本模块提供两种使用方式：

- 周期采样：EXMQ 实时进程运行期间按 ``rcms.monitor_udp_interval`` 秒
  （连续收不到报文时指数退避，最长 120 秒）注册一次接收端，短暂采集
  ``type=300`` 的封锁区报文后关闭 socket（不长期占用监听端口）。
- 常驻实时源（``[realtime] source = "udp"``）：``Udp_info_update`` 保持
  注册状态持续接收，把机器人状态/路径、有效车数、封锁区写入与 EXMQ /
  ZeroMQ 相同的 Redis key，作为不依赖 MQTT 的实时数据来源。

报文中的数值统一按真实值的 2 倍编码（0.5 单位），解析时统一还原。
只做接收和解析，不发送任何 RCS 控制指令。
"""

from __future__ import annotations

import logging
import os
import pathlib
import socket
import struct
import threading
import time
import uuid
from datetime import datetime

import orjson

from util.codec.dataparse import AlarmType, AmrStatusType
from util.core.config import cfg, r
from util.core.paths import DATA_DIR
from util.core.process import pid_is_running

logger = logging.getLogger(__name__)

BLOCK_CELL_MESSAGE_TYPE = 300
# RCS$ 报文不含车型（MonitorClient::ParseRobotStatus 也没有该字段），而地图监控
# 要按机型类别决定是否显示举升/放下。车型基本不变，直接复用 RCS 机器人列表
# 的磁盘缓存 util/data/cache/<host>/devicelist.json（与地图缓存同一套刷新：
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
AREA_INFO_MESSAGE_TYPE = 301
THROUGHPUT_MESSAGE_TYPE = 400

DEFAULT_UDP_PORT = 8990
# 每次采样时注册并接收的时长（秒）
POLL_WINDOW_SECONDS = 3.0
# 两次采样之间的默认间隔（秒），可用 rcms.monitor_udp_interval 覆盖
DEFAULT_POLL_INTERVAL_SECONDS = 15.0
MIN_POLL_INTERVAL_SECONDS = POLL_WINDOW_SECONDS + 2.0
# 连续收不到报文时按指数退避拉长采样间隔，避免离线环境下持续产生无用 UDP
# 流量；一旦收到报文立即恢复到配置的采样间隔。
MAX_POLL_INTERVAL_SECONDS = 120.0
# 采样窗口内重复注册的间隔（防止注册包丢失）
REGISTER_RETRY_SECONDS = 1.5
# 常驻实时源的重复注册间隔：保持监控服务持续向本端推送
SOURCE_REGISTER_INTERVAL_SECONDS = 10.0
REDIS_TTL_SECONDS = 8
# 采样模式下快照至少保留到下一次采样，避免两次采样之间前端丢封锁区
REDIS_TTL_MARGIN_SECONDS = 5.0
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

_stop_event = threading.Event()
_thread: threading.Thread | None = None
_thread_lock = threading.Lock()
_last_error_log = 0.0
# 复用同一个注册 ID，避免每轮采样在监控服务上堆积新的客户端
_instance_id = str(uuid.uuid4()).upper()


def get_rdstag() -> str:
    """与 zeromq.py / websocket.py 保持一致的 Redis key 前缀。"""
    host = str(cfg.get_with_reload("rcms.host") or "").strip()
    if "://" in host:
        host = host.split("://", 1)[1]
    return host.split("/", 1)[0].replace(":", "-")


def _config_target(require_enabled: bool = True) -> tuple[str, int] | None:
    """读取 UDP 监控服务地址；未启用或未配置时返回 None。

    ``require_enabled=False`` 供实时数据源使用：选择 ``source = "udp"`` 本身
    就表示要接收，``rcms.monitor_udp_enabled`` 只约束 EXMQ 的周期采样。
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


def get_configured_target() -> tuple[str, int] | None:
    """实时数据源使用的 UDP 监控服务地址；地址不可用时返回 None。"""
    return _config_target(require_enabled=False)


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


def _half(value) -> int:
    """报文数值是真实值的 2 倍；0.5 单位还原成整数。"""
    if value is None:
        return 0
    return int(round(_signed(int(value)) / 2))


def _text(value) -> str:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "ignore").strip("\x00")
    return ""


def _flag(value) -> bool:
    """布尔字段：RCS 可能把 true 编码为 1 或 2，非零即真。"""
    return bool(_signed(int(value))) if value is not None else False


def _parse_block_message(body: bytes) -> tuple[str, list[dict]]:
    """解析 RcsBlockCellMsg，返回 (mapCode, blocks)。"""
    map_code = ""
    blocks: list[dict] = []
    for field_no, wire, value in _pb_fields(body):
        if field_no == 1 and wire == 2:
            map_code = bytes(value).decode("utf-8", "ignore").strip("\x00")
        elif field_no == 4 and wire == 2:
            blocks.append(_parse_block(bytes(value)))
    return map_code, [block for block in blocks if block.get("areaName")]


def _parse_block(buf: bytes) -> dict:
    raw: dict[str, object] = {}
    for field_no, wire, value in _pb_fields(buf):
        if field_no == 1 and wire == 2:
            raw["areaName"] = bytes(value).decode("utf-8", "ignore").strip("\x00")
        elif field_no == 2 and wire == 0:
            raw["leftUpPosX"] = int(value)
        elif field_no == 3 and wire == 0:
            raw["leftUpPosY"] = int(value)
        elif field_no == 4 and wire == 0:
            raw["rightDownPosX"] = int(value)
        elif field_no == 5 and wire == 0:
            raw["rightDownPosY"] = int(value)
        elif field_no == 6 and wire == 0:
            raw["blockType"] = int(value)
        elif field_no == 7 and wire == 2:
            raw["remark"] = bytes(value).decode("utf-8", "ignore").strip("\x00")

    x1 = float(raw.get("leftUpPosX") or 0) / UNITS_PER_METER
    y1 = float(raw.get("leftUpPosY") or 0) / UNITS_PER_METER
    x2 = float(raw.get("rightDownPosX") or 0) / UNITS_PER_METER
    y2 = float(raw.get("rightDownPosY") or 0) / UNITS_PER_METER
    if not any((x1, y1, x2, y2)):
        return {}
    # 对外保留 mm 字段（与 MonitorClient 日志一致），前端使用米制 min/max
    def _mm(key: str):
        value = raw.get(key)
        return int(round(float(value) / 2)) if value is not None else None

    return {
        "areaName": str(raw.get("areaName") or ""),
        "minX": round(min(x1, x2), 3),
        "minY": round(min(y1, y2), 3),
        "maxX": round(max(x1, x2), 3),
        "maxY": round(max(y1, y2), 3),
        "leftUpPosX": _mm("leftUpPosX"),
        "leftUpPosY": _mm("leftUpPosY"),
        "rightDownPosX": _mm("rightDownPosX"),
        "rightDownPosY": _mm("rightDownPosY"),
        "blockType": _half(raw.get("blockType")),
        "remark": str(raw.get("remark") or ""),
    }


def _poll_interval() -> float:
    """采样间隔（秒），配置非法时回退默认值。"""
    try:
        interval = float(
            cfg.get_with_reload("rcms.monitor_udp_interval")
            or DEFAULT_POLL_INTERVAL_SECONDS
        )
    except (TypeError, ValueError):
        interval = DEFAULT_POLL_INTERVAL_SECONDS
    return max(interval, MIN_POLL_INTERVAL_SECONDS)


def _publish_snapshot(
    rdstag: str,
    map_code: str,
    blocks: list[dict],
    ttl: int = REDIS_TTL_SECONDS,
) -> None:
    payload = {
        "mapCode": map_code,
        "timestamp": time.time(),
        "blocks": blocks,
    }
    try:
        r.set(
            f"{rdstag}:BLOCK_CELL",
            orjson.dumps(payload),
            ex=ttl,
        )
    except Exception as exc:  # Redis 不可用时不影响 UDP 接收
        _log_error(f"写入封锁区缓存失败: {exc}")


def _clear_snapshot(rdstag: str) -> None:
    try:
        r.delete(f"{rdstag}:BLOCK_CELL")
    except Exception:
        pass


def _snapshot_ttl(interval: float, window: float) -> int:
    """快照至少保留到下一轮采样，避免两次采样之间前端丢封锁区。"""
    return max(REDIS_TTL_SECONDS, int(interval + window + REDIS_TTL_MARGIN_SECONDS))


def _refresh_snapshot_ttl(rdstag: str, ttl: int) -> None:
    """收不到报文时延长旧快照的 TTL，配合指数退避继续显示上次封锁区。"""
    try:
        # 快照不存在时 expire 返回 False，无需额外判断
        r.expire(f"{rdstag}:BLOCK_CELL", ttl)
    except Exception:
        pass


def _log_error(message: str) -> None:
    global _last_error_log
    now = time.time()
    if now - _last_error_log >= 30:
        _last_error_log = now
        logger.warning(message)


def _robot_type_cache_path() -> pathlib.Path:
    """与 RcmsApi.cache_data 相同的 devicelist 缓存位置。"""
    host = str(cfg.get_with_reload("rcms.host") or cfg.get_with_reload("rcms.rcms_rest_api") or "")
    host = host.split("://", 1)[-1].replace(".", "_").replace(":", "-")
    return pathlib.Path(DATA_DIR) / "cache" / host / ROBOT_TYPE_CACHE_NAME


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


def _poll_once(host: str, port: int, window: float) -> dict | None:
    """注册一次接收端，采集 window 秒内的封锁区报文。

    返回最新快照；窗口内没有收到任何 BlockCell 报文时返回 None
    （此时保留 Redis 中的旧快照，等待下一轮采样）。
    """
    packet = _registration_packet(_instance_id)
    snapshot: dict[str, dict] = {}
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
            if len(data) < 80 or not data.startswith(b"RCS$"):
                continue
            msg_type = struct.unpack_from(">H", data, 16)[0]
            if msg_type != BLOCK_CELL_MESSAGE_TYPE:
                continue
            header_map = data[8:10].decode("utf-8", "ignore").strip("\x00")
            try:
                body_map, blocks = _parse_block_message(data[80:])
            except Exception as exc:
                _log_error(f"解析封锁区报文失败: {exc}")
                continue
            saw_message = True
            current_map = body_map or header_map
            if current_map:
                map_code = current_map
            for block in blocks:
                snapshot[block["areaName"]] = block
    finally:
        try:
            sock.close()
        except OSError:
            pass

    if not saw_message:
        return None
    return {
        "mapCode": map_code,
        "timestamp": time.time(),
        "blocks": [snapshot[name] for name in sorted(snapshot)],
    }


def _run(host: str, port: int) -> None:
    rdstag = get_rdstag()
    interval = _poll_interval()
    window = min(POLL_WINDOW_SECONDS, interval)
    backoff_cap = max(interval, MAX_POLL_INTERVAL_SECONDS)
    next_interval = interval
    failures = 0
    logger.info(
        "RCS 封锁区 UDP 采样启动: %s:%s，每 %.0f 秒采样 %.1f 秒",
        host,
        port,
        interval,
        window,
    )

    while not _stop_event.is_set():
        started = time.monotonic()
        try:
            payload = _poll_once(host, port, window)
        except Exception as exc:
            payload = None
            _log_error(f"封锁区 UDP 采样异常: {exc}")
        if payload is not None and not _stop_event.is_set():
            if failures:
                logger.info(
                    "封锁区报文已恢复（%s:%s），采样间隔恢复到 %.0f 秒",
                    host,
                    port,
                    interval,
                )
            failures = 0
            next_interval = interval
            _publish_snapshot(
                rdstag,
                str(payload.get("mapCode") or ""),
                payload.get("blocks") or [],
                ttl=_snapshot_ttl(next_interval, window),
            )
        elif payload is None:
            failures += 1
            next_interval = min(
                interval * (2 ** min(failures - 1, 8)),
                backoff_cap,
            )
            # 旧快照的 TTL 原来只覆盖一个采样间隔，退避后要续到下一轮采样。
            _refresh_snapshot_ttl(rdstag, _snapshot_ttl(next_interval, window))
            _log_error(
                f"未收到封锁区报文（{host}:{port}），保留上次快照，"
                f"等待时间指数增加至 {next_interval:.0f} 秒"
            )
        elapsed = time.monotonic() - started
        _stop_event.wait(max(next_interval - elapsed, 0.5))

    _clear_snapshot(rdstag)
    logger.info("RCS 封锁区 UDP 采样已停止")


def start_block_cell_poller() -> bool:
    """启动后台 UDP 周期采样；已启动或未配置时返回 False。"""
    global _thread
    target = _config_target()
    if target is None:
        logger.info("未启用 RCS 封锁区 UDP 采样（rcms.monitor_udp_*）")
        return False
    with _thread_lock:
        if _thread and _thread.is_alive():
            return False
        _stop_event.clear()
        _thread = threading.Thread(
            target=_run,
            args=target,
            name="rcs-block-cell-udp-poll",
            daemon=True,
        )
        _thread.start()
        return True


def stop_block_cell_poller() -> None:
    """停止采样线程；线程退出时会清除 Redis 中的封锁区快照。"""
    global _thread
    _stop_event.set()
    thread = _thread
    if thread and thread.is_alive():
        thread.join(timeout=POLL_WINDOW_SECONDS + 1.0)
    if thread is None or not thread.is_alive():
        _thread = None


def get_block_cells(rdstag: str | None = None) -> dict:
    """读取最新封锁区快照；无数据或缓存损坏时返回空字典。"""
    try:
        raw = r.get(f"{rdstag or get_rdstag()}:BLOCK_CELL")
        if not raw:
            return {}
        data = orjson.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# 常驻实时数据源（[realtime] source = "udp"）
# ---------------------------------------------------------------------------
OFFLINE_STATUS_TEXT = "离线"
# 同一机器人/路径最多每秒写一次 Redis，与 WebSocket 推送频率一致
STATUS_WRITE_INTERVAL_SECONDS = 0.9

source_msg_dict = {
    "ROBOT_STATUS": 0,
    "ROBOT_OFFLINE": 0,
    "ROBOT_PATH": 0,
    "BLOCK_CELL": 0,
    "VALID_ROBOT_NUM": 0,
    "TRP_BLOCK_CELL": 0,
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

    字段按 MonitorClient trace 文本顺序确定；报文数值均为真实值的 2 倍。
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
    pod_bind = 0
    pod_raw = raw.get(34)
    if isinstance(pod_raw, (bytes, bytearray)):
        for field_no, wire, value in _pb_fields(bytes(pod_raw)):
            if field_no == 1 and wire == 2:
                pod_id = _text(value)
            elif field_no == 6 and wire == 0:
                pod_bind = _half(value)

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
        "pod": {"id": pod_id or None, "bind": pod_bind},
        "time": now,
        "online": "1",
        # ---- UDP 额外字段（前端忽略未知字段） ----
        "height": _half(raw.get(6)),
        "weight": _half(raw.get(8)),
        "battery_voltage": _half(raw.get(23)),
        "battery_current": _half(raw.get(25)),
        "battery_temp": _half(raw.get(26)),
        "battery_min_cell_voltage": _half(raw.get(27)),
        "battery_max_cell_voltage": _half(raw.get(28)),
        "battery_capacity": _half(raw.get(29)),
        "task_uuid": _text(raw.get(32)),
        "actuator_index": _half(raw.get(33)),
        "tgt_x": _half(raw.get(38)),
        "tgt_y": _half(raw.get(39)),
        "tgt_id": _half(raw.get(40)),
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


def _parse_robot_path_msg(body: bytes) -> tuple[int, int, list[dict]]:
    """解析 type=1 的机器人路径（MonitorClient::ParseRobotPath）。"""
    robot_id = 0
    path_num = 0
    points: list[dict] = []
    for field_no, wire, value in _pb_fields(body):
        if field_no == 2 and wire == 0:
            robot_id = _half(value)
        elif field_no == 3 and wire == 0:
            path_num = _half(value)
        elif field_no == 4 and wire == 2:
            point: dict = {}
            for pf, pw, pv in _pb_fields(bytes(value)):
                if pf == 1 and pw == 0:
                    point["@x"] = _half(pv)
                elif pf == 2 and pw == 0:
                    point["@y"] = _half(pv)
                elif pf == 3 and pw == 0:
                    point["@th"] = _half(pv)
            if "@x" in point and "@y" in point:
                points.append(point)
    return robot_id, path_num, points


def _parse_valid_robot_msg(body: bytes) -> int:
    """解析 type=2 的有效机器人数量（MonitorClient 的 VALID_AMR）。"""
    for field_no, wire, value in _pb_fields(body):
        if field_no == 2 and wire == 0:
            return _half(value)
    return 0


def _write_robot_status(rdstag: str, record: dict) -> None:
    record = _with_robot_type(record)
    try:
        r.hset(
            f"{rdstag}:ROBOT_STATUS",
            str(record.get("RobotId") or "-1"),
            orjson.dumps(record),
        )
    except Exception as exc:
        _log_error(f"写入机器人状态失败: {exc}")


def _write_robot_offline(rdstag: str, item: dict) -> None:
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


def _run_udp_source(host: str, port: int, rdstag: str, stop_event: threading.Event) -> None:
    packet = _registration_packet(_instance_id)
    last_register = 0.0
    last_data = time.monotonic()
    # 首轮先攒满一个刷新周期再写，避免开局只推送第一个区域
    last_flush = time.monotonic()
    last_write: dict[tuple[str, int], float] = {}
    # areaName -> (最后出现时间, 区域)
    block_snapshot: dict[str, tuple[float, dict]] = {}

    def can_write(key: tuple[str, int]) -> bool:
        now = time.monotonic()
        if now - last_write.get(key, 0.0) < STATUS_WRITE_INTERVAL_SECONDS:
            return False
        last_write[key] = now
        return True

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        except OSError:
            pass
        sock.bind(("0.0.0.0", 0))
        sock.settimeout(1.0)
        sock.sendto(packet, (host, port))
        last_register = time.monotonic()
        logger.info(
            "RCS UDP 实时数据源启动: %s:%s（本地端口 %s）",
            host,
            port,
            sock.getsockname()[1],
        )

        while not stop_event.is_set():
            now = time.monotonic()
            if now - last_register >= SOURCE_REGISTER_INTERVAL_SECONDS:
                sock.sendto(packet, (host, port))
                last_register = now
            try:
                data, _addr = sock.recvfrom(MAX_DATAGRAM)
            except socket.timeout:
                if time.monotonic() - last_data >= 60:
                    _log_error(f"未收到 RCS$ 监控报文（{host}:{port}），继续尝试注册")
                continue
            except OSError:
                break
            if len(data) < 80 or not data.startswith(b"RCS$"):
                continue

            last_data = time.monotonic()
            _bump("UDP_MESSAGES")
            msg_type = struct.unpack_from(">H", data, 16)[0]
            body = data[80:]
            header_map = data[8:10].decode("utf-8", "ignore").strip("\x00")
            try:
                if msg_type == ROBOT_STATUS_MESSAGE_TYPE:
                    record = _parse_robot_status_msg(body)
                    if record and can_write(("status", int(record["RobotId"]))):
                        _write_robot_status(rdstag, record)
                    _bump("ROBOT_STATUS")
                elif msg_type == ROBOT_OFFLINE_MESSAGE_TYPE:
                    for item in _parse_robot_offline_msg(body):
                        if can_write(("status", int(item["robot_id"]))):
                            _write_robot_offline(rdstag, item)
                        _bump("ROBOT_OFFLINE")
                elif msg_type == ROBOT_PATH_MESSAGE_TYPE:
                    robot_id, path_num, points = _parse_robot_path_msg(body)
                    if robot_id > 0:
                        path_key = f"{rdstag}:ROBOT_PATH:{robot_id}"
                        if path_num <= 0 or not points:
                            r.delete(path_key)
                        elif can_write(("path", robot_id)):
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
                        f"{rdstag}:VALID_ROBOT_NUM",
                        orjson.dumps({"ValidRobots": {"@Count": str(count)}}),
                    )
                    _bump("VALID_ROBOT_NUM")
                elif msg_type == BLOCK_CELL_MESSAGE_TYPE:
                    map_code, blocks = _parse_block_message(body)
                    now_m = time.monotonic()
                    for block in blocks:
                        block_snapshot[block["areaName"]] = (now_m, block)
                    if now_m - last_flush >= BLOCK_CELL_FLUSH_INTERVAL_SECONDS:
                        last_flush = now_m
                        stale = [
                            name
                            for name, (seen, _) in block_snapshot.items()
                            if now_m - seen > BLOCK_CELL_STALE_SECONDS
                        ]
                        for name in stale:
                            block_snapshot.pop(name, None)
                        fresh = sorted(
                            (block for _, block in block_snapshot.values()),
                            key=lambda block: block["areaName"],
                        )
                        _publish_snapshot(
                            rdstag,
                            map_code or header_map,
                            fresh,
                            ttl=BLOCK_CELL_TTL_SECONDS,
                        )
                    _bump("BLOCK_CELL")
                elif msg_type == TRP_BLOCK_CELL_MESSAGE_TYPE:
                    _bump("TRP_BLOCK_CELL")
                elif msg_type == THROUGHPUT_MESSAGE_TYPE:
                    _bump("THROUGHPUT")
                elif msg_type == AREA_INFO_MESSAGE_TYPE:
                    pass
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

    target = get_configured_target()
    if target is None:
        logger.error(
            "RCS UDP 实时数据源未配置（rcms.monitor_udp_host 或 rcms.host）"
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

    host, port = target

    def update_program_info():
        while not stop_event.is_set():
            try:
                with _source_counter_lock:
                    counts = dict(source_msg_dict)
                program_info = {
                    "pid": pid,
                    "source": "udp",
                    "hostname": socket.gethostname(),
                    "start_time": start_time.strftime("%Y-%m-%d %H:%M:%S"),
                    "last_update": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "msg_dict": counts,
                    "extra": {
                        "host": host,
                        "port": port,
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
        _run_udp_source(host, port, rdstag, stop_event)
    except KeyboardInterrupt:
        logger.info("收到中断信号，UDP 实时数据源停止")
    except Exception as e:
        logger.error(f"UDP 实时数据源运行错误: {e}")
    finally:
        stop_event.set()
        info_thread.join(timeout=2)
        _cleanup_program_info(program_info_key, pid)
