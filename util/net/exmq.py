"""EXMQ(MQTT) 实时机器人状态订阅。

RCS 的 EXMQ 消息队列会向 ``pubmsg/amr/<rcs>/<map>/<amrCode>`` 持续发布机器人
状态 JSON。本模块把该 JSON 规范化为与 ``util/net/zeromq.py`` 一致的字段结构，
写入同一批 Redis key，前端无需区分数据来源。

与 ZeroMQ 不同，EXMQ 是 MQTT broker，消息在独立网络线程中推送，因此这里使用
paho-mqtt 的异步循环 + threading.Event 控制启停。
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
import uuid
from datetime import datetime
from functools import lru_cache

import orjson
import paho.mqtt.client as mqtt

from util.codec.dataparse import AlarmType, AmrStatusType
from util.core.config import cfg, r
from util.core.process import pid_is_running
from util.core.realtime_keys import (
    get_robot_map,
    normalize_map,
    project_tag,
    set_robot_map,
)

logger = logging.getLogger(__name__)

SOURCE = "exmq"
DEFAULT_TOPIC = "pubmsg/amr/#"
DEFAULT_PORT = 32106
OFFLINE_STATUS_TEXT = "离线"

# program_info 中展示的计数器。前两项与 ZeroMQ 的 msg_dict 语义对齐，
# 后几项用于在服务仪表盘上观察 MQTT 连接健康度。
msg_dict = {
    "ROBOT_STATUS": 0,
    "ROBOT_PATH": 0,
    "MQTT_MESSAGES": 0,
    "MQTT_CONNECTED": 0,
    "MQTT_RECONNECTS": 0,
    "MQTT_ERRORS": 0,
}
_counter_lock = threading.Lock()

# 离线车 time 冻结在最后一次在线时间，供 Home.vue 的“离线”页签使用
_online_times: dict[str, float] = {}
_online_times_lock = threading.Lock()


# ---------------------------------------------------------------------------
# 基础转换
# ---------------------------------------------------------------------------
def _to_int(value, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_number(value, default=0):
    """尽量转成 int/float，保留坐标精度。"""
    try:
        if value is None or value == "":
            return default
        number = float(value)
        return int(number) if number.is_integer() else number
    except (TypeError, ValueError):
        return default


def _to_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _to_str(value, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def get_rdstag() -> str:
    """实时数据 Redis 第一层前缀：当前项目 id。"""
    return project_tag()


@lru_cache(maxsize=1024)
def _status_info(code: int) -> tuple[str, bool]:
    return AmrStatusType(code, "1")


@lru_cache(maxsize=1024)
def _alarm_info(main: str, sub: str) -> dict:
    # 子码缺失/为 0 时只传主码，否则 AlarmType 会因找不到子码而把主报警名也丢掉
    if sub and sub != "0":
        return AlarmType(f"{main}-{sub}")
    return AlarmType(main)


def normalize_alarm(alarm: dict | None) -> dict:
    alarm = alarm if isinstance(alarm, dict) else {}
    main = _to_str(alarm.get("mainCode", alarm.get("main_code", "0")), "0")
    sub = _to_str(alarm.get("subCode", alarm.get("sub_code", "0")), "0")
    return _alarm_info(main, sub)


def _resolve_report_time(robot_id: str, payload: dict, now: float) -> float:
    """在线车用消息时间；离线车冻结在最后一次在线时间。"""
    report_time = None
    try:
        raw = float(payload.get("timestamp"))
        if raw > 1e12:  # 毫秒时间戳
            raw /= 1000.0
        # 与接收时间偏差超过 5 分钟视为异常值
        if abs(raw - now) <= 300:
            report_time = raw
    except (TypeError, ValueError):
        pass
    if report_time is None:
        report_time = now

    online = _to_bool(payload.get("online", 1))
    with _online_times_lock:
        if online:
            _online_times[robot_id] = report_time
            return report_time
        return _online_times.setdefault(robot_id, now)


def normalize_status(
    payload: dict,
    topic: str | None = None,
    now: float | None = None,
) -> dict:
    """把 EXMQ JSON 转成与 Robot_msg_decode.parse_robot_status 兼容的结构。"""
    now = time.time() if now is None else now
    robot_id = _to_str(payload.get("amrCode"))
    if not robot_id and topic:
        robot_id = _to_str(topic.rsplit("/", 1)[-1])

    status_code = _to_int(payload.get("reportStatusCode"), -1)
    status_text, abnormal = _status_info(status_code)
    online = _to_bool(payload.get("online", 1))
    if not online:
        status_text = OFFLINE_STATUS_TEXT

    direction = _to_int(payload.get("direction"))
    lmr_info = payload.get("lmrInfo") if isinstance(payload.get("lmrInfo"), dict) else {}
    ctu_info = payload.get("ctuInfo") if isinstance(payload.get("ctuInfo"), dict) else {}
    target = payload.get("target") if isinstance(payload.get("target"), dict) else {}

    return {
        "type": "ROBOT_STATUS",
        "source": SOURCE,
        "map_code": payload.get("mapCode"),
        "RobotId": robot_id,
        "ip": payload.get("ip"),
        "position": {
            "x": _to_number(payload.get("cooX")),
            "y": _to_number(payload.get("cooY")),
            "h": direction,
        },
        "load_status": 0,
        "direction": direction,
        "battery": _to_int(payload.get("battery")),
        "soh": _to_int(payload.get("batterySoh")),
        "speed": _to_int(payload.get("speed")),
        "status": status_text,
        "status_code": status_code,
        "abnormal": abnormal,
        "alarm": normalize_alarm(payload.get("alarm")),
        "stop": _to_bool(payload.get("pause")),
        "stay": False,
        "tgt_distance": _to_int(target.get("distance")),
        "remove": _to_bool(payload.get("exclude")),
        "change": False,
        "version": "",
        "roller_status_code": 0,
        "pod": {"id": None, "bind": 0},
        "time": _resolve_report_time(robot_id, payload, now),
        # ---- EXMQ 额外字段（前端会忽略未知字段） ----
        "online": "1" if online else "0",
        "amr_category": payload.get("amrCategory"),
        "amr_type": payload.get("amrType"),
        "amr_name": payload.get("amrName"),
        "battery_temp": _to_int(payload.get("batteryTemp")),
        "battery_voltage": _to_int(payload.get("batteryVoltage")),
        "battery_current": _to_int(payload.get("batteryCurrent")),
        "battery_health": _to_int(payload.get("batteryHealth")),
        "signal_level": _to_int(payload.get("signalLevel")),
        "task_type": _to_int(payload.get("taskType")),
        "act_type": _to_int(payload.get("actType")),
        "lock": _to_bool(payload.get("lock")),
        "target": target,
        "location": payload.get("location") or {},
        "maintenance": payload.get("maintenance") or {},
        "lmr_info": lmr_info,
        "ctu_info": ctu_info,
        "crash_tree": payload.get("crashTree") or {},
        "sequence": payload.get("sequence"),
        "send_interval": _to_int(payload.get("sendInterval")),
        "report_timestamp": payload.get("timestamp"),
        "received_at": now,
    }


def _path_point(point):
    if isinstance(point, dict):
        x = point.get("cooX", point.get("x", point.get("@x", 0)))
        y = point.get("cooY", point.get("y", point.get("@y", 0)))
        th = point.get("direction", point.get("th", point.get("@th", 0)))
    elif isinstance(point, (list, tuple)) and len(point) >= 2:
        x, y = point[0], point[1]
        th = point[2] if len(point) > 2 else 0
    else:
        return None
    return {"@x": _to_number(x), "@y": _to_number(y), "@th": _to_number(th)}


def normalize_path(path_items, robot_id: str) -> dict | None:
    """把 EXMQ 的 path 数组转成前端 pathshow 需要的 Paths 结构。"""
    if not isinstance(path_items, list):
        return None
    points = []
    for item in path_items:
        point = _path_point(item)
        if point is not None:
            points.append(point)
    return {
        "type": "ROBOT_PATH",
        "RobotId": _to_str(robot_id),
        "Paths": {"@Count": str(len(points)), "Path": points},
    }


# ---------------------------------------------------------------------------
# MQTT 订阅
# ---------------------------------------------------------------------------
class ExmqSubscriber:
    """paho-mqtt 订阅封装：断线重连、重订阅、优雅退出。"""

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        username: str | None = None,
        password: str | None = None,
        topic: str | None = None,
        client_id: str | None = None,
    ):
        self.host = _to_str(host if host is not None else cfg.get("EXMQ.host"))
        self.port = _to_int(
            port if port is not None else cfg.get("EXMQ.port"), DEFAULT_PORT
        )
        self.username = _to_str(
            username if username is not None else cfg.get("EXMQ.username")
        )
        self.password = _to_str(
            password if password is not None else cfg.get("EXMQ.password")
        )
        self.topic = _to_str(
            topic if topic is not None else cfg.get("EXMQ.topic"), DEFAULT_TOPIC
        ) or DEFAULT_TOPIC
        self.client_id = client_id or (
            f"agv_{os.getpid() & 0xFFFF:04x}_{uuid.uuid4().hex[:8]}"
        )

        self.client: mqtt.Client | None = None
        self._callback = None
        self._had_connection = False
        self._last_error_log = 0.0

    def validate(self) -> str | None:
        if not self.host:
            return "EXMQ host 未配置"
        if not (0 < self.port < 65536):
            return f"EXMQ port 非法: {self.port}"
        if not self.topic:
            return "EXMQ topic 未配置"
        return None

    def _log_error(self, message: str):
        now = time.time()
        if now - self._last_error_log >= 5:
            self._last_error_log = now
            logger.error(message)

    def run(self, callback, stop_event: threading.Event | None = None) -> None:
        stop_event = stop_event or threading.Event()
        error = self.validate()
        if error:
            raise ValueError(error)

        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=self.client_id,
            protocol=mqtt.MQTTv311,
            clean_session=True,
        )
        if self.username:
            client.username_pw_set(self.username, self.password or None)
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message

        self.client = client
        self._callback = callback
        logger.info(
            "EXMQ 订阅者启动: mqtt://%s:%s topic=%s client_id=%s",
            self.host,
            self.port,
            self.topic,
            self.client_id,
        )

        client.connect_async(self.host, self.port, keepalive=60)
        client.loop_start()
        try:
            while not stop_event.is_set():
                stop_event.wait(0.5)
        finally:
            self.close()

    def close(self) -> None:
        client = self.client
        if client is None:
            return
        try:
            client.disconnect()
        except Exception:
            pass
        try:
            client.loop_stop()
        except Exception:
            pass
        with _counter_lock:
            msg_dict["MQTT_CONNECTED"] = 0
        logger.info("EXMQ 订阅者已停止")

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        code = getattr(reason_code, "value", reason_code)
        if code == 0:
            if self._had_connection:
                with _counter_lock:
                    msg_dict["MQTT_RECONNECTS"] += 1
            self._had_connection = True
            with _counter_lock:
                msg_dict["MQTT_CONNECTED"] = 1
            client.subscribe(self.topic, qos=0)
            logger.info("EXMQ 已连接，订阅 %s", self.topic)
        else:
            with _counter_lock:
                msg_dict["MQTT_CONNECTED"] = 0
                msg_dict["MQTT_ERRORS"] += 1
            self._log_error(f"EXMQ 连接失败: {reason_code}")

    def _on_disconnect(
        self, client, userdata, disconnect_flags=None, reason_code=None, properties=None
    ):
        with _counter_lock:
            msg_dict["MQTT_CONNECTED"] = 0
        if reason_code is not None and getattr(reason_code, "value", reason_code) != 0:
            self._log_error(f"EXMQ 连接断开，等待重连: {reason_code}")

    def _on_message(self, client, userdata, message):
        with _counter_lock:
            msg_dict["MQTT_MESSAGES"] += 1
        try:
            payload = orjson.loads(message.payload)
        except Exception:
            with _counter_lock:
                msg_dict["MQTT_ERRORS"] += 1
            self._log_error("EXMQ 消息不是合法 JSON，已忽略")
            return
        if not isinstance(payload, dict):
            with _counter_lock:
                msg_dict["MQTT_ERRORS"] += 1
            self._log_error("EXMQ 消息不是 JSON 对象，已忽略")
            return
        try:
            self._callback(message.topic, payload)
        except Exception as e:
            with _counter_lock:
                msg_dict["MQTT_ERRORS"] += 1
            self._log_error(f"EXMQ 消息处理失败: {e}")


# ---------------------------------------------------------------------------
# 主循环
# ---------------------------------------------------------------------------
def _cleanup_program_info(program_info_key: str, pid: int) -> None:
    try:
        existing = r.get(program_info_key)
        if not existing:
            return
        info = orjson.loads(existing)
        if info.get("pid") == pid:
            r.delete(program_info_key)
    except Exception:
        pass


def Exmq_info_update(
    stop_event: threading.Event | None = None,
    show_count: bool = True,
) -> None:
    """订阅 EXMQ 并把机器人状态写入 Redis，直到 stop_event / Ctrl+C。"""
    rdstag = get_rdstag()
    program_info_key = f"{rdstag}:program_info"
    stop_event = stop_event or threading.Event()
    start_time = datetime.now()
    pid = os.getpid()

    # 防止同机重复启动（旧进程的 program_info 可能已过期/僵死）
    existing = r.get(program_info_key)
    if existing:
        try:
            info = orjson.loads(existing)
        except Exception:
            info = {}
        existing_pid = info.get("pid")
        if existing_pid and pid_is_running(existing_pid):
            logger.info(
                "已有实时更新进程在运行（source=%s, PID=%s），EXMQ 退出",
                info.get("source", "zeromq"),
                existing_pid,
            )
            return
        r.delete(program_info_key)
        logger.warning("清理僵尸 program_info（PID=%s）", existing_pid)

    subscriber = ExmqSubscriber()
    error = subscriber.validate()
    if error:
        logger.error("EXMQ 配置不完整: %s", error)
        return

    # 封锁区不在 MQTT 中：EXMQ 进程不再定时采样，由前端手动刷新时通过
    # /api/rcms/refresh_block_cell 触发一次 UDP 采样并缓存。

    def update_program_info():
        while not stop_event.is_set():
            try:
                with _counter_lock:
                    counts = dict(msg_dict)
                program_info = {
                    "pid": pid,
                    "source": SOURCE,
                    "hostname": socket.gethostname(),
                    "start_time": start_time.strftime("%Y-%m-%d %H:%M:%S"),
                    "last_update": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "msg_dict": counts,
                    "extra": {
                        "host": subscriber.host,
                        "port": subscriber.port,
                        "topic": subscriber.topic,
                    },
                }
                r.set(program_info_key, orjson.dumps(program_info), ex=3)
                if show_count:
                    print(f" | ".join(f"{k}:{v}" for k, v in counts.items()) + " \r", end="", flush=True)
            except Exception as e:
                logger.error(f"更新程序信息到 Redis 时出错: {e}")
            stop_event.wait(2)

    info_thread = threading.Thread(target=update_program_info, daemon=True)
    info_thread.start()

    def message_callback(topic: str, payload: dict):
        robot_id = _to_str(payload.get("amrCode")) or _to_str(
            topic.rsplit("/", 1)[-1]
        )
        if not robot_id:
            return

        status = normalize_status(payload, topic=topic)
        map_code = normalize_map(status.get("map_code"))
        previous_map = get_robot_map(robot_id, rdstag)
        if previous_map and previous_map != map_code:
            # 车辆换图后清掉旧地图的同 id 记录，避免广播时两边的快照打架
            r.hdel(f"{rdstag}:{previous_map}:ROBOT_STATUS", robot_id)
        r.hset(f"{rdstag}:{map_code}:ROBOT_STATUS", robot_id, orjson.dumps(status))
        set_robot_map(robot_id, map_code, rdstag)
        with _counter_lock:
            msg_dict["ROBOT_STATUS"] += 1

        path_key = f"{rdstag}:{map_code}:ROBOT_PATH:{robot_id}"
        if "path" in payload:
            path_items = payload.get("path")
            if isinstance(path_items, list) and path_items:
                path_data = normalize_path(path_items, robot_id)
                if path_data:
                    r.set(path_key, orjson.dumps(path_data), ex=5)
                    with _counter_lock:
                        msg_dict["ROBOT_PATH"] += 1
            else:
                # 显式空路径：立即清除，避免前端继续显示旧路径
                r.delete(path_key)

    try:
        subscriber.run(message_callback, stop_event)
    except KeyboardInterrupt:
        logger.info("收到中断信号，EXMQ 订阅者停止")
    except Exception as e:
        logger.error(f"EXMQ 订阅者运行错误: {e}")
    finally:
        stop_event.set()
        info_thread.join(timeout=2)
        _cleanup_program_info(program_info_key, pid)
