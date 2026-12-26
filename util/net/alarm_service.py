"""监控客户端告警聚合服务。

对齐 ``doc/MC组件--监控客户端.md`` 4.5「告警管理」：

- 多源输入：AMS 推送（MQTT ``AMS_PUBLISH_ALARM``）、平台告警历史
  （``alarmLog/page``）、RCS 实时状态帧里的设备告警字段（Redis 兜底）。
- 聚合规则：GUID 幂等更新，开始/结束配对；最多保留 1000 行，新行在前；
  等级归一为 1 严重 / 2 一般；设备告警优先级 设备 AMS > RCS 状态帧 > 服务告警。
- 本地清理：按 ``AlarmClearTime``（分钟，<=0 或未配置按 30）把超时持续告警
  置为解除，结束时间写 ``AutoClear``。客户端只做本地视图，不回写服务端。
"""

from __future__ import annotations

import json
import logging
import os
import re
import ssl
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from functools import lru_cache

import orjson
import paho.mqtt.client as mqtt

from util.core.config import cfg, r
from util.core.paths import DATA_DIR
from util.core.realtime_keys import project_tag
from util.net.rcs4_api import Rcs4Api

logger = logging.getLogger(__name__)

AMS_TOPIC = "AMS_PUBLISH_ALARM"
MAX_ALARMS = 1000
DEFAULT_CLEAR_MINUTES = 30
DEFAULT_POLL_INTERVAL = 5.0
REST_MIN_INTERVAL = 10.0
REST_MAX_BACKOFF = 60.0
RATE_LIMIT_BASE_PAUSE = 30.0
RATE_LIMIT_MAX_PAUSE = 300.0
ROBOT_SYNC_INTERVAL = 1.0
MQTT_PORTS = (32107, 32109)
MQTT_RECONNECT_DELAY = 2.0
MAP_NAME_CACHE_SECONDS = 600.0
PLATFORM_MODULES = (1, 2, 4, 11)
# 平台接口有频率限制：设备告警较重要但 AMS 实时推送已是主通道，REST 仅兜底
PLATFORM_MODULE_INTERVALS = {1: 15.0, 2: 120.0, 4: 300.0, 11: 300.0}
PLATFORM_START_OFFSETS = {1: 0.0, 2: 1.5, 4: 3.0, 11: 4.5}
PLATFORM_PAGE_SIZE = 100
PLATFORM_BACKFILL_PAGE_SIZE = 100
PLATFORM_MAX_PAGES = 5
PLATFORM_MAX_ROWS = 100
MAX_PLATFORM_SEEN = 10000

MODULE_NAMES = {
    0: "全部",
    1: "设备告警",
    2: "服务告警",
    4: "电梯告警",
    11: "充电桩告警",
}
LEVEL_NAMES = {1: "严重", 2: "一般"}

_IDLE_UNSET = object()


def _to_int(value, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_str(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _first(data: dict, *keys, default=""):
    for key in keys:
        if key in data and data[key] not in (None, ""):
            return data[key]
    return default


def _is_placeholder_text(text) -> bool:
    """AMS 未完成本地化时会下发 ``lang 0 m_17`` 这类占位文案。"""
    value = _to_str(text)
    if not value:
        return True
    return bool(re.match(r"^lang\s*\d+\s*m_\d+", value, re.IGNORECASE))


def _format_ts(ts: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if ts is None else ts).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


def _parse_ts(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        return ts if ts > 0 else None
    text = str(value).strip()
    if not text or text.lower() in ("none", "null", "-", "autoclear"):
        return None
    text = text.replace("T", " ").split(".")[0]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).timestamp()
        except ValueError:
            continue
    return None


def _parse_coord(value) -> tuple[int, int]:
    if isinstance(value, dict):
        return _to_int(value.get("x")), _to_int(value.get("y"))
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return _to_int(value[0]), _to_int(value[1])
    text = str(value or "").strip()
    if not text:
        return 0, 0
    parts = text.replace("，", ",").split(",")
    if len(parts) >= 2:
        return _to_int(parts[0]), _to_int(parts[1])
    return 0, 0


def _normalize_level(raw, *, force_serious: bool = False) -> int:
    if force_serious:
        return 1
    value = _to_int(raw, 0)
    # 文档 4.5.1：原始等级 3 归一为 1（严重），其余为 2
    return 1 if value == 3 else 2


def _find_data_file(name: str) -> str | None:
    try:
        entries = os.listdir(DATA_DIR)
    except OSError:
        return None
    wanted = name.lower()
    for entry in entries:
        if entry.lower() == wanted:
            return os.path.join(DATA_DIR, entry)
    return None


@lru_cache(maxsize=1)
def _alarm_dictionary() -> dict:
    """告警字典：Alarminfo.json 的主/子类型名称 + 机器人告警参考表的建议。"""
    main_by_module: dict[tuple[str, str], str] = {}
    main_any: dict[str, str] = {}
    sub_by_module: dict[tuple[str, str, str], str] = {}
    sub_any: dict[tuple[str, str], str] = {}
    solution_by_sub: dict[tuple[str, str], str] = {}
    # 平台告警历史只给中文名称，按名称反查编码/建议
    main_code_by_name: dict[str, str] = {}
    sub_by_names: dict[tuple[str, str], dict] = {}

    path = _find_data_file("Alarminfo.json")
    if path:
        try:
            with open(path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            for item in data if isinstance(data, list) else []:
                if not isinstance(item, dict):
                    continue
                code = _to_str(item.get("code"))
                type_code = _to_str(item.get("typeCode"))
                name = _to_str(item.get("name"))
                if code and name:
                    main_by_module.setdefault((type_code, code), name)
                    main_any.setdefault(code, name)
                    main_code_by_name.setdefault(name, code)
                children = item.get("alarmTpeVO")
                if not isinstance(children, list):
                    continue
                for sub in children:
                    if not isinstance(sub, dict):
                        continue
                    sub_code = _to_str(sub.get("code"))
                    sub_name = _to_str(sub.get("name"))
                    solution = _to_str(sub.get("solution"))
                    if code and sub_code and sub_name:
                        sub_by_module.setdefault((type_code, code, sub_code), sub_name)
                        sub_any.setdefault((code, sub_code), sub_name)
                    if sub_code and solution:
                        solution_by_sub.setdefault((code, sub_code), solution)
                    if name and sub_name:
                        sub_by_names.setdefault(
                            (name, sub_name),
                            {
                                "main_code": code,
                                "sub_code": sub_code,
                                "solution": solution,
                                "grade": 0,
                            },
                        )
        except Exception as exc:
            logger.warning("加载告警字典失败: %s", exc)

    reference: dict[tuple[str, str], dict] = {}
    ref_path = _find_data_file("agv_robot_reference.json")
    if ref_path:
        try:
            with open(ref_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            for item in data.get("alarm_sub_types") or []:
                if not isinstance(item, dict):
                    continue
                main_code = _to_str(item.get("main_type"))
                sub_code = _to_str(item.get("sub_type_code") or item.get("sub_type"))
                module = _to_str(item.get("module") or "1")
                if not main_code or not sub_code:
                    continue
                entry = {
                    "main_name": _to_str(item.get("main_type_name")),
                    "name": _to_str(item.get("name")),
                    "description": _to_str(item.get("description")),
                    "solution": _to_str(item.get("solution")),
                    "grade": _to_int(item.get("grade"), 0),
                }
                reference[(module, f"{main_code}-{sub_code}")] = entry
                reference.setdefault(("1", f"{main_code}-{sub_code}"), entry)
                main_name = entry["main_name"]
                sub_name = entry["name"]
                if main_name and sub_name:
                    existing = sub_by_names.get((main_name, sub_name)) or {}
                    sub_by_names.setdefault(
                        (main_name, sub_name),
                        {
                            "main_code": existing.get("main_code") or main_code,
                            "sub_code": existing.get("sub_code") or sub_code,
                            "solution": existing.get("solution") or entry["solution"],
                            "grade": existing.get("grade") or entry["grade"],
                        },
                    )
        except Exception as exc:
            logger.warning("加载告警参考表失败: %s", exc)

    return {
        "main_by_module": main_by_module,
        "main_any": main_any,
        "sub_by_module": sub_by_module,
        "sub_any": sub_any,
        "solution_by_sub": solution_by_sub,
        "reference": reference,
        "main_code_by_name": main_code_by_name,
        "sub_by_names": sub_by_names,
    }


def resolve_alarm_type(
    module: int,
    main_code: str,
    sub_code: str,
    main_text: str = "",
    sub_text: str = "",
    *,
    module_type_code: str | None = None,
) -> dict:
    """按模块 + 主/子编码解析文案、建议与严重等级。"""
    d = _alarm_dictionary()
    main_code = _to_str(main_code)
    sub_code = _to_str(sub_code)
    main_text = _to_str(main_text)
    sub_text = _to_str(sub_text)
    if _is_placeholder_text(main_text):
        main_text = ""
    if _is_placeholder_text(sub_text):
        sub_text = ""
    by_names = d["sub_by_names"].get((main_text, sub_text)) if (main_text and sub_text) else None
    if by_names:
        main_code = main_code or by_names.get("main_code", "")
        sub_code = sub_code or by_names.get("sub_code", "")
    if not main_code and main_text:
        main_code = d["main_code_by_name"].get(main_text, "")
    type_code = str(module_type_code) if module_type_code is not None else (
        "2" if int(module or 1) in (2, 4) else "1"
    )
    main_name = main_text or d["main_by_module"].get((type_code, main_code)) or (
        d["main_any"].get(main_code, "")
    )
    sub_name = sub_text or d["sub_by_module"].get(
        (type_code, main_code, sub_code)
    ) or d["sub_any"].get((main_code, sub_code), "")
    solution = d["solution_by_sub"].get((main_code, sub_code), "")
    reference = d["reference"].get((str(module or 1), f"{main_code}-{sub_code}")) or {}
    if not main_name:
        main_name = reference.get("main_name", "")
    if not sub_name:
        sub_name = reference.get("name", "")
    if not solution:
        solution = (by_names or {}).get("solution", "") or reference.get("solution", "")
    grade = (by_names or {}).get("grade") or reference.get("grade", 0)
    level = 1 if grade == 3 else 2
    return {
        "main_type": main_name,
        "sub_type": sub_name,
        "tips": solution,
        "detail_hint": reference.get("description", ""),
        "level": level,
    }


def _guess_module_from_classification(text: str) -> int:
    if "服务" in text:
        return 2
    if "电梯" in text:
        return 4
    if "充电" in text:
        return 11
    return 1


class AlarmService:
    """内存告警仓库 + 后台轮询/订阅线程。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._alarms: dict[str, dict] = {}
        self._cleared: set[str] = set()
        self._cleared_order: deque[str] = deque()
        self._robot_active: dict[str, set[str]] = {}
        self._threads_started = False
        self._threads: list[threading.Thread] = []
        self._generation = 0
        self._stop = threading.Event()
        self._poll_lock = threading.Lock()
        self._api: Rcs4Api | None = None
        self._api_host = ""
        self._map_name_to_code: dict[str, str] = {}
        self._map_codes: set[str] = set()
        self._map_names_at = 0.0
        self._last_poll_at = 0.0
        self._last_poll_error = ""
        self._module_next_at: dict[int, float] = {}
        self._module_fail_count: dict[int, int] = {}
        self._rate_limit_until = 0.0
        self._rate_limit_count = 0
        self._platform_seen: set[str] = set()
        self._platform_seen_order: deque[str] = deque()
        self._platform_initialized: set[int] = set()
        self._mqtt_connected = False
        self._mqtt_error = ""
        self._mqtt_last_message_at = 0.0
        self._refresh_config()

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    def _refresh_config(self) -> None:
        try:
            interval = cfg.get("rcms.alarm_poll_interval")
        except Exception:
            interval = None
        try:
            interval_value = float(interval) if interval not in (None, "") else DEFAULT_POLL_INTERVAL
        except (TypeError, ValueError):
            interval_value = DEFAULT_POLL_INTERVAL
        self.poll_interval = interval_value if interval_value >= 1 else DEFAULT_POLL_INTERVAL

    def alarm_config(self) -> dict:
        try:
            tip_raw = cfg.get("rcms.alarm_tip")
            if tip_raw is None:
                tip_raw = cfg.get("alarm_tip")
            tip = _to_int(tip_raw, 1)
        except Exception:
            tip = 1
        try:
            clear_raw = cfg.get("rcms.alarm_clear_time")
            if clear_raw is None:
                clear_raw = cfg.get("alarm_clear_time")
            clear_minutes = _to_int(clear_raw, DEFAULT_CLEAR_MINUTES)
        except Exception:
            clear_minutes = DEFAULT_CLEAR_MINUTES
        if clear_minutes <= 0:
            clear_minutes = DEFAULT_CLEAR_MINUTES
        return {
            "alarm_tip": tip,
            "alarm_clear_time": clear_minutes,
            "mqtt_connected": self._mqtt_connected,
            "mqtt_error": self._mqtt_error,
            "last_poll_at": self._last_poll_at,
            "last_poll_error": self._last_poll_error,
            "poll_interval": self.poll_interval,
        }

    # ------------------------------------------------------------------
    # 生命周期（跟随 EXMQ 实时进程启停）
    # ------------------------------------------------------------------
    def is_running(self) -> bool:
        return bool(self._threads_started) and not self._stop.is_set()

    def _reset_state_locked(self) -> None:
        self._alarms.clear()
        self._cleared.clear()
        self._cleared_order.clear()
        self._robot_active.clear()
        self._platform_seen.clear()
        self._platform_seen_order.clear()
        self._platform_initialized.clear()
        self._module_fail_count.clear()
        self._rate_limit_count = 0
        self._rate_limit_until = 0.0
        self._last_poll_at = 0.0
        self._last_poll_error = ""
        self._mqtt_connected = False
        self._mqtt_error = ""
        self._mqtt_last_message_at = 0.0

    def ensure_started(self) -> None:
        with self._lock:
            if self._threads_started and not self._stop.is_set():
                return
            self._generation += 1
            self._stop = threading.Event()
            self._threads_started = True
            self._reset_state_locked()
            now = time.time()
            self._module_next_at = {
                module: now + PLATFORM_START_OFFSETS.get(module, 0.0)
                for module in PLATFORM_MODULES
            }
            stop_event = self._stop
            poll_thread = threading.Thread(
                target=self._poll_loop,
                args=(stop_event,),
                name="alarm-poll",
                daemon=True,
            )
            mqtt_thread = threading.Thread(
                target=self._mqtt_loop,
                args=(stop_event,),
                name="alarm-mqtt",
                daemon=True,
            )
            self._threads = [poll_thread, mqtt_thread]
            poll_thread.start()
            mqtt_thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            self._threads_started = False
            threads = list(self._threads)
            self._threads = []
        current = threading.current_thread()
        for thread in threads:
            if thread is not current and thread.is_alive():
                thread.join(timeout=2.0)
        with self._lock:
            self._reset_state_locked()
            self._module_next_at.clear()

    def never_polled(self) -> bool:
        return self._last_poll_at <= 0

    def refresh_now(self, *, wait: bool = True) -> None:
        if not self.is_running():
            return
        with self._lock:
            self._module_next_at.clear()
        self._poll_once(blocking=wait)

    def _mark_platform_seen(self, guid: str) -> None:
        if not guid or guid in self._platform_seen:
            return
        self._platform_seen.add(guid)
        self._platform_seen_order.append(guid)
        while len(self._platform_seen_order) > MAX_PLATFORM_SEEN:
            old = self._platform_seen_order.popleft()
            self._platform_seen.discard(old)

    @staticmethod
    def _platform_row_guid(module: int, row: dict) -> str:
        guid = _to_str(row.get("alarmGuid"))
        if guid:
            return guid
        source = _to_str(_first(row, "source", "alarmSource", "alarm_source"))
        main_text = _to_str(_first(row, "mainType", "main_type"))
        sub_text = _to_str(_first(row, "minorType", "subType", "sub_type"))
        start_time = _to_str(_first(row, "startTime", "start_time", "alarmTime"))
        return f"platform:{module}:{source}:{start_time}:{main_text}:{sub_text}"

    # ------------------------------------------------------------------
    # 写入与聚合
    # ------------------------------------------------------------------
    def _mark_cleared(self, guid: str) -> None:
        if guid and guid not in self._cleared:
            self._cleared.add(guid)
            self._cleared_order.append(guid)
            while len(self._cleared_order) > 5000:
                old = self._cleared_order.popleft()
                self._cleared.discard(old)

    def _build_record(
        self,
        *,
        guid: str,
        source_type: str,
        module: int,
        map_code: str,
        source: str,
        device_id: str = "",
        carrier_id: str = "",
        main_code: str = "",
        sub_code: str = "",
        main_type: str = "",
        sub_type: str = "",
        status: int = 1,
        level: int = 2,
        start_time: str = "",
        end_time: str = "",
        detail: str = "",
        param1: str = "",
        param2: str = "",
        x: int = 0,
        y: int = 0,
        tips: str = "",
        classification: str = "",
        recover_time: str = "",
        reach_time: float | None = None,
        auto_cleared: bool = False,
    ) -> dict:
        now = time.time()
        start_ts = _parse_ts(start_time) or now
        end_ts = _parse_ts(end_time) if str(end_time or "").lower() != "autoclear" else None
        if status == 1:
            end_time = ""
            end_ts = None
        elif not end_time:
            end_time = _format_ts(end_ts or now)
        return {
            "guid": guid,
            "source_type": source_type,
            "module": int(module or 1),
            "module_name": MODULE_NAMES.get(int(module or 1), f"模块{module}"),
            "map_code": _to_str(map_code).upper(),
            "source": _to_str(source),
            "device_id": _to_str(device_id or source),
            "carrier_id": _to_str(carrier_id),
            "main_code": _to_str(main_code),
            "sub_code": _to_str(sub_code),
            "main_type": _to_str(main_type),
            "sub_type": _to_str(sub_type),
            "status": 1 if int(status or 0) == 1 else 0,
            "level": 1 if int(level or 2) == 1 else 2,
            "start_time": _format_ts(start_ts) if not start_time else str(start_time),
            "start_ts": start_ts,
            "end_time": _to_str(end_time),
            "end_ts": end_ts or 0.0,
            "detail": _to_str(detail),
            "param1": _to_str(param1),
            "param2": _to_str(param2),
            "x": int(x or 0),
            "y": int(y or 0),
            "tips": _to_str(tips),
            "classification": _to_str(classification),
            "recover_time": _to_str(recover_time),
            "reach_time": now if reach_time is None else float(reach_time),
            "last_seen": now,
            "updated_at": now,
            "auto_cleared": bool(auto_cleared),
        }

    def _upsert(self, record: dict, *, respect_cleared: bool = True) -> None:
        guid = record.get("guid")
        if not guid:
            return
        with self._lock:
            if respect_cleared and guid in self._cleared:
                return
            if not respect_cleared:
                self._cleared.discard(guid)
            existing = self._alarms.get(guid)
            if existing:
                # 幂等更新：保留首次到达/开始时间，只覆盖服务端最新字段
                start_time = existing.get("start_time") or record["start_time"]
                start_ts = existing.get("start_ts") or record["start_ts"]
                record = {**existing, **record}
                record["start_time"] = start_time
                record["start_ts"] = start_ts
                record["reach_time"] = existing.get("reach_time", record["reach_time"])
                record["first_seen"] = existing.get("first_seen", existing.get("reach_time", record["reach_time"]))
            else:
                record["first_seen"] = record["reach_time"]
            record["updated_at"] = time.time()
            self._alarms[guid] = record
            self._trim_locked()

    def _trim_locked(self) -> None:
        if len(self._alarms) <= MAX_ALARMS:
            return
        ordered = sorted(
            self._alarms.items(),
            key=lambda kv: float(kv[1].get("start_ts") or kv[1].get("reach_time") or 0),
        )
        for guid, _ in ordered[: max(0, len(ordered) - MAX_ALARMS)]:
            self._alarms.pop(guid, None)

    def _end_alarm(self, guid: str, end_time: str = "", *, auto_cleared: bool = False) -> None:
        with self._lock:
            # 机器人告警 guid 不含开始时间，本轮解除后允许下次重新出现
            self._cleared.discard(guid)
            record = self._alarms.get(guid)
            if not record or record.get("status") != 1:
                return
            now = time.time()
            record["status"] = 0
            record["end_time"] = end_time or _format_ts(now)
            ts = _parse_ts(record["end_time"])
            if ts:
                record["end_ts"] = ts
            record["auto_cleared"] = auto_cleared
            record["updated_at"] = now

    def clear(self, guids: list[str] | None = None) -> int:
        """界面「清空」：只清本地记录，不回写服务端。"""
        with self._lock:
            if guids:
                targets = [str(g) for g in guids if str(g) in self._alarms]
            else:
                targets = list(self._alarms.keys())
            for guid in targets:
                self._alarms.pop(guid, None)
                self._mark_cleared(guid)
            return len(targets)

    # ------------------------------------------------------------------
    # 地图代码归一（平台告警历史 elcMap 给的是地图名称，如 FRS2 → BB）
    # ------------------------------------------------------------------
    def _refresh_map_names(self, api: Rcs4Api) -> None:
        if time.time() - self._map_names_at < MAP_NAME_CACHE_SECONDS:
            return
        try:
            mapping = api.find_map_list()
        except Exception:
            return
        name_to_code = {}
        codes = set()
        if isinstance(mapping, dict):
            for code, name in mapping.items():
                code_str = _to_str(code).upper()
                if not code_str:
                    continue
                codes.add(code_str)
                name_str = _to_str(name).upper()
                if name_str:
                    name_to_code[name_str] = code_str
        self._map_name_to_code = name_to_code
        self._map_codes = codes
        self._map_names_at = time.time()

    def _normalize_map_code(self, map_code) -> str:
        code = _to_str(map_code).upper()
        if not code:
            return ""
        if code in self._map_name_to_code:
            return self._map_name_to_code[code]
        if code in self._map_codes:
            return code
        return code

    # ------------------------------------------------------------------
    # AMS MQTT 推送
    # ------------------------------------------------------------------
    def ingest_ams_payload(self, payload, *, source_channel: str = "mqtt") -> int:
        items: list[dict] = []
        if isinstance(payload, list):
            items = [item for item in payload if isinstance(item, dict)]
        elif isinstance(payload, dict):
            messages = payload.get("alarmMessage")
            if isinstance(messages, list):
                items = [item for item in messages if isinstance(item, dict)]
            elif isinstance(messages, dict):
                items = [messages]
            elif payload.get("alarmGuid") or payload.get("alarmModule"):
                items = [payload]
        count = 0
        now = time.time()
        for item in items:
            classification = _to_str(
                _first(item, "alarmClassification", "AlarmClassification", "classification")
            )
            guid = _to_str(_first(item, "alarmGuid", "AlarmGuid", "guid"))
            module = _to_int(
                _first(item, "alarmModule", "AlarmModule", "module", default=1), 1
            ) or 1
            main_code = _to_str(_first(item, "mainType", "MainType", "mainCode"))
            sub_code = _to_str(_first(item, "subType", "SubType", "subCode"))
            main_text_in = _to_str(_first(item, "mainTypeText", "MainTypeText"))
            sub_text_in = _to_str(_first(item, "subTypeText", "SubTypeText"))
            if _is_placeholder_text(main_text_in):
                main_text_in = ""
            if _is_placeholder_text(sub_text_in):
                sub_text_in = ""
            resolved = resolve_alarm_type(
                module, main_code, sub_code, main_text_in, sub_text_in
            )
            main_text_in = main_text_in or resolved["main_type"]
            sub_text_in = sub_text_in or resolved["sub_type"]
            tips = resolved["tips"]
            level = _normalize_level(
                _first(item, "alarmLevel", "AlarmLevel", "level"),
                force_serious=(source_channel == "mqtt"),
            )
            source = _to_str(_first(item, "alarmSource", "AlarmSource", "source"))
            param2 = _to_str(_first(item, "alarmParam2", "AlarmParam2", "param2"))
            device_id = param2 if module == 2 else source
            start_time = _to_str(
                _first(item, "alarmTime", "AlarmTime", "startTime", "start_time")
            )
            end_time = _to_str(_first(item, "endTime", "EndTime", "end_time"))
            start_ts = _parse_ts(start_time)
            if not guid:
                guid = "ams:{}:{}:{}:{}:{}".format(
                    module,
                    source,
                    main_code,
                    sub_code,
                    start_time or _format_ts(start_ts),
                )
            x, y = _parse_coord(
                {
                    "x": _first(item, "alarmX", "AlarmX", "alarm_x"),
                    "y": _first(item, "alarmY", "AlarmY", "alarm_y"),
                }
            )
            status = _to_int(
                _first(item, "alarmStatus", "AlarmStatus", "status", default=1), 1
            )
            record = self._build_record(
                guid=guid,
                source_type="ams",
                module=module,
                map_code=self._normalize_map_code(
                    _first(item, "mapCode", "MapCode", "alarmMap", "AlarmMap", "map_code")
                ),
                source=source,
                device_id=device_id,
                main_code=main_code,
                sub_code=sub_code,
                main_type=main_text_in,
                sub_type=sub_text_in,
                status=1 if status == 1 else 0,
                level=level,
                start_time=start_time,
                end_time=end_time,
                detail=_to_str(
                    _first(item, "alarmDetail", "AlarmDetail", "detail")
                ),
                param1=_to_str(
                    _first(item, "alarmParam1", "AlarmParam1", "param1")
                ),
                param2=param2,
                x=x,
                y=y,
                tips=tips,
                classification=classification,
                recover_time=_to_str(_first(item, "recoverTime", "recover_time")),
                reach_time=now,
                auto_cleared=False,
            )
            self._upsert(record, respect_cleared=False)
            count += 1
        return count

    # ------------------------------------------------------------------
    # 平台 REST 告警历史
    # ------------------------------------------------------------------
    def ingest_platform_rows(self, module: int, rows: list[dict]) -> int:
        count = 0
        now = time.time()
        for row in rows:
            if not isinstance(row, dict):
                continue
            source = _to_str(_first(row, "source", "alarmSource", "alarm_source"))
            main_raw = _to_str(_first(row, "mainType", "main_type"))
            sub_raw = _to_str(_first(row, "minorType", "subType", "sub_type"))
            main_code = _to_str(_first(row, "mainCode", "main_code"))
            sub_code = _to_str(_first(row, "subCode", "sub_code"))
            # 部分查询不返回翻译文案，mainType/minorType 直接是数字编码
            if main_raw.isdigit():
                main_code = main_code or main_raw
                main_raw = ""
            if sub_raw.isdigit():
                sub_code = sub_code or sub_raw
                sub_raw = ""
            main_text = main_raw
            sub_text = sub_raw
            start_time = _to_str(_first(row, "startTime", "start_time", "alarmTime"))
            end_time = _to_str(_first(row, "endTime", "end_time"))
            status = 1 if not end_time else 0
            classification = _to_str(_first(row, "alarmClassification", "classification"))
            map_code = self._normalize_map_code(_first(row, "elcMap", "mapCode", "map_code"))
            coord = _first(row, "coordinate", "coords", "coord")
            x, y = _parse_coord(coord)
            if x == 0 and y == 0:
                x = _to_int(_first(row, "x", "alarmX"))
                y = _to_int(_first(row, "y", "alarmY"))
            guid = self._platform_row_guid(module, row)
            resolved = resolve_alarm_type(
                module, main_code, sub_code, main_text, sub_text
            )
            level = 1 if resolved["level"] == 1 else 2
            if "严重" in classification:
                level = 1
            record = self._build_record(
                guid=guid,
                source_type="platform",
                module=module,
                map_code=map_code,
                source=source,
                device_id=source if module == 1 else _to_str(row.get("param2")),
                main_code=main_code,
                sub_code=sub_code,
                main_type=main_text or resolved["main_type"],
                sub_type=sub_text or resolved["sub_type"],
                status=status,
                level=level,
                start_time=start_time,
                end_time=end_time,
                detail=_to_str(_first(row, "alarmDetail", "detail", "description")),
                param1=_to_str(_first(row, "param1", "alarmParam1")),
                param2=_to_str(_first(row, "param2", "alarmParam2")),
                x=x,
                y=y,
                tips=resolved["tips"],
                classification=classification,
                recover_time=_to_str(_first(row, "recoverTime", "recover_time")),
                reach_time=now,
            )
            self._upsert(record, respect_cleared=True)
            self._mark_platform_seen(guid)
            count += 1
        return count

    # ------------------------------------------------------------------
    # RCS 实时状态里的设备告警（兜底）
    # ------------------------------------------------------------------
    def sync_robot_alarms(self) -> None:
        """从 Redis 的机器人实时状态同步设备告警。

        设备离线（10 秒无更新）时既有告警行保持不变；只有收到明确的无告警
        状态帧才把对应告警置为解除。
        """
        try:
            tag = project_tag()
            keys = r.keys(f"{tag}:*:ROBOT_STATUS")
        except Exception as exc:
            logger.debug("读取机器人实时告警失败: %s", exc)
            return
        now = time.time()
        current_by_robot: dict[str, set[str]] = {}
        for key in keys or []:
            key_str = key.decode("utf-8", "ignore") if isinstance(key, bytes) else str(key)
            parts = key_str.split(":")
            map_code = parts[1] if len(parts) >= 3 else ""
            try:
                entries = r.hgetall(key)
            except Exception:
                continue
            for raw_rid, raw in (entries or {}).items():
                rid = raw_rid.decode("utf-8", "ignore") if isinstance(raw_rid, bytes) else str(raw_rid)
                try:
                    payload = orjson.loads(raw)
                except Exception:
                    continue
                if not isinstance(payload, dict):
                    continue
                received_at = float(payload.get("received_at") or payload.get("time") or 0)
                fresh = received_at <= 0 or (now - received_at) <= 10.0
                if not fresh:
                    # 离线/长时间无更新：保留旧告警，不在此处结束
                    continue
                alarm = payload.get("alarm")
                alarm = alarm if isinstance(alarm, dict) else {}
                main_code = _to_str(alarm.get("main_code"))
                sub_code = _to_str(alarm.get("sub_code"))
                main_name = _to_str(alarm.get("main_name"))
                sub_name = _to_str(alarm.get("sub_name"))
                has_alarm = (
                    main_code not in ("", "0")
                    or sub_code not in ("", "0")
                    or bool(main_name)
                    or bool(sub_name)
                )
                active_keys: set[str] = set()
                if has_alarm:
                    resolved = resolve_alarm_type(
                        module=1,
                        main_code=main_code,
                        sub_code=sub_code,
                        main_text=main_name,
                        sub_text=sub_name,
                    )
                    map_val = _to_str(payload.get("map_code") or payload.get("mapCode") or map_code)
                    guid = "robot:{}:{}:{}:{}".format(
                        map_val.upper(), rid, main_code or main_name, sub_code or sub_name
                    )
                    pos_obj = payload.get("position") if isinstance(payload.get("position"), dict) else {}
                    x = _to_int(pos_obj.get("x", payload.get("x")))
                    y = _to_int(pos_obj.get("y", payload.get("y")))
                    pod = payload.get("pod") if isinstance(payload.get("pod"), dict) else {}
                    existing = self._alarms.get(guid)
                    start_time = existing.get("start_time") if existing else _format_ts(now)
                    record = self._build_record(
                        guid=guid,
                        source_type="robot",
                        module=1,
                        map_code=map_val,
                        source=rid,
                        device_id=rid,
                        carrier_id=_to_str(pod.get("id")),
                        main_code=main_code,
                        sub_code=sub_code,
                        main_type=main_name or resolved["main_type"],
                        sub_type=sub_name or resolved["sub_type"],
                        status=1,
                        level=resolved["level"],
                        start_time=start_time,
                        detail="",
                        param1=_to_str(payload.get("amr_name")),
                        x=x,
                        y=y,
                        tips=_to_str(alarm.get("solution")) or resolved["tips"],
                    )
                    self._upsert(record, respect_cleared=True)
                    active_keys.add(guid)
                current_by_robot[rid] = active_keys

        with self._lock:
            # 同一机器人若明确上报新告警/无告警，则结束上一轮已消失的告警
            for rid, current_keys in current_by_robot.items():
                previous = self._robot_active.get(rid)
                if previous is None:
                    self._robot_active[rid] = current_keys
                    continue
                for guid in previous - current_keys:
                    self._end_alarm(guid, _format_ts(now))
                self._robot_active[rid] = current_keys
                if not current_keys:
                    # 机器人在线且明确无告警，清理其机器人告警记录映射
                    self._robot_active.pop(rid, None)

    # ------------------------------------------------------------------
    # 清理
    # ------------------------------------------------------------------
    def _cleanup_expired(self) -> None:
        clear_minutes = self.alarm_config()["alarm_clear_time"]
        if clear_minutes <= 0:
            clear_minutes = DEFAULT_CLEAR_MINUTES
        cutoff = time.time() - clear_minutes * 60
        with self._lock:
            for guid, record in list(self._alarms.items()):
                if record.get("status") != 1:
                    continue
                last_seen = float(record.get("last_seen") or record.get("reach_time") or 0)
                if last_seen and last_seen < cutoff:
                    record["status"] = 0
                    record["end_time"] = "AutoClear"
                    record["end_ts"] = time.time()
                    record["auto_cleared"] = True
                    record["updated_at"] = time.time()

    # ------------------------------------------------------------------
    # 后台轮询
    # ------------------------------------------------------------------
    def _get_api(self) -> Rcs4Api:
        host = str(cfg.get("rcms.host") or cfg.get("rcms.rcms_rest_api") or "").strip()
        if self._api is None or self._api_host != host:
            if self._api is not None:
                try:
                    self._api.close()
                except Exception:
                    pass
            self._api = Rcs4Api(timeout=10.0)
            self._api_host = host
        return self._api

    def _platform_interval(self, module: int) -> float:
        base = PLATFORM_MODULE_INTERVALS.get(module, self.poll_interval)
        return max(float(base), self.poll_interval)

    @staticmethod
    def _is_rate_limit_error(error: Exception | str) -> bool:
        text = str(error or "")
        return "请求次数过多" in text or "稍后再试" in text or "rate limit" in text.lower()

    def _schedule_module_failure(self, module: int, error: Exception | str) -> None:
        now = time.time()
        if self._is_rate_limit_error(error):
            self._rate_limit_count += 1
            pause = min(
                RATE_LIMIT_MAX_PAUSE,
                RATE_LIMIT_BASE_PAUSE * (2 ** (self._rate_limit_count - 1)),
            )
            self._rate_limit_until = max(self._rate_limit_until, now + pause)
            self._module_next_at[module] = self._rate_limit_until
            if self._rate_limit_count == 1:
                logger.warning("平台接口限流，暂停告警轮询 %s 秒: %s", int(pause), error)
            return
        fail = self._module_fail_count.get(module, 0) + 1
        self._module_fail_count[module] = fail
        delay = min(
            REST_MAX_BACKOFF,
            max(
                REST_MIN_INTERVAL,
                min(self._platform_interval(module), 10.0),
            )
            * (2 ** (fail - 1)),
        )
        self._module_next_at[module] = now + delay
        if fail == 1:
            logger.warning("拉取平台告警失败（模块 %s）: %s", module, error)

    def _platform_max_rows(self) -> int:
        try:
            raw = cfg.get("rcms.alarm_history_max_rows")
        except Exception:
            raw = None
        value = _to_int(raw, PLATFORM_MAX_ROWS)
        return value if value > 0 else PLATFORM_MAX_ROWS

    def _poll_platform_module(
        self, api: Rcs4Api, module: int, stop_event: threading.Event | None = None
    ) -> None:
        """拉取单个模块：首次用大页回填历史，之后只取最新一页。"""
        page = 1
        fetched = 0
        max_rows = self._platform_max_rows()
        base_size = (
            PLATFORM_PAGE_SIZE
            if module in self._platform_initialized
            else PLATFORM_BACKFILL_PAGE_SIZE
        )
        while page <= PLATFORM_MAX_PAGES and fetched < max_rows:
            if stop_event is not None and stop_event.is_set():
                return
            page_size = min(base_size, max_rows - fetched)
            result = api.find_alarm_logs(
                page_num=page, page_size=page_size, alarm_module=module
            )
            rows = result.get("data") if isinstance(result, dict) else result
            rows = [row for row in (rows or []) if isinstance(row, dict)]
            total = _to_int(result.get("total"), 0) if isinstance(result, dict) else len(rows)
            if not rows:
                break
            if stop_event is not None and stop_event.is_set():
                return
            with self._lock:
                has_known = any(
                    self._platform_row_guid(module, row) in self._platform_seen
                    for row in rows
                )
            self.ingest_platform_rows(module, rows)
            fetched += len(rows)
            self._platform_initialized.add(module)
            if has_known:
                break
            if total and page * page_size >= total:
                break
            if len(rows) < page_size:
                break
            page += 1

    def _poll_once(
        self,
        *,
        blocking: bool = False,
        stop_event: threading.Event | None = None,
    ) -> None:
        if stop_event is not None and stop_event.is_set():
            return
        if not self._poll_lock.acquire(blocking=blocking):
            return
        try:
            if stop_event is not None and stop_event.is_set():
                return
            self._refresh_config()
            self.sync_robot_alarms()
            now = time.time()
            due_modules = (
                []
                if now < self._rate_limit_until
                else [
                    module
                    for module in PLATFORM_MODULES
                    if now >= self._module_next_at.get(module, 0.0)
                ]
            )
            errors: list[str] = []
            api: Rcs4Api | None = None
            polled_any = False
            for module in due_modules:
                if stop_event is not None and stop_event.is_set():
                    break
                if time.time() < self._rate_limit_until:
                    break
                polled_any = True
                if api is None:
                    try:
                        api = self._get_api()
                        self._refresh_map_names(api)
                    except Exception as exc:
                        errors.append(str(exc))
                        self._schedule_module_failure(module, exc)
                        continue
                try:
                    self._poll_platform_module(api, module, stop_event)
                    if stop_event is not None and stop_event.is_set():
                        return
                    self._module_fail_count[module] = 0
                    self._rate_limit_count = 0
                    self._module_next_at[module] = (
                        time.time() + self._platform_interval(module)
                    )
                except Exception as exc:
                    if stop_event is not None and stop_event.is_set():
                        return
                    errors.append(f"模块 {module}: {exc}")
                    self._schedule_module_failure(module, exc)
            if stop_event is not None and stop_event.is_set():
                return
            with self._lock:
                self._last_poll_at = time.time()
                if errors:
                    self._last_poll_error = "; ".join(errors)
                elif polled_any:
                    self._last_poll_error = ""
            self._cleanup_expired()
        finally:
            self._poll_lock.release()

    def _poll_loop(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            try:
                self._poll_once(blocking=True, stop_event=stop_event)
            except Exception as exc:
                if stop_event.is_set():
                    break
                logger.warning("告警轮询异常: %s", exc)
                with self._lock:
                    self._last_poll_error = str(exc)
                    self._last_poll_at = time.time()
            stop_event.wait(ROBOT_SYNC_INTERVAL)

    # ------------------------------------------------------------------
    # MQTT AMS 推送订阅
    # ------------------------------------------------------------------
    def _mqtt_loop(self, stop_event: threading.Event) -> None:
        failures = 0
        while not stop_event.is_set():
            was_connected = False
            try:
                was_connected = self._mqtt_session(stop_event)
                failures = 0 if was_connected else failures + 1
            except Exception as exc:
                if stop_event.is_set():
                    break
                failures += 1
                self._mqtt_error = str(exc)
                logger.debug("AMS 告警 MQTT 订阅失败: %s", exc)
            self._mqtt_connected = False
            delay = (
                MQTT_RECONNECT_DELAY
                if was_connected
                else min(30.0, MQTT_RECONNECT_DELAY * (2 ** max(0, failures - 1)))
            )
            stop_event.wait(delay)

    def _mqtt_session(self, stop_event: threading.Event) -> bool:
        api = self._get_api()
        mqtt_cfg = api.get_mqtt_config()
        host = str(mqtt_cfg.get("ip") or "").strip()
        token = str(mqtt_cfg.get("password") or "").strip()
        if not host or not token:
            raise RuntimeError("MQTT 配置为空")
        ports: list[int] = []
        for raw_port in (*MQTT_PORTS, mqtt_cfg.get("wsport")):
            try:
                port = int(raw_port)
            except (TypeError, ValueError):
                continue
            if port and port not in ports:
                ports.append(port)

        for port in ports:
            if stop_event.is_set():
                return False
            # 固定 client_id + 持久会话：短时断线重连后 broker 会补发 QoS1 告警
            client_id = f"agvmon-alarm-{uuid.getnode():012x}"
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=client_id,
                clean_session=False,
                protocol=mqtt.MQTTv311,
            )
            client.username_pw_set(token, token)
            client.tls_set(cert_reqs=ssl.CERT_NONE)
            client.tls_insecure_set(True)
            connected = threading.Event()

            def on_connect(c, userdata, flags, reason_code, properties=None):
                if str(reason_code) != "Success":
                    self._mqtt_error = f"连接被拒绝: {reason_code}"
                    return
                c.subscribe(AMS_TOPIC, qos=1)
                self._mqtt_connected = True
                self._mqtt_error = ""
                logger.info("AMS 告警 MQTT 已连接 %s:%s", host, port)
                connected.set()

            def on_disconnect(c, userdata, flags=None, reason_code=None, properties=None):
                connected.clear()
                self._mqtt_connected = False

            def on_message(c, userdata, message):
                if stop_event.is_set():
                    return
                try:
                    payload = orjson.loads(message.payload)
                except Exception:
                    try:
                        payload = json.loads(message.payload.decode("utf-8", "ignore"))
                    except Exception:
                        return
                self._mqtt_last_message_at = time.time()
                try:
                    self.ingest_ams_payload(payload, source_channel="mqtt")
                except Exception as exc:
                    logger.warning("解析 AMS 告警失败: %s", exc)

            def on_subscribe(c, userdata, mid, reason_code_list, properties=None):
                try:
                    if reason_code_list and any(
                        int(getattr(code, "value", code)) >= 0x80
                        for code in reason_code_list
                    ):
                        self._mqtt_error = "订阅 AMS_PUBLISH_ALARM 被拒绝"
                        logger.warning("AMS 告警主题订阅被拒绝: %s", reason_code_list)
                except Exception:
                    pass

            client.on_connect = on_connect
            client.on_disconnect = on_disconnect
            client.on_message = on_message
            client.on_subscribe = on_subscribe
            try:
                client.connect(host, port, keepalive=60)
            except Exception as exc:
                self._mqtt_error = f"{host}:{port} {exc}"
                continue
            client.loop_start()
            ready = False
            for _ in range(80):
                if connected.wait(0.1):
                    ready = True
                    break
                if stop_event.is_set():
                    break
            if not ready:
                client.loop_stop()
                try:
                    client.disconnect()
                except Exception:
                    pass
                if stop_event.is_set():
                    return False
                continue
            while connected.is_set() and not stop_event.is_set():
                stop_event.wait(1.0)
            client.loop_stop()
            try:
                client.disconnect()
            except Exception:
                pass
            self._mqtt_connected = False
            return True
        return False

    # ------------------------------------------------------------------
    # 快照
    # ------------------------------------------------------------------
    def _serialize(self, record: dict, now: float) -> dict:
        item = dict(record)
        start_ts = float(item.get("start_ts") or 0)
        end_ts = float(item.get("end_ts") or 0)
        if item.get("status") == 1:
            duration = max(0, int(now - start_ts)) if start_ts else 0
            item["duration"] = duration
            item["status_text"] = "持续"
        else:
            duration = max(0, int((end_ts or now) - start_ts)) if start_ts else 0
            item["duration"] = duration
            item["status_text"] = "解除"
        item["level_text"] = LEVEL_NAMES.get(int(item.get("level") or 2), "一般")
        item["is_active"] = item.get("status") == 1
        item["x_m"] = round(float(item.get("x") or 0) / 1000.0, 3)
        item["y_m"] = round(float(item.get("y") or 0) / 1000.0, 3)
        return item

    def _sorted_records_locked(self) -> list[dict]:
        return sorted(
            self._alarms.values(),
            key=lambda item: (
                1 if item.get("status") == 1 else 0,
                float(item.get("start_ts") or item.get("reach_time") or 0),
            ),
            reverse=True,
        )

    @staticmethod
    def _alarm_signature(record: dict) -> tuple:
        return (
            int(record.get("module") or 1),
            _to_str(record.get("device_id") or record.get("source")),
            _to_str(record.get("map_code")).upper(),
            _to_str(record.get("main_type")),
            _to_str(record.get("sub_type")),
        )

    @classmethod
    def _history_keep_guids(cls, records: list[dict]) -> set[str]:
        """已解除的历史行按告警签名 + 开始时间（±5 秒）去重，保留高优先级来源。"""
        priorities = {"ams": 3, "platform": 2, "robot": 1}
        ended = [record for record in records if record.get("status") != 1]
        ended.sort(
            key=lambda record: (
                -priorities.get(_to_str(record.get("source_type")), 0),
                -float(record.get("start_ts") or record.get("reach_time") or 0),
            )
        )
        kept_by_sig: dict[tuple, list[tuple[float, str]]] = {}
        keep: set[str] = set()
        for record in ended:
            sig = cls._alarm_signature(record)
            start = float(record.get("start_ts") or record.get("reach_time") or 0)
            source_type = _to_str(record.get("source_type"))
            entries = kept_by_sig.setdefault(sig, [])
            # 只消除不同来源之间同一告警的重复行；同来源重复告警是独立事件
            if any(
                other_source != source_type and abs(start - other_start) <= 5
                for other_start, other_source in entries
            ):
                continue
            entries.append((start, source_type))
            keep.add(_to_str(record.get("guid")))
        return keep

    @classmethod
    def _active_keep_guids(cls, records: list[dict]) -> set[str]:
        """同一设备同一告警多来源持续时，按 AMS > 平台历史 > 机器人状态保留一条。"""
        priorities = {"ams": 3, "platform": 2, "robot": 1}
        chosen: dict[tuple, tuple] = {}
        for record in records:
            if record.get("status") != 1:
                continue
            sig = cls._alarm_signature(record)
            priority = priorities.get(_to_str(record.get("source_type")), 0)
            candidate = (
                priority,
                float(record.get("start_ts") or record.get("reach_time") or 0),
                _to_str(record.get("guid")),
            )
            if sig not in chosen or candidate > chosen[sig]:
                chosen[sig] = candidate
        return {item[2] for item in chosen.values()}

    def _dedupe_active(self, records: list[dict]) -> list[dict]:
        """同一告警多来源持续时只保留优先级最高的一条；不同告警互不覆盖。"""
        keep_guids = self._active_keep_guids(records)
        return [
            record
            for record in records
            if record.get("status") == 1
            and _to_str(record.get("guid")) in keep_guids
        ]

    def list_payload(
        self,
        *,
        map_code: str = "",
        module: int | None = None,
        status: int | None = None,
        level: int | None = None,
        keyword: str = "",
        limit: int = MAX_ALARMS,
    ) -> dict:
        now = time.time()
        keyword = _to_str(keyword).lower()
        map_filter = _to_str(map_code).upper()
        with self._lock:
            records = self._sorted_records_locked()
        keep_active = self._active_keep_guids(records)
        keep_ended = self._history_keep_guids(records)
        alarms = []
        for record in records:
            guid = _to_str(record.get("guid"))
            if record.get("status") == 1:
                if guid not in keep_active:
                    continue
            elif guid not in keep_ended:
                continue
            if map_filter and record.get("map_code") != map_filter:
                continue
            if module not in (None, 0, "") and int(record.get("module") or 0) != int(module):
                continue
            if status not in (None, "") and int(record.get("status") or 0) != int(status):
                continue
            if level not in (None, 0, "") and int(record.get("level") or 2) != int(level):
                continue
            if keyword:
                haystack = " ".join(
                    str(
                        record.get(key)
                        or ""
                    )
                    for key in (
                        "map_code", "source", "device_id", "carrier_id",
                        "main_type", "sub_type", "detail", "param1", "param2",
                        "tips", "classification", "guid",
                    )
                ).lower()
                if keyword not in haystack:
                    continue
            alarms.append(self._serialize(record, now))
            if len(alarms) >= max(1, min(int(limit or MAX_ALARMS), MAX_ALARMS)):
                break
        active = [a for a in alarms if a["is_active"]]
        by_map: dict[str, int] = {}
        for alarm in active:
            code = alarm.get("map_code") or ""
            by_map[code] = by_map.get(code, 0) + 1
        return {
            "success": True,
            "alarms": alarms,
            "total": len(alarms),
            "active_count": len(active),
            "by_map": by_map,
            "server_time": now,
            "config": self.alarm_config(),
        }

    def realtime_payload(self) -> dict:
        """WebSocket 实时推送：只带持续告警，附带摘要与配置。"""
        now = time.time()
        with self._lock:
            records = self._dedupe_active(self._sorted_records_locked())
        alarms = [self._serialize(record, now) for record in records]
        by_map: dict[str, int] = {}
        for alarm in alarms:
            code = alarm.get("map_code") or ""
            by_map[code] = by_map.get(code, 0) + 1
        return {
            "alarms": alarms,
            "summary": {
                "active_count": len(alarms),
                "by_map": by_map,
            },
            "config": self.alarm_config(),
            "server_time": now,
        }

    def stats(self) -> dict:
        with self._lock:
            total = len(self._alarms)
            active = sum(1 for item in self._alarms.values() if item.get("status") == 1)
        return {
            "total": total,
            "active": active,
            "running": self.is_running(),
            "mqtt_connected": self._mqtt_connected,
            "mqtt_last_message_at": self._mqtt_last_message_at,
            "last_poll_at": self._last_poll_at,
            "last_poll_error": self._last_poll_error,
        }


_SERVICE: AlarmService | None = None
_SERVICE_LOCK = threading.Lock()


def get_alarm_service() -> AlarmService:
    global _SERVICE
    if _SERVICE is None:
        with _SERVICE_LOCK:
            if _SERVICE is None:
                _SERVICE = AlarmService()
    return _SERVICE
