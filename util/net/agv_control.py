"""RoboLink AGV 直连控制 —— 新协议（TLS 9002 + JSON）/ 旧协议（9000 登录 + 8060 控制）。

协议依据：``AGV_Python控制协议说明.md`` 与参考实现 ``agv_control.py``。
本模块把协议封装成可长期保持的后台会话 :class:`AgvControlSession`，供
「AGV 控制」页面通过 REST + WebSocket 使用：

- 连接前自动探测（TCP 9000 发送 0x8000 探测帧），按挑战包选择新/旧协议；
- 新协议：TLS 9002 登录（客户端证书），建立控制连接（msgType 65552），
  自动回复设备心跳（msgType 1）、每 3 秒请求状态（msgType 7）；
- 旧协议：TCP 9000 HMAC 登录，本机监听 8060 并连 AGV:8060 注册长连接，
  等待 AGV 回连，每秒心跳（msgType 2）；
- 双向反馈：所有收发/状态/指令结果都会生成事件推送给 WebSocket 订阅者；
- 断线检测 + 指数退避自动重连；运动采用「租约」机制（前端按住期间续租，
  松开或网络中断后后端自动发送停止帧，避免失控）。

配置项（``config.toml`` 的 ``[agv_control]``，缺省使用内置默认值）::

    [agv_control]
    username = "admin"              # AGV 控制登录用户名（不同于 SSH 登录）
    password = "Hik@456++"          # AGV 控制登录密码
    protocol = "auto"               # auto / new / old
    probe_port = 9000
    tls_port = 9002
    legacy_port = 8060
    bind_port = 8060                # 旧协议本机监听端口（被占用时自动改用临时端口）
    connect_timeout = 5.0
    accept_timeout = 10.0
    heartbeat_timeout = 8.0         # 超过该时间未收到任何设备数据判定断线
    status_interval = 3.0           # 新协议状态轮询间隔
    motion_lease_ms = 300           # 运动租约（前端需在租约内续发 move）
    max_linear_speed = 1000         # mm/s
    max_rot_speed = 200
    max_move_duration = 5.0         # 单次显式 movement duration 上限（秒）
    reconnect_enabled = true
    reconnect_base_delay = 1.0
    reconnect_max_delay = 15.0
    reconnect_max_attempts = 3      # 自动重连最多尝试次数
    auto_reconnect_default = true   # 新建会话默认是否自动重连
    lan_type = "0"                  # 中文系统 "0"，其他 "1"
    client_info = ""
    local_ip = ""                   # 留空自动探测
    cert_dir = "certs/agv"          # TLS 客户端证书目录
    tls_verify = false
    max_sessions = 4
    max_log_entries = 400
    max_preview_bytes = 2048
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import os
import queue
import socket
import ssl
import struct
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from util.core.config import APP_ROOT, cfg
from util.core.logger import logger

# ----------------------------------------------------------------------
# 协议常量（与 agv_control.py 保持一致）
# ----------------------------------------------------------------------
MAGIC = b"HKMV"
HEADER_LEN = 40

MSG_PROBE = 0x8000
MSG_LEGACY_HEARTBEAT = 2
MSG_LEGACY_LOGOUT = 3
MSG_LEGACY_LONG_CONNECT = 0x2000

MSG_NEW_LOGIN = 1048592  # 0x100010
MSG_NEW_CONNECT = 65552  # 0x10010
MSG_NEW_HEARTBEAT = 1
MSG_NEW_GET_CAP = 2
MSG_NEW_EXECUTE = 3
MSG_NEW_EMERGENCY = 4
MSG_NEW_AVD = 5
MSG_NEW_GET_STATUS = 7

# 旧协议固定短命令
CMD_LIFT_UP = 65537
CMD_LIFT_DOWN = 65538
CMD_GROUND_LIGHT_ON = 65539
CMD_GROUND_LIGHT_OFF = 65540
CMD_POD_LIGHT_ON = 65541
CMD_POD_LIGHT_OFF = 65542
CMD_AVD_ON = 65543
CMD_AVD_OFF = 65544
CMD_CHARGE_START = 16409
CMD_CHARGE_STOP = 16410

MOVE_STOP_CAR0 = 512
MOVE_STOP_CAR1 = 1024

# 会话状态
STATE_IDLE = "idle"
STATE_CONNECTING = "connecting"
STATE_CONNECTED = "connected"
STATE_RECONNECTING = "reconnecting"
STATE_DISCONNECTED = "disconnected"
STATE_ERROR = "error"
STATE_CLOSED = "closed"

# 指令 → 中文标签
ACTION_LABELS = {
    "lift_up": "举升上升",
    "lift_down": "举升下降",
    "pod_light_on": "上补光灯开",
    "pod_light_off": "上补光灯关",
    "ground_light_on": "下补光灯开",
    "ground_light_off": "下补光灯关",
    "charge_start": "开始充电",
    "charge_stop": "停止充电",
    "avd_on": "开启避障(AVD)",
    "avd_off": "关闭避障(AVD)",
}

# 新协议：动作 → (capability cmd_type, params)
NEW_ACTIONS: dict[str, tuple[str, dict[str, str]]] = {
    "lift_up": ("PARAM_EXECUTE_LIFT_UP", {"opt_type": "1"}),
    "lift_down": ("PARAM_EXECUTE_LIFT_DOWN", {"opt_type": "0"}),
    # 与 agv_control.py 一致：灯/充电按 a.json 模板使用 OPEN_LOOP/CLOSE_LOOP + turn_light
    "pod_light_on": ("PARAM_EXECUTE_OPEN_LOOP", {"turn_light": "0"}),
    "pod_light_off": ("PARAM_EXECUTE_CLOSE_LOOP", {"turn_light": "1"}),
    "ground_light_on": ("PARAM_EXECUTE_OPEN_LOOP", {"turn_light": "0"}),
    "ground_light_off": ("PARAM_EXECUTE_CLOSE_LOOP", {"turn_light": "1"}),
    "charge_start": ("PARAM_EXECUTE_OPEN_LOOP", {"turn_light": "0"}),
    "charge_stop": ("PARAM_EXECUTE_CLOSE_LOOP", {"turn_light": "1"}),
}

# 旧协议：动作 → 短命令 msgType
OLD_ACTION_CODES: dict[str, int] = {
    "lift_up": CMD_LIFT_UP,
    "lift_down": CMD_LIFT_DOWN,
    "ground_light_on": CMD_GROUND_LIGHT_ON,
    "ground_light_off": CMD_GROUND_LIGHT_OFF,
    "pod_light_on": CMD_POD_LIGHT_ON,
    "pod_light_off": CMD_POD_LIGHT_OFF,
    "avd_on": CMD_AVD_ON,
    "avd_off": CMD_AVD_OFF,
    "charge_start": CMD_CHARGE_START,
    "charge_stop": CMD_CHARGE_STOP,
}

# 旧协议执行器 msgType 与含义
ACTUATOR_CODES = {
    0x520: "前后伸缩",
    0x521: "左右伸缩",
    0x522: "举升",
    0x523: "侧移",
    0x524: "旋转",
}

MOTION_REPEAT_INTERVAL = 0.04
LEGACY_HEARTBEAT_INTERVAL = 1.0
TICK_INTERVAL = 0.5

# ----------------------------------------------------------------------
# 配置读取
# ----------------------------------------------------------------------
def _cfg(key: str, default: Any) -> Any:
    try:
        value = cfg.get(f"agv_control.{key}")
    except Exception:
        value = None
    if value is None or value == "":
        return default
    return value


def _cfg_float(key: str, default: float) -> float:
    try:
        return float(_cfg(key, default))
    except (TypeError, ValueError):
        return default


def _cfg_int(key: str, default: int) -> int:
    try:
        return int(_cfg(key, default))
    except (TypeError, ValueError):
        return default


def _cfg_bool(key: str, default: bool) -> bool:
    value = _cfg(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _cert_dir() -> Path:
    raw = str(_cfg("cert_dir", "certs/agv") or "certs/agv").strip()
    path = Path(raw)
    if not path.is_absolute():
        candidate = APP_ROOT / path
        if candidate.exists():
            path = candidate
        else:
            repo = Path(__file__).resolve().parents[2] / path
            path = repo if repo.exists() else candidate
    return path


def _limits() -> dict:
    return {
        "max_linear": _cfg_int("max_linear_speed", 1000),
        "max_rot": _cfg_int("max_rot_speed", 200),
        "max_move_duration": _cfg_float("max_move_duration", 5.0),
        "motion_lease_ms": _cfg_int("motion_lease_ms", 300),
    }


def app_config() -> dict:
    """供前端展示/创建表单使用的默认配置（不暴露密码明文）。"""
    cdir = _cert_dir()
    return {
        "default_username": str(_cfg("username", "admin")),
        "has_default_password": bool(_cfg("password", "Hik@456++")),
        "protocol": str(_cfg("protocol", "auto")),
        "auto_reconnect_default": _cfg_bool("auto_reconnect_default", True),
        "ports": {
            "probe": _cfg_int("probe_port", 9000),
            "tls": _cfg_int("tls_port", 9002),
            "legacy": _cfg_int("legacy_port", 8060),
            "bind": _cfg_int("bind_port", 8060),
        },
        "timeouts": {
            "connect": _cfg_float("connect_timeout", 5.0),
            "accept": _cfg_float("accept_timeout", 10.0),
            "heartbeat": _cfg_float("heartbeat_timeout", 8.0),
            "status_interval": _cfg_float("status_interval", 3.0),
        },
        "reconnect": {
            "enabled": _cfg_bool("reconnect_enabled", True),
            "base_delay": _cfg_float("reconnect_base_delay", 1.0),
            "max_delay": _cfg_float("reconnect_max_delay", 15.0),
            "max_attempts": max(1, _cfg_int("reconnect_max_attempts", 3)),
        },
        "limits": _limits(),
        "cert_dir": str(cdir),
        "certs_ready": (cdir / "kclient.key.pem").exists()
        and (cdir / "kclient.cert.pem").exists(),
        "max_sessions": _cfg_int("max_sessions", 4),
    }


AGV_CONTROL_DEFAULTS = {
    "username": "admin",
    "password": "Hik@456++",
    "protocol": "auto",
    "probe_port": 9000,
    "tls_port": 9002,
    "legacy_port": 8060,
    "bind_port": 8060,
    "connect_timeout": 5.0,
    "accept_timeout": 10.0,
    "heartbeat_timeout": 8.0,
    "status_interval": 3.0,
    "motion_lease_ms": 300,
    "max_linear_speed": 1000,
    "max_rot_speed": 200,
    "max_move_duration": 5.0,
    "reconnect_enabled": True,
    "reconnect_base_delay": 1.0,
    "reconnect_max_delay": 15.0,
    "reconnect_max_attempts": 3,
    "auto_reconnect_default": True,
    "lan_type": "0",
    "client_info": "",
    "local_ip": "",
    "cert_dir": "certs/agv",
    "tls_verify": False,
    "max_sessions": 4,
    "max_log_entries": 400,
    "max_preview_bytes": 2048,
}


def ensure_agv_control_section() -> bool:
    """把缺失的 [agv_control] 配置项补进 config.toml，返回是否写了盘。

    老机器升级后 config.toml 里没有新增段，设置页就不会显示「AGV 控制」分区。
    """
    current = cfg.get("agv_control")
    merged = dict(AGV_CONTROL_DEFAULTS)
    if isinstance(current, dict):
        merged.update(current)
    if merged == current:
        return False
    cfg.set("agv_control", merged)
    cfg.save()
    cfg.reload()
    return True


# ----------------------------------------------------------------------
# 通用工具 / 帧编解码
# ----------------------------------------------------------------------
class AgvControlError(Exception):
    """可读的控制/协议异常；``retryable`` 决定是否值得自动重连。"""

    def __init__(
        self,
        message: str,
        code: str = "",
        retryable: bool = True,
        errinfo: str = "",
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.retryable = retryable
        self.errinfo = errinfo or message


class ProbeError(AgvControlError):
    """探测失败。"""


def now_ts() -> str:
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


def decode_text(raw: bytes) -> str:
    """解码设备文本：新固件用 UTF-8，低版本设备可能用 GBK/GB18030。"""
    if not raw:
        return ""
    for encoding in ("utf-8-sig", "gb18030", "big5"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _encode_cstr(raw: bytes) -> str:
    return decode_text(raw.split(b"\x00", 1)[0])


def detect_local_ip(host: str, port: int, override: str = "") -> str:
    if override:
        return override
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(1.0)
        s.connect((host, port))
        ip = s.getsockname()[0]
        if ip and ip != "0.0.0.0":
            return ip
    except Exception:
        pass
    finally:
        s.close()
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def frame40(
    msg_type: int,
    user_id: int = 0,
    payload: bytes = b"",
    seq: int = 0,
    version: int = 1,
    is_enc: int = 0,
) -> bytes:
    total = HEADER_LEN + len(payload)
    header = struct.pack(
        ">4sIIIBB2xII6s2xI",
        MAGIC,
        total,
        msg_type & 0xFFFFFFFF,
        seq & 0xFFFFFFFF,
        version & 0xFF,
        is_enc & 0xFF,
        user_id & 0xFFFFFFFF,
        0,
        b"\x00" * 6,
        0,
    )
    return header + payload


def parse_frame40(data: bytes) -> dict:
    if len(data) < HEADER_LEN:
        raise ValueError(f"frame too short: {len(data)}")
    magic, msg_len, msg_type, seq, version, is_enc, user_id, client_ip, mac, crc = (
        struct.unpack_from(">4sIIIBB2xII6s2xI", data, 0)
    )
    if magic != MAGIC:
        raise ValueError(f"bad magic: {magic!r}")
    end = min(msg_len, len(data))
    return {
        "msg_len": msg_len,
        "msg_type": msg_type,
        "seq": seq,
        "version": version,
        "is_enc": is_enc,
        "user_id": user_id,
        "client_ip": client_ip,
        "crc32": crc,
        "client_mac": mac.rstrip(b"\x00").decode("ascii", "replace"),
        "payload": data[HEADER_LEN:end],
    }


def recv_exact(sock, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("socket closed by peer")
        buf += chunk
    return bytes(buf)


def recv_frame40(sock) -> dict:
    head = recv_exact(sock, HEADER_LEN)
    msg_len = struct.unpack_from(">I", head, 4)[0]
    if msg_len < HEADER_LEN or msg_len > 8 * 1024 * 1024:
        raise ValueError(f"invalid frame length: {msg_len}")
    payload = recv_exact(sock, msg_len - HEADER_LEN)
    return parse_frame40(head + payload)


def recv_first_packet(sock) -> bytes:
    """8 字节 'HKMV'+totalLen 格式（挑战/登录结果/长连接应答）。"""
    head = recv_exact(sock, 8)
    if head[:4] != MAGIC:
        raise ValueError(f"bad magic: {head[:4]!r}")
    total = struct.unpack_from(">I", head, 4)[0]
    if total < 8 or total > 8 * 1024 * 1024:
        raise ValueError(f"bad first-packet length {total}")
    return recv_exact(sock, total - 8)


def handshake_probe() -> bytes:
    return frame40(MSG_PROBE, user_id=0, payload=b"", seq=0, version=1)


def parse_challenge_payload(payload: bytes) -> dict:
    if len(payload) < 68:
        raise ValueError("challenge payload < 68 bytes")
    res0, res1, res2, ret_val = struct.unpack_from(">BBBB", payload, 0)
    check_sum = struct.unpack_from(">I", payload, 64)[0]
    challenge = _encode_cstr(payload[4:64])
    return {
        "res0": res0,
        "res1": res1,
        "res2": res2,
        "retVal": ret_val,
        "challenge": challenge,
        "checkSum": check_sum,
        "protocol": "new" if (res2 == 1 and ret_val >= 4) else "old",
    }


def parse_recognize_payload(payload: bytes) -> dict:
    if len(payload) < 24:
        raise ValueError("recognize payload < 24 bytes")
    login_result, error_code, user_id = struct.unpack_from(">III", payload, 0)
    return {
        "loginResult": login_result,
        "errorCode": error_code,
        "usrId": user_id,
        "checkSum": struct.unpack_from(">I", payload, 20)[0],
        "success": login_result == 0 and error_code == 0,
    }


def parse_long_connect_payload(payload: bytes) -> dict:
    if len(payload) < 48:
        raise ValueError("long-connect payload < 48 bytes")
    (
        msg_type,
        msg_seq,
        version,
        is_enc,
        user_id,
        client_ip,
        mac,
        crc,
        ret_code,
    ) = struct.unpack_from(">IIBB2xII6s2xIH", payload, 0)
    return {
        "msgType": msg_type,
        "msgSeq": msg_seq,
        "version": version,
        "isEnc": is_enc,
        "userId": user_id,
        "clientIp": client_ip,
        "clientMac": mac.rstrip(b"\x00").decode("ascii", "replace"),
        "crc32": crc,
        "retCode": ret_code,
        "success": ret_code == 0,
    }


# 旧协议定长载荷解析（与 agv_control.py 一致）
def parse_vehicle_type(payload: bytes) -> dict:
    if len(payload) < 12:
        return {}
    return {
        "carType": payload[0],
        "turntable": payload[1],
        "avdFlag": payload[2],
        "version": struct.unpack_from(">I", payload, 4)[0],
        "speed": struct.unpack_from(">I", payload, 8)[0],
    }


def parse_heartbeat(payload: bytes) -> dict:
    if len(payload) < 40:
        return {}
    names = (
        "speed",
        "rotVel",
        "actualVelocity",
        "yaw",
        "carX",
        "carY",
        "carTheta",
        "podX",
        "podY",
        "podTheta",
    )
    return dict(zip(names, struct.unpack_from(">10I", payload, 0)))


def parse_actuator_info(payload: bytes) -> dict:
    keys = (
        "liftCnt",
        "turntableCnt",
        "rollerCnt",
        "blockCnt",
        "sideWayCnt",
        "ctuLengthWayCnt",
        "ctuWidthWayCnt",
        "ctuLiftCnt",
        "ctuShifterCnt",
        "ctuRotCnt",
    )
    return {k: payload[i] for i, k in enumerate(keys) if i < len(payload)}


def parse_version_info(payload: bytes) -> dict:
    keys = ("castorVer", "mcuVer", "motionVer", "navigationVer", "batteryVer")
    return {
        k: _encode_cstr(payload[i * 32 : (i + 1) * 32])
        for i, k in enumerate(keys)
        if len(payload) >= (i + 1) * 32
    }


def parse_config_info(payload: bytes) -> dict:
    d: dict[str, Any] = {}
    if len(payload) >= 48:
        d.update(
            rcsIp=_encode_cstr(payload[0:16]),
            wifi=_encode_cstr(payload[16:32]),
            password=_encode_cstr(payload[32:48]),
        )
    if len(payload) >= 64:
        d["carIp"] = _encode_cstr(payload[48:64])
    if len(payload) >= 66:
        d["port"] = struct.unpack_from(">H", payload, 64)[0]
    return d


def parse_maintain_info(payload: bytes) -> dict:
    if len(payload) < 16:
        return {}
    names = ("runTime", "runMile", "liftCount", "chargeCount")
    return dict(zip(names, struct.unpack_from(">4I", payload, 0)))


def parse_device_detail(payload: bytes) -> dict:
    d: dict[str, Any] = {}
    for name, off in (
        ("taskInfo", 0),
        ("currentStatus", 40),
        ("alarmWarn", 80),
        ("alarmError", 120),
    ):
        if len(payload) >= off + 40:
            d[name] = _encode_cstr(payload[off : off + 40])
    return d


def hmac_md5_b64key(data: bytes, key_b64: str) -> bytes:
    key = base64.b64decode(key_b64)
    return hmac.new(key, data, hashlib.md5).digest()


def build_new_login_json(
    username: str,
    password: str,
    challenge_b64: str,
    client_info: str,
    client_ip: str,
) -> str:
    h_user = hmac_md5_b64key(username.encode("utf-8"), challenge_b64)
    h_pass = hmac_md5_b64key(password.encode("utf-8"), challenge_b64)
    obj = {
        "cmd": "login",
        "username": base64.b64encode(h_user).decode("ascii"),
        "password": base64.b64encode(h_pass).decode("ascii"),
        "challenge": challenge_b64,
        "charset": "UTF-8",
        "client_info": client_info,
        "permission_check": 1,
        "client_ip": client_ip,
        "client_type": 2,
    }
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def build_new_login_frame(login_json: str) -> bytes:
    try:
        payload = login_json.encode("gb2312")
    except UnicodeEncodeError:
        payload = login_json.encode("utf-8")
    total = HEADER_LEN + len(payload)
    head = (
        MAGIC
        + struct.pack(">II", total, MSG_NEW_LOGIN)
        + b"\x00" * 8
        + struct.pack(">I", 0xFFFFFFFF)
        + b"\x00" * 16
    )
    return head + payload


def build_new_json_frame(user_id: int, msg_type: int, json_text: str = "") -> bytes:
    return frame40(
        msg_type,
        user_id=user_id,
        payload=json_text.encode("utf-8"),
        seq=0,
        version=1,
    )


def build_old_login_frame(username: str, password: str, challenge_b64: str) -> bytes:
    h_user = hmac_md5_b64key(username.encode("utf-8"), challenge_b64)
    h_pass = hmac_md5_b64key(password.encode("utf-8"), challenge_b64)
    return (
        struct.pack(">4sIII", MAGIC, 64, MSG_PROBE, 0)
        + h_user
        + b"\x00" * 16
        + h_pass
    )


def build_move_payload(
    stop_flag: int,
    speed_flag: int,
    vel_x: int,
    vel_y: int,
    rot_vel: int,
    target_velocity: int,
    max_acc: int,
) -> bytes:
    out = bytearray(24)
    out[0] = stop_flag & 0xFF
    out[1] = speed_flag & 0xFF
    struct.pack_into(
        ">IIIII",
        out,
        4,
        vel_x & 0xFFFFFFFF,
        vel_y & 0xFFFFFFFF,
        rot_vel & 0xFFFFFFFF,
        target_velocity & 0xFFFFFFFF,
        max_acc & 0xFFFFFFFF,
    )
    return bytes(out)


def json_chassis(robot_id: str, vel_x=None, vel_y=None, omg=None) -> str:
    p: dict[str, str] = {"cmd_type": "PARAM_CHASSIS"}
    if omg is not None:
        p["omg"] = str(omg)
    if vel_x is not None:
        p["vel_x"] = str(vel_x)
    if vel_y is not None:
        p["vel_y"] = str(vel_y)
    return json.dumps({"robot_id": robot_id, "msg_param": [p]}, separators=(",", ":"))


def json_capability(robot_id: str, params: dict) -> str:
    return json.dumps(
        {"msg_param": [params], "robot_id": robot_id},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _json_preview(text: str, limit: int = 600) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"…（共 {len(text)} 字符）"


# ----------------------------------------------------------------------
# 独立探测（只读，不登录）
# ----------------------------------------------------------------------
def probe_agv(host: str, timeout: Optional[float] = None) -> dict:
    """连接 AGV:9000 发送探测帧，返回协议判定结果。"""
    host = (host or "").strip()
    if not host:
        raise ProbeError("主机地址不能为空", retryable=False)
    timeout = timeout or _cfg_float("connect_timeout", 5.0)
    port = _cfg_int("probe_port", 9000)
    started = time.monotonic()
    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.sendall(handshake_probe())
        payload = recv_first_packet(sock)
    except Exception as exc:
        msg, code, _ = _classify_exception(exc, timeout)
        raise ProbeError(msg, code=code, retryable=True) from exc
    finally:
        if sock is not None:
            with contextlib.suppress(Exception):
                sock.close()
    if len(payload) != 68:
        raise ProbeError(
            f"探测响应长度异常（{len(payload)} 字节），目标可能不是 AGV 控制端口 {port}",
            code="BAD_PROBE",
            retryable=False,
        )
    try:
        info = parse_challenge_payload(payload)
    except Exception as exc:
        raise ProbeError(f"探测响应解析失败：{exc}", code="BAD_PROBE", retryable=False) from exc
    info["host"] = host
    info["port"] = port
    info["elapsed_ms"] = round((time.monotonic() - started) * 1000, 1)
    return info


def _classify_exception(exc: Exception, timeout: float) -> tuple[str, str, bool]:
    if isinstance(exc, AgvControlError):
        return exc.message, exc.code, exc.retryable
    if isinstance(exc, (socket.timeout, TimeoutError, asyncio.TimeoutError)):
        return f"连接超时（{timeout:.1f}s），请检查 IP、网口与防火墙", "TIMEOUT", True
    if isinstance(exc, ConnectionRefusedError):
        return "连接被拒绝（端口未开放或设备离线）", "REFUSED", True
    if isinstance(exc, ssl.SSLError):
        return f"TLS 握手失败：{exc}", "TLS_ERROR", True
    if isinstance(exc, socket.gaierror):
        return f"无法解析主机地址：{exc}", "DNS_ERROR", True
    if isinstance(exc, OSError):
        return f"网络错误：{exc.strerror or exc}", "NETWORK", True
    if isinstance(exc, ValueError):
        return f"协议数据异常：{exc}", "BAD_FRAME", True
    return f"未知错误：{type(exc).__name__}: {exc}", "UNKNOWN", True


# ----------------------------------------------------------------------
# 会话
# ----------------------------------------------------------------------
class AgvControlSession:
    """一条 AGV 控制会话（主机 + 凭据 + 自动重连 + 事件订阅）。"""

    def __init__(
        self,
        host: str,
        *,
        name: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        protocol: str = "auto",
        auto_reconnect: bool = True,
    ):
        self.id = uuid.uuid4().hex[:12]
        self.host = host.strip()
        self.name = (name or "").strip() or self.host
        self.username = (username or "").strip() or str(_cfg("username", "admin"))
        self.password = password if password not in (None, "") else str(
            _cfg("password", "Hik@456++")
        )
        self.protocol_pref = protocol if protocol in ("auto", "new", "old") else "auto"
        self.protocol = ""  # 连接成功后为 "new" / "old"
        self.auto_reconnect = bool(auto_reconnect)

        self.state = STATE_IDLE
        self.phase = "未连接"
        self.note = ""
        self.last_error = ""
        self.error_code = ""
        self.created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.connected_at: Optional[str] = None
        self.last_rx_wall: Optional[str] = None
        self.last_rx_mono = 0.0
        self.last_tx_wall: Optional[str] = None
        self.reconnect_attempt = 0
        self.next_retry_at = 0.0

        self.info: dict[str, Any] = {
            "usr_id": None,
            "robot_id": "",
            "agv_type": "",
            "prod_no": "",
            "local_ip": "",
            "car_type": None,
            "max_speed": None,
            "probe": {},
            "lan_type": str(_cfg("lan_type", "0")),
            "ports": {},
        }
        self.telemetry: dict[str, Any] = self._empty_telemetry()
        self.stats = {
            "tx_count": 0,
            "rx_count": 0,
            "bytes_sent": 0,
            "bytes_recv": 0,
            "commands_sent": 0,
            "commands_ok": 0,
            "commands_fail": 0,
            "reconnects": 0,
        }
        self._last_command: Optional[dict] = None

        # 日志与订阅
        self._max_log_entries = _cfg_int("max_log_entries", 400)
        self._max_preview_bytes = _cfg_int("max_preview_bytes", 2048)
        self._log_deque: deque[dict] = deque(maxlen=self._max_log_entries)
        self._seq = 0
        self._subscribers: list[asyncio.Queue] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._sub_lock = threading.Lock()

        # 线程与生命周期
        self._want_connected = False
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._initial_done = threading.Event()
        self._main_thread: Optional[threading.Thread] = None
        self._rx_thread: Optional[threading.Thread] = None
        self._ticker_thread: Optional[threading.Thread] = None
        self._conn_stop = threading.Event()
        self._disconnect_event = threading.Event()
        self._disconnect_reason = ""
        self._disconnect_retryable = True
        self._intentional_disconnect = False
        self._running = False
        self._secondary_exit = False

        # 传输层对象
        self._socks: set[socket.socket] = set()
        self._socks_lock = threading.Lock()
        self._sock: Optional[ssl.SSLSocket] = None
        self._old_agv: Optional[socket.socket] = None
        self._old_cli: Optional[socket.socket] = None
        self._old_server: Optional[socket.socket] = None
        self._send_lock = threading.Lock()
        self._seq_lock = threading.Lock()
        self._old_seq = 0
        self._pending: dict[int, queue.Queue] = {}
        self._pending_lock = threading.Lock()
        self._request_lock = threading.Lock()

        # 运动 / 执行器租约
        self._motion_lock = threading.Lock()
        self._motion: Optional[dict] = None
        self._actuator_hold: Optional[dict] = None

        # 运行时参数（连接时按配置读取）
        self._timeouts: dict[str, float] = {}
        self._load_runtime_settings()

    # ------------------------------------------------------------------
    # 基础属性
    # ------------------------------------------------------------------
    def _load_runtime_settings(self) -> None:
        self._probe_port = _cfg_int("probe_port", 9000)
        self._tls_port = _cfg_int("tls_port", 9002)
        self._legacy_port = _cfg_int("legacy_port", 8060)
        self._bind_port = _cfg_int("bind_port", 8060)
        self._connect_timeout = _cfg_float("connect_timeout", 5.0)
        self._accept_timeout = _cfg_float("accept_timeout", 10.0)
        self._heartbeat_timeout = _cfg_float("heartbeat_timeout", 8.0)
        self._status_interval = _cfg_float("status_interval", 3.0)
        self._motion_lease_ms = _cfg_int("motion_lease_ms", 300)
        self._max_linear = _cfg_int("max_linear_speed", 1000)
        self._max_rot = _cfg_int("max_rot_speed", 200)
        self._max_move_duration = _cfg_float("max_move_duration", 5.0)
        self._reconnect_enabled = _cfg_bool("reconnect_enabled", True)
        self._reconnect_base = _cfg_float("reconnect_base_delay", 1.0)
        self._reconnect_max = _cfg_float("reconnect_max_delay", 15.0)
        self._reconnect_max_attempts = max(1, _cfg_int("reconnect_max_attempts", 3))
        self._tls_verify = _cfg_bool("tls_verify", False)
        self._client_info = str(_cfg("client_info", "") or "")
        self._local_ip_override = str(_cfg("local_ip", "") or "")
        self._lan_type = str(_cfg("lan_type", "0"))

    @staticmethod
    def _empty_telemetry() -> dict:
        return {
            "robot_id": "",
            "agv_type": "",
            "prod_no": "",
            "car_info": None,
            "capability": None,
            "status": None,
            "last_heartbeat": None,
            "secondary_confirm": None,
            "secondary_confirm_at": None,
            "vehicle": None,
            "heartbeat": None,
            "actuator": None,
            "version": None,
            "config": None,
            "maintain": None,
            "detail": None,
            "last_status_at": None,
            "last_heartbeat_at": None,
            "avd": None,
        }

    @property
    def _protocol_label(self) -> str:
        if self.protocol == "new":
            return f"新协议 · TLS {self._tls_port}"
        if self.protocol == "old":
            return f"旧协议 · 控制端口 {self._legacy_port}"
        return "未协商"

    @property
    def connected(self) -> bool:
        return self.state == STATE_CONNECTED and self._sock is not None or (
            self.state == STATE_CONNECTED and self._old_agv is not None
        )

    def bind_loop(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        self._loop = loop or asyncio.get_running_loop()

    # ------------------------------------------------------------------
    # 日志 / 事件发布
    # ------------------------------------------------------------------
    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _log(
        self,
        direction: str,
        label: str,
        text: str = "",
        *,
        level: str = "info",
        msg_type: Optional[int] = None,
        extra: Optional[dict] = None,
    ) -> dict:
        entry: dict[str, Any] = {
            "seq": self._next_seq(),
            "ts": now_ts(),
            "direction": direction,
            "label": label,
            "text": (text or "")[: self._max_preview_bytes],
            "level": level,
            "msg_type": msg_type,
        }
        if extra:
            entry.update(extra)
        self._log_deque.append(entry)
        self._publish({"type": "log", "entry": entry})
        return entry

    def _sys(self, label: str, text: str = "", level: str = "info") -> None:
        self._log("sys", label, text, level=level)

    def _alert(self, level: str, message: str, kind: str = "") -> None:
        self._publish(
            {"type": "alert", "level": level, "message": message, "kind": kind}
        )

    def _publish(self, event: dict) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._publish_nowait, event)
        except RuntimeError:
            pass

    def _publish_nowait(self, event: dict) -> None:
        with self._sub_lock:
            queues = list(self._subscribers)
        for q in queues:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(event)

    def subscribe(self, maxsize: int = 800) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        with self._sub_lock:
            self._subscribers.append(q)
        return q

    def subscribe_exclusive(self, maxsize: int = 800) -> Optional[asyncio.Queue]:
        """独占订阅：同一会话同时只允许一个控制客户端接入，已被占用时返回 None。"""
        q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        with self._sub_lock:
            if self._subscribers:
                return None
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._sub_lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    @property
    def subscriber_count(self) -> int:
        with self._sub_lock:
            return len(self._subscribers)

    def log_entries(self, after_seq: int = 0, limit: int = 400) -> list[dict]:
        entries = [e for e in self._log_deque if e["seq"] > after_seq]
        if limit and len(entries) > limit:
            entries = entries[-limit:]
        return entries

    def clear_log(self) -> None:
        self._log_deque.clear()
        self._publish({"type": "cleared"})

    # ------------------------------------------------------------------
    # 快照
    # ------------------------------------------------------------------
    def _live_fields(self) -> dict:
        now = time.monotonic()
        age = round(now - self.last_rx_mono, 2) if self.last_rx_mono else None
        stale_limit = max(1.5, self._heartbeat_timeout * 0.5)
        stale = (
            self.state == STATE_CONNECTED
            and age is not None
            and age > stale_limit
        )
        next_retry_in = None
        if self.next_retry_at:
            next_retry_in = max(0.0, round(self.next_retry_at - time.time(), 1))
        with self._motion_lock:
            motion = self._motion_snapshot_locked(now)
            actuator = self._actuator_snapshot_locked(now)
        return {
            "last_rx_age": age,
            "last_rx_at": self.last_rx_wall,
            "stale": stale,
            "stale_limit": stale_limit,
            "next_retry_in": next_retry_in,
            "reconnect_attempt": self.reconnect_attempt,
            "motion": motion,
            "actuator_hold": actuator,
            "stats": dict(self.stats),
        }

    def _motion_snapshot_locked(self, now: Optional[float] = None) -> Optional[dict]:
        if not self._motion:
            return None
        now = now or time.monotonic()
        m = self._motion
        return {
            "active": True,
            "vx": m["vx"],
            "vy": m["vy"],
            "rot": m["rot"],
            "started_at": m["started_at"],
            "remaining_ms": max(0, int((m["deadline"] - now) * 1000)),
            "lease": m.get("lease", False),
        }

    def _actuator_snapshot_locked(self, now: Optional[float] = None) -> Optional[dict]:
        if not self._actuator_hold:
            return None
        now = now or time.monotonic()
        a = self._actuator_hold
        return {
            "active": True,
            "code": a["code"],
            "value": a["value"],
            "remaining_ms": max(0, int((a["deadline"] - now) * 1000)),
        }

    def _telemetry_snapshot(self) -> dict:
        return json.loads(json.dumps(self.telemetry, default=str))

    def snapshot(self) -> dict:
        live = self._live_fields()
        now = time.monotonic()
        return {
            "id": self.id,
            "name": self.name,
            "host": self.host,
            "username": self.username,
            "protocol_pref": self.protocol_pref,
            "protocol": self.protocol,
            "protocol_label": self._protocol_label,
            "state": self.state,
            "phase": self.phase,
            "note": self.note,
            "last_error": self.last_error,
            "error_code": self.error_code,
            "auto_reconnect": self.auto_reconnect,
            "created_at": self.created_at,
            "connected_at": self.connected_at,
            "stale": live["stale"],
            "last_rx_age": live["last_rx_age"],
            "last_rx_at": live["last_rx_at"],
            "last_tx_at": self.last_tx_wall,
            "reconnect_attempt": self.reconnect_attempt,
            "reconnect_max_attempts": self._reconnect_max_attempts,
            "next_retry_in": live["next_retry_in"],
            "info": dict(self.info),
            "telemetry": self._telemetry_snapshot(),
            "motion": live["motion"],
            "actuator_hold": live["actuator_hold"],
            "stats": live["stats"],
            "last_command": dict(self._last_command) if self._last_command else None,
            "limits": _limits(),
            "log_count": len(self._log_deque),
            "last_seq": self._seq,
            "subscribers": self.subscriber_count,
            "cert_dir": str(_cert_dir()),
        }

    def _emit_state(
        self,
        state: str,
        *,
        note: str = "",
        phase: Optional[str] = None,
        error: Optional[str] = None,
        error_code: Optional[str] = None,
    ) -> None:
        self.state = state
        if phase is not None:
            self.phase = phase
        self.note = note
        if error is not None:
            self.last_error = error
        if error_code is not None:
            self.error_code = error_code
        self._publish({"type": "state", "data": self.snapshot()})

    def _publish_telemetry(self) -> None:
        self._publish({"type": "telemetry", "data": self._telemetry_snapshot()})

    def _publish_motion(self, active: bool, reason: str = "") -> None:
        now = time.monotonic()
        with self._motion_lock:
            motion = self._motion_snapshot_locked(now)
        self._publish(
            {
                "type": "motion",
                "active": active,
                "reason": reason,
                "motion": motion,
                "ts": time.time(),
            }
        )

    def _publish_actuator(self, active: bool, reason: str = "") -> None:
        now = time.monotonic()
        with self._motion_lock:
            hold = self._actuator_snapshot_locked(now)
        self._publish(
            {
                "type": "actuator_hold",
                "active": active,
                "reason": reason,
                "hold": hold,
                "ts": time.time(),
            }
        )

    # ------------------------------------------------------------------
    # 指令事件
    # ------------------------------------------------------------------
    def _start_command(self, ctype: str, label: str, params: Optional[dict] = None) -> dict:
        self.stats["commands_sent"] += 1
        cmd = {
            "id": uuid.uuid4().hex[:10],
            "type": ctype,
            "label": label,
            "params": params or {},
            "status": "running",
            "ok": None,
            "code": "",
            "errinfo": "",
            "detail": "",
            "started_at": time.time(),
            "finished_at": None,
        }
        self._last_command = dict(cmd)
        self._publish({"type": "command", "command": dict(cmd)})
        return cmd

    def _finish_command(
        self,
        cmd: dict,
        ok: bool,
        detail: str = "",
        code: str = "",
        errinfo: str = "",
    ) -> dict:
        cmd.update(
            status="ok" if ok else "error",
            ok=bool(ok),
            detail=detail,
            code=str(code or ""),
            errinfo=str(errinfo or ""),
            finished_at=time.time(),
        )
        self._last_command = dict(cmd)
        if ok:
            self.stats["commands_ok"] += 1
            level = "success"
        else:
            self.stats["commands_fail"] += 1
            level = "error"
        self._log(
            "cmd",
            f"指令 · {cmd['label']}",
            detail or ("执行成功" if ok else "执行失败"),
            level=level,
            extra={
                "command_id": cmd["id"],
                "ok": bool(ok),
                "code": cmd["code"],
                "errinfo": cmd["errinfo"],
            },
        )
        self._publish({"type": "command", "command": dict(cmd)})
        return cmd

    def _run_command(self, ctype: str, label: str, params: dict, func) -> dict:
        cmd = self._start_command(ctype, label, params)
        try:
            if self.state != STATE_CONNECTED:
                raise AgvControlError("连接未建立，请先连接小车", code="NOT_CONNECTED", retryable=False)
            result = func()
            if isinstance(result, dict):
                ok = bool(result.get("ok"))
                detail = str(result.get("detail", ""))
                code = str(result.get("code", ""))
                errinfo = str(result.get("errinfo", ""))
            else:
                ok, detail, code, errinfo = result
        except Exception as exc:
            msg, code, _ = self._describe_error(exc)
            ok, detail, errinfo = False, msg, msg
        return self._finish_command(cmd, ok, detail, code, errinfo)

    # ------------------------------------------------------------------
    # 错误描述
    # ------------------------------------------------------------------
    def _describe_error(self, exc: Exception) -> tuple[str, str, bool]:
        return _classify_exception(exc, self._connect_timeout)

    # ------------------------------------------------------------------
    # 连接生命周期（后台线程）
    # ------------------------------------------------------------------
    def start(self) -> dict:
        """启动/恢复连接（非阻塞），返回快照。"""
        self._load_runtime_settings()
        if self.state == STATE_CONNECTED and self._want_connected:
            return self.snapshot()
        if self.state == STATE_CONNECTING and self._want_connected:
            return self.snapshot()
        if self.state in (STATE_ERROR, STATE_DISCONNECTED):
            self.reconnect_attempt = 0
            self.next_retry_at = 0.0
        self._initial_done.clear()
        self._want_connected = True
        self._stop_event.clear()
        if self._main_thread is None or not self._main_thread.is_alive():
            self._main_thread = threading.Thread(
                target=self._run,
                name=f"agvctl-{self.id}",
                daemon=True,
            )
            self._main_thread.start()
        else:
            self._wake_event.set()
        return self.snapshot()

    def wait_initial(self, timeout: Optional[float] = None) -> dict:
        if timeout is None:
            timeout = min(20.0, self._connect_timeout + self._accept_timeout + 2.0)
        self._initial_done.wait(timeout)
        return self.snapshot()

    def disconnect(self, note: str = "已主动断开连接") -> dict:
        """主动断开（不触发自动重连）；仅断开，会话保留可再次连接。"""
        self._want_connected = False
        self._intentional_disconnect = True
        self._disconnect_reason = note
        self._disconnect_retryable = True
        self._wake_event.set()
        # 先尽力停止运动，再关闭连接
        with contextlib.suppress(Exception):
            if self.state == STATE_CONNECTED:
                self.release_motion("断开连接")
                self.release_actuator("断开连接")
        self._disconnect_event.set()
        self._conn_stop.set()
        self._close_all_sockets()
        self._initial_done.set()
        return self.snapshot()

    def close(self) -> None:
        """删除会话前的彻底清理。"""
        self._want_connected = False
        with contextlib.suppress(Exception):
            if self.state == STATE_CONNECTED:
                self.release_motion("会话已销毁")
                self.release_actuator("会话已销毁")
        self._stop_event.set()
        self._wake_event.set()
        self._disconnect_event.set()
        self._conn_stop.set()
        self._close_all_sockets()
        self._initial_done.set()
        thread = self._main_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        self._join_conn_threads(timeout=1.0)
        self._emit_state(STATE_CLOSED, note="会话已删除", phase="已关闭")

    # ---- 运行主循环 ----
    def _run(self) -> None:
        while not self._stop_event.is_set():
            if not self._want_connected:
                if self.state not in (STATE_DISCONNECTED, STATE_IDLE, STATE_CLOSED) and not (
                    self.state == STATE_ERROR and not self._intentional_disconnect
                ):
                    self._emit_state(
                        STATE_DISCONNECTED,
                        note=self._disconnect_reason or "已断开连接",
                        phase="已断开",
                    )
                self._wake_event.wait(0.3)
                self._wake_event.clear()
                continue

            self._conn_stop.clear()
            self._disconnect_event.clear()
            self._intentional_disconnect = False
            self._disconnect_reason = ""
            self._disconnect_retryable = True
            self._running = False
            self._reset_connection_runtime()
            self._load_runtime_settings()

            failure: Optional[Exception] = None
            connected_ok = False
            try:
                self._emit_state(
                    STATE_CONNECTING,
                    note=f"正在连接 {self.host} …",
                    phase="探测协议",
                    error="",
                    error_code="",
                )
                self._log("sys", "开始连接", f"目标 {self.host}（协议偏好 {self.protocol_pref}）")
                self._connect_once()
                connected_ok = True
                self.reconnect_attempt = 0
                self.next_retry_at = 0.0
                self.last_error = ""
                self.error_code = ""
                self.connected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self._initial_done.set()
                self._emit_state(
                    STATE_CONNECTED,
                    note=f"已连接 {self.host}（{self._protocol_label}）",
                    phase="控制通道已就绪",
                )
                self._log(
                    "sys",
                    "连接成功",
                    f"{self._protocol_label} · {self.host}",
                    level="success",
                )
                self._alert("success", f"已连接 {self.host}（{self._protocol_label}）")
                self._session_wait()
                if not self._intentional_disconnect and self._want_connected:
                    reason = self._disconnect_reason or "连接已断开"
                    self.last_error = reason
                    self._log("sys", "连接已断开", reason, level="warn")
                    self._alert("warning", f"连接已断开：{reason}")
                elif self._intentional_disconnect:
                    self._log("sys", "已断开连接", self._disconnect_reason or "主动断开")
            except Exception as exc:  # noqa: BLE001
                if self._intentional_disconnect or not self._want_connected:
                    if not self._disconnect_reason:
                        self._disconnect_reason = "已主动断开连接"
                else:
                    failure = exc
                    msg, code, retryable = self._describe_error(exc)
                    self._disconnect_reason = msg
                    self._disconnect_retryable = retryable
                    self.last_error = msg
                    self.error_code = code
                    self._log("sys", "连接失败", f"{msg}（{code}）" if code else msg, level="error")
                    self._alert("error", f"连接失败：{msg}")
            finally:
                self._cleanup_transport()

            if self._stop_event.is_set():
                break

            if not self._want_connected:
                self._emit_state(
                    STATE_DISCONNECTED,
                    note=self._disconnect_reason or "已主动断开连接",
                    phase="已断开",
                )
                self._initial_done.set()
                continue

            # 判断是否重连
            retryable = self._disconnect_retryable
            if failure is not None:
                retryable = self._describe_error(failure)[2]
            retries_exhausted = self.reconnect_attempt >= self._reconnect_max_attempts
            can_retry = (
                self.auto_reconnect
                and self._reconnect_enabled
                and retryable
                and not retries_exhausted
            )

            if not can_retry:
                self._want_connected = False
                reason = self._disconnect_reason or "连接已断开"
                if not retryable:
                    self._emit_state(
                        STATE_ERROR,
                        note=reason,
                        phase="连接失败",
                        error=reason,
                        error_code=self.error_code,
                    )
                elif retries_exhausted:
                    limit_note = (
                        f"{reason} · 自动重连已达 {self._reconnect_max_attempts} 次上限，已停止重试"
                    )
                    self.last_error = limit_note
                    self._emit_state(
                        STATE_ERROR,
                        note=limit_note,
                        phase="重连失败",
                        error=limit_note,
                        error_code=self.error_code,
                    )
                    self._log("sys", "停止重连", limit_note, level="error")
                else:
                    self._emit_state(
                        STATE_DISCONNECTED,
                        note=reason,
                        phase="已断开",
                        error=reason,
                    )
                self._initial_done.set()
                continue

            # 指数退避重连
            self.reconnect_attempt += 1
            self.stats["reconnects"] += 1
            delay = min(
                self._reconnect_max,
                self._reconnect_base * (2 ** (self.reconnect_attempt - 1)),
            )
            delay = max(0.2, delay)
            self.next_retry_at = time.time() + delay
            reason = self._disconnect_reason or "连接已断开"
            self._emit_state(
                STATE_RECONNECTING,
                note=f"{reason} · {delay:.0f}s 后第 {self.reconnect_attempt} 次重连",
                phase="等待重连",
                error=reason,
                error_code=self.error_code,
            )
            self._initial_done.set()
            self._log(
                "sys",
                "等待重连",
                f"{reason}，{delay:.1f}s 后第 {self.reconnect_attempt} 次重连"
                f"（下次重试 {datetime.fromtimestamp(self.next_retry_at).strftime('%H:%M:%S')}）",
                level="warn",
            )
            self._wait_retry_delay(delay)
            self.next_retry_at = 0.0
            if self._stop_event.is_set():
                break
            if not self._want_connected:
                continue

    def _wait_retry_delay(self, delay: float) -> None:
        deadline = time.monotonic() + delay
        while not self._stop_event.is_set() and self._want_connected:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if self._wake_event.wait(min(0.2, remaining)):
                self._wake_event.clear()
                return

    def _session_wait(self) -> None:
        while not self._stop_event.is_set() and self._want_connected:
            if self._disconnect_event.wait(0.15):
                break
            if self._intentional_disconnect:
                break
        if self._stop_event.is_set() and not self._disconnect_reason:
            self._disconnect_reason = "会话已关闭"
            self._intentional_disconnect = True

    def _reset_connection_runtime(self) -> None:
        self.protocol = ""
        self.telemetry = self._empty_telemetry()
        self.info.update(
            {
                "usr_id": None,
                "robot_id": "",
                "agv_type": "",
                "prod_no": "",
                "local_ip": "",
                "car_type": None,
                "max_speed": None,
                "probe": {},
                "ports": {},
            }
        )
        self.last_rx_mono = 0.0
        self.last_rx_wall = None
        self.last_tx_wall = None
        self._old_seq = 0
        self._secondary_exit = False
        self._pending.clear()
        with self._motion_lock:
            self._motion = None
            self._actuator_hold = None

    # ---- socket 跟踪 ----
    def _track(self, sock) -> None:
        with self._socks_lock:
            self._socks.add(sock)

    def _untrack(self, sock) -> None:
        with self._socks_lock:
            self._socks.discard(sock)

    def _close_sock(self, sock) -> None:
        if sock is None:
            return
        self._untrack(sock)
        with contextlib.suppress(Exception):
            sock.close()

    def _close_all_sockets(self) -> None:
        with self._socks_lock:
            socks = list(self._socks)
            self._socks.clear()
        for sock in socks:
            with contextlib.suppress(Exception):
                sock.close()

    def _join_conn_threads(self, timeout: float = 1.0) -> None:
        current = threading.current_thread()
        for thread in (self._rx_thread, self._ticker_thread):
            if (
                thread is not None
                and thread.is_alive()
                and thread is not current
            ):
                thread.join(timeout=timeout)
        self._rx_thread = None
        self._ticker_thread = None

    def _cleanup_transport(self) -> None:
        # 旧协议主动断开时上报注销帧
        if (
            self._intentional_disconnect
            and self._old_agv is not None
            and self._running
        ):
            with contextlib.suppress(Exception):
                self._old_agv.sendall(
                    frame40(
                        MSG_LEGACY_LOGOUT,
                        user_id=self.info.get("usr_id") or 0,
                        payload=b"",
                        seq=self._old_next_seq(),
                    )
                )
        with self._motion_lock:
            had_motion = self._motion is not None
            had_act = self._actuator_hold is not None
            self._motion = None
            self._actuator_hold = None
        self._running = False
        self._conn_stop.set()
        self._close_all_sockets()
        self._sock = None
        self._old_agv = None
        self._old_cli = None
        self._old_server = None
        self._pending.clear()
        self._join_conn_threads(timeout=1.0)
        if had_motion:
            self._publish({"type": "motion", "active": False, "reason": "连接已断开", "motion": None, "ts": time.time()})
        if had_act:
            self._publish({"type": "actuator_hold", "active": False, "reason": "连接已断开", "hold": None, "ts": time.time()})

    def _fail_link(self, reason: str, retryable: bool = True) -> None:
        if self._disconnect_event.is_set():
            return
        self._disconnect_reason = reason
        self._disconnect_retryable = retryable
        self._disconnect_event.set()
        self._conn_stop.set()
        self._close_all_sockets()

    # ------------------------------------------------------------------
    # 连接阶段
    # ------------------------------------------------------------------
    def _emit_phase(self, phase: str, note: str) -> None:
        self._emit_state(STATE_CONNECTING, note=note, phase=phase)

    def _connect_once(self) -> None:
        self._emit_phase("探测协议", f"正在探测 {self.host}:{self._probe_port} …")
        probe = self._discover()
        self.info["probe"] = {
            "protocol": probe["protocol"],
            "retVal": probe["retVal"],
            "res2": probe["res2"],
            "elapsed_ms": probe.get("elapsed_ms"),
        }
        pref = self.protocol_pref
        proto = probe["protocol"] if pref == "auto" else pref
        if proto == "new":
            if probe["protocol"] != "new":
                raise AgvControlError(
                    f"设备协商为旧协议（版本 {probe['retVal']}），无法按新协议连接，请改用 auto 或 old",
                    code="PROTOCOL_MISMATCH",
                    retryable=False,
                )
            self.protocol = "new"
            self.info["ports"] = {"probe": self._probe_port, "control": self._tls_port}
            self._log(
                "sys",
                "协议探测",
                f"新协议（TLS {self._tls_port}，协议版本 {probe['retVal']}）",
            )
            self._emit_phase("登录认证", f"正在登录 {self.host}（新协议 TLS {self._tls_port}）…")
            self._connect_new(probe)
        elif proto == "old":
            if probe["protocol"] != "old":
                raise AgvControlError(
                    f"设备协商为新协议（版本 {probe['retVal']}），无法按旧协议连接，请改用 auto 或 new",
                    code="PROTOCOL_MISMATCH",
                    retryable=False,
                )
            self.protocol = "old"
            self.info["ports"] = {"probe": self._probe_port, "control": self._legacy_port}
            self._log(
                "sys",
                "协议探测",
                f"旧协议（探测/登录 {self._probe_port}，控制 {self._legacy_port}）",
            )
            self._emit_phase("登录认证", f"正在登录 {self.host}（旧协议）…")
            self._connect_old()
        else:
            raise AgvControlError(f"未知协议类型: {proto}", code="PROTOCOL", retryable=False)

    def _discover(self) -> dict:
        timeout = self._connect_timeout
        sock = None
        started = time.monotonic()
        try:
            sock = socket.create_connection((self.host, self._probe_port), timeout=timeout)
            self._track(sock)
            sock.settimeout(timeout)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.sendall(handshake_probe())
            payload = recv_first_packet(sock)
        except Exception as exc:
            msg, code, _ = self._describe_error(exc)
            raise AgvControlError(
                f"探测失败：{msg}", code=code, retryable=code not in ("BAD_PROBE",)
            ) from exc
        finally:
            if sock is not None:
                self._close_sock(sock)
        if len(payload) != 68:
            raise AgvControlError(
                f"探测响应长度异常（{len(payload)} 字节），目标可能不是 AGV 控制端口 {self._probe_port}",
                code="BAD_PROBE",
                retryable=False,
            )
        info = parse_challenge_payload(payload)
        info["elapsed_ms"] = round((time.monotonic() - started) * 1000, 1)
        return info

    # ------------------------------------------------------------------
    # 新协议（TLS 9002 + JSON）
    # ------------------------------------------------------------------
    def _tls_connect(self) -> ssl.SSLSocket:
        cdir = _cert_dir()
        key = cdir / "kclient.key.pem"
        cert = cdir / "kclient.cert.pem"
        trust = cdir / "tclient.cert.pem"
        if not key.exists() or not cert.exists():
            raise AgvControlError(
                f"缺少 TLS 客户端证书（{cdir}/kclient.key.pem / kclient.cert.pem），请检查 agv_control.cert_dir 配置",
                code="CERT_MISSING",
                retryable=False,
            )
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        try:
            ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
        except ssl.SSLError:
            pass
        ctx.check_hostname = False
        if self._tls_verify and trust.exists():
            ctx.verify_mode = ssl.CERT_REQUIRED
            ctx.load_verify_locations(cafile=str(trust))
        else:
            ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
        except Exception as exc:
            raise AgvControlError(
                f"加载 TLS 客户端证书失败：{exc}",
                code="CERT_ERROR",
                retryable=False,
            ) from exc

        raw = None
        try:
            raw = socket.create_connection((self.host, self._tls_port), timeout=self._connect_timeout)
            self._track(raw)
            raw.settimeout(self._connect_timeout)
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            raw.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            sslsock = ctx.wrap_socket(raw, server_hostname=None)
            self._untrack(raw)
            self._track(sslsock)
            return sslsock
        except Exception:
            if raw is not None:
                self._close_sock(raw)
            raise

    def _connect_new(self, probe: dict) -> None:
        challenge = probe["challenge"]
        local_ip = detect_local_ip(self.host, self._tls_port, self._local_ip_override)
        self.info["local_ip"] = local_ip
        self.info["lan_type"] = self._lan_type
        login_json = build_new_login_json(
            self.username,
            self.password,
            challenge,
            self._client_info,
            local_ip,
        )
        # 1) TLS 登录（短连接）
        self._emit_phase("登录认证", f"正在向 {self.host} 提交登录认证…")
        ls = None
        try:
            ls = self._tls_connect()
            ls.settimeout(self._connect_timeout)
            ls.sendall(build_new_login_frame(login_json))
            frame = recv_frame40(ls)
        except AgvControlError:
            raise
        except Exception as exc:
            msg, code, retryable = self._describe_error(exc)
            raise AgvControlError(f"登录连接失败：{msg}", code=code, retryable=retryable) from exc
        finally:
            if ls is not None:
                self._close_sock(ls)

        try:
            resp = json.loads(decode_text(frame["payload"]))
        except Exception as exc:  # noqa: BLE001
            raise AgvControlError(
                f"登录响应不是有效 JSON（msgType={frame['msg_type']:#x}）",
                code="BAD_LOGIN_REPLY",
                retryable=False,
            ) from exc
        err = resp.get("errCode", resp.get("errcode", 0))
        try:
            err_int = int(err)
        except (TypeError, ValueError):
            err_int = -1
        if err_int != 0:
            extra = (
                resp.get("errinfo")
                or resp.get("errInfo")
                or resp.get("msg")
                or resp.get("message")
                or ""
            )
            hints = {
                4096: "设备未知错误",
                4097: "账号或密码错误",
                4098: "账号或密码错误",
                4100: "该账号已在其他客户端登录",
            }
            if err_int in (4097, 4098):
                message = f"登录失败：账号或密码错误（errCode={err_int}）"
            elif err_int == 4100:
                ip = resp.get("client_ip") or extra or "未知"
                message = f"登录失败：该账号已被其他客户端占用（errCode=4100，占用 IP: {ip}）"
            else:
                hint = hints.get(err_int, "设备返回错误")
                message = f"登录失败：{hint}（errCode={err}）"
                if extra:
                    message += f" {extra}"
            raise AgvControlError(
                message,
                code=f"LOGIN_{err_int}",
                retryable=False,
            )
        usr_id = int(resp.get("usrid", 0) or 0)
        if usr_id == 0:
            raise AgvControlError(
                f"登录响应缺少 usrId：{resp}",
                code="BAD_LOGIN_REPLY",
                retryable=False,
            )
        self.info["usr_id"] = usr_id
        self._log(
            "sys",
            "登录成功",
            f"usrId={usr_id} · client_ip={resp.get('client_ip') or local_ip}",
            level="success",
        )

        # 2) TLS 控制长连接
        self._emit_phase("建立控制通道", "正在建立控制长连接…")
        sock = self._tls_connect()
        sock.settimeout(0.5)
        self._sock = sock
        self._running = True
        self.last_rx_mono = time.monotonic()
        self._pending.clear()
        self._rx_thread = threading.Thread(
            target=self._new_rx_loop,
            name=f"agvctl-rx-{self.id}",
            daemon=True,
        )
        self._rx_thread.start()

        payload = self._new_request_frames(
            MSG_NEW_CONNECT,
            json.dumps({"lan_type": self._lan_type}, separators=(",", ":")),
            timeout=self._connect_timeout,
            log_tx=True,
            label="建立控制通道 msgType=65552",
        )
        try:
            car = json.loads(decode_text(payload))
        except Exception:
            car = {}
        mp = (car.get("msg_param") or [{}])[0]
        code = str(mp.get("code", ""))
        errinfo = str(mp.get("errinfo", ""))
        if code != "0":
            msg = (
                "建立控制通道失败：登录态已失效（code=5）"
                if code == "5"
                else f"建立控制通道失败：code={code} {errinfo or '设备拒绝连接'}"
            )
            raise AgvControlError(msg, code=f"CONNECT_{code or 'ERR'}", retryable=False)
        robot_id = str(car.get("robot_id", "") or "")
        agv_type = str(car.get("agv_type", "") or "")
        prod_no = str(car.get("prod_no", "") or "")
        if car.get("lan_type") not in (None, ""):
            self.info["lan_type"] = str(car.get("lan_type"))
        self.info["robot_id"] = robot_id
        self.info["agv_type"] = agv_type
        self.info["prod_no"] = prod_no
        if robot_id:
            self.name = robot_id
        self.telemetry["robot_id"] = robot_id
        self.telemetry["agv_type"] = agv_type
        self.telemetry["prod_no"] = prod_no
        self.telemetry["car_info"] = car
        self._log(
            "sys",
            "控制通道已建立",
            f"robot_id={robot_id or '-'} · agv_type={agv_type or '-'}"
            f" · prod_no={prod_no or '-'}",
            level="success",
        )

        # 3) 获取能力模板（失败不阻断连接）
        try:
            cap_payload = self._new_request_frames(
                MSG_NEW_GET_CAP,
                "",
                timeout=min(3.0, self._connect_timeout),
                log_tx=True,
                label="请求能力模板 msgType=2",
            )
            cap = json.loads(decode_text(cap_payload))
            self.telemetry["capability"] = cap
            self._publish_telemetry()
            self._log("sys", "能力模板已获取", "msgType=2")
        except AgvControlError as exc:
            if self._disconnect_event.is_set():
                raise
            self._log("sys", "获取能力模板失败", exc.message, level="warn")

        # 4) 启动心跳/状态轮询/运动节拍线程
        self._conn_stop.clear()
        self._ticker_thread = threading.Thread(
            target=self._new_ticker_loop,
            name=f"agvctl-tick-{self.id}",
            daemon=True,
        )
        self._ticker_thread.start()
        self._publish_telemetry()

    def _new_rx_loop(self) -> None:
        try:
            while self._running and not self._conn_stop.is_set() and self._sock is not None:
                frame = self._recv_frame_conn(self._sock)
                if frame is None:
                    break
                self._on_new_frame(frame)
        except Exception as exc:  # noqa: BLE001
            if self._running and not self._conn_stop.is_set() and not self._intentional_disconnect:
                if isinstance(exc, ConnectionError):
                    reason = f"设备已断开连接（{exc}）"
                else:
                    reason = f"接收异常：{exc}"
                self._fail_link(reason)
        finally:
            self._running = False

    def _recv_frame_conn(self, sock) -> Optional[dict]:
        """在当前连接上读取一帧；socket 超时只跳出继续等，不丢半包。"""
        head = self._recv_exact_conn(sock, HEADER_LEN)
        if head is None:
            return None
        msg_len = struct.unpack_from(">I", head, 4)[0]
        if msg_len < HEADER_LEN or msg_len > 8 * 1024 * 1024:
            raise ValueError(f"invalid frame length: {msg_len}")
        payload = self._recv_exact_conn(sock, msg_len - HEADER_LEN)
        if payload is None:
            return None
        return parse_frame40(head + payload)

    def _recv_exact_conn(self, sock, n: int) -> Optional[bytes]:
        buf = bytearray()
        while len(buf) < n:
            if self._conn_stop.is_set() or not self._running:
                return None
            try:
                chunk = sock.recv(n - len(buf))
            except socket.timeout:
                continue
            except ssl.SSLWantReadError:
                continue
            except OSError:
                if self._conn_stop.is_set() or not self._running:
                    return None
                raise
            if not chunk:
                raise ConnectionError("socket closed by peer")
            buf += chunk
        return bytes(buf)

    def _on_new_frame(self, frame: dict) -> None:
        t = frame["msg_type"]
        payload = frame["payload"]
        now = time.monotonic()
        self.last_rx_mono = now
        self.last_rx_wall = datetime.now().strftime("%H:%M:%S")
        self.stats["rx_count"] += 1
        self.stats["bytes_recv"] += len(payload) + HEADER_LEN

        if t == MSG_NEW_HEARTBEAT:
            try:
                info = json.loads(decode_text(payload))
            except Exception:
                info = {}
            self.telemetry["last_heartbeat"] = info
            self.telemetry["last_heartbeat_at"] = time.time()
            sc = info.get("secondary_confirm")
            if sc is not None:
                sc = str(sc)
                prev = self.telemetry.get("secondary_confirm")
                self.telemetry["secondary_confirm"] = sc
                self.telemetry["secondary_confirm_at"] = time.time()
                if sc != prev:
                    if sc == "0":
                        self._log("sys", "设备请求二次确认", "secondary_confirm=0，请在 30 秒内确认", level="warn")
                        self._alert("warning", "设备请求二次确认，请在 30 秒内确认", kind="secondary_confirm")
                    elif sc == "2":
                        self._log("sys", "设备要求退出控制", "secondary_confirm=2", level="error")
                        self._alert("error", "设备要求退出控制（secondary_confirm=2）", kind="secondary_confirm")
                        self._secondary_exit = True
                    else:
                        self._log("sys", "二次确认状态", f"secondary_confirm={sc}")
            self._publish_telemetry()
            # 收到设备心跳必须立即回空 msgType 1
            try:
                self._send_json(MSG_NEW_HEARTBEAT, "", log_tx=False)
            except Exception:  # noqa: BLE001
                pass
            if self._secondary_exit:
                self._secondary_exit = False
                self.release_motion("设备要求退出控制")
                with self._motion_lock:
                    self._actuator_hold = None
                self._fail_link("设备要求退出控制（secondary_confirm=2）", retryable=False)
            return

        if t == MSG_NEW_GET_STATUS:
            try:
                obj = json.loads(decode_text(payload))
            except Exception:
                obj = {"_raw": decode_text(payload)}
            self.telemetry["status"] = obj
            self.telemetry["last_status_at"] = time.time()
            self._publish_telemetry()
            self._put_pending(t, payload)
            return

        if t == MSG_NEW_GET_CAP:
            try:
                obj = json.loads(decode_text(payload))
            except Exception:
                obj = {"_raw": decode_text(payload)}
            self.telemetry["capability"] = obj
            self._publish_telemetry()
            self._put_pending(t, payload)
            return

        if t == MSG_NEW_EXECUTE:
            if self._has_pending(t):
                self._put_pending(t, payload)
            else:
                # 运动过程/设备主动回报的 msgType 3
                self._handle_unsolicited_exec_reply(payload)
            return

        if t == MSG_NEW_CONNECT:
            self._put_pending(t, payload)
            return

        # 4 急停应答 / 5 AVD 应答 / 其他
        if not self._put_pending(t, payload):
            text = decode_text(payload)
            self._log(
                "rx",
                f"RX msgType={t}",
                _json_preview(text),
                msg_type=t,
            )

    def _handle_unsolicited_exec_reply(self, payload: bytes) -> None:
        code, errinfo = self._parse_reply_code(payload)
        with self._motion_lock:
            active = self._motion is not None
            if active and code not in ("", "0"):
                self._motion = None
        if active and code not in ("", "0"):
            msg = f"运动指令被设备拒绝：code={code} {errinfo}"
            self._log("sys", "运动指令被拒绝", msg, level="error")
            self._alert("error", msg)
            self._publish_motion(False, msg)

    def _has_pending(self, msg_type: int) -> bool:
        with self._pending_lock:
            return msg_type in self._pending

    def _put_pending(self, msg_type: int, payload: bytes) -> bool:
        with self._pending_lock:
            q = self._pending.get(msg_type)
        if q is None:
            return False
        try:
            q.put_nowait(payload)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                q.get_nowait()
            with contextlib.suppress(queue.Full):
                q.put_nowait(payload)
        return True

    def _new_rx_put_pending(self) -> None:  # pragma: no cover - 占位保持结构清晰
        return None

    def _new_ticker_loop(self) -> None:
        next_status = 0.0
        next_tick = 0.0
        while self._running and not self._conn_stop.is_set():
            now = time.monotonic()
            self._tick_motion_and_actuator(now)
            if now >= next_status:
                next_status = now + max(0.5, self._status_interval)
                try:
                    self._send_json(MSG_NEW_GET_STATUS, "", log_tx=False)
                except Exception:  # noqa: BLE001
                    break
            if self.last_rx_mono and now - self.last_rx_mono > self._heartbeat_timeout:
                age = now - self.last_rx_mono
                self._fail_link(f"心跳超时：{age:.1f}s 未收到设备数据")
                break
            if now >= next_tick:
                next_tick = now + TICK_INTERVAL
                self._publish({"type": "tick", "data": self._live_fields()})
            self._conn_stop.wait(0.02)

    def _send_new_raw(
        self,
        data: bytes,
        *,
        log_tx: bool = False,
        label: str = "",
        msg_type: Optional[int] = None,
        text: str = "",
    ) -> None:
        sock = self._sock
        if sock is None or not self._running or self._conn_stop.is_set():
            raise AgvControlError("连接未建立或已断开", code="NOT_CONNECTED", retryable=False)
        with self._send_lock:
            if self._sock is None or not self._running:
                raise AgvControlError("连接未建立或已断开", code="NOT_CONNECTED", retryable=False)
            try:
                sock.sendall(data)
            except Exception as exc:
                self._fail_link(f"发送失败：{exc}")
                raise AgvControlError(
                    f"发送失败，连接已断开：{exc}", code="SEND_FAILED", retryable=True
                ) from exc
        self.stats["tx_count"] += 1
        self.stats["bytes_sent"] += len(data)
        self.last_tx_wall = datetime.now().strftime("%H:%M:%S")
        if log_tx:
            self._log(
                "tx",
                label or f"TX msgType={msg_type if msg_type is not None else '?'}",
                _json_preview(text),
                msg_type=msg_type,
            )

    def _send_json(
        self,
        msg_type: int,
        json_text: str = "",
        *,
        log_tx: bool = False,
        label: str = "",
    ) -> None:
        frame = build_new_json_frame(self.info.get("usr_id") or 0, msg_type, json_text)
        self._send_new_raw(
            frame,
            log_tx=log_tx,
            label=label or f"TX msgType={msg_type}",
            msg_type=msg_type,
            text=json_text,
        )

    def _wait_pending(self, q: queue.Queue, msg_type: int, timeout: float) -> bytes:
        deadline = time.monotonic() + timeout
        while True:
            if self._disconnect_event.is_set():
                raise AgvControlError(
                    self._disconnect_reason or "连接已断开",
                    code="DISCONNECTED",
                    retryable=True,
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AgvControlError(
                    f"等待设备响应超时（msgType {msg_type}，{timeout:.1f}s）",
                    code="TIMEOUT",
                    retryable=True,
                )
            try:
                return q.get(timeout=min(0.2, remaining))
            except queue.Empty:
                continue

    def _new_request_frames(
        self,
        msg_type: int,
        json_text: str = "",
        *,
        repeat: int = 1,
        interval: float = 0.0,
        timeout: Optional[float] = None,
        log_tx: bool = False,
        label: str = "",
    ) -> bytes:
        timeout = timeout or self._connect_timeout
        q: queue.Queue = queue.Queue(maxsize=64)
        with self._request_lock:
            with self._pending_lock:
                self._pending[msg_type] = q
            try:
                count = max(1, int(repeat))
                for i in range(count):
                    self._send_json(msg_type, json_text, log_tx=log_tx and i == 0, label=label)
                    if i + 1 < count:
                        time.sleep(max(0.0, interval))
                return self._wait_pending(q, msg_type, timeout)
            finally:
                with self._pending_lock:
                    if self._pending.get(msg_type) is q:
                        self._pending.pop(msg_type, None)

    @staticmethod
    def _parse_reply_code(payload: bytes) -> tuple[str, str]:
        try:
            obj = json.loads(decode_text(payload))
            p = (obj.get("msg_param") or [{}])[0]
            return str(p.get("code", "")), str(p.get("errinfo", ""))
        except Exception:
            return "", decode_text(payload)

    def _new_capability(self, cmd_type: str, params: dict, repeat: int = 1, interval: float = 0.1) -> dict:
        robot_id = self.info.get("robot_id") or self.telemetry.get("robot_id") or ""
        if not robot_id:
            raise AgvControlError("缺少 robot_id，无法发送能力指令", code="NO_ROBOT_ID", retryable=False)
        params = {str(k): str(v) for k, v in (params or {}).items() if k != "cmd_type"}
        body = {"cmd_type": cmd_type}
        body.update(params)
        text = json_capability(robot_id, body)
        payload = self._new_request_frames(
            MSG_NEW_EXECUTE,
            text,
            repeat=repeat,
            interval=interval,
            timeout=self._connect_timeout,
            log_tx=True,
            label=f"能力指令 {cmd_type} (msgType=3)",
        )
        code, errinfo = self._parse_reply_code(payload)
        if code != "0":
            detail = f"设备拒绝执行：code={code or '?'} {errinfo}".strip()
            return {"ok": False, "detail": detail, "code": code, "errinfo": errinfo}
        return {"ok": True, "detail": f"执行成功（code=0 {errinfo}）".strip(), "code": code, "errinfo": errinfo}

    def _new_avd(self, on: bool) -> dict:
        robot_id = self.info.get("robot_id") or self.telemetry.get("robot_id") or ""
        if not robot_id:
            raise AgvControlError("缺少 robot_id，无法发送 AVD 指令", code="NO_ROBOT_ID", retryable=False)
        opt = "1" if on else "0"
        text = json_capability(robot_id, {"cmd_type": "PARAM_CTRL_AVD", "opt_type": opt})
        payload = self._new_request_frames(
            MSG_NEW_AVD,
            text,
            timeout=self._connect_timeout,
            log_tx=True,
            label=f"AVD {'开' if on else '关'} (msgType=5)",
        )
        code, errinfo = self._parse_reply_code(payload)
        if code != "0":
            return {
                "ok": False,
                "detail": f"设备拒绝执行：code={code or '?'} {errinfo}".strip(),
                "code": code,
                "errinfo": errinfo,
            }
        self.telemetry["avd"] = bool(on)
        self._publish_telemetry()
        return {"ok": True, "detail": f"AVD 已{'开启' if on else '关闭'}（code=0）", "code": code, "errinfo": errinfo}

    # ------------------------------------------------------------------
    # 旧协议（TCP 9000 登录 + TCP 8060 控制）
    # ------------------------------------------------------------------
    def _old_next_seq(self) -> int:
        with self._seq_lock:
            v = self._old_seq
            self._old_seq = (self._old_seq + 1) & 0x7FFFFFFF
            return v

    def _connect_old(self) -> None:
        local_ip = detect_local_ip(self.host, self._legacy_port, self._local_ip_override)
        self.info["local_ip"] = local_ip
        # 1) 9000 探测 + 登录
        sock = None
        try:
            sock = socket.create_connection((self.host, self._probe_port), timeout=self._connect_timeout)
            self._track(sock)
            sock.settimeout(self._connect_timeout)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.sendall(handshake_probe())
            payload = recv_first_packet(sock)
            if len(payload) != 68:
                raise AgvControlError(
                    f"旧协议探测响应长度异常：{len(payload)}",
                    code="BAD_PROBE",
                    retryable=False,
                )
            ch = parse_challenge_payload(payload)
            challenge = ch["challenge"]
            if ch["protocol"] != "old":
                raise AgvControlError(
                    f"设备协商为新协议（版本 {ch['retVal']}），无法按旧协议登录",
                    code="PROTOCOL_MISMATCH",
                    retryable=False,
                )
            logged = False
            last_error = "登录失败"
            for _attempt in range(3):
                sock.sendall(build_old_login_frame(self.username, self.password, challenge))
                payload = recv_first_packet(sock)
                if len(payload) == 24:
                    res = parse_recognize_payload(payload)
                    if not res["success"]:
                        raise AgvControlError(
                            f"登录失败：loginResult={res['loginResult']} errorCode={res['errorCode']}",
                            code=f"LOGIN_{res['errorCode']}",
                            retryable=False,
                        )
                    self.info["usr_id"] = res["usrId"]
                    self._log(
                        "sys",
                        "登录成功",
                        f"usrId={res['usrId']}（旧协议）",
                        level="success",
                    )
                    logged = True
                    break
                if len(payload) == 68:
                    challenge = parse_challenge_payload(payload)["challenge"]
                    self._log("sys", "收到新挑战", "重新计算登录凭据", level="warn")
                    continue
                if len(payload) == 48:
                    info = parse_long_connect_payload(payload)
                    if info["success"]:
                        self.info["usr_id"] = info["userId"]
                        self._log(
                            "sys",
                            "登录成功",
                            f"usrId={info['userId']}（长连接应答）",
                            level="success",
                        )
                        logged = True
                        break
                    raise AgvControlError(
                        f"旧协议长连接登录失败：retCode={info['retCode']}",
                        code="LOGIN_REJECTED",
                        retryable=False,
                    )
                raise AgvControlError(
                    f"登录响应长度异常：{len(payload)}",
                    code="BAD_LOGIN_REPLY",
                    retryable=True,
                )
            if not logged:
                raise AgvControlError(last_error, code="LOGIN_FAILED", retryable=False)
        except AgvControlError:
            raise
        except Exception as exc:
            msg, code, retryable = self._describe_error(exc)
            raise AgvControlError(f"登录连接失败：{msg}", code=code, retryable=retryable) from exc
        finally:
            if sock is not None:
                self._close_sock(sock)

        # 2) 建立 8060 控制通道并等待回连
        self._emit_phase("建立控制通道", f"正在监听本机端口并等待 AGV 回连…")
        server = None
        cli = None
        bind_port = self._bind_port
        try:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            # Windows 上 SO_REUSEADDR 会允许重复绑定同一端口，反而不利于发现端口占用后回退临时端口
            if os.name != "nt":
                server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                server.bind(("0.0.0.0", bind_port))
            except OSError:
                self._log(
                    "sys",
                    "端口占用",
                    f"本机端口 {bind_port} 不可用，改用临时端口",
                    level="warn",
                )
                server.bind(("0.0.0.0", 0))
                bind_port = server.getsockname()[1]
            server.listen(1)
            server.settimeout(self._accept_timeout)
            self._old_server = server
            self._track(server)
            self._log("sys", "等待 AGV 回连", f"本机 {local_ip}:{bind_port}（0.0.0.0:{bind_port}）")

            cli = socket.create_connection((self.host, self._legacy_port), timeout=self._connect_timeout)
            self._track(cli)
            cli.settimeout(self._connect_timeout)
            cli.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            payload8 = socket.inet_aton(local_ip) + struct.pack(">I", bind_port)
            frame = frame40(
                MSG_LEGACY_LONG_CONNECT,
                user_id=self.info.get("usr_id") or 0,
                payload=payload8,
                seq=self._old_next_seq(),
            )
            cli.sendall(frame)
            resp = recv_first_packet(cli)
            if len(resp) == 48:
                info = parse_long_connect_payload(resp)
                if not info["success"]:
                    raise AgvControlError(
                        f"旧协议长连接被拒绝：retCode={info['retCode']}",
                        code="LONG_CONNECT_REJECTED",
                        retryable=False,
                    )
                self._log(
                    "sys",
                    "长连接注册成功",
                    f"msgType={info['msgType']} userId={info['userId']}",
                    level="success",
                )
            elif len(resp) == 24:
                info = parse_recognize_payload(resp)
                if not info["success"]:
                    raise AgvControlError(
                        f"旧协议控制通道被拒绝：loginResult={info['loginResult']}",
                        code="LONG_CONNECT_REJECTED",
                        retryable=False,
                    )
            else:
                self._log(
                    "sys",
                    "长连接应答",
                    f"长度 {len(resp)} 字节（按已接受处理）",
                    level="warn",
                )

            try:
                agv, addr = server.accept()
            except socket.timeout as exc:
                raise AgvControlError(
                    f"AGV 未在 {self._accept_timeout:.0f}s 内回连 {local_ip}:{bind_port}"
                    "（请检查防火墙是否放行该端口、本机 IP 是否正确）",
                    code="CALLBACK_TIMEOUT",
                    retryable=True,
                ) from exc
            finally:
                self._close_sock(server)
                self._old_server = None
            self._track(agv)
            agv.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            agv.settimeout(0.5)
            cli.settimeout(0.5)
            self._old_agv = agv
            self._old_cli = cli
            self._log(
                "sys",
                "AGV 已回连",
                f"来自 {addr[0]}:{addr[1]}",
                level="success",
            )
        except AgvControlError:
            if server is not None:
                self._close_sock(server)
            if cli is not None:
                self._close_sock(cli)
            raise
        except Exception as exc:
            if server is not None:
                self._close_sock(server)
            if cli is not None:
                self._close_sock(cli)
            msg, code, retryable = self._describe_error(exc)
            raise AgvControlError(f"建立控制通道失败：{msg}", code=code, retryable=retryable) from exc

        self._running = True
        self.last_rx_mono = time.monotonic()
        self._rx_thread = threading.Thread(
            target=self._old_rx_loop,
            name=f"agvctl-rx-{self.id}",
            daemon=True,
        )
        self._rx_thread.start()
        self._conn_stop.clear()
        self._ticker_thread = threading.Thread(
            target=self._old_ticker_loop,
            name=f"agvctl-tick-{self.id}",
            daemon=True,
        )
        self._ticker_thread.start()

        # 等待最初车辆类型/心跳信息，最多 1.5s（不阻断连接）
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and self._running:
            if self.telemetry.get("vehicle") is not None and self.telemetry.get("heartbeat") is not None:
                break
            if self._disconnect_event.is_set():
                raise AgvControlError(
                    self._disconnect_reason or "旧协议连接已断开",
                    code="DISCONNECTED",
                    retryable=True,
                )
            time.sleep(0.05)
        vehicle = self.telemetry.get("vehicle") or {}
        if vehicle:
            self._log(
                "sys",
                "车辆信息已获取",
                f"carType={vehicle.get('carType')} speed={vehicle.get('speed')} "
                f"turntable={vehicle.get('turntable')} avdFlag={vehicle.get('avdFlag')}",
            )
        else:
            self._log("sys", "尚未收到车辆信息", "使用默认 carType=0", level="warn")
        self._publish_telemetry()

    def _old_rx_loop(self) -> None:
        try:
            while (
                self._running
                and not self._conn_stop.is_set()
                and self._old_agv is not None
            ):
                frame = self._recv_frame_conn(self._old_agv)
                if frame is None:
                    break
                self._on_old_frame(frame)
        except Exception as exc:  # noqa: BLE001
            if self._running and not self._conn_stop.is_set() and not self._intentional_disconnect:
                if isinstance(exc, ConnectionError):
                    reason = f"设备已断开连接（{exc}）"
                else:
                    reason = f"接收异常：{exc}"
                self._fail_link(reason)
        finally:
            self._running = False

    def _on_old_frame(self, frame: dict) -> None:
        t = frame["msg_type"]
        p = frame["payload"]
        now = time.monotonic()
        self.last_rx_mono = now
        self.last_rx_wall = datetime.now().strftime("%H:%M:%S")
        self.stats["rx_count"] += 1
        self.stats["bytes_recv"] += len(p) + HEADER_LEN

        if t == 1:
            self.telemetry["vehicle"] = parse_vehicle_type(p)
            vehicle = self.telemetry["vehicle"]
            self.info["car_type"] = vehicle.get("carType")
            self.info["max_speed"] = vehicle.get("speed") or 1000
            self._log("rx", "车辆类型", json.dumps(vehicle, ensure_ascii=False), msg_type=t)
            self._publish_telemetry()
        elif t == 2:
            self.telemetry["heartbeat"] = parse_heartbeat(p)
            self.telemetry["last_heartbeat_at"] = time.time()
            self._publish_telemetry()
        elif t == 3:
            ret = struct.unpack_from(">H", p, 0)[0] if len(p) >= 2 else -1
            self._log("rx", "设备断开通知", f"msgType=3 retCode={ret}，链路即将关闭", level="warn", msg_type=t)
            self._fail_link(f"设备要求断开连接（retCode={ret}）")
        elif t == 4:
            self.telemetry["actuator"] = parse_actuator_info(p)
            self._log("rx", "执行器信息", json.dumps(self.telemetry["actuator"], ensure_ascii=False), msg_type=t)
            self._publish_telemetry()
        elif t == 6:
            self.telemetry["version"] = parse_version_info(p)
            self._log("rx", "版本信息", json.dumps(self.telemetry["version"], ensure_ascii=False), msg_type=t)
            self._publish_telemetry()
        elif t == 7:
            self.telemetry["config"] = parse_config_info(p)
            self._log("rx", "配置信息", json.dumps(self.telemetry["config"], ensure_ascii=False), msg_type=t)
            self._publish_telemetry()
        elif t == 8:
            self.telemetry["maintain"] = parse_maintain_info(p)
            self._log("rx", "维护信息", json.dumps(self.telemetry["maintain"], ensure_ascii=False), msg_type=t)
            self._publish_telemetry()
        elif t == 9:
            self.telemetry["detail"] = parse_device_detail(p)
            self._log("rx", "设备详情", json.dumps(self.telemetry["detail"], ensure_ascii=False), msg_type=t)
            self._publish_telemetry()
        else:
            text = decode_text(p)
            self._log(
                "rx",
                f"RX msgType={t}",
                text[:200] if text.strip() else f"len={len(p)} hex={p[:64].hex()}",
                msg_type=t,
            )

    def _old_ticker_loop(self) -> None:
        next_hb = 0.0
        next_tick = 0.0
        while self._running and not self._conn_stop.is_set():
            now = time.monotonic()
            self._tick_motion_and_actuator(now)
            if now >= next_hb:
                next_hb = now + LEGACY_HEARTBEAT_INTERVAL
                try:
                    frame = frame40(
                        MSG_LEGACY_HEARTBEAT,
                        user_id=self.info.get("usr_id") or 0,
                        payload=b"",
                        seq=self._old_next_seq(),
                    )
                    self._old_send_agv(frame, log_tx=False)
                except Exception:  # noqa: BLE001
                    break
            if self.last_rx_mono and now - self.last_rx_mono > self._heartbeat_timeout:
                age = now - self.last_rx_mono
                self._fail_link(f"心跳超时：{age:.1f}s 未收到设备心跳")
                break
            if now >= next_tick:
                next_tick = now + TICK_INTERVAL
                self._publish({"type": "tick", "data": self._live_fields()})
            self._conn_stop.wait(0.02)

    def _old_send_raw(
        self,
        sock: Optional[socket.socket],
        frame: bytes,
        *,
        log_tx: bool = False,
        label: str = "",
        msg_type: Optional[int] = None,
        text: str = "",
        what: str = "控制连接",
    ) -> None:
        if sock is None or not self._running or self._conn_stop.is_set():
            raise AgvControlError(f"{what}未建立或已断开", code="NOT_CONNECTED", retryable=False)
        with self._send_lock:
            try:
                sock.sendall(frame)
            except Exception as exc:
                self._fail_link(f"发送失败：{exc}")
                raise AgvControlError(
                    f"发送失败，连接已断开：{exc}", code="SEND_FAILED", retryable=True
                ) from exc
        self.stats["tx_count"] += 1
        self.stats["bytes_sent"] += len(frame)
        self.last_tx_wall = datetime.now().strftime("%H:%M:%S")
        if log_tx:
            self._log(
                "tx",
                label or f"TX msgType={msg_type if msg_type is not None else '?'}",
                text,
                msg_type=msg_type,
            )

    def _old_send_agv(self, frame: bytes, **kwargs) -> None:
        self._old_send_raw(self._old_agv, frame, what="AGV 回连连接", **kwargs)

    def _old_send_cli(self, frame: bytes, **kwargs) -> None:
        self._old_send_raw(self._old_cli, frame, what="控制连接", **kwargs)

    # ------------------------------------------------------------------
    # 运动控制（租约 + 自动停止）
    # ------------------------------------------------------------------
    def _validate_motion(self, vx: int, vy: int, rot: int) -> tuple[int, int, int]:
        try:
            vx, vy, rot = int(round(vx)), int(round(vy)), int(round(rot))
        except (TypeError, ValueError):
            raise AgvControlError("速度参数必须是数字", code="BAD_PARAM", retryable=False)
        order = 10 ** max(len(str(self._max_linear)), len(str(self._max_rot)))
        if abs(vx) > self._max_linear or abs(vy) > self._max_linear:
            raise AgvControlError(
                f"线速度超出限制：|vx|,|vy| ≤ {self._max_linear} mm/s",
                code="SPEED_LIMIT",
                retryable=False,
            )
        if abs(rot) > self._max_rot:
            raise AgvControlError(
                f"旋转速度超出限制：|rot| ≤ {self._max_rot}",
                code="SPEED_LIMIT",
                retryable=False,
            )
        return vx, vy, rot

    def _build_move_frames(self, vx: int, vy: int, rot: int) -> list[tuple[bytes, str, str]]:
        """按当前协议构造运动指令帧列表，返回 [(frame_bytes, label, text)]。"""
        if self.protocol == "new":
            robot_id = self.info.get("robot_id") or self.telemetry.get("robot_id") or ""
            if not robot_id:
                raise AgvControlError("缺少 robot_id，无法运动", code="NO_ROBOT_ID", retryable=False)
            has_trans = bool(vx or vy)
            if rot and has_trans:
                text = json_chassis(robot_id, vel_x=vx, vel_y=vy, omg=rot)
            elif rot:
                text = json_chassis(robot_id, omg=rot)
            else:
                text = json_chassis(robot_id, vel_x=vx, vel_y=vy)
            frame = build_new_json_frame(self.info.get("usr_id") or 0, MSG_NEW_EXECUTE, text)
            return [(frame, "运动指令 msgType=3", text)]

        # 旧协议：平移与旋转使用不同 msgType，同时操作时分两帧发送
        car_type = self.info.get("car_type")
        if car_type is None:
            vehicle = self.telemetry.get("vehicle") or {}
            car_type = int(vehicle.get("carType", 0) or 0)
        car_type = int(car_type or 0)
        out: list[tuple[bytes, str, str]] = []
        if rot:
            msg_type = 259 if car_type == 0 else 771
            payload = build_move_payload(1, 0, 0, 0, rot, 1, 800)
            frame = frame40(
                msg_type,
                user_id=self.info.get("usr_id") or 0,
                seq=self._old_next_seq(),
                payload=payload,
            )
            out.append(
                (
                    frame,
                    f"运动指令 msgType={msg_type}",
                    f"msgType={msg_type} velX=0 velY=0 rotVel={rot} stopFlag=1 targetVelocity=1 maxAcc=800",
                )
            )
        if vx or vy:
            msg_type = 257 if car_type == 0 else 769
            if car_type == 0:
                vel_x, vel_y = vy, vx
            else:
                vel_x, vel_y = vx, vy
            payload = build_move_payload(1, 0, vel_x, vel_y, 0, 1, 800)
            frame = frame40(
                msg_type,
                user_id=self.info.get("usr_id") or 0,
                seq=self._old_next_seq(),
                payload=payload,
            )
            out.append(
                (
                    frame,
                    f"运动指令 msgType={msg_type}",
                    f"msgType={msg_type} velX={vel_x} velY={vel_y} rotVel=0 stopFlag=1 targetVelocity=1 maxAcc=800",
                )
            )
        return out

    def _build_stop_move_frames(self, motion: Optional[dict]) -> list[tuple[bytes, str, str]]:
        """构造运动停止帧（new 返回 JSON 帧，old 返回 40B 短帧）。"""
        if self.protocol == "new":
            robot_id = self.info.get("robot_id") or self.telemetry.get("robot_id") or ""
            if not robot_id:
                return []
            if motion and motion.get("rot"):
                has_trans = bool(motion.get("vx") or motion.get("vy"))
                texts = []
                if has_trans:
                    texts.append(json_chassis(robot_id, vel_x=0, vel_y=0))
                texts.append(json_chassis(robot_id, omg=0))
            else:
                texts = [json_chassis(robot_id, vel_x=0, vel_y=0)]
            out = []
            for text in texts:
                out.append(
                    (
                        build_new_json_frame(self.info.get("usr_id") or 0, MSG_NEW_EXECUTE, text),
                        "运动停止 msgType=3",
                        text,
                    )
                )
            return out
        car_type = self.info.get("car_type")
        if car_type is None:
            vehicle = self.telemetry.get("vehicle") or {}
            car_type = int(vehicle.get("carType", 0) or 0)
        stop_type = MOVE_STOP_CAR0 if int(car_type or 0) == 0 else MOVE_STOP_CAR1
        payload = build_move_payload(0, 0, 0, 0, 0, 0, 0)
        frame = frame40(
            stop_type,
            user_id=self.info.get("usr_id") or 0,
            seq=self._old_next_seq(),
            payload=payload,
        )
        return [(frame, f"运动停止 msgType={stop_type}", f"msgType={stop_type} payload=全零")]

    def _build_full_stop_frames(self) -> list[tuple[bytes, str, str]]:
        if self.protocol == "new":
            robot_id = self.info.get("robot_id") or self.telemetry.get("robot_id") or ""
            if not robot_id:
                return []
            texts = [
                json_chassis(robot_id, vel_x=0, vel_y=0),
                json_chassis(robot_id, omg=0),
            ]
            return [
                (
                    build_new_json_frame(self.info.get("usr_id") or 0, MSG_NEW_EXECUTE, text),
                    "停止指令 msgType=3",
                    text,
                )
                for text in texts
            ]
        return self._build_stop_move_frames(None)

    def _send_frame(self, frame: bytes, *, log_tx: bool = False, label: str = "", msg_type=None, text: str = "") -> None:
        if self.protocol == "new":
            self._send_new_raw(frame, log_tx=log_tx, label=label, msg_type=msg_type, text=text)
        else:
            self._old_send_agv(frame, log_tx=log_tx, label=label, msg_type=msg_type, text=text)

    def _clear_motion_locked(self, send_stop: bool) -> Optional[dict]:
        motion = self._motion
        self._motion = None
        if motion and send_stop:
            for frame, label, text in self._build_stop_move_frames(motion):
                try:
                    self._send_frame(frame, log_tx=True, label=label, msg_type=MSG_NEW_EXECUTE, text=text)
                except Exception:  # noqa: BLE001
                    pass
        return motion

    def _tick_motion_and_actuator(self, now: float) -> None:
        # ---- 运动租约 ----
        stopped_reason = ""
        stopped_motion = False
        with self._motion_lock:
            motion = self._motion
            if motion is not None:
                if now >= motion["deadline"]:
                    self._clear_motion_locked(send_stop=True)
                    stopped_reason = "运动租约到期，已自动发送停止指令"
                    stopped_motion = True
                elif now >= motion["next_send"]:
                    motion["next_send"] = now + MOTION_REPEAT_INTERVAL
                    try:
                        for frame, label, text in self._build_move_frames(
                            motion["vx"], motion["vy"], motion["rot"]
                        ):
                            self._send_frame(frame, log_tx=False)
                    except AgvControlError as exc:
                        self._motion = None
                        stopped_reason = f"运动指令发送失败：{exc.message}"
                        stopped_motion = True
                        if not exc.retryable:
                            pass
                    except Exception as exc:  # noqa: BLE001
                        self._motion = None
                        stopped_reason = f"运动指令发送失败：{exc}"
                        stopped_motion = True
        if stopped_motion:
            self._log("sys", "运动停止", stopped_reason, level="warn")
            self._publish_motion(False, stopped_reason)

        # ---- 旧协议执行器按住 ----
        act_stopped_reason = ""
        act_stopped = False
        with self._motion_lock:
            hold = self._actuator_hold
            if hold is not None:
                if now >= hold["deadline"]:
                    self._actuator_hold = None
                    act_stopped_reason = "执行器租约到期，已自动松开"
                    act_stopped = True
                elif now >= hold["next_send"]:
                    hold["next_send"] = now + MOTION_REPEAT_INTERVAL
                    try:
                        frame = self._build_actuator_frame(hold["code"], hold["value"])
                        self._old_send_agv(frame, log_tx=False)
                    except Exception as exc:  # noqa: BLE001
                        self._actuator_hold = None
                        act_stopped_reason = f"执行器指令发送失败：{exc}"
                        act_stopped = True
        if act_stopped:
            self._log("sys", "执行器停止", act_stopped_reason, level="warn")
            self._publish_actuator(False, act_stopped_reason)

    def set_motion(
        self,
        vx: int = 0,
        vy: int = 0,
        rot: int = 0,
        *,
        lease_ms: Optional[int] = None,
        duration: Optional[float] = None,
    ) -> dict:
        """设置运动目标并续租；非阻塞。由后台节拍线程每 75ms 重发。"""
        if self.state != STATE_CONNECTED:
            raise AgvControlError("连接未建立，请先连接小车", code="NOT_CONNECTED", retryable=False)
        vx, vy, rot = self._validate_motion(vx, vy, rot)
        if not (vx or vy or rot):
            self.release_motion("目标速度为零")
            return {"ok": True, "active": False, "detail": "运动已停止"}

        now = time.monotonic()
        if duration is not None:
            try:
                duration = float(duration)
            except (TypeError, ValueError):
                raise AgvControlError("duration 必须是数字", code="BAD_PARAM", retryable=False)
            if duration <= 0 or duration > self._max_move_duration:
                raise AgvControlError(
                    f"duration 必须在 (0, {self._max_move_duration:g}] 秒内",
                    code="BAD_PARAM",
                    retryable=False,
                )
            deadline = now + duration
            lease = False
        else:
            lease_ms = int(lease_ms) if lease_ms is not None else self._motion_lease_ms
            lease_ms = max(100, min(lease_ms, 5000))
            deadline = now + lease_ms / 1000.0
            lease = True

        # 提前验证帧构造（避免进入节拍后才报错）
        self._build_move_frames(vx, vy, rot)

        with self._motion_lock:
            prev = self._motion
            started = prev is None or (
                prev["vx"], prev["vy"], prev["rot"]
            ) != (vx, vy, rot)
            self._motion = {
                "vx": vx,
                "vy": vy,
                "rot": rot,
                "started_at": time.time(),
                "deadline": deadline,
                "next_send": now + MOTION_REPEAT_INTERVAL,
                "lease": lease,
            }
            motion_snapshot = self._motion_snapshot_locked(now)
        if started:
            # 首次/变更立即下发，避免等待后台节拍造成卡顿
            with contextlib.suppress(Exception):
                for frame, _label, _text in self._build_move_frames(vx, vy, rot):
                    self._send_frame(frame, log_tx=False)
            direction = "平移+旋转" if rot and (vx or vy) else "旋转" if rot else "平移"
            self._log(
                "sys",
                "开始运动",
                f"{direction} vx={vx} vy={vy} rot={rot} "
                f"{'租约 %.1fs' % ((deadline - now)) if lease else '持续 %.1fs' % (deadline - now)}",
            )
            self._publish_motion(True, "开始运动")
        return {"ok": True, "active": True, "motion": motion_snapshot, "detail": "运动指令已下发"}

    def release_motion(self, reason: str = "已松开") -> dict:
        """松开/停止：立即清除运动目标并发送停止帧（不改完整停止按钮语义）。"""
        stopped = False
        with self._motion_lock:
            motion = self._motion
            if motion is not None:
                self._motion = None
                stopped = True
                for frame, label, text in self._build_stop_move_frames(motion):
                    try:
                        self._send_frame(frame, log_tx=True, label=label, msg_type=MSG_NEW_EXECUTE, text=text)
                    except Exception as exc:  # noqa: BLE001
                        self._log("sys", "停止帧发送失败", str(exc), level="warn")
        if stopped:
            self._log("sys", "运动停止", reason)
            self._publish_motion(False, reason)
        return {"ok": True, "active": False, "stopped": stopped, "detail": reason}

    def stop(self) -> dict:
        def _do():
            if self.protocol == "new":
                payloads: list[tuple[str, str]] = []
                with self._motion_lock:
                    self._clear_motion_locked(send_stop=False)
                    self._actuator_hold = None
                for frame, label, text in self._build_full_stop_frames():
                    payload = self._new_request_frames(
                        MSG_NEW_EXECUTE,
                        text,
                        timeout=self._connect_timeout,
                        log_tx=True,
                        label=label,
                    )
                    code, errinfo = self._parse_reply_code(payload)
                    payloads.append((code, errinfo))
                all_ok = all(c == "0" for c, _ in payloads)
                code = ",".join(c for c, _ in payloads)
                errinfo = "; ".join(e for _, e in payloads if e)
                detail = (
                    "已停止（平移+旋转归零，设备确认 code=0）"
                    if all_ok
                    else f"停止指令返回异常：code={code} {errinfo}".strip()
                )
                return {"ok": all_ok, "detail": detail, "code": code, "errinfo": errinfo}

            with self._motion_lock:
                self._clear_motion_locked(send_stop=False)
                self._actuator_hold = None
            frames = self._build_full_stop_frames()
            if not frames:
                raise AgvControlError("无法构造停止帧（carType 未知）", code="STOP_FRAME", retryable=False)
            for frame, label, text in frames:
                self._old_send_agv(
                    frame,
                    log_tx=True,
                    label=label,
                    msg_type=int(label.split("=")[-1]) if "msgType=" in label else None,
                    text=text,
                )
            return {
                "ok": True,
                "detail": "已发送停止指令（旧协议停止帧）",
                "code": "0",
                "errinfo": "",
            }

        cmd = self._start_command("stop", "停止", {})
        try:
            if self.state != STATE_CONNECTED:
                raise AgvControlError("连接未建立，请先连接小车", code="NOT_CONNECTED", retryable=False)
            result = _do()
        except Exception as exc:
            msg, code, _ = self._describe_error(exc)
            result = {"ok": False, "detail": msg, "code": code, "errinfo": msg}
        self._publish({"type": "motion", "active": False, "reason": "停止指令", "motion": None, "ts": time.time()})
        return self._finish_command(cmd, result["ok"], result["detail"], result["code"], result["errinfo"])

    def estop(self) -> dict:
        def _do():
            with self._motion_lock:
                self._clear_motion_locked(send_stop=False)
                self._actuator_hold = None
            if self.protocol == "new":
                robot_id = self.info.get("robot_id") or self.telemetry.get("robot_id") or ""
                if not robot_id:
                    raise AgvControlError("缺少 robot_id，无法急停", code="NO_ROBOT_ID", retryable=False)
                text = json_capability(robot_id, {"cmd_type": "PARAM_EMERGE_STOP"})
                self._send_json(
                    MSG_NEW_EMERGENCY,
                    text,
                    log_tx=True,
                    label="急停 PARAM_EMERGE_STOP (msgType=4)",
                )
                return {
                    "ok": True,
                    "detail": "已发送急停指令（PARAM_EMERGE_STOP，msgType 4）",
                    "code": "0",
                    "errinfo": "",
                }
            # 旧协议没有独立急停帧：退化为运动停止
            frames = self._build_full_stop_frames()
            for frame, label, text in frames:
                self._old_send_agv(frame, log_tx=True, label=label, text=text)
            return {
                "ok": True,
                "detail": "旧协议无独立急停帧，已发送运动停止（建议同时按车辆物理急停）",
                "code": "0",
                "errinfo": "",
            }

        cmd = self._start_command("estop", "急停", {})
        try:
            if self.state != STATE_CONNECTED:
                raise AgvControlError("连接未建立，请先连接小车", code="NOT_CONNECTED", retryable=False)
            result = _do()
        except Exception as exc:
            msg, code, _ = self._describe_error(exc)
            result = {"ok": False, "detail": msg, "code": code, "errinfo": msg}
        self._publish({"type": "motion", "active": False, "reason": "急停", "motion": None, "ts": time.time()})
        self._alert("warning" if result["ok"] else "error", f"急停：{result['detail']}", kind="estop")
        return self._finish_command(cmd, result["ok"], result["detail"], result["code"], result["errinfo"])

    # ------------------------------------------------------------------
    # 动作 / 能力 / 执行器 / 原始帧
    # ------------------------------------------------------------------
    def action(self, action: str) -> dict:
        action = str(action or "").strip()
        label = ACTION_LABELS.get(action, action or "未知动作")
        params = {"action": action}

        def _do():
            if self.protocol == "new":
                if action in ("avd_on", "avd_off"):
                    res = self._new_avd(action == "avd_on")
                elif action in NEW_ACTIONS:
                    cmd_type, extra = NEW_ACTIONS[action]
                    res = self._new_capability(cmd_type, extra, repeat=1, interval=0.0)
                else:
                    raise AgvControlError(f"不支持的动作: {action}", code="BAD_ACTION", retryable=False)
                return res
            code = OLD_ACTION_CODES.get(action)
            if code is None:
                raise AgvControlError(f"不支持的动作: {action}", code="BAD_ACTION", retryable=False)
            frame = frame40(
                code,
                user_id=self.info.get("usr_id") or 0,
                seq=self._old_next_seq(),
            )
            self._old_send_cli(
                frame,
                log_tx=True,
                label=f"短命令 {label} (0x{code:x})",
                msg_type=code,
                text=f"msgType={code} (#0x{code:x}) 无载荷",
            )
            return {
                "ok": True,
                "detail": f"已发送短命令 0x{code:x}（{code}）",
                "code": str(code),
                "errinfo": "",
            }

        return self._run_command("action", label, params, _do)

    def capability(
        self,
        cmd_type: str,
        params: Optional[dict] = None,
        repeat: int = 1,
        interval: float = 0.1,
    ) -> dict:
        cmd_type = str(cmd_type or "").strip()
        params = {str(k): str(v) for k, v in (params or {}).items()}
        label = f"能力 {cmd_type or '?'}"

        def _do():
            if self.protocol != "new":
                raise AgvControlError(
                    "能力模板 JSON 仅新协议支持，旧协议请使用「动作」或「执行器」",
                    code="PROTOCOL_UNSUPPORTED",
                    retryable=False,
                )
            if not cmd_type:
                raise AgvControlError("cmd_type 不能为空", code="BAD_PARAM", retryable=False)
            return self._new_capability(cmd_type, params, repeat=repeat, interval=interval)

        return self._run_command("capability", label, {"cmd_type": cmd_type, **params}, _do)

    def _build_actuator_frame(self, code: int, value: int) -> bytes:
        payload = bytearray(32)
        payload[2] = int(value) & 0xFF
        return frame40(
            int(code),
            user_id=self.info.get("usr_id") or 0,
            seq=self._old_next_seq(),
            payload=bytes(payload),
        )

    def actuator(
        self,
        code: int,
        value: int,
        *,
        duration: Optional[float] = None,
        lease_ms: Optional[int] = None,
    ) -> dict:
        code_int = int(code)
        value_int = int(value)
        label = f"执行器 0x{code_int:x}（{ACTUATOR_CODES.get(code_int, '自定义')}）={value_int}"

        if lease_ms is not None:
            return self._set_actuator_hold(code_int, value_int, lease_ms)

        def _do():
            if self.protocol != "old":
                raise AgvControlError(
                    "执行器 0x520..0x524 仅旧协议支持；新协议请使用能力指令",
                    code="PROTOCOL_UNSUPPORTED",
                    retryable=False,
                )
            if duration is None:
                count = 1
            else:
                try:
                    duration_f = float(duration)
                except (TypeError, ValueError):
                    raise AgvControlError("duration 必须是数字", code="BAD_PARAM", retryable=False)
                if duration_f < 0 or duration_f > 10:
                    raise AgvControlError("duration 必须在 0~10 秒内", code="BAD_PARAM", retryable=False)
                count = max(1, int(duration_f / MOTION_REPEAT_INTERVAL))
            for i in range(count):
                frame = self._build_actuator_frame(code_int, value_int)
                self._old_send_agv(
                    frame,
                    log_tx=(i == 0),
                    label=label,
                    msg_type=code_int,
                    text=f"msgType={code_int} (#0x{code_int:x}) payload=[0,0,{value_int & 0xFF}] 帧 {i + 1}/{count}",
                )
                if i + 1 < count:
                    time.sleep(MOTION_REPEAT_INTERVAL)
            return {
                "ok": True,
                "detail": f"已发送 {count} 帧（每 {int(MOTION_REPEAT_INTERVAL * 1000)}ms）",
                "code": "0",
                "errinfo": "",
            }

        return self._run_command("actuator", label, {"code": code_int, "value": value_int, "duration": duration}, _do)

    def _set_actuator_hold(self, code: int, value: int, lease_ms: int) -> dict:
        if self.state != STATE_CONNECTED:
            raise AgvControlError("连接未建立，请先连接小车", code="NOT_CONNECTED", retryable=False)
        if self.protocol != "old":
            raise AgvControlError(
                "执行器按住操作仅旧协议支持；新协议请使用能力指令",
                code="PROTOCOL_UNSUPPORTED",
                retryable=False,
            )
        lease_ms = max(100, min(int(lease_ms), 5000))
        now = time.monotonic()
        with self._motion_lock:
            prev = self._actuator_hold
            started = prev is None or (prev["code"], prev["value"]) != (code, value)
            self._actuator_hold = {
                "code": code,
                "value": value,
                "deadline": now + lease_ms / 1000.0,
                "next_send": 0.0,
            }
            hold = self._actuator_snapshot_locked(now)
        if started:
            self._log(
                "sys",
                "执行器按住",
                f"0x{code:x}（{ACTUATOR_CODES.get(code, '自定义')}）= {value}",
            )
            self._publish_actuator(True, "开始按住")
        return {"ok": True, "active": True, "hold": hold, "detail": "执行器按住中"}

    def release_actuator(self, reason: str = "已松开") -> dict:
        stopped = False
        with self._motion_lock:
            if self._actuator_hold is not None:
                self._actuator_hold = None
                stopped = True
        if stopped:
            self._log("sys", "执行器松开", reason)
            self._publish_actuator(False, reason)
        return {"ok": True, "active": False, "stopped": stopped, "detail": reason}

    def raw(self, msg_type: int, json_text: str = "{}", value: int = 0) -> dict:
        msg_type_int = int(msg_type)
        label = f"原始帧 msgType={msg_type_int}"

        def _do():
            if self.protocol == "new":
                text = json_text if isinstance(json_text, str) else json.dumps(json_text, ensure_ascii=False)
                self._send_json(
                    msg_type_int,
                    text,
                    log_tx=True,
                    label=f"原始帧 msgType={msg_type_int}",
                )
                return {
                    "ok": True,
                    "detail": f"已发送 msgType={msg_type_int}",
                    "code": "0",
                    "errinfo": "",
                }
            frame = self._build_actuator_frame(msg_type_int, int(value))
            self._old_send_agv(
                frame,
                log_tx=True,
                label=f"原始帧 msgType={msg_type_int}",
                msg_type=msg_type_int,
                text=f"msgType={msg_type_int} payload=[0,0,{int(value) & 0xFF}]",
            )
            return {
                "ok": True,
                "detail": f"已发送 msgType={msg_type_int} value={value}",
                "code": "0",
                "errinfo": "",
            }

        return self._run_command("raw", label, {"msg_type": msg_type_int, "json": json_text, "value": value}, _do)


# ----------------------------------------------------------------------
# 会话管理器
# ----------------------------------------------------------------------
class AgvControlManager:
    def __init__(self) -> None:
        self._sessions: dict[str, AgvControlSession] = {}
        self._lock = threading.Lock()

    @property
    def max_sessions(self) -> int:
        return _cfg_int("max_sessions", 4)

    def create(
        self,
        host: str,
        *,
        name: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        protocol: str = "auto",
        auto_reconnect: Optional[bool] = None,
    ) -> AgvControlSession:
        host = (host or "").strip()
        if not host:
            raise AgvControlError("主机地址不能为空", code="BAD_HOST", retryable=False)
        if any(ch.isspace() for ch in host):
            raise AgvControlError("主机地址不能包含空格", code="BAD_HOST", retryable=False)
        with self._lock:
            if len(self._sessions) >= self.max_sessions:
                raise AgvControlError(
                    f"会话数已达上限（{self.max_sessions}），请先删除不用的会话",
                    code="MAX_SESSIONS",
                    retryable=False,
                )
            if auto_reconnect is None:
                auto_reconnect = _cfg_bool("auto_reconnect_default", True)
            session = AgvControlSession(
                host,
                name=name,
                username=username,
                password=password,
                protocol=protocol,
                auto_reconnect=auto_reconnect,
            )
            session.bind_loop()
            self._sessions[session.id] = session
        logger.info(f"AGV 控制新建会话 {session.host} ({session.id})")
        return session

    def get(self, session_id: str) -> Optional[AgvControlSession]:
        return self._sessions.get(session_id)

    def require(self, session_id: str) -> AgvControlSession:
        session = self.get(session_id)
        if session is None:
            raise AgvControlError(f"会话不存在: {session_id}", code="NOT_FOUND", retryable=False)
        return session

    def list(self) -> list[dict]:
        return [s.snapshot() for s in self._sessions.values()]

    def remove(self, session_id: str) -> bool:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        session.close()
        logger.info(f"AGV 控制删除会话 {session.host} ({session_id})")
        return True


# 全局注册表
agv_sessions = AgvControlManager()