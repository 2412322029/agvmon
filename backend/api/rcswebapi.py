import asyncio
import json
import logging
import re
import time
import uuid
from datetime import datetime
from functools import wraps
from typing import Any

import orjson
from fastapi import APIRouter, Body

from backend.api.redis_client import get_all_robot_status
from util.core.config import cfg, r
from util.net.rcs4_api import extract_control_task_uid
from util.net.rcs_web_api import RcsWebApi

logger = logging.getLogger(__name__)

rcs_web_router = APIRouter(
    prefix="/rcs_web",
    tags=["rcs_web"],
)

# 创建RcsWebApi实例
rcs_api = RcsWebApi()

# 切换地图后，UDP 监控流仍会持续上报旧地图的离线报文；用该提示避免覆盖新地图状态
MAP_SWITCH_HINT_TTL_SECONDS = 86400


def _rdstag():
    """实时状态在 Redis 中使用的第一层前缀：当前项目 id。"""
    from util.core.realtime_keys import project_tag

    return project_tag()


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _switch_status_record(amr_code: str, map_code: str) -> dict | None:
    """切换地图后按 RCS 实时查询构造状态记录。

    UDP 监控流只覆盖一张地图，切换后旧地图会持续上报离线报文；用 RCS
    ``robot/query`` 的实时结果写一条新地图的在线记录供页面展示。
    查询失败时返回 None，避免写入编造的状态。
    """
    try:
        robot = rcs_api.api4.query_robot(amr_code) or {}
    except Exception as exc:
        logger.warning("切换地图后查询 AMR %s 实时状态失败: %s", amr_code, exc)
        return None
    if not isinstance(robot, dict) or not robot:
        return None
    live = robot.get("robotStatus")
    live = live if isinstance(live, dict) else {}
    network = str(live.get("network") or "").upper()
    online = "0" if network in ("OFFLINE", "OFF") else "1"
    direction = _to_float(robot.get("robotDir"))
    if direction < 0:
        direction = 0.0
    now = time.time()
    return {
        "type": "ROBOT_STATUS",
        "source": "rcs_api",
        "map_code": str(map_code or robot.get("mapCode") or ""),
        "RobotId": str(amr_code),
        "ip": str(robot.get("robotIp") or ""),
        "position": {
            "x": _to_float(robot.get("x")),
            "y": _to_float(robot.get("y")),
            "h": direction,
        },
        "load_status": 0,
        "direction": direction,
        "battery": _to_float(robot.get("battery")),
        "soh": 0,
        "speed": _to_float(robot.get("speed")),
        "status": "离线" if online == "0" else "在线",
        "status_code": 0,
        "abnormal": str(live.get("abnormal") or "NO").upper() != "NO",
        "alarm": {
            "main_code": "0",
            "main_name": "",
            "sub_code": "",
            "sub_name": "",
            "solution": "",
        },
        "stop": False,
        "stay": False,
        "tgt_distance": 0,
        "remove": False,
        "change": True,
        "version": 0,
        "roller_status_code": 0,
        "pod": {"id": None, "bind": 0},
        "time": now,
        "online": online,
        "source_protocol": "rcs_api",
        "received_at": now,
    }


def _refresh_switched_status(amr_code: str, map_code: str) -> None:
    """记录切换提示并刷新 Redis 中的机器人状态（同步，供线程池调用）。"""
    from util.net.rcs_udp_monitor import _write_robot_status

    rdstag = _rdstag()
    r.set(
        f"{rdstag}:MAP_SWITCH:{amr_code}",
        orjson.dumps({"map": str(map_code).upper(), "ts": time.time()}),
        ex=MAP_SWITCH_HINT_TTL_SECONDS,
    )
    record = _switch_status_record(amr_code, map_code)
    if record:
        _write_robot_status(rdstag, record)


def _robot_category(amr_code):
    """读取缓存中的机器人类别；读取失败时返回空字符串。"""
    try:
        robots = get_all_robot_status(_rdstag())
        status = robots.get(str(amr_code)) or {}
        return str(status.get("amr_category") or status.get("amrCategory") or "").strip().upper()
    except Exception:
        return ""


def _move_task_key():
    return f"{_rdstag()}:MOVE_TASK"


def _parse_control_data(raw):
    """RCS amrControlBS 的 data 字段是字符串形式的 JSON。"""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return {}
    return raw if isinstance(raw, dict) else {}


def _remember_move_task(amr_code, task_uid, map_code, x_mm, y_mm):
    """记录本系统最近下发的移动任务，供刷新页面后仍可取消。"""
    if not amr_code or not task_uid:
        return
    payload = {
        "amrCode": str(amr_code),
        "taskUid": str(task_uid),
        "mapCode": str(map_code or ""),
        "xMm": x_mm,
        "yMm": y_mm,
        "sentAt": time.time(),
        "sentAtText": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        key = _move_task_key()
        r.hset(key, str(amr_code), orjson.dumps(payload))
        r.expire(key, 24 * 3600)
    except Exception:
        pass


def _load_move_task(amr_code):
    if not amr_code:
        return None
    try:
        raw = r.hget(_move_task_key(), str(amr_code))
        if not raw:
            return None
        data = orjson.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _clear_move_task(amr_code, task_uid=""):
    if not amr_code:
        return
    current = _load_move_task(amr_code)
    if current and task_uid and str(current.get("taskUid") or "") != str(task_uid):
        return
    try:
        r.hdel(_move_task_key(), str(amr_code))
    except Exception:
        pass


# 监控客户端（MonitorClient）/本系统下发的任务号以 _CLS 结尾；
# 平台任务不能用 CANCEL_TASK_REQ 在监控客户端取消，否则调度状态会异常。
CLIENT_TASK_SUFFIX = "_CLS"


def _is_client_task_uid(task_uid: str) -> bool:
    return str(task_uid or "").strip().upper().endswith(CLIENT_TASK_SUFFIX)


def _read_live_robot_task(amr_code: str) -> dict:
    """读取机器人当前 RCS 任务号：实时状态 task_uuid 优先，其次任务推送。"""
    code = str(amr_code or "").strip()
    if not code:
        return {}
    rdstag = _rdstag()
    try:
        from util.core.realtime_keys import get_robot_map

        map_code = get_robot_map(code, rdstag)
    except Exception:
        map_code = ""
    try:
        all_keys = r.keys(f"{rdstag}:*:ROBOT_STATUS")
    except Exception:
        all_keys = []
    all_key_names = [
        key.decode("utf-8", "ignore")
        if isinstance(key, (bytes, bytearray))
        else str(key)
        for key in all_keys
    ]
    status_keys = []
    if map_code:
        status_keys.append(f"{rdstag}:{map_code}:ROBOT_STATUS")
    for key_name in all_key_names:
        if key_name not in status_keys:
            status_keys.append(key_name)
    for key in status_keys:
        try:
            raw = r.hget(key, code)
        except Exception:
            raw = None
        if not raw:
            continue
        try:
            record = orjson.loads(raw)
        except Exception:
            continue
        if not isinstance(record, dict):
            continue
        parts = key.split(":")
        key_map = (
            str(record.get("map_code") or "").strip().upper()
            or (parts[1] if len(parts) >= 3 else "")
        )
        task_uid = str(record.get("task_uuid") or "").strip()
        if task_uid:
            return {
                "taskUid": task_uid,
                "mapCode": key_map,
                "source": "realtime_status",
            }
        try:
            raw_task = r.get(f"{rdstag}:{key_map}:TASK_INFO_REQ:{code}")
        except Exception:
            raw_task = None
        if raw_task:
            try:
                task_info = orjson.loads(raw_task)
            except Exception:
                task_info = {}
            if isinstance(task_info, dict):
                pushed_uid = str(
                    task_info.get("TaskId") or task_info.get("TaskUuid") or ""
                ).strip()
                if pushed_uid:
                    return {
                        "taskUid": pushed_uid,
                        "mapCode": key_map,
                        "source": "task_push",
                    }
    return {}


def handle_rcs_exception():
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            try:
                return await func(*args, **kwargs)
            except Exception as e:
                error_str = str(e).strip()
                error_msg = error_str if error_str else repr(e)
                return {"message": f"error {error_msg}", "success": False}

        return wrapper

    return decorator


@rcs_web_router.post("/find_tasks_detail")
@handle_rcs_exception()
async def find_tasks_detail_api(
    robotCode: str = Body("", description="机器人代码"),
    taskTyp: str = Body("", description="任务类型"),
    taskStatus: Any = Body("2", description="任务状态"),
    carrierId: str = Body("", description="载体ID"),
    podCode: str = Body("", description="Pod代码"),
    ctnrCode: str = Body("", description="容器代码"),
    tranTaskNum: str = Body("", description="任务号"),
    wbCode: str = Body("", description="工作站代码"),
    uname: str = Body("", description="用户名"),
    dstMapCode: str = Body("", description="目标地图代码"),
    groupNum: str = Body("", description="组号"),
    liftCode: str = Body("", description="电梯代码"),
    srcEqName: str = Body("", description="源设备名称"),
    desEqName: str = Body("", description="目标设备名称"),
    sdateTo: str = Body(None, description="开始时间"),
    edateTo: str = Body(None, description="结束时间"),
    limit: int = Body(20, description="每页数量"),
):
    if cfg.get("rcms.test_fake"):
        return {
            "total": 1,
            "code": 0,
            "data": [
                {
                    "carrierId": "P8000118A2MH021672027",
                    "carrierLoc": "MFAGV3AE",
                    "chgRobDate": "2026-01-21 01:19:10",
                    "customField": "null",
                    "dateChg": "2026-01-21 01:18:03",
                    "dateCr": "2026-01-21 01:18:03",
                    "desEqName": "MFBUF303B03",
                    "desMac": "MFBUF303B",
                    "desMacType": "BUFFER",
                    "desPort": "MFBUF303B03",
                    "dstMapCode": "AA",
                    "liftCode": "",
                    "mapCode": "AA",
                    "priority": 50,
                    "repalce": 50,
                    "robotCode": "3002",
                    "srcEqName": "MFPATH00",
                    "srcMac": "MFAGV3AE",
                    "srcMacType": "EQ",
                    "srcPort": "MFAGV3AE",
                    "taskStatus": "2",
                    "taskStatusStr": "正在执行",
                    "taskTyp": "偏贴下料(G#H#K#)",
                    "tranTaskItem": "MFAGV3002026012101180413442HS",
                    "tranTaskNum": "MFAGV3002026012101180413442HS",
                    "uname": "MCS",
                    "upDown": "DOWN",
                    "userCallCode": "110137AA030537",
                    "via": '["110137AA030537","128620AA038975"]',
                },
                {
                    "carrierId": "P8000118A2MH021672027",
                    "carrierLoc": "MFAGV3AE",
                    "chgRobDate": "2026-01-21 01:19:10",
                    "customField": "null",
                    "dateChg": "2026-01-21 01:18:03",
                    "dateCr": "2026-01-21 01:18:03",
                    "desEqName": "MFBUF303B03",
                    "desMac": "MFBUF303B",
                    "desMacType": "BUFFER",
                    "desPort": "MFBUF303B03",
                    "dstMapCode": "AA",
                    "liftCode": "",
                    "mapCode": "AA",
                    "priority": 50,
                    "repalce": 50,
                    "robotCode": "3002",
                    "srcEqName": "MFPATH00",
                    "srcMac": "MFAGV3AE",
                    "srcMacType": "EQ",
                    "srcPort": "MFAGV3AE",
                    "taskStatus": "2",
                    "taskStatusStr": "正在执行",
                    "taskTyp": "偏贴下料(G#H#K#)",
                    "tranTaskItem": "MFAGV3002026112101180413442HS",
                    "tranTaskNum": "MFAGV3002026112101180413442HS",
                    "uname": "MCS",
                    "upDown": "DOWN",
                    "userCallCode": "110137AA030537",
                    "via": '["110137AA030537","128620AA038975"]',
                },
            ],
            "success": True,
            "count": 1,
        }

    async with rcs_api:
        result = await rcs_api.find_tasks_detail(
            robotCode=robotCode,
            taskTyp=taskTyp,
            taskStatus=taskStatus,
            carrierId=carrierId,
            podCode=podCode,
            ctnrCode=ctnrCode,
            tranTaskNum=tranTaskNum,
            wbCode=wbCode,
            uname=uname,
            dstMapCode=dstMapCode,
            groupNum=groupNum,
            liftCode=liftCode,
            srcEqName=srcEqName,
            desEqName=desEqName,
            sdateTo=sdateTo,
            edateTo=edateTo,
            limit=limit,
        )
    return result


@rcs_web_router.post("/find_sub_tasks_detail")
@handle_rcs_exception()
async def find_sub_tasks_detail_api(
    trans_task_num: str = Body("", description="任务编号"),
    search_year: int = Body(2020, description="搜索年份"),
    show_his_data: str = Body("false", description="是否显示历史数据"),
):
    if cfg.get("rcms.test_fake"):
        return {
            "data": [
                {
                    "dateChg": "2026-01-21 01:20:22",
                    "dateCr": "2026-01-21 01:18:03",
                    "dstMapCode": "AA",
                    "endX": 110137.0,
                    "endY": 30537.0,
                    "groupFlag": 0,
                    "loopExec": "0",
                    "mainTaskNum": "MFAGV3002026012101180413442HS",
                    "mainTaskSeq": 1,
                    "mapCode": "MOD2L30",
                    "needConfirm": "0",
                    "needTrigger": "0",
                    "podTyp": "",
                    "priority": 50,
                    "robotCode": "3002_Check",
                    "subTaskNum": "19BDC69DC32VZ44_ECS",
                    "subTaskSeq": 1,
                    "subTaskTyp": "辊筒车移动",
                    "taskMsg": '&lt;?xml version="1.0" encoding="UTF-8"?&gt;\n &lt;Message ReqCode="19BDC69DC35VZ45"&gt;\n &lt;Type &gt;EXECUTE_REQ &lt;/Type &gt;\n &lt;MapCode &gt;AA &lt;/MapCode &gt;\n &lt;Id &gt;19BDC69DC32VZ44_ECS &lt;/Id &gt;\n &lt;CanceledId/&gt;\n &lt;RobotId &gt;-1 &lt;/RobotId &gt;\n &lt;Priority &gt;50 &lt;/Priority &gt;\n &lt;RobotType &gt;$21 &lt;/RobotType &gt;\n &lt;Task &gt;\n &lt;TaskType &gt;MOVE_ROBOT_LOAD &lt;/TaskType &gt;\n &lt;SubTaskNum &gt;1 &lt;/SubTaskNum &gt;\n &lt;SubTask &gt;&lt;SubTaskType &gt;MOVE_ROBOT_LOAD &lt;/SubTaskType &gt;&lt;Seq &gt;1 &lt;/Seq &gt;&lt;Target x="110137.0" y="30537.0" name="MFPATH00"/&gt;&lt;Load Index="101"&gt;2 &lt;/Load &gt;&lt;Direction &gt;1000 &lt;/Direction &gt;&lt;Offset &gt;1 &lt;/Offset &gt;&lt;Stay &gt;1 &lt;/Stay &gt;&lt;/SubTask &gt;&lt;/Task &gt;\n &lt;/Message &gt;',
                    "taskStatus": "9",
                    "taskStatusStr": "已结束",
                    "taskTypCode": "PTA_BUF_DOWN_1",
                    "thirdMethod": "toAgv",
                    "thirdOutBinMethod": "",
                    "thirdStartMethod": "",
                    "thirdTyp": "LIFT",
                    "thirdUrl": "/agvCallback",
                    "transTaskNum": "MFAGV3002026012101180413442HS",
                    "wbCode": "110137AA030537",
                    "wbCodeName": "110137AA030537",
                },
                {
                    "dateChg": "2026-01-21 01:20:25",
                    "dateCr": "2026-01-21 01:18:03",
                    "dstMapCode": "AA",
                    "endX": 110137.0,
                    "endY": 30537.0,
                    "groupFlag": 0,
                    "loopExec": "0",
                    "mainTaskNum": "MFAGV3002026012101180413442HS",
                    "mainTaskSeq": 1,
                    "mapCode": "MOD2L30",
                    "needConfirm": "0",
                    "needTrigger": "1",
                    "podTyp": "",
                    "priority": 50,
                    "robotCode": "3002_Check",
                    "startX": 110137.0,
                    "startY": 30537.0,
                    "subTaskNum": "19BDC69DC3AVZ46_ECS",
                    "subTaskSeq": 2,
                    "subTaskTyp": "辊筒旋转",
                    "taskMsg": '&lt;?xml version="1.0" encoding="UTF-8"?&gt;\n &lt;Message ReqCode="19BDC69DC3BVZ47"&gt;\n &lt;Type &gt;EXECUTE_REQ &lt;/Type &gt;\n &lt;MapCode &gt;AA &lt;/MapCode &gt;\n &lt;Id &gt;19BDC69DC3AVZ46_ECS &lt;/Id &gt;\n &lt;CanceledId/&gt;\n &lt;RobotId &gt;3002 &lt;/RobotId &gt;\n &lt;Priority &gt;50 &lt;/Priority &gt;\n &lt;RobotType &gt;$21 &lt;/RobotType &gt;\n &lt;Task &gt;\n &lt;TaskType &gt;ROBOT_ROLL &lt;/TaskType &gt;\n &lt;SubTaskNum &gt;1 &lt;/SubTaskNum &gt;\n &lt;SubTask &gt;&lt;SubTaskType &gt;ROBOT_ROLL &lt;/SubTaskType &gt;&lt;Seq &gt;1 &lt;/Seq &gt;&lt;Target x="110137.0" y="30537.0"/&gt;&lt;Roll Index="1" Operator="2" BoxNum="1" Offset="1"/&gt;&lt;Wait time="1"&gt;1 &lt;/Wait &gt;&lt;Stay &gt;0 &lt;/Stay &gt;&lt;/SubTask &gt;&lt;/Task &gt;\n &lt;/Message &gt;',
                    "taskStatus": "2",
                    "taskStatusStr": "正在执行",
                    "taskTypCode": "PTA_BUF_DOWN_1",
                    "thirdMethod": "release",
                    "thirdOutBinMethod": "",
                    "thirdStartMethod": "",
                    "thirdTyp": "LIFT",
                    "thirdUrl": "/agvCallback",
                    "transTaskNum": "MFAGV3002026012101180413442HS",
                    "triggerSource": "MFAGV3002026012101180413442HS",
                    "triggerTyp": "任务单号",
                    "wbCode": "110137AA030537",
                    "wbCodeName": "110137AA030537",
                },
                {
                    "dateChg": "2026-01-21 01:18:03",
                    "dateCr": "2026-01-21 01:18:03",
                    "dstMapCode": "AA",
                    "endX": 128620.0,
                    "endY": 38975.0,
                    "groupFlag": 0,
                    "loopExec": "0",
                    "mainTaskNum": "MFAGV3002026012101180413442HS",
                    "mainTaskSeq": 1,
                    "mapCode": "",
                    "needConfirm": "0",
                    "needTrigger": "0",
                    "podTyp": "",
                    "priority": 50,
                    "robotCode": "-1",
                    "subTaskNum": "19BDC69DC3BVZ48_ECS",
                    "subTaskSeq": 3,
                    "subTaskTyp": "辊筒车移动",
                    "taskMsg": '&lt;?xml version="1.0" encoding="UTF-8"?&gt;\n &lt;Message ReqCode="19BDC69DC3EVZ49"&gt;\n &lt;Type &gt;EXECUTE_REQ &lt;/Type &gt;\n &lt;MapCode &gt;AA &lt;/MapCode &gt;\n &lt;Id &gt;19BDC69DC3BVZ48_ECS &lt;/Id &gt;\n &lt;CanceledId/&gt;\n &lt;RobotId &gt;-1 &lt;/RobotId &gt;\n &lt;Priority &gt;50 &lt;/Priority &gt;\n &lt;RobotType &gt;$21 &lt;/RobotType &gt;\n &lt;Task &gt;\n &lt;TaskType &gt;MOVE_ROBOT_LOAD &lt;/TaskType &gt;\n &lt;SubTaskNum &gt;1 &lt;/SubTaskNum &gt;\n &lt;SubTask &gt;&lt;SubTaskType &gt;MOVE_ROBOT_LOAD &lt;/SubTaskType &gt;&lt;Seq &gt;1 &lt;/Seq &gt;&lt;Target x="128620.0" y="38975.0"/&gt;&lt;Load Index=""&gt;1 &lt;/Load &gt;&lt;Direction &gt;1000 &lt;/Direction &gt;&lt;Offset &gt;1 &lt;/Offset &gt;&lt;Stay &gt;1 &lt;/Stay &gt;&lt;/SubTask &gt;&lt;/Task &gt;\n &lt;/Message &gt;',
                    "taskStatus": "1",
                    "taskStatusStr": "已创建",
                    "taskTypCode": "PTA_BUF_DOWN_1",
                    "thirdMethod": "fromAgv",
                    "thirdOutBinMethod": "",
                    "thirdStartMethod": "",
                    "thirdTyp": "LIFT",
                    "thirdUrl": "/agvCallback",
                    "transTaskNum": "MFAGV3002026012101180413442HS",
                    "wbCode": "110137AA030537",
                    "wbCodeName": "110137AA030537",
                },
                {
                    "dateChg": "2026-01-21 01:18:03",
                    "dateCr": "2026-01-21 01:18:03",
                    "dstMapCode": "AA",
                    "groupFlag": 0,
                    "loopExec": "0",
                    "mainTaskNum": "MFAGV3002026012101180413442HS",
                    "mainTaskSeq": 1,
                    "mapCode": "MOD2L30",
                    "needConfirm": "0",
                    "needTrigger": "1",
                    "podTyp": "",
                    "priority": 50,
                    "robotCode": "-1",
                    "subTaskNum": "19BDC69DC45VZ40_ECS",
                    "subTaskSeq": 4,
                    "subTaskTyp": "辊筒旋转",
                    "taskMsg": '&lt;?xml version="1.0" encoding="UTF-8"?&gt;\n &lt;Message ReqCode="19BDC69DC48VZ4A"&gt;\n &lt;Type &gt;EXECUTE_REQ &lt;/Type &gt;\n &lt;MapCode &gt;AA &lt;/MapCode &gt;\n &lt;Id &gt;19BDC69DC45VZ40_ECS &lt;/Id &gt;\n &lt;CanceledId/&gt;\n &lt;RobotId &gt;-1 &lt;/RobotId &gt;\n &lt;Priority &gt;50 &lt;/Priority &gt;\n &lt;RobotType &gt;$21 &lt;/RobotType &gt;\n &lt;Task &gt;\n &lt;TaskType &gt;ROBOT_ROLL &lt;/TaskType &gt;\n &lt;SubTaskNum &gt;1 &lt;/SubTaskNum &gt;\n &lt;SubTask &gt;&lt;SubTaskType &gt;ROBOT_ROLL &lt;/SubTaskType &gt;&lt;Seq &gt;1 &lt;/Seq &gt;&lt;Target x="" y=""/&gt;&lt;Roll Index="" Operator="1" BoxNum="1" Station="1" Offset="1"/&gt;&lt;Wait time="-1"&gt;1 &lt;/Wait &gt;&lt;Stay &gt;0 &lt;/Stay &gt;&lt;/SubTask &gt;&lt;/Task &gt;\n &lt;/Message &gt;',
                    "taskStatus": "1",
                    "taskStatusStr": "已创建",
                    "taskTypCode": "PTA_BUF_DOWN_1",
                    "thirdMethod": "release",
                    "thirdOutBinMethod": "",
                    "thirdStartMethod": "",
                    "thirdTyp": "LIFT",
                    "thirdUrl": "/agvCallback",
                    "transTaskNum": "MFAGV3002026012101180413442HS",
                    "triggerTyp": "任务单号",
                    "wbCode": "110137AA030537",
                    "wbCodeName": "110137AA030537",
                },
            ],
            "success": True,
        }

    async with rcs_api:
        result = await rcs_api.find_sub_tasks_detail(
            trans_task_num=trans_task_num,
            search_year=search_year,
            show_his_data=show_his_data,
        )
    return result


@rcs_web_router.post("/stopagv")
@handle_rcs_exception()
async def stopagv(
    agvcode=Body("", description="agv编号"),
    stop=Body(False, description="true=暂停，false=继续"),
    map_code: str = Body("", description="地图代码，留空用 rcms.map_code"),
):
    async with rcs_api:
        result = await rcs_api.stopResumeOffline(
            agvCodes=agvcode,
            flag="stop" if stop else "resume",
            map_code=map_code,
        )
    return result


@rcs_web_router.post("/lift_amr")
@handle_rcs_exception()
async def lift_amr_api(
    amr_code: str = Body("", description="AMR 编号"),
    action: str = Body("lift", description="lift=举起，lower=放下"),
    map_code: str = Body("", description="地图代码，留空用 rcms.map_code"),
):
    """举起/放下 AMR（RCS 4.x DIRECT_CONTROL_AMR_REQ）。

    前端必须在用户二次确认后调用；服务端不主动下发控制指令。
    仅 LMR 潜伏机器人支持举升/下降，其他机型直接拒绝。
    """
    category = _robot_category(amr_code)
    if category and category != "LMR":
        return {
            "success": False,
            "code": -1,
            "message": f"仅 LMR 潜伏机器人支持举起/放下（当前机型类别：{category}）",
            "data": None,
        }
    async with rcs_api:
        result = await rcs_api.lift_amr(
            amr_code=amr_code,
            action=action,
            map_code=map_code,
        )
    return result


@rcs_web_router.get("/robot_detail")
@handle_rcs_exception()
async def robot_detail_api(amr_code: str = ""):
    """AMR 静态信息 + 实时信息（只读），用于前端 AMR 信息弹窗。"""
    if not amr_code.strip():
        return {
            "success": False,
            "code": -1,
            "message": "未指定机器人",
            "data": {"amr": {}, "live": {}},
        }
    async with rcs_api:
        return await rcs_api.get_robot_detail(amr_code.strip())


@rcs_web_router.post("/get_agv_status")
@handle_rcs_exception()
async def get_agv_status_api(
    client_code: str = "",
    robot_count: str = "-1",
    robots: str = "",
    map_short_name: str = "",
):
    async with rcs_api:
        result = await rcs_api.get_agv_status(
            client_code=client_code,
            robot_count=robot_count,
            robots=robots,
            map_short_name=map_short_name,
        )
    return result


@rcs_web_router.post("/login")
@handle_rcs_exception()
async def login_api(
    username: str = Body(..., embed=False),
    password: str = Body(..., embed=False),
    pwd_safe_level: str = Body("3", embed=False),
):
    async with rcs_api:
        result = await rcs_api.login(
            username=username, password=password, pwd_safe_level=pwd_safe_level
        )
    return result


@rcs_web_router.get("/login2")
@handle_rcs_exception()
async def login_api2():
    async with rcs_api:
        result = await rcs_api.login(
            username=cfg.get("rcms.username"),
            password=cfg.get("rcms.password"),
            pwd_safe_level="3",
        )
    return result


@rcs_web_router.get("/task_cancel_options")
@handle_rcs_exception()
async def task_cancel_options_api():
    """RCS 4.x 任务取消可选项：取消类型、返回流程、取消原因。"""
    async with rcs_api:
        result = await rcs_api.get_task_cancel_options()
    return result


@rcs_web_router.post("/task_cancel_precheck")
@handle_rcs_exception()
async def task_cancel_precheck_api(
    task_chain_codes: list[str] = Body(
        [], embed=True, description="任务链编号列表"
    ),
):
    """取消前检查：关联任务、是否涉及 CMR。"""
    async with rcs_api:
        result = await rcs_api.precheck_task_cancel(task_chain_codes)
    return result


@rcs_web_router.post("/cancel_task_chain")
@handle_rcs_exception()
async def cancel_task_chain_api(
    task_chain_code: str = Body("", description="任务链编号"),
    cancel_type: str = Body(
        "CANCEL", description="CANCEL=软取消(回区域)，DROP=强制取消"
    ),
    area_code: str = Body("", description="软取消的回区域"),
    return_task_type: str = Body("", description="软取消的返回任务流程"),
    reason: str = Body("", description="强制取消原因"),
    auto_handle_msg: int = Body(0, description="自动处理消息：1 是 / 0 否"),
    cancel_relation_task: int = Body(0, description="同时取消关联任务：1 是 / 0 否"),
):
    """取消 RCS 4.x 任务链（软取消 / 强制取消）。

    前端必须在用户二次确认后调用；RCS 返回的失败任务会逐条返回。
    """
    async with rcs_api:
        result = await rcs_api.cancel_task_chain(
            task_chain_code=task_chain_code,
            cancel_type=cancel_type,
            area_code=area_code,
            return_task_type=return_task_type,
            reason=reason,
            auto_handle_msg=auto_handle_msg,
            cancel_relation_task=cancel_relation_task,
        )
    return result


@rcs_web_router.post("/freeagv")
@handle_rcs_exception()
async def freeagv_action(
    agvcode: str = Body("", embed=True, description="agv编号"),
    map_code: str = Body("", embed=True, description="地图代码，留空用 rcms.map_code"),
):
    """释放 AMR（RCS 4.x amrMeddle/freeAmr）。

    对应 Portal amrControl 页面的「释放AGV」，前端必须先经过二次确认。
    """
    code = str(agvcode or "").strip()
    if not re.fullmatch(r"^(?:[1-9]\d{0,7}|-1)$", code):
        return {"success": False, "message": "AMR 编号必须是 1-8 位数字（或 -1）"}
    map_value = str(map_code or cfg.get("rcms.map_code") or "").strip()
    if not re.fullmatch(r"[A-Za-z]{1,2}", map_value):
        return {"success": False, "message": "地图代码必须是 1-2 位字母"}
    async with rcs_api:
        result = await rcs_api.freeagv(agvcode=code, map_code=map_value)
    return result


@rcs_web_router.post("/switch_map")
@handle_rcs_exception()
async def switch_map_action(
    amr_code: str = Body("", embed=True, description="AMR 编号"),
    map_code: str = Body("", embed=True, description="当前地图代码"),
    new_map_code: str = Body("", embed=True, description="目标地图代码"),
):
    """切换 AMR 地图（RCS 4.x amr/switchElcMap）。

    对应 RCS AMR 管理页的「切换地图」，前端必须先经过二次确认。
    """
    code = str(amr_code or "").strip()
    if not re.fullmatch(r"^(?:[1-9]\d{0,7}|-1)$", code):
        return {"success": False, "message": "AMR 编号必须是 1-8 位数字（或 -1）"}
    old_map = str(map_code or cfg.get("rcms.map_code") or "").strip()
    if not re.fullmatch(r"[A-Za-z]{1,2}", old_map):
        return {"success": False, "message": "当前地图代码必须是 1-2 位字母"}
    new_map = str(new_map_code or "").strip()
    if not re.fullmatch(r"[A-Za-z]{1,2}", new_map):
        return {"success": False, "message": "目标地图代码必须是 1-2 位字母"}
    if new_map.upper() == old_map.upper():
        return {"success": False, "message": f"机器人已在地图 {new_map} 上"}
    async with rcs_api:
        result = await rcs_api.switch_amr_map(
            amr_code=code,
            map_code=old_map,
            new_map_code=new_map,
        )
    if isinstance(result, dict) and result.get("success"):
        try:
            await asyncio.to_thread(_refresh_switched_status, code, new_map)
        except Exception as exc:
            logger.warning("切换地图后刷新 AMR %s 状态失败: %s", code, exc)
    return result


@rcs_web_router.post("/move_robot")
@handle_rcs_exception()
async def move_robot_api(
    amr_code: str = Body(..., embed=True, description="机器人代码"),
    map_code: str = Body("", embed=True, description="地图代码，留空用 rcms.map_code"),
    x: float = Body(..., embed=True, description="目标 X（米）"),
    y: float = Body(..., embed=True, description="目标 Y（米）"),
    amr_category: str = Body("LMR", embed=True, description="机器人类型"),
):
    """向 RCS 4.x 下发 MOVE_AMR 移动任务（参考 HAR 的 amrControlBS 报文）。"""
    if not amr_code:
        return {"success": False, "message": "机器人代码不能为空"}
    map_code = (map_code or str(cfg.get("rcms.map_code") or "")).strip()
    if not map_code:
        return {"success": False, "message": "地图代码不能为空"}
    x_mm = int(round(float(x) * 1000))
    y_mm = int(round(float(y) * 1000))
    # 使用调用方生成的 taskUid；以 _CLS 结尾标识为监控客户端任务，
    # 与 MonitorClient 一致，RCS 会在 TASK_RSP 中原样返回，取消时复用
    task_uid = f"{uuid.uuid4().hex.upper()}{CLIENT_TASK_SUFFIX}"
    async with rcs_api:
        result = await rcs_api.move_amr(
            amr_code=amr_code,
            map_code=map_code,
            x_mm=x_mm,
            y_mm=y_mm,
            amr_category=amr_category or "LMR",
            task_uid=task_uid,
        )
    inner = _parse_control_data(result)
    inner_code = str(inner.get("code", "")).strip()
    if inner_code and inner_code != "0":
        return {
            "success": False,
            "message": "移动任务下发失败："
            + (str(inner.get("message") or "") or f"code={inner_code}"),
            "data": result,
            "mapCode": map_code,
            "taskUid": task_uid,
            "x_mm": x_mm,
            "y_mm": y_mm,
        }
    # RCS 可能重写或补全 taskUid（如 _CLS 后缀），以返回值为准
    effective_uid = extract_control_task_uid(inner) or task_uid
    _remember_move_task(amr_code, effective_uid, map_code, x_mm, y_mm)
    return {
        "success": True,
        "message": f"已向 {amr_code} 下发移动任务",
        "data": result,
        "mapCode": map_code,
        "taskUid": effective_uid,
        "x_mm": x_mm,
        "y_mm": y_mm,
    }


@rcs_web_router.get("/move_task")
@handle_rcs_exception()
async def get_move_task_api(amr_code: str = ""):
    """查询本系统最近为某台机器人下发的移动任务（只读）。"""
    task = _load_move_task(amr_code.strip())
    return {"success": bool(task), "data": task}


async def _do_cancel_robot_task(
    amr_code: str, task_uid: str = "", map_code: str = ""
) -> dict:
    """取消机器人当前 RCS 任务（MonitorClient CANCEL_TASK_REQ 方案）。

    未传 task_uid 时依次取实时状态里的 task_uuid、任务推送的 TaskId，
    最后回退到本系统记录的最近移动任务。
    """
    code = str(amr_code or "").strip()
    if not code:
        return {"success": False, "code": -1, "message": "未指定机器人", "data": None}
    local_task = _load_move_task(code) or {}
    live_task = {} if str(task_uid or "").strip() else await asyncio.to_thread(
        _read_live_robot_task, code
    )
    uid = (
        str(task_uid or "").strip()
        or str(live_task.get("taskUid") or "")
        or str(local_task.get("taskUid") or "")
    )
    if not uid:
        return {
            "success": False,
            "code": -1,
            "message": "没有找到可取消的任务（当前车辆没有执行中的 RCS 任务）",
            "data": None,
        }
    local_uid = str(local_task.get("taskUid") or "").strip()
    if not (_is_client_task_uid(uid) or (local_uid and uid == local_uid)):
        return {
            "success": False,
            "code": -1,
            "platformTask": True,
            "message": "该任务是平台任务（任务号不以 _CLS 结尾），不能在监控客户端取消，请在平台任务列表中处理",
            "data": {"taskUid": uid, "platformTask": True},
        }
    resolved_map = (
        str(map_code or "").strip()
        or str(live_task.get("mapCode") or "")
        or str(local_task.get("mapCode") or "")
        or str(cfg.get("rcms.map_code") or "")
    )
    async with rcs_api:
        result = await rcs_api.cancel_move_task(
            amr_code=code,
            task_uid=uid,
            map_code=resolved_map,
        )
    if result.get("success") or result.get("taskGone"):
        # 机器人的 RCS 当前任务已取消/已失效，本系统最近下发的记录随之清理
        _clear_move_task(code)
    result.setdefault("taskUid", uid)
    result.setdefault("mapCode", resolved_map)
    if live_task.get("source"):
        result.setdefault("source", live_task["source"])
    return result


@rcs_web_router.post("/cancel_move_robot")
@handle_rcs_exception()
async def cancel_move_robot_api(
    amr_code: str = Body("", embed=True, description="机器人代码"),
    task_uid: str = Body("", embed=True, description="下发时返回的 taskUid"),
    map_code: str = Body("", embed=True, description="地图代码"),
):
    """取消本系统下发的移动任务（CANCEL_TASK_REQ）。

    前端必须在用户二次确认后调用；未传 task_uid 时依次使用实时状态里的
    当前任务号与后端记录的最近移动任务。RCS 返回“任务不存在”等已结束
    提示时，同样清除本地记录并返回 taskGone。
    """
    return await _do_cancel_robot_task(amr_code, task_uid, map_code)


@rcs_web_router.post("/cancel_robot_task")
@handle_rcs_exception()
async def cancel_robot_task_api(
    amr_code: str = Body("", embed=True, description="机器人代码"),
    task_uid: str = Body("", embed=True, description="当前 RCS 任务号（可选）"),
    map_code: str = Body("", embed=True, description="地图代码"),
):
    """取消机器人当前的 RCS 任务（MonitorClient 同款 CANCEL_TASK_REQ）。

    仅允许取消监控客户端任务（任务号以 _CLS 结尾，或与本系统记录的移动
    任务一致）；平台任务禁止走该通道，需在平台任务列表取消。
    """
    return await _do_cancel_robot_task(amr_code, task_uid, map_code)


@rcs_web_router.post("/getPort")
@handle_rcs_exception()
async def Port(
    start: int = Body(1, embed=True),
    limit: int = Body(20, embed=True),
    port: str = Body("", embed=True),
    mapDataCode: str = Body("", embed=True),
    cmsIndex: str = Body("", embed=True),
    carrierId: str = Body("", embed=True),
    carrierLoc: str = Body("", embed=True),
    type: str = Body("-1", embed=True),
    upDown: str = Body("-1", embed=True),
    buforeq: str = Body("machinePort", embed=True),
):
    async with rcs_api:
        result = await rcs_api.getPort(
            start,
            limit,
            port,
            mapDataCode,
            cmsIndex,
            carrierId,
            carrierLoc,
            type,
            upDown,
            buforeq,
        )
    return result


@rcs_web_router.get("/get_device_type_options")
@handle_rcs_exception()
async def get_device_type_options():
    """
    获取设备类型选项 CMS索引映射表缓存
    """
    return rcs_api.get_device_type_options()

@rcs_web_router.post("/wcs_task_state")
@handle_rcs_exception()
async def wcs_task_state_api(
    start: int = Body(1, description="起始页"),
    limit: int = Body(100, description="每页数量"),
    deviceType: str = Body("lift", description="设备类型"),
    deviceIndex: str = Body("", description="设备索引"),
):
    async with rcs_api:
        result = await rcs_api.wcsTaskState(
            start=start,
            limit=limit,
            deviceType=deviceType,
            deviceIndex=deviceIndex,
        )
    return result


@rcs_web_router.post("/wcs_get_other_devices")
@handle_rcs_exception()
async def wcs_get_other_devices_api():
    """查询WCS OtherDevices"""
    async with rcs_api:
        result = await rcs_api.wcsgetOtherDevices()
    return result


_TASK_SLOT_CATEGORIES = {"SITE", "BIN"}
_TASK_CARRIER_CATEGORIES = {"POD", "PALLET", "BOX", "MAT"}
_TASK_INVOKES = {"BIND", "UNBIND", "UNION_BIND", "UNION_UNBIND"}


def _normalize_site_code(code: str) -> str:
    """RCS 4.x 站点地码坐标补足 7 位（382390BB369894 → 0382390BB0369894）。"""
    text = str(code or "").strip()
    match = re.fullmatch(r"(-?\d+)([A-Za-z]+)(-?\d+)", text)
    if not match:
        return text

    def pad(part: str) -> str:
        sign = "-" if part.startswith("-") else ""
        digits = part[1:] if sign else part
        return sign + digits.zfill(7)

    return pad(match.group(1)) + match.group(2) + pad(match.group(3))
_TASK_ROUTE_TYPES = {
    "SITE",
    "STORAGE",
    "BIN",
    "ZONE",
    "CARRIER",
    "CARRIER_TYPE",
    "BIN_TYPE",
    "MULTI_BIN_GROUP",
    "MAT_LABEL",
    "STACK",
    "STACK_LABEL",
    "EQPT",
    "PTL_WALL",
    "PILE_COUNT",
    "CHANNEL",
    "MIX_CONDITION",
}


_FOCUS_PROCESS_TTL = 86400
_focus_process_cache: dict[str, Any] = {"time": 0.0, "data": None}


@rcs_web_router.get("/task_processes")
@handle_rcs_exception()
async def task_processes_api(refresh: bool = False):
    """项目关注流程：生成任务的任务类型下拉（key 英文，name 中文）。

    流程定义很少变，默认缓存 1 天；refresh=true 强制回源。
    """
    cached = _focus_process_cache["data"]
    if (
        not refresh
        and cached is not None
        and time.time() - _focus_process_cache["time"] < _FOCUS_PROCESS_TTL
    ):
        return cached
    async with rcs_api:
        result = await rcs_api.get_focus_processes()
    if isinstance(result, dict) and result.get("success") and result.get("data") is not None:
        _focus_process_cache["time"] = time.time()
        _focus_process_cache["data"] = result
    return result


@rcs_web_router.post("/bind_storage_carrier")
@handle_rcs_exception()
async def bind_storage_carrier_api(
    slot_category: str = Body("", embed=True, description="存储对象种类：SITE / BIN"),
    slot_code: str = Body("", embed=True, description="存储对象编号：站点地码 / 仓位编号"),
    carrier_category: str = Body(
        "", embed=True, description="搬运对象种类：POD / PALLET / BOX / MAT"
    ),
    invoke: str = Body(
        "",
        embed=True,
        description="绑定类型：BIND / UNBIND / UNION_BIND / UNION_UNBIND",
    ),
    carrier_code: str = Body("", embed=True, description="搬运对象编号"),
    carrier_type: str = Body("", embed=True, description="搬运对象类型（可选）"),
    carrier_dir: int | None = Body(None, embed=True, description="搬运对象角度（可选）"),
    col_count: int | None = Body(None, embed=True, description="列数（可选）"),
    stack_label: str = Body("", embed=True, description="巷道特征值（可选）"),
    check_carrier_task: str = Body("", embed=True, description="校验载具任务：1/0"),
    temporary: str = Body("", embed=True, description="临时绑定：1/0"),
):
    """存储对象与搬运对象绑定/解绑（RCS schedule/bind）。

    前端必须在用户二次确认后调用；对应 Portal taskDispatch 页面的
    「存储对象与搬运对象绑定解绑」。
    """
    slot_category = str(slot_category or "").strip().upper()
    carrier_category = str(carrier_category or "").strip().upper()
    invoke = str(invoke or "").strip().upper()
    slot_code = str(slot_code or "").strip()
    carrier_code = str(carrier_code or "").strip()

    if slot_category not in _TASK_SLOT_CATEGORIES:
        return {"success": False, "message": "存储对象种类只能是 SITE 或 BIN"}
    if carrier_category not in _TASK_CARRIER_CATEGORIES:
        return {
            "success": False,
            "message": "搬运对象种类只能是 POD / PALLET / BOX / MAT",
        }
    if invoke not in _TASK_INVOKES:
        return {"success": False, "message": "绑定类型不合法"}
    if not slot_code:
        return {"success": False, "message": "请填写存储对象编号"}
    if slot_category == "SITE":
        slot_code = _normalize_site_code(slot_code)
    if invoke in ("BIND", "UNION_BIND") and not carrier_code:
        return {"success": False, "message": "绑定操作请填写搬运对象编号"}
    # RCS 约定载具编号 -1 表示解绑；解绑时留空按 -1 提交
    if not carrier_code and invoke in ("UNBIND", "UNION_UNBIND"):
        carrier_code = "-1"

    payload = {
        "slotCategory": slot_category,
        "slotCode": slot_code,
        "carrierCategory": carrier_category,
        "carrierCode": carrier_code or None,
        "carrierType": str(carrier_type or "").strip(),
        "carrierDir": carrier_dir,
        "colCount": col_count,
        "stackLabel": str(stack_label or "").strip(),
        "checkCarrierTask": str(check_carrier_task or "").strip(),
        "temporary": str(temporary or "").strip(),
        "invoke": invoke,
    }
    async with rcs_api:
        return await rcs_api.bind_storage_carrier(payload)


@rcs_web_router.post("/generate_task")
@handle_rcs_exception()
async def generate_task_api(
    task_type: str = Body("", embed=True, description="任务类型（流程 key，英文）"),
    target_routes: list[dict] = Body([], embed=True, description="目标路线"),
    robot_code: list[str] = Body([], embed=True, description="指定 AMR（可留空）"),
    init_priority: int | None = Body(None, embed=True, description="初始优先级"),
    interrupt: int = Body(0, embed=True, description="能否打断：1 是 / 0 否"),
    lift_code: str = Body("", embed=True, description="电梯编号"),
    group_code: str = Body("", embed=True, description="任务组编号"),
    robot_type: str = Body(
        "",
        embed=True,
        description="AMR 枚举类型：ROBOTS（指定单台 AMR，默认）/ GROUPS（AMR 组）",
    ),
    deadline: str = Body("", embed=True, description="任务截止时间"),
    extra: dict = Body({}, embed=True, description="任务扩展参数"),
):
    """生成任务（RCS schedule/submit）。

    任务类型取「项目关注」流程的英文 key；目标路线中的站点编号使用地码。
    前端必须在用户二次确认后调用。
    """
    task_type = str(task_type or "").strip()
    if not task_type:
        return {"success": False, "message": "请选择任务类型"}
    if not target_routes:
        return {"success": False, "message": "请至少填写一个目标路线"}

    routes = []
    for item in target_routes:
        if not isinstance(item, dict):
            continue
        route_type = str(item.get("type") or "").strip().upper()
        code = str(item.get("code") or "").strip()
        if not route_type or not code:
            return {"success": False, "message": "目标路线的类型和编号不能为空"}
        if route_type not in _TASK_ROUTE_TYPES:
            return {
                "success": False,
                "message": f"不支持的目标路线类型：{route_type}",
            }
        route_extra = item.get("extra")
        if route_type == "SITE":
            code = _normalize_site_code(code)
        routes.append(
            {
                "type": route_type,
                "code": code,
                "name": code,
                "seq": 0,
                "autoStart": 1,
                "extra": route_extra if isinstance(route_extra, dict) else {},
            }
        )
    if not routes:
        return {"success": False, "message": "目标路线格式不正确"}

    payload = {
        "taskType": task_type,
        "targetRoute": routes,
        "extra": extra if isinstance(extra, dict) else {},
        "interrupt": 1 if int(interrupt or 0) else 0,
        "liftCode": str(lift_code or "").strip(),
        "groupCode": str(group_code or "").strip(),
        "robotType": str(robot_type or "").strip().upper(),
    }
    codes = [str(code).strip() for code in robot_code if str(code).strip()]
    if len(codes) > 4:
        return {"success": False, "message": "指定 AMR 最多 4 个"}
    if codes:
        payload["robotCode"] = codes
        # RCS 要求 robotCode 与 robotType 配套，指定单台 AMR 时固定为 ROBOTS
        if not payload["robotType"]:
            payload["robotType"] = "ROBOTS"
    if init_priority is not None:
        payload["initPriority"] = int(init_priority)
    if str(deadline or "").strip():
        payload["deadline"] = str(deadline).strip()

    async with rcs_api:
        return await rcs_api.generate_task(payload)


@handle_rcs_exception()
def refresh_rcs_api():
    """
    刷新RCS Web API客户端
    """
    global rcs_api
    rcs_api = RcsWebApi()
    return {"message": "success", "base_url": rcs_api.base_url}
