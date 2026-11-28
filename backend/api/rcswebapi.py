import json
import time
import uuid
from datetime import datetime
from functools import wraps
from typing import Any

import orjson
from fastapi import APIRouter, Body

from backend.api.redis_client import get_all_robot_status
from util.core.config import cfg, r
from util.net.rcs_web_api import RcsWebApi

rcs_web_router = APIRouter(
    prefix="/rcs_web",
    tags=["rcs_web"],
)

# 创建RcsWebApi实例
rcs_api = RcsWebApi()


def _rdstag():
    """实时状态在 Redis 中使用的实例标签（与 WebSocket 广播保持一致）。"""
    host = str(cfg.get_with_reload("rcms.host") or "").strip()
    if "://" in host:
        host = host.split("://", 1)[1]
    return host.replace(":", "-").rstrip("/")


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


@rcs_web_router.post("/check_is_rolling")
@handle_rcs_exception()
async def check_is_rolling_api(
    trans_task_nums: str = Body(
        "", embed=True, description="传输任务编号，多个任务号用逗号分隔"
    ),
):
    async with rcs_api:
        result = await rcs_api.check_is_rolling(trans_task_nums=trans_task_nums)
    return result


@rcs_web_router.post("/check_starting_trans_tasks")
@handle_rcs_exception()
async def check_starting_trans_tasks_api(
    trans_task_nums: str = Body(
        "", embed=True, description="传输任务编号，多个任务号用逗号分隔"
    ),
):
    async with rcs_api:
        result = await rcs_api.check_starting_trans_tasks(
            trans_task_nums=trans_task_nums
        )
    return result


@rcs_web_router.post("/check_soft_cancel")
@handle_rcs_exception()
async def check_soft_cancel_api(
    trans_task_nums: str = Body(
        "", embed=True, description="传输任务编号，多个任务号用逗号分隔"
    ),
):
    async with rcs_api:
        result = await rcs_api.check_soft_cancel(trans_task_nums=trans_task_nums)
    return result


@rcs_web_router.post("/cancel_trans_tasks")
@handle_rcs_exception()
async def cancel_trans_tasks_api(
    trans_task_nums: str = Body(
        "", embed=True, description="传输任务编号，多个任务号用逗号分隔"
    ),
    cancel_type: str = Body("0", embed=True, description="取消类型"),
    toStationTaskCodes: str = Body("2", embed=True, description="回区域"),
):
    async with rcs_api:
        result = await rcs_api.cancel_trans_tasks(
            trans_task_nums=trans_task_nums,
            cancel_type=cancel_type,
            toStationTaskCodes=toStationTaskCodes,
        )
    return result


@rcs_web_router.post("/forceCancelTask")
@handle_rcs_exception()
async def fCancelTask(
    taskCode: str = Body("", embed=True, description="任务编号"),
):
    async with rcs_api:
        result = await rcs_api.forceCancelTask(trans_task_nums=taskCode)
    return result


@rcs_web_router.post("/resumeAction")
@handle_rcs_exception()
async def resume_action(
    agvid: str = Body("", embed=True, description="agv编号"),
):
    async with rcs_api:
        result = await rcs_api.resumeAction(agvcode=agvid)
    return result


@rcs_web_router.post("/freeagv")
@handle_rcs_exception()
async def freeagv_action(
    agvcode: str = Body("", embed=True, description="agv编号"),
):
    async with rcs_api:
        result = await rcs_api.freeagv(agvcode=agvcode)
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
    # 使用调用方生成的 taskUid，RCS 会在 TASK_RSP 中原样返回，取消时复用
    task_uid = uuid.uuid4().hex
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
    _remember_move_task(amr_code, task_uid, map_code, x_mm, y_mm)
    return {
        "success": True,
        "message": f"已向 {amr_code} 下发移动任务",
        "data": result,
        "mapCode": map_code,
        "taskUid": task_uid,
        "x_mm": x_mm,
        "y_mm": y_mm,
    }


@rcs_web_router.get("/move_task")
@handle_rcs_exception()
async def get_move_task_api(amr_code: str = ""):
    """查询本系统最近为某台机器人下发的移动任务（只读）。"""
    task = _load_move_task(amr_code.strip())
    return {"success": bool(task), "data": task}


@rcs_web_router.post("/cancel_move_robot")
@handle_rcs_exception()
async def cancel_move_robot_api(
    amr_code: str = Body("", embed=True, description="机器人代码"),
    task_uid: str = Body("", embed=True, description="下发时返回的 taskUid"),
    map_code: str = Body("", embed=True, description="地图代码"),
):
    """取消本系统下发的移动任务（CANCEL_TASK_REQ）。

    前端必须在用户二次确认后调用；未传 task_uid 时使用后端记录的最近任务。
    RCS 返回“任务不存在”等已结束提示时，同样清除本地记录并返回 taskGone。
    """
    code = str(amr_code or "").strip()
    if not code:
        return {"success": False, "code": -1, "message": "未指定机器人", "data": None}
    task = _load_move_task(code)
    uid = str(task_uid or "").strip() or str((task or {}).get("taskUid") or "")
    if not uid:
        return {
            "success": False,
            "code": -1,
            "message": "没有找到可取消的移动任务",
            "data": None,
        }
    default_map = (
        str(map_code or "").strip()
        or str((task or {}).get("mapCode") or "")
        or str(cfg.get("rcms.map_code") or "")
    )
    async with rcs_api:
        result = await rcs_api.cancel_move_task(
            amr_code=code,
            task_uid=uid,
            map_code=default_map,
        )
    # RCS 报告任务已不存在（已完成/已取消）时也要移除本地记录，
    # 否则页面会一直显示“当前移动任务/可取消”。
    if result.get("success") or result.get("taskGone"):
        _clear_move_task(code, uid)
    result.setdefault("taskUid", uid)
    return result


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


@handle_rcs_exception()
def refresh_rcs_api():
    """
    刷新RCS Web API客户端
    """
    global rcs_api
    rcs_api = RcsWebApi()
    return {"message": "success", "base_url": rcs_api.base_url}
