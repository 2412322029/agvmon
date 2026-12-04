import asyncio
import functools
import json
import logging
import os
import pathlib
import re
from datetime import datetime

import httpx

from util.core.config import cfg
from util.core.paths import DATA_DIR
from util.net.rcs4_api import Rcs4Api

logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger()
cache_path = pathlib.Path(os.path.join(DATA_DIR, "cache"))
if not cache_path.exists():
    cache_path.mkdir()


def _map_task_status_filter(status) -> str:
    """任务状态直接使用 RCS 4.x taskStatus 代码。"""
    if status is None:
        return ""
    return str(status).strip()


# RCS 在任务已结束/不存在时返回的提示；此时本地记录的移动任务已失效
_TASK_GONE_HINTS = (
    "任务不存在",
    "任务已不存在",
    "不存在该任务",
    "任务已结束",
    "任务已完成",
    "任务已取消",
    "task not exist",
    "task does not exist",
    "task not found",
)


def _is_task_gone_message(message) -> bool:
    text = str(message or "").lower()
    return any(hint in text for hint in _TASK_GONE_HINTS)


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _in_date_range(value, start, end) -> bool:
    dt = _parse_dt(value)
    if dt is None:
        return True
    start_dt = _parse_dt(start) if start else None
    end_dt = _parse_dt(end) if end else None
    if start_dt and dt < start_dt:
        return False
    if end_dt and dt > end_dt:
        return False
    return True


# RCS 任务参数里会携带内部 authorization / token，展示全部字段前必须打码
_SECRET_KEY_RE = re.compile(
    r"^(authorization|token|accessToken|refreshToken|password|longPwd|secret|apiKey|api_key)$",
    re.IGNORECASE,
)
_SECRET_TEXT_RE = re.compile(
    r'("?(?:authorization|token|accessToken|refreshToken|password|longPwd|secret|apiKey|api_key)"?\s*:\s*")[^"]*(")',
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+")


def _redact_secrets(value):
    if isinstance(value, dict):
        return {
            key: "***" if _SECRET_KEY_RE.match(str(key)) else _redact_secrets(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_secrets(item) for item in value]
    if isinstance(value, str):
        return _BEARER_RE.sub("Bearer ***", _SECRET_TEXT_RE.sub(r"\1***\2", value))
    return value


class RcsWebApi:
    """RCS 4.x 客户端（任务/AGV 查询 + 已确认的控制动作）。

    已接入的控制：MOVE_AMR 移动、暂停/继续、举起/放下、取消客户端任务、
    任务链软取消/强制取消。查询结果直接返回 RCS 4.x 原始字段。
    """

    def __init__(self, base_url=None, username=None, password=None):
        self.host = (
            cfg.get_with_reload("rcms.host")
            or cfg.get_with_reload("rcms.rcms_rest_api")
            or ""
        )
        self.base_url = base_url or self.host + "/rcms/web"
        self.username = username or cfg.get_with_reload("rcms.username")
        self.password = password or cfg.get_with_reload("rcms.password")
        self.client = None
        self.cookies = None
        # RCS 4.x 查询客户端（Portal 统一登录）
        self.api4 = Rcs4Api(
            host=self.host, username=self.username, password=self.password
        )
        host_part = str(cfg.get("rcms.host") or self.host).split("://", 1)[-1]
        self.current_cache_path = cache_path / host_part.replace(".", "_").replace(
            ":", "-"
        )

    async def __aenter__(self):
        self._init_client()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.client:
            await self.client.aclose()
            self.client = None
        # api4 的 httpx.Client 会被全局 rcs_api 复用，不在这里关闭

    def _init_client(self):
        """创建httpx客户端（含默认headers）"""
        self.client = httpx.AsyncClient(
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            },
            cookies={"same": "agvmon"},
            verify=False,
        )

    async def _request(
        self,
        endpoint: str,
        data: dict = None,
        json_data: dict = None,
        content_type: str = "application/x-www-form-urlencoded; charset=UTF-8",
        timeout: int = 10,
        retry_on_empty: bool = True,
        extra_headers: dict = None,
    ) -> dict:
        """
        统一POST请求，自动处理headers、cookies、登录过期重试、JSON解析。

        返回dict，HTTP/解析错误时包含 _error=True 标记，调用方可据此判断。
        """
        url = self.base_url + endpoint
        headers = {"Content-Type": content_type}
        if extra_headers:
            headers.update(extra_headers)
        self.client.headers.update(headers)
        self.client.cookies = self.cookies
        resp = await self.client.post(url, data=data, json=json_data, timeout=timeout)

        if not resp.text and retry_on_empty:
            await self.login(self.username, self.password)
            self.client.cookies = self.cookies
            resp = await self.client.post(
                url, data=data, json=json_data, timeout=timeout
            )

        if resp.status_code != 200:
            return {
                "success": False,
                "_error": True,
                "msg": f"请求失败，状态码：{resp.status_code}，响应内容：{resp.text}",
            }

        try:
            return resp.json()
        except Exception:
            return {
                "success": False,
                "_error": True,
                "msg": f"解析响应失败，状态码：{resp.status_code}，响应内容：{resp.text}",
            }

    async def login(self, username, password, pwd_safe_level="3"):
        """登录 RCS 4.x（Portal /unify/basic/api/unify/login）"""
        if not username or not password:
            raise Exception("用户名和密码不能为空")
        self.username = username
        self.password = password
        self.api4.username = username
        self.api4.password = password
        token = await asyncio.to_thread(self.api4.login, True)
        logger.info("登录 RCS 4.x 成功")
        return {
            "success": True,
            "code": 0,
            "message": "登录成功",
            "data": {"token": token},
        }

    async def find_tasks_detail(
        self,
        robotCode="",
        taskTyp="",
        taskStatus="",
        carrierId="",
        podCode="",
        ctnrCode="",
        tranTaskNum="",
        wbCode="",
        uname="",
        dstMapCode="",
        groupNum="",
        liftCode="",
        srcEqName="",
        desEqName="",
        sdateTo=None,
        edateTo=None,
        limit=20,
    ):
        """查询任务详情（RCS 4.x taskChain/list）"""

        def _sync():
            try:
                limit_value = max(1, int(limit or 20))
            except (TypeError, ValueError):
                limit_value = 20
            page_size = max(100, min(500, limit_value * 5))
            result = self.api4.find_task_chains(
                page_size=page_size,
                amr_code=robotCode or "",
                task_status=_map_task_status_filter(taskStatus),
                task_chain_code=tranTaskNum or "",
                create_time=[sdateTo, edateTo] if (sdateTo and edateTo) else None,
            )
            # 直接返回 RCS 4.x taskChain 原始字段，不再翻译成 3.x 结构
            items = [
                item
                for item in result.get("data", [])
                if isinstance(item, dict)
            ]

            # 4.x taskChain/list 不支持这些过滤字段，本地按所有字段做包含匹配
            text_filters = (
                taskTyp,
                carrierId,
                podCode,
                ctnrCode,
                wbCode,
                uname,
                dstMapCode,
                groupNum,
                liftCode,
                srcEqName,
                desEqName,
            )
            for value in text_filters:
                if not value:
                    continue
                needle = str(value).lower()
                items = [
                    item
                    for item in items
                    if needle in json.dumps(item, ensure_ascii=False).lower()
                ]

            if sdateTo or edateTo:
                items = [
                    item
                    for item in items
                    if _in_date_range(item.get("createTime"), sdateTo, edateTo)
                ]

            # 统一按创建时间倒序，保证返回的是最新 N 条
            items.sort(
                key=lambda item: str(item.get("createTime") or ""),
                reverse=True,
            )
            items = items[:limit_value]
            items = [_redact_secrets(item) for item in items]
            return {
                "total": len(items),
                "count": len(items),
                "code": 0,
                "data": items,
                "success": True,
            }

        return await asyncio.to_thread(_sync)

    async def find_sub_tasks_detail(
        self, trans_task_num, search_year=2020, show_his_data="false"
    ):
        """查询子任务详情（RCS 4.x subTask/getByTaskChainCode）"""

        def _sync():
            items = self.api4.find_sub_tasks_by_chain(trans_task_num)
            data = [
                _redact_secrets(item) for item in items if isinstance(item, dict)
            ]
            return {
                "total": len(data),
                "count": len(data),
                "code": 0,
                "data": data,
                "success": True,
            }

        return await asyncio.to_thread(_sync)

    async def stopResumeOffline(self, agvCodes="", flag="resume", map_code=""):
        """暂停/继续 AGV（RCS 4.x amrMeddle/pauseAmr）。

        ``flag="stop"`` 对应暂停（operation=1），``flag="resume"`` 对应继续
        （operation=0）。参考现场 HAR 的 amrControl 页面。
        """
        codes = [
            item.strip()
            for item in str(agvCodes or "").replace("，", ",").split(",")
            if item.strip()
        ]
        if not codes:
            return {
                "success": False,
                "code": -1,
                "message": "未指定机器人",
                "data": {"amrCodes": [], "errors": []},
            }
        operation = 1 if flag == "stop" else 0
        default_map = str(map_code or cfg.get("rcms.map_code") or "")

        def _sync():
            done: list[str] = []
            errors: list[dict] = []
            for code in codes:
                try:
                    self.api4.pause_amr(code, default_map, operation)
                    done.append(code)
                except Exception as exc:
                    logger.warning("机器人 %s 暂停/继续失败: %s", code, exc)
                    errors.append({"amrCode": code, "message": str(exc)})

            action = "暂停" if operation == 1 else "继续"
            if done:
                message = f"已{action} {', '.join(done)}"
                if errors:
                    message += f"；失败 {', '.join(item['amrCode'] for item in errors)}"
                return {
                    "success": True,
                    "code": 0,
                    "message": message,
                    "data": {"amrCodes": done, "errors": errors},
                }
            return {
                "success": False,
                "code": -1,
                "message": f"{action}失败：{errors[0]['message'] if errors else '未知错误'}",
                "data": {"amrCodes": [], "errors": errors},
            }

        return await asyncio.to_thread(_sync)

    async def lift_amr(self, amr_code="", action="lift", map_code=""):
        """举起/放下 AMR（RCS 4.x DIRECT_CONTROL_AMR_REQ）。

        ``action="lift"`` 对应 operation=1，``action="lower"`` 对应
        operation=2。参考 RCS 4.4 客户端监控页面。属于控制接口，前端必须
        经过二次确认后再调用。
        """
        code = str(amr_code or "").strip()
        if not code:
            return {
                "success": False,
                "code": -1,
                "message": "未指定机器人",
                "data": None,
            }
        action_key = str(action or "").strip().lower()
        if action_key in ("lift", "up", "raise", "rise", "1"):
            operation = 1
            label = "举起"
        elif action_key in ("lower", "down", "2"):
            operation = 2
            label = "放下"
        else:
            return {
                "success": False,
                "code": -1,
                "message": f"不支持的操作：{action}",
                "data": None,
            }

        default_map = str(map_code or cfg.get("rcms.map_code") or "")

        def _sync():
            raw = self.api4.lift_amr(code, default_map, operation)
            inner = raw
            if isinstance(raw, str):
                try:
                    inner = json.loads(raw)
                except (TypeError, ValueError):
                    inner = raw
            detail = ""
            if isinstance(inner, dict):
                detail = str(inner.get("message") or "")
            message = f"已下发{label}指令"
            if detail and detail != "成功":
                message += f"：{detail}"
            return {
                "success": True,
                "code": 0,
                "message": message,
                "data": raw,
            }

        try:
            return await asyncio.to_thread(_sync)
        except Exception as exc:
            logger.warning("机器人 %s %s失败: %s", code, label, exc)
            return {
                "success": False,
                "code": -1,
                "message": f"{label}失败：{exc}",
                "data": None,
            }

    @staticmethod
    def _unsupported(action: str) -> dict:
        return {
            "success": False,
            "code": -1,
            "message": f"RCS 4.x 仅接入查询接口，{action}未迁移；请在 RCS Portal 操作",
        }

    @staticmethod
    def _amr_to_legacy(item: dict) -> dict:
        return {
            "RobotId": item.get("amrCode") or "",
            "RobotName": item.get("amrName") or item.get("amrCode") or "",
            "robotIp": item.get("ip") or "",
            "mapCode": item.get("currentMapCode") or item.get("mapCode") or "",
            "mapName": item.get("currentMapName") or item.get("mapName") or "",
            "typeCode": item.get("typeCode") or "",
            "typeName": item.get("typeName") or "",
            "status": item.get("status"),
            "statusText": item.get("statusText") or "",
            "amrCategory": item.get("amrCategory"),
        }

    async def get_agv_status(
        self, client_code="", robot_count="-1", robots="", map_short_name=""
    ):
        """获取 AGV 状态（RCS 4.x amr/page）"""

        def _sync():
            wanted = {
                code.strip() for code in str(robots or "").split(",") if code.strip()
            }
            items = self.api4.find_amr_list(page_size=500)
            if wanted:
                items = [item for item in items if item.get("amrCode") in wanted]
            if map_short_name:
                items = [
                    item
                    for item in items
                    if map_short_name
                    in {item.get("mapCode"), item.get("currentMapCode"), item.get("mapName")}
                ]
            data = [self._amr_to_legacy(item) for item in items]
            return {
                "success": True,
                "code": 0,
                "message": "成功",
                "data": data,
                "count": len(data),
            }

        return await asyncio.to_thread(_sync)

    async def move_amr(
        self,
        amr_code: str,
        map_code: str,
        x_mm: int,
        y_mm: int,
        amr_category: str = "LMR",
        task_uid: str | None = None,
    ):
        """下发 MOVE_AMR 移动任务（RCS 4.x amrControlBS，参考 HAR）。"""
        return await asyncio.to_thread(
            self.api4.move_amr,
            amr_code,
            map_code,
            x_mm,
            y_mm,
            amr_category,
            task_uid,
        )

    async def cancel_move_task(
        self, amr_code="", task_uid="", map_code=""
    ):
        """取消由 agvmon / MonitorClient 下发的客户端任务。

        参考 MonitorClient 4.4.2 实测报文（``CANCEL_TASK_REQ``）。优先走
        RTAS 的 ``amrControlBS``（agvmon 下发任务使用同一通道），失败后再
        尝试 MonitorClient 的 RCMS ``amrControl`` 通道。
        """
        code = str(amr_code or "").strip()
        uid = str(task_uid or "").strip()
        if not uid:
            return {
                "success": False,
                "code": -1,
                "message": "未指定要取消的任务编号",
                "data": None,
            }
        default_map = str(map_code or cfg.get("rcms.map_code") or "")

        def _sync():
            errors: list[str] = []
            for channel in ("rtas", "rcms"):
                try:
                    raw = self.api4.cancel_task(uid, default_map, channel)
                except Exception as exc:
                    errors.append(f"{channel}: {exc}")
                    continue
                inner = raw
                if isinstance(raw, str):
                    try:
                        inner = json.loads(raw)
                    except (TypeError, ValueError):
                        inner = {}
                inner = inner if isinstance(inner, dict) else {}
                inner_code = str(inner.get("code", "")).strip()
                detail = str(inner.get("message") or "").strip()
                if inner_code and inner_code != "0":
                    errors.append(
                        f"{channel}: {detail or f'code={inner_code}'}"
                    )
                    continue
                return {
                    "success": True,
                    "code": 0,
                    "message": "已取消移动任务",
                    "data": raw,
                    "channel": channel,
                }
            # 任务已结束/不存在时 RCS 会返回“任务不存在”，此时取消已无意义：
            # 视为完成并清掉本地记录，避免页面一直显示可取消的移动任务。
            if errors and any(_is_task_gone_message(err) for err in errors):
                return {
                    "success": True,
                    "code": 0,
                    "taskGone": True,
                    "message": "该移动任务已不存在（可能已完成或已取消），已移除当前移动任务",
                    "data": {"amrCode": code, "taskUid": uid, "errors": errors},
                }
            return {
                "success": False,
                "code": -1,
                "message": "取消移动任务失败："
                + ("；".join(errors) if errors else "RCS 未返回成功"),
                "data": {"amrCode": code, "taskUid": uid, "errors": errors},
            }

        return await asyncio.to_thread(_sync)

    async def get_task_cancel_options(self):
        """任务取消可选项（RCS 4.x taskChain 取消类型/返回流程/原因）。"""

        def _sync():
            data = {"cancelTypes": {}, "returnTaskTypes": {}, "reasons": {}}
            errors = []
            for key, func in (
                ("cancelTypes", self.api4.get_cancel_type_map),
                ("returnTaskTypes", self.api4.get_cancel_return_types),
                ("reasons", self.api4.get_cancel_reasons),
            ):
                try:
                    data[key] = func()
                except Exception as exc:
                    logger.warning("获取任务取消选项 %s 失败: %s", key, exc)
                    errors.append(f"{key}: {exc}")
            return {
                "success": not errors,
                "code": 0 if not errors else -1,
                "data": data,
                "errors": errors,
            }

        return await asyncio.to_thread(_sync)

    async def precheck_task_cancel(self, task_chain_codes):
        """取消前检查：关联任务 + 是否涉及 CMR。"""
        codes = [
            str(code).strip()
            for code in (task_chain_codes or [])
            if str(code).strip()
        ]
        if not codes:
            return {
                "success": False,
                "code": -1,
                "message": "未指定任务编号",
                "data": {},
            }

        def _sync():
            data = {"relationTask": {}, "isCMR": False}
            errors = []
            try:
                data["relationTask"] = self.api4.query_derive_relation_task(codes)
            except Exception as exc:
                logger.warning("查询关联任务失败: %s", exc)
                errors.append(f"关联任务: {exc}")
            try:
                device = self.api4.query_task_chain_device_type(codes)
                data["isCMR"] = bool(device.get("isCMR"))
            except Exception as exc:
                logger.warning("查询任务车型失败: %s", exc)
                errors.append(f"车型: {exc}")
            return {
                "success": not errors,
                "code": 0 if not errors else -1,
                "data": data,
                "errors": errors,
            }

        return await asyncio.to_thread(_sync)

    async def cancel_task_chain(
        self,
        task_chain_code="",
        task_chain_codes=None,
        cancel_type="CANCEL",
        area_code="",
        return_task_type="",
        reason="",
        auto_handle_msg=0,
        cancel_relation_task=0,
    ):
        """取消 RCS 4.x 任务链（CANCEL=软取消回区域，DROP=强制取消）。

        RCS 返回失败任务列表，空列表表示全部提交成功；失败时逐条返回
        RCS 的 message，前端据此展示。
        """
        codes = list(task_chain_codes or [])
        if task_chain_code:
            codes.insert(0, task_chain_code)
        codes = [str(code).strip() for code in codes if str(code).strip()]
        if not codes:
            return {
                "success": False,
                "code": -1,
                "message": "未指定任务编号",
                "data": [],
            }
        kind = str(cancel_type or "CANCEL").strip().upper()
        label = "软取消" if kind == "CANCEL" else "强制取消"

        def _sync():
            try:
                raw = self.api4.cancel_task_chain(
                    codes,
                    cancel_type=kind,
                    area_code=area_code,
                    return_task_type=return_task_type,
                    reason=reason,
                    auto_handle_msg=auto_handle_msg,
                    cancel_relation_task=cancel_relation_task,
                )
            except Exception as exc:
                logger.warning("取消任务 %s 失败: %s", codes, exc)
                return {
                    "success": False,
                    "code": -1,
                    "message": f"{label}失败：{exc}",
                    "data": [],
                }

            if isinstance(raw, dict):
                failures = [raw]
            elif isinstance(raw, list):
                failures = [item for item in raw if isinstance(item, dict)]
            else:
                failures = []
            if failures:
                messages = [
                    str(item.get("message") or item.get("code") or "取消失败")
                    for item in failures
                ]
                return {
                    "success": False,
                    "code": 0,
                    "message": "；".join(messages),
                    "data": failures,
                }
            return {
                "success": True,
                "code": 0,
                "message": f"已提交{label}：{', '.join(codes)}",
                "data": [],
            }

        return await asyncio.to_thread(_sync)

    async def freeagv(self, agvcode: str, map_code: str = ""):
        """释放 AGV（RCS 4.x amrMeddle/freeAmr）。

        对应 Portal ``/portal/subSystem/rcs/control/amrControl`` 的「释放AGV」，
        前端必须在用户二次确认后调用。
        """
        code = str(agvcode or "").strip()
        if not code:
            return {
                "success": False,
                "code": -1,
                "message": "未指定机器人",
                "data": None,
            }
        map_value = str(map_code or cfg.get("rcms.map_code") or "").strip()

        def _sync():
            raw = self.api4.free_amr(code, map_value)
            detail = ""
            if isinstance(raw, dict):
                detail = str(raw.get("message") or "")
            message = f"已下发释放 AMR {code}"
            if detail and detail != "成功":
                message += f"：{detail}"
            return {
                "success": True,
                "code": 0,
                "message": message,
                "data": raw,
            }

        return await asyncio.to_thread(_sync)

    async def switch_amr_map(
        self,
        amr_code: str,
        map_code: str = "",
        new_map_code: str = "",
    ):
        """切换 AMR 地图（RCS 4.x amr/switchElcMap）。

        对应 RCS AMR 管理页的「切换地图」。前端必须在用户二次确认后调用。
        """
        code = str(amr_code or "").strip()
        if not code:
            return {
                "success": False,
                "code": -1,
                "message": "未指定机器人",
                "data": None,
            }
        old_code = str(map_code or "").strip()
        new_code = str(new_map_code or "").strip()
        if not new_code:
            return {
                "success": False,
                "code": -1,
                "message": "未指定目标地图",
                "data": None,
            }

        def _sync():
            raw = self.api4.switch_elc_map(code, old_code, new_code)
            detail = ""
            if isinstance(raw, dict):
                detail = str(raw.get("message") or "")
            message = f"已将 AMR {code} 从地图 {old_code or '-'} 切换到 {new_code}"
            if detail and detail != "成功":
                message += f"：{detail}"
            return {
                "success": True,
                "code": 0,
                "message": message,
                "data": raw,
            }

        return await asyncio.to_thread(_sync)

    async def findAllAgv(self):
        """查询所有 AGV（RCS 4.x amr/page）"""

        def _sync():
            items = self.api4.find_amr_list(page_size=500)
            data = [self._amr_to_legacy(item) for item in items]
            return {"success": True, "code": 0, "data": data, "count": len(data)}

        return await asyncio.to_thread(_sync)

    async def get_agv(self, agvid=""):
        """查询单个 AGV 状态（RCS 4.x robot/query，含 robotIp）"""

        def _sync():
            robot = {}
            try:
                robot = self.api4.query_robot(agvid or "")
            except Exception as exc:  # 查询失败时回退静态列表
                logger.warning("查询机器人 %s 实时状态失败: %s", agvid, exc)

            if robot:
                status = robot.get("robotStatus") or {}
                data = [
                    {
                        "RobotId": robot.get("singleRobotCode") or agvid,
                        "robotIp": robot.get("robotIp") or "",
                        "mapCode": robot.get("mapCode") or "",
                        "battery": robot.get("battery"),
                        "x": robot.get("x"),
                        "y": robot.get("y"),
                        "direction": robot.get("robotDir"),
                        "speed": robot.get("speed"),
                        "status": status.get("network"),
                        "taskable": status.get("taskable"),
                        "abnormal": status.get("abnormal"),
                        "robotStatus": status,
                    }
                ]
                return {"success": True, "code": "0", "message": "成功", "data": data}

            items = self.api4.find_amr_list(amr_code=agvid or "", page_size=10)
            data = [self._amr_to_legacy(item) for item in items]
            if not data:
                return {"success": False, "code": "1", "msg": f"未找到 AGV {agvid}"}
            return {"success": True, "code": "0", "message": "成功", "data": data}

        return await asyncio.to_thread(_sync)

    async def get_robot_detail(self, amr_code: str):
        """AMR 详情：静态信息（amr/page）+ 实时信息（robot/query）。

        供前端「AMR 信息」弹窗使用；实时接口限流失败时仍返回静态信息。
        """

        def _sync():
            amr: dict = {}
            try:
                items = self.api4.find_amr_list(amr_code=amr_code, page_size=10)
                for item in items:
                    if str(item.get("amrCode")) == str(amr_code):
                        amr = item
                        break
                if not amr and items:
                    amr = items[0]
            except Exception as exc:
                logger.warning("查询机器人 %s 静态信息失败: %s", amr_code, exc)

            live: dict = {}
            try:
                live = self.api4.query_robot(amr_code)
            except Exception as exc:
                logger.warning("查询机器人 %s 实时信息失败: %s", amr_code, exc)

            if not amr and not live:
                return {
                    "success": False,
                    "code": -1,
                    "message": f"未找到机器人 {amr_code}",
                    "data": {"amr": {}, "live": {}},
                }
            return {
                "success": True,
                "code": 0,
                "message": "成功",
                "data": {"amr": amr, "live": live},
            }

        return await asyncio.to_thread(_sync)

    async def wcsTaskState(
        self, start=1, limit=100, deviceType="rotate", deviceIndex=""
    ):
        """查询WCS任务状态"""
        return await self._request(
            "/wcsTaskState/findTaskState.action",
            data={
                "start": start,
                "limit": limit,
                "deviceType": deviceType,
                "deviceIndex": deviceIndex,
            },
        )

    # http://172.27.6.43:8181/rcms/web/eqpInfo/getOtherDevices.action
    async def wcsgetOtherDevices(self):
        """查询WCS OtherDevices"""
        return await self._request(
            "/eqpInfo/getOtherDevices.action",
        )

    async def saveagvinfo(self):
        """缓存AGV信息到本地文件"""
        file_path = self.current_cache_path / "agvinfo.json"
        await self.login(username=self.username, password=self.password)
        logger.info("开始缓存AGV信息")
        d = await self.findAllAgv()
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=4)
        logger.info(f"缓存AGV信息到{file_path}")

    async def getPort(
        self,
        start=1,
        limit=20,
        port="",
        mapDataCode="",
        cmsIndex="",
        carrierId="",
        carrierLoc="",
        type=-1,
        upDown=-1,
        buforeq="bufferPort",
        cache=False,
    ):
        """查询端口（bufferPort/machinePort），支持缓存到本地"""
        if buforeq not in ("bufferPort", "machinePort"):
            return {"success": False, "msg": "未知类型bufferPort / machinePort"}

        if cache:
            start, limit = 1, 1000
            port = mapDataCode = cmsIndex = carrierId = carrierLoc = ""
            type = upDown = -1

        data = {
            "start": start,
            "limit": limit,
            "port": port,
            "mapDataCode": mapDataCode,
            "cmsIndex": cmsIndex,
            "carrierId": carrierId,
            "carrierLoc": carrierLoc,
            "type": type,
        }
        if buforeq == "bufferPort":
            data["upDown"] = upDown

        d = await self._request(f"/{buforeq}/findListWithPages.action", data=data)

        if not d.get("_error") and cache:
            file_path = self.current_cache_path / f"{buforeq}.json"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(file_path, "w") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)
            logger.info(f"{buforeq}缓存成功，路径：{file_path}")

        return d

    async def saveallport(self):
        """缓存所有端口（bufferPort + machinePort）"""
        import traceback

        for buforeq in ("bufferPort", "machinePort"):
            try:
                logger.info(f"开始缓存{buforeq}")
                data = await self.getPort(limit=1000, buforeq=buforeq, cache=True)
                if data.get("success"):
                    logger.info(f"{data.get('success')}|{data.get('total')}")
                else:
                    print(data)
            except Exception as e:
                traceback.print_exc()
                logger.error(f"缓存{buforeq}失败: {e}")

    def transport(self):
        """从缓存的bufferPort/machinePort生成cmsindexmap.json"""
        with open(self.current_cache_path / "bufferPort.json") as f:
            buffer_data = json.load(f)

        result = {}
        # bufferPort: type → 分组
        for key, type_val in {
            "BUFFER": "1",
            "CV": "2",
            "NO_POWER_BUFFER": "3",
            "S_CV": "8",
            "VS": "9",
        }.items():
            d = {}
            for one in buffer_data.get("data", []):
                if one.get("type") != type_val:
                    continue
                name = one.get("port")[:4] if type_val == "1" else one.get("port")
                if name not in d:
                    d[name] = one.get("cmsIndex", "")[:4] + "00"
            result[key] = d

        with open(self.current_cache_path / "machinePort.json") as f:
            machine_data = json.load(f)

        # machinePort: (type, name提取函数) → 分组
        for key, (type_val, name_fn) in {
            "EQ": (
                "1",
                lambda o: (
                    o.get("eqName", "")[:8] + (o.get("carrierLoc", "")[-1:] or "")
                ),
            ),
            "PODEQ": ("4", lambda o: o.get("port", "")),
            "STK": ("3", lambda o: o.get("eqName", "")),
        }.items():
            d = {}
            for one in machine_data.get("data", []):
                if one.get("type") != type_val:
                    continue
                name = name_fn(one)
                if name not in d:
                    d[name] = one.get("cmsIndex", "")[:4] + "00"
            result[key] = d

        file_path = self.current_cache_path / "cmsindexmap.json"
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        logger.info(f"cmsindexmap.json缓存成功，路径：{file_path}")

    def get_cmsindexmap(self):
        """从缓存文件读取CMS索引映射表"""
        file_path = self.current_cache_path / "cmsindexmap.json"
        with open(file_path, "r", encoding="utf-8") as f:
            return json.load(f)

    # ------------------------------------------------------------------
    # 任务派发（taskDispatch）
    # ------------------------------------------------------------------
    async def get_focus_processes(self):
        """项目关注流程列表：key=英文任务类型，name=中文名称。"""

        def _sync():
            items = self.api4.find_focus_processes()
            data = []
            for item in items:
                key = str(item.get("key") or "").strip()
                if not key:
                    continue
                data.append(
                    {
                        "key": key,
                        "name": str(item.get("name") or key),
                        "defType": str(item.get("defType") or ""),
                        "version": item.get("version"),
                        "focusFlag": item.get("focusFlag"),
                        "remarks": str(item.get("remarks") or ""),
                    }
                )
            data.sort(key=lambda row: row["name"])
            return {"success": True, "code": 0, "count": len(data), "data": data}

        return await asyncio.to_thread(_sync)

    async def bind_storage_carrier(self, params: dict):
        """存储对象与搬运对象绑定/解绑（schedule/bind）。"""

        def _sync():
            raw = self.api4.bind_storage_carrier(params)
            message = "已提交绑定解绑操作"
            if isinstance(raw, dict) and raw.get("message"):
                message = str(raw.get("message"))
            return {
                "success": True,
                "code": 0,
                "message": message,
                "data": raw,
            }

        return await asyncio.to_thread(_sync)

    async def generate_task(self, params: dict):
        """生成任务（schedule/submit）。"""

        def _sync():
            raw = self.api4.submit_task(params)
            message = "任务已提交"
            if isinstance(raw, dict) and raw.get("message"):
                message = str(raw.get("message"))
            return {
                "success": True,
                "code": 0,
                "message": message,
                "data": raw,
            }

        return await asyncio.to_thread(_sync)

    @functools.lru_cache(maxsize=1)
    def get_device_type_options(self):
        """获取设备类型选项（缓存结果）"""
        cmsindexmap = self.get_cmsindexmap()
        return {
            "options": {
                device_type: [
                    {"value": cms_index, "label": device_name}
                    for device_name, cms_index in devices.items()
                ]
                for device_type, devices in cmsindexmap.items()
            }
        }


if __name__ == "__main__":
    import asyncio

    async def main():
        rcs_web_api = RcsWebApi(
            username=cfg.get("rcms.username"),
            password=cfg.get("rcms.password"),
        )
        async with rcs_web_api:
            await rcs_web_api.login(rcs_web_api.username, rcs_web_api.password)
            data = await rcs_web_api.get_agv(agvid="1069")
            print(data)

    asyncio.run(main())
