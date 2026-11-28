"""RCS 4.4 封锁区 UDP 周期采样。

现场 RCS 4.4 的封锁区不在 MQTT 中，而由监控服务通过 UDP ``RCS$`` 报文
（默认 8990）下发。为避免长期占用一个后台监听端口，本模块不做常驻监听：
在 EXMQ 实时数据进程运行期间，按 ``rcms.monitor_udp_interval`` 秒（连续
收不到报文时指数退避，最长 120 秒）注册一次接收端，短暂采集 ``type=300``
的 BlockCell 报文后关闭 socket，把最新快照写入 Redis，供 WebSocket 推送
给前端地图监控。

只做接收和解析，不发送任何 RCS 控制指令。
"""

from __future__ import annotations

import logging
import socket
import struct
import threading
import time
import uuid

import orjson

from util.core.config import cfg, r

logger = logging.getLogger(__name__)

BLOCK_CELL_MESSAGE_TYPE = 300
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
REDIS_TTL_SECONDS = 8
# 采样模式下快照至少保留到下一次采样，避免两次采样之间前端丢封锁区
REDIS_TTL_MARGIN_SECONDS = 5.0
MAX_DATAGRAM = 65535
# RCS$ 报文中的坐标单位是 0.5 mm（MonitorClient 会除以 2 得到 mm）
UNITS_PER_METER = 2000.0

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


def _config_target() -> tuple[str, int] | None:
    """读取 UDP 监控服务地址；未启用或未配置时返回 None。"""
    host = str(cfg.get_with_reload("rcms.monitor_udp_host") or "").strip()
    enabled = cfg.get_with_reload("rcms.monitor_udp_enabled")
    if enabled is None:
        # 没有显式开关时，只有配置了地址才启动，避免对其它部署产生无意义流量
        enabled = bool(host)
    if not bool(enabled):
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
        "blockType": raw.get("blockType"),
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
