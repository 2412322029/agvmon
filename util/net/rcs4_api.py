"""RCS 4.x（Portal / RTAS / RCMS Web）只读查询客户端。

现场 RCS 已从 3.x 升级到 4.x（Portal 统一登录 + ``/rcs/rcms/web``、
``/rcs/rtas/web`` 接口），本模块负责：

- 通过 Portal ``/unify/basic/api`` 登录（protocolToken + challengeCode + login）
- 提供地图、AMR、任务、报警、设备类型等**查询**接口
- 仅实现现场已确认的控制报文：MOVE_AMR 移动、暂停/继续 AMR、
  举起/放下 AMR、取消客户端任务、任务链软取消/强制取消

接口字段参考现场 HAR（``D:\\24123\\Desktop\\hik\\cfg``）以及 RCS 4.4 前端资源。
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import logging
import threading
import time
import uuid
from typing import Any

import httpx

from util.core.config import cfg

logger = logging.getLogger(__name__)

UNIFY_PREFIX = "/unify/basic/api"
RCMS_WEB = "/rcs/rcms/web"
RTAS_WEB = "/rcs/rtas/web"

# 登录态失效时后端可能用这些词提示，命中后自动重登一次
_AUTH_RETRY_HINTS = ("登录", "token", "Token", "未授权", "认证", "鉴权", "过期")

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
)


class Rcs4ApiError(RuntimeError):
    """RCS 4.x 接口调用失败。"""

    def __init__(self, message: str, code: Any = None, payload: Any = None):
        super().__init__(message)
        self.code = code
        self.payload = payload


def _sha256_upper(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest().upper()


def _sha512_upper(text: str) -> str:
    return hashlib.sha512(text.encode("utf-8")).hexdigest().upper()


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return list(value.values())
    return []


def parse_control_response(raw: Any) -> dict:
    """解析 amrControl/amrControlBS 返回的 data（通常是字符串形式的内层 JSON）。"""
    value = raw
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return {}
        try:
            value = json.loads(text)
        except (TypeError, ValueError):
            return {"_raw": text}
    if isinstance(value, dict):
        return value
    if value is None:
        return {}
    return {"_raw": value}


def control_response_ok(inner: Any) -> tuple[bool, str]:
    """业务成败看内层 code：缺省或 "0" 视为受理成功。"""
    data = inner if isinstance(inner, dict) else parse_control_response(inner)
    code = str(data.get("code", "")).strip()
    message = str(data.get("message") or "").strip()
    if not code or code == "0":
        return True, message
    return False, message or f"code={code}"


def extract_control_task_uid(inner: Any) -> str:
    """从内层响应里取 RCS 返回的完整 taskUid（可能被服务端重写/补后缀）。"""
    data = inner if isinstance(inner, dict) else parse_control_response(inner)
    task = data.get("task")
    if isinstance(task, dict):
        for key in ("taskUid", "taskUuid", "taskId"):
            value = task.get(key)
            if value:
                return str(value).strip()
    for key in ("taskUid", "taskUuid"):
        value = data.get(key)
        if value:
            return str(value).strip()
    return ""


def normalize_amr_status_defs(items: Any) -> list[dict]:
    """把 ``amrStatus/page`` 返回项转成 AmrStatusInfo.json 同款字段。"""
    result: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in _as_list(items):
        if not isinstance(item, dict):
            continue
        code = str(item.get("amrStatusCode") or item.get("code") or "").strip()
        type_code = str(
            item.get("amrStatusTypeCode") or item.get("type") or ""
        ).strip()
        name = str(item.get("amrStatusName") or item.get("name") or "").strip()
        if not code or not type_code:
            continue
        key = (code, type_code)
        if key in seen:
            continue
        seen.add(key)
        abnormal_raw = item.get("abnormalFlag")
        if abnormal_raw is None:
            abnormal_raw = item.get("abnormal", 0)
        if isinstance(abnormal_raw, str):
            abnormal = abnormal_raw.strip().lower() in ("1", "true", "yes")
        else:
            abnormal = bool(abnormal_raw)
        result.append(
            {
                "code": code,
                "name": name,
                "type": type_code,
                "abnormal": "1" if abnormal else "0",
            }
        )
    return result


class Rcs4Api:
    """RCS 4.x 查询客户端（同步，线程安全）。"""

    def __init__(
        self,
        host: str | None = None,
        username: str | None = None,
        password: str | None = None,
        timeout: float = 30.0,
        client_type: str = "web",
    ):
        self.host = self._normalize_host(
            host
            or cfg.get_with_reload("rcms.host")
            or cfg.get("rcms.rcms_rest_api")
            or ""
        )
        self.client_type = str(client_type or "web")
        self.username = str(
            username if username is not None else cfg.get("rcms.username") or ""
        )
        self.password = str(
            password if password is not None else cfg.get("rcms.password") or ""
        )
        self.timeout = timeout
        self._lock = threading.RLock()
        self._token = ""
        self._login_at = 0.0
        self._token_ttl = 20 * 60  # 提前于 1440 分钟过期，避免边界失效
        self.client = httpx.Client(
            base_url=self.host,
            verify=False,
            timeout=timeout,
            headers=self._base_headers(),
            follow_redirects=True,
        )

    # ------------------------------------------------------------------
    # 基础
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_host(host: str) -> str:
        host = str(host or "").strip().rstrip("/")
        # 允许把 Portal 地址直接填进配置
        for suffix in ("/portal/", "/portal"):
            if host.endswith(suffix):
                host = host[: -len(suffix)]
                break
        if host and "://" not in host:
            host = "https://" + host
        return host

    def _base_headers(self) -> dict[str, str]:
        return {
            "User-Agent": _USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN;q=0.9",
            "Content-Type": "application/json;charset=UTF-8",
            "X-lr-lang": "zh_CN",
            "X-Lr-Timezone": "CTT",
            "X-lr-source": "RCSFRONT",
            "Origin": self.host,
            "Referer": f"{self.host}/portal/login",
        }

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    @property
    def token(self) -> str:
        return self._token

    # ------------------------------------------------------------------
    # 登录
    # ------------------------------------------------------------------
    def login(self, force: bool = False) -> str:
        """Portal 统一登录，返回 accessToken。"""
        with self._lock:
            if (
                not force
                and self._token
                and time.time() - self._login_at < self._token_ttl
            ):
                return self._token

            if not self.host:
                raise Rcs4ApiError("未配置 rcms.host")
            if not self.username or not self.password:
                raise Rcs4ApiError("未配置 rcms.username / rcms.password")

            self._token = ""
            self.client.cookies.clear()
            self.client.headers.pop("Authorization", None)

            # protocolToken 用于标记当前为 HTTPS，缺少它会返回
            # “检测到平台由 HTTPS 协议切换到 HTTP 协议”
            resp = self.client.get(f"{UNIFY_PREFIX}/unify/protocol")
            self._raise_http(resp, "获取协议标记失败")

            resp = self.client.get(
                f"{UNIFY_PREFIX}/unify/challengeCode",
                params={
                    "username": self.username,
                    "clientType": self.client_type,
                    "purpose": 0,
                },
            )
            challenge = self._json(resp, "获取 challengeCode 失败")
            data = challenge.get("data") or {}
            code_id = str(data.get("codeId") or "")
            if not code_id:
                raise Rcs4ApiError(
                    challenge.get("message") or "challengeCode 返回为空",
                    challenge.get("code"),
                    challenge,
                )

            salt = str(data.get("salt") or "")
            password = _sha256_upper(_sha256_upper(self.password + salt) + code_id)
            long_pwd = _sha512_upper(_sha512_upper(self.password + salt) + code_id)
            payload = {
                "username": self.username,
                "password": password,
                "longPwd": long_pwd,
                "authId": data.get("authId", ""),
                "captchaCode": "",
                "clientType": self.client_type,
                "loginMethod": "0",
            }
            resp = self.client.post(f"{UNIFY_PREFIX}/unify/login", json=payload)
            login_data = self._json(resp, "登录失败")
            if not login_data.get("success"):
                raise Rcs4ApiError(
                    login_data.get("message") or "登录失败",
                    login_data.get("code"),
                    login_data,
                )

            token = str((login_data.get("data") or {}).get("token") or "")
            if not token:
                raise Rcs4ApiError("登录成功但未返回 token", login_data.get("code"))

            self._token = token
            self._login_at = time.time()
            self.client.headers["Authorization"] = f"Bearer {token}"
            logger.info("RCS 4.x 登录成功: %s", self.host)
            return token

    # ------------------------------------------------------------------
    # 请求
    # ------------------------------------------------------------------
    def _raise_http(self, resp: httpx.Response, message: str) -> None:
        if resp.status_code == 401 or resp.status_code == 403:
            raise Rcs4ApiError(f"{message}: HTTP {resp.status_code}", resp.status_code)
        resp.raise_for_status()

    def _json(self, resp: httpx.Response, message: str) -> dict:
        self._raise_http(resp, message)
        try:
            body = resp.json()
        except Exception as exc:
            raise Rcs4ApiError(
                f"{message}: 响应不是 JSON ({resp.status_code})"
            ) from exc
        if not isinstance(body, dict):
            raise Rcs4ApiError(f"{message}: 响应结构异常")
        return body

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json_body: Any | None = None,
        timeout: float | None = None,
        _retry: bool = True,
    ) -> Any:
        self.login()
        try:
            with self._lock:
                resp = self.client.request(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    timeout=timeout or self.timeout,
                    # RTAS /rcs/rtas/api/* 接口要求该头存在
                    headers={"X-lr-request-id": uuid.uuid4().hex},
                )
        except httpx.HTTPError as exc:
            raise Rcs4ApiError(f"请求 {path} 失败: {exc}") from exc

        if resp.status_code in (401, 403) and _retry:
            self.login(force=True)
            return self._request(
                method,
                path,
                params=params,
                json_body=json_body,
                timeout=timeout,
                _retry=False,
            )

        body = self._json(resp, f"请求 {path} 失败")
        if not body.get("success", True):
            message = str(body.get("message") or "")
            if _retry and any(hint in message for hint in _AUTH_RETRY_HINTS):
                self.login(force=True)
                return self._request(
                    method,
                    path,
                    params=params,
                    json_body=json_body,
                    timeout=timeout,
                    _retry=False,
                )
            raise Rcs4ApiError(
                message or f"RCS 4.x 接口失败: {path}",
                body.get("code"),
                body,
            )
        return body.get("data")

    def _page_all(
        self,
        path: str,
        payload: dict | None = None,
        page_size: int = 200,
        max_pages: int = 100,
    ) -> list[dict]:
        """循环分页拉取全部数据。"""
        items: list[dict] = []
        page = 1
        base = dict(payload or {})
        while page <= max_pages:
            body = {**base, "pageNum": page, "pageSize": page_size}
            data = self._request("POST", path, json_body=body)
            if isinstance(data, dict):
                batch = data.get("data") or []
                total = _to_int(data.get("total"), -1)
            else:
                batch = data if isinstance(data, list) else []
                total = len(batch)
            batch = [item for item in batch if isinstance(item, dict)]
            items.extend(batch)
            if not batch:
                break
            if total >= 0:
                # 服务端可能把 pageSize 截断到更小值，必须按 total 判断结束
                if len(items) >= total:
                    break
            elif len(batch) < page_size:
                break
            page += 1
        return items

    # ------------------------------------------------------------------
    # 地图
    # ------------------------------------------------------------------
    def find_map_list(self) -> dict[str, str]:
        """地图代码 → 地图名称。"""
        data = self._request(
            "POST", f"{RCMS_WEB}/elcMap/findAllList4Ddl", json_body={}
        )
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
        return {}

    def find_map_options(self) -> list[dict]:
        return [
            {"code": code, "name": name, "label": f"{code} · {name}"}
            for code, name in sorted(self.find_map_list().items())
        ]

    # ------------------------------------------------------------------
    # 服务器（每个 RCS 实例对应一张地图，含 UDP 监控端口）
    # ------------------------------------------------------------------
    def find_rcs_servers(self, timeout: float | None = None) -> list[dict]:
        """服务器管理页的 RCS 实例列表。

        ``timeout`` 供后台自动解析使用较短超时；页面手动查询沿用默认值。
        """
        data = self._request(
            "POST",
            f"{RCMS_WEB}/server/page",
            json_body={"pageNum": 1, "pageSize": 100},
            timeout=timeout if timeout is not None else max(self.timeout, 15.0),
        )
        if isinstance(data, dict):
            data = data.get("data")
        return _as_list(data)

    def find_map_monitor_targets(
        self, timeout: float | None = None
    ) -> dict[str, tuple[str, int]]:
        """地图代码 → 对应 RCS 实例的 UDP 监控地址。

        服务器管理页（``/portal/subSystem/rcs/server``）中每个 RCS 实例
        对应一张地图，``remoteConfParam.rcs.pubMonitorMsgPort`` 为监控
        UDP 端口，地址取实例的业务 VIP。
        """
        targets: dict[str, tuple[str, int]] = {}
        for server in self.find_rcs_servers(timeout=timeout):
            if str(server.get("typeCode") or "") != "1":
                continue
            map_code = str(server.get("mapCodeStr") or "").strip().upper()
            if not map_code:
                continue
            conf: dict = {}
            raw = server.get("remoteConfParam")
            if isinstance(raw, str) and raw.strip():
                try:
                    conf = json.loads(raw)
                except (TypeError, ValueError):
                    conf = {}
            rcs_conf = conf.get("rcs") if isinstance(conf, dict) else {}
            rcs_conf = rcs_conf if isinstance(rcs_conf, dict) else {}
            host = str(
                server.get("vip") or rcs_conf.get("businessIp") or ""
            ).strip()
            if not host:
                continue
            try:
                port = int(rcs_conf.get("pubMonitorMsgPort") or 8990)
            except (TypeError, ValueError):
                port = 8990
            if not (0 < port < 65536):
                port = 8990
            targets[map_code] = (host, port)
        return targets

    def resolve_map_monitor_target(self, map_code: str) -> tuple[str, int] | None:
        """按地图代码解析该地图所在 RCS 服务器的 UDP 监控地址。"""
        wanted = str(map_code or "").strip().upper()
        if not wanted:
            return None
        return self.find_map_monitor_targets().get(wanted)

    def get_map_info(self, map_code: str) -> dict:
        data = self._request(
            "GET",
            f"{RCMS_WEB}/elcMap/mapInfo",
            params={"code": map_code},
        )
        return data if isinstance(data, dict) else {}

    def export_map_content(self, map_code: str) -> dict:
        """导出完整拓扑地图（mapInfo / pointList / edgeList / areaList）。"""
        try:
            data = self._request(
                "GET",
                f"{RCMS_WEB}/elcMap/exportContent",
                params={"code": map_code},
                timeout=max(self.timeout, 120.0),
            )
            if isinstance(data, dict) and "pointList" in data:
                return data
        except Rcs4ApiError as exc:
            logger.warning("exportContent 获取地图 %s 失败，尝试 mapContent: %s", map_code, exc)

        # 兼容 mapContent：content 为 gzip + base64 的 JSON
        data = self._request(
            "GET",
            f"{RCMS_WEB}/elcMap/mapContent",
            params={"code": map_code},
            timeout=max(self.timeout, 120.0),
        )
        content = str((data or {}).get("content") or "")
        if not content:
            raise Rcs4ApiError(f"地图 {map_code} 内容为空")
        raw = base64.b64decode(content)
        try:
            raw = gzip.decompress(raw)
        except OSError:
            pass
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise Rcs4ApiError(f"地图 {map_code} 内容解析失败") from exc
        if not isinstance(parsed, dict) or "pointList" not in parsed:
            raise Rcs4ApiError(f"地图 {map_code} 不是拓扑地图 JSON")
        return parsed

    def find_map_elements(self) -> dict[str, str]:
        """地图元素类型代码 → 名称（如 16=高速点、11=充电桩）。"""
        data = self._request(
            "POST", f"{RCMS_WEB}/mapEleConf/findAllMapElement", json_body={}
        )
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
        return {}

    # ------------------------------------------------------------------
    # RCS / AMR
    # ------------------------------------------------------------------
    def find_rcs_list(self) -> list[dict]:
        data = self._request(
            "POST", f"{RTAS_WEB}/client/getRcsInfo", json_body={}
        )
        return [item for item in _as_list(data) if isinstance(item, dict)]

    def get_mqtt_config(self) -> dict:
        """MQTT（EMQX）连接信息：ip / wsport / username / password。

        与 MonitorClient 使用同一个 ``/rcs/rtas/web/client/getMqttConfig``。
        """
        data = self._request("GET", f"{RTAS_WEB}/client/getMqttConfig")
        return data if isinstance(data, dict) else {}

    def find_amr_list(
        self,
        map_code: str = "",
        amr_code: str = "",
        type_code: str = "",
        amr_main_version: str = "",
        page_size: int = 200,
    ) -> list[dict]:
        payload = {
            "mapCode": map_code or "",
            "amrCode": amr_code or "",
            "typeCode": type_code or "",
            "amrMainVersion": amr_main_version or "",
            "sort": "",
        }
        return self._page_all(
            f"{RCMS_WEB}/amr/page", payload, page_size=page_size
        )

    def find_amr_type_names(self) -> dict[str, str]:
        data = self._request(
            "POST", f"{RCMS_WEB}/amrType/findAllAmrType", json_body={}
        )
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
        return {}

    def find_amr_types(self) -> list[dict]:
        return self._page_all(
            f"{RCMS_WEB}/amrType/page",
            {"amrTypeCode": "", "amrTypeName": "", "sort": ""},
            page_size=200,
        )

    def find_nav_types(self) -> dict[str, str]:
        data = self._request("POST", f"{RCMS_WEB}/amr/findNavType", json_body={})
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
        return {}

    def find_map_arguments(self) -> dict:
        """地图参数（mapArguments 页面）：属性分组树 + 扁平属性定义。"""
        tree = self._request("GET", f"{RCMS_WEB}/mapArguments/nodeTree")
        data = self._request(
            "POST",
            f"{RCMS_WEB}/mapArguments/findAttributeList",
            json_body={
                "pageNum": 1,
                "pageSize": 2000,
                "sortOrder": "",
                "sortName": "",
                "code": "",
                "parentCode": "",
                "showName": None,
                "argumentsKey": None,
            },
        )
        rows = data.get("data") if isinstance(data, dict) else data
        attributes = [item for item in _as_list(rows) if isinstance(item, dict)]
        node_tree = [item for item in _as_list(tree) if isinstance(item, dict)]
        return {
            "nodeTree": node_tree,
            "attributes": attributes,
            "total": len(attributes),
        }

    def find_amr_status_defs(self) -> list[dict]:
        """AMR 状态映射（``amrStatus/page``），字段与 AmrStatusInfo.json 对齐。"""
        return normalize_amr_status_defs(
            self._page_all(
                f"{RCMS_WEB}/amrStatus/page",
                {
                    "amrStatusCode": "",
                    "amrStatusName": "",
                    "amrStatusTypeCode": "",
                    "sort": "",
                },
                page_size=500,
            )
        )

    # ------------------------------------------------------------------
    # 库位 / 货架（Portal /portal/subSystem/rcs/store/*）
    # ------------------------------------------------------------------
    def find_bin_types(self) -> list[dict]:
        """库位类型（store/binType 页面）。"""
        return self._page_all(
            f"{RCMS_WEB}/binType/page",
            {"binTypeCode": "", "binTypeName": "", "sort": ""},
            page_size=500,
        )

    def find_bins(self, map_code: str = "") -> list[dict]:
        """库位（store/bin 页面）；map_code 为空时返回全部。"""
        return self._page_all(
            f"{RCMS_WEB}/bin/page",
            {
                "binCode": "",
                "binName": "",
                "binTypeCode": "",
                "storageCode": "",
                "mapCode": map_code or "",
                "storageType": "",
                "singleFlag": "",
                "sort": "",
            },
            page_size=500,
        )

    def find_racks(self, map_code: str = "") -> list[dict]:
        """货架（store/rack 页面）；rackStructure 为货架结构 JSON 字符串。"""
        return self._page_all(
            f"{RCMS_WEB}/rack/page",
            {"rackCode": "", "mapCode": map_code or "", "rackCategory": "", "sort": ""},
            page_size=500,
        )

    def query_site_status(self, site_code: str = "", map_code: str = "") -> list[dict]:
        """站点实时状态（含绑定的料箱 carrierCode）。

        对应 RCS 4.x「库位状态」页的站点查询：
        ``/rcs/rtas/web/modelStatus/querySiteStatusInfo``。按站点查询时只返回
        1 条，避免一次拉取全量库位状态。
        """
        data = self._request(
            "POST",
            f"{RTAS_WEB}/modelStatus/querySiteStatusInfo",
            json_body={
                "siteCode": site_code or "",
                "siteName": "",
                "mapCode": map_code or "",
                "carrierCode": "",
                "sort": "",
                "sortOrder": "",
                "pageNum": 1,
                "pageSize": 10 if site_code else 5000,
            },
            timeout=max(self.timeout, 30.0),
        )
        items = data.get("data") if isinstance(data, dict) else data
        return [item for item in _as_list(items) if isinstance(item, dict)]

    # ------------------------------------------------------------------
    # 料箱 / 载具类型（Portal /portal/subSystem/rcs/carrier/*）
    # ------------------------------------------------------------------
    def find_pod_types(self) -> list[dict]:
        """料架（POD）类型（carrier/podType 页面）。"""
        return self._page_all(
            f"{RCMS_WEB}/podTypeInfo/page", {"sort": ""}, page_size=200
        )

    def find_box_types(self) -> list[dict]:
        """料箱（BOX）类型（carrier/boxType 页面）。"""
        return self._page_all(
            f"{RCMS_WEB}/boxTypeInfo/page", {"sort": ""}, page_size=200
        )

    def find_carrier_types(self) -> list[dict]:
        """载具类型（carrier/carrierType 页面）。"""
        return self._page_all(
            f"{RCMS_WEB}/carrierType/page", {"sort": ""}, page_size=200
        )

    def query_robot(self, amr_code: str) -> dict:
        """查询单台机器人实时状态（含 IP/坐标/电量）。

        对应 RTAS ``/rcs/rtas/api/robot/controller/robot/query``，
        属于只读接口，需要 ``X-lr-request-id`` 请求头。
        """
        data = self._request(
            "POST",
            "/rcs/rtas/api/robot/controller/robot/query",
            json_body={"singleRobotCode": amr_code},
        )
        return data if isinstance(data, dict) else {}

    def amr_control(
        self,
        request_msg: dict | str,
        map_code: str,
        content: str = "",
        channel: str = "monitor",
    ):
        """统一控制入口（MonitorClient 4.4 ``amrControl`` 报文）。

        外层请求 ``{"content", "mapCode", "requestMsg"}``，``requestMsg`` 为
        内层 JSON 字符串；``data`` 返回的是内层响应 JSON 字符串。

        通道：
        - ``monitor``：``/rcs/rtas/web/clientService/amrControl``（MonitorClient）
        - ``rtas_bs`` / ``rtas``：``/rcs/rtas/web/clientService/amrControlBS``（Web）
        - ``rcms``：``/rcs/rcms/web/clientService/amrControl``（旧兜底）
        """
        if isinstance(request_msg, (dict, list)):
            inner_text = json.dumps(
                request_msg, ensure_ascii=False, separators=(",", ":")
            )
        else:
            inner_text = str(request_msg or "")
        payload = {
            "content": str(content or ""),
            "mapCode": str(map_code or ""),
            "requestMsg": inner_text,
        }
        key = str(channel or "monitor").strip().lower()
        paths = {
            "monitor": f"{RTAS_WEB}/clientService/amrControl",
            "rtas_bs": f"{RTAS_WEB}/clientService/amrControlBS",
            "rtas": f"{RTAS_WEB}/clientService/amrControlBS",
            "rcms": f"{RCMS_WEB}/clientService/amrControl",
        }
        path = paths.get(key, paths["monitor"])
        return self._request(
            "POST",
            path,
            json_body=payload,
            timeout=max(self.timeout, 15.0),
        )

    def move_amr(
        self,
        amr_code: str,
        map_code: str,
        x_mm: int | str,
        y_mm: int | str,
        amr_category: str = "LMR",
        task_uid: str | None = None,
    ):
        """下发 MOVE_AMR 移动任务。

优先使用 MonitorClient 同款 RTAS ``amrControl`` 通道，失败时回退 Web 端
``amrControlBS``；返回解析后的内层响应（包含 code/message/task）。
"""
        payload = build_move_amr_payload(
            amr_code=amr_code,
            map_code=map_code,
            x_mm=x_mm,
            y_mm=y_mm,
            amr_category=amr_category,
            task_uid=task_uid,
        )
        errors: list[str] = []
        last_inner: dict | None = None
        for channel in ("monitor", "rtas_bs"):
            try:
                raw = self.amr_control(
                    payload["requestMsg"],
                    map_code,
                    payload["content"],
                    channel=channel,
                )
            except Exception as exc:
                errors.append(f"{channel}: {exc}")
                continue
            inner = parse_control_response(raw)
            if not inner:
                errors.append(f"{channel}: 返回结果为空")
                continue
            ok, detail = control_response_ok(inner)
            if ok:
                return inner
            last_inner = inner
            errors.append(f"{channel}: {detail}")
        if last_inner is not None:
            return last_inner
        raise Rcs4ApiError(
            "移动任务下发失败：" + ("；".join(errors) if errors else "无响应")
        )

    def pause_amr(
        self,
        amr_code: str,
        map_code: str = "",
        operation: int = 1,
    ):
        """暂停/继续 AMR。

        参考现场 HAR（``/portal/subSystem/rcs/control/amrControl``）::

            POST /rcs/rtas/web/amrMeddle/pauseAmr
            {"amrCode":"5069","mapCode":"BB","operation":1}

        ``operation=1`` 暂停，``operation=0`` 继续。属于控制接口，
        调用方必须先经过界面确认。
        """
        payload = {
            "amrCode": str(amr_code),
            "mapCode": map_code or str(cfg.get("rcms.map_code") or ""),
            "operation": int(operation),
        }
        return self._request(
            "POST",
            f"{RTAS_WEB}/amrMeddle/pauseAmr",
            json_body=payload,
            timeout=max(self.timeout, 15.0),
        )

    def free_amr(self, amr_code: str, map_code: str = ""):
        """释放 AMR（``/rcs/rtas/web/amrMeddle/freeAmr``）。

        参考 RCS 4.4 ``/portal/subSystem/rcs/control/amrControl`` 页面的
        「释放AGV」：报文只需 ``amrCode`` + ``mapCode``，两者均必填。

        属于控制接口，调用方必须先经过界面确认。
        """
        return self._request(
            "POST",
            f"{RTAS_WEB}/amrMeddle/freeAmr",
            json_body={
                "amrCode": str(amr_code),
                "mapCode": map_code or str(cfg.get("rcms.map_code") or ""),
            },
            timeout=max(self.timeout, 15.0),
        )

    def switch_elc_map(
        self,
        amr_code: str,
        map_code: str = "",
        new_map_code: str = "",
    ):
        """切换 AMR 使用的地图（``/rcs/rcms/web/amr/switchElcMap``）。

        参考 RCS 4.4 AMR 管理页的「切换地图」::

            POST /rcs/rcms/web/amr/switchElcMap
            {"codes":["5069"],"mapCode":"BB","newMapCode":"CC"}

        ``mapCode`` 为机器人当前地图，``newMapCode`` 为目标地图。属于控制
        接口，调用方必须先经过界面确认。
        """
        code = str(amr_code or "").strip()
        if not code:
            raise Rcs4ApiError("切换地图缺少 AMR 编号")
        new_code = str(new_map_code or "").strip()
        if not new_code:
            raise Rcs4ApiError("切换地图缺少目标地图")
        payload = {
            "codes": [code],
            "mapCode": map_code or str(cfg.get("rcms.map_code") or ""),
            "newMapCode": new_code,
        }
        return self._request(
            "POST",
            f"{RCMS_WEB}/amr/switchElcMap",
            json_body=payload,
            timeout=max(self.timeout, 15.0),
        )

    def lift_amr(
        self,
        amr_code: str,
        map_code: str = "",
        operation: int = 1,
    ):
        """举起/放下 AMR（Direct Control）。

        参考 RCS 4.4 ``/portal/subSystem/rcs/client`` 页面 AMR 详情：
        与移动共用 ``clientService/amrControlBS``，报文消息类型为
        ``DIRECT_CONTROL_AMR_REQ``；``operation=1`` 举起，``operation=2`` 放下。

        属于控制接口，调用方必须先经过界面确认。
        """
        payload = build_lift_amr_payload(
            amr_code=amr_code,
            map_code=map_code or str(cfg.get("rcms.map_code") or ""),
            operation=operation,
        )
        return self._request(
            "POST",
            f"{RTAS_WEB}/clientService/amrControlBS",
            json_body=payload,
            timeout=max(self.timeout, 15.0),
        )

    def cancel_task(
        self,
        task_uid: str,
        map_code: str = "",
        channel: str = "monitor",
    ):
        """取消 RCS 任务（``CANCEL_TASK_REQ``，MonitorClient 同款报文）。

        ``channel`` 支持 ``monitor``（RTAS amrControl，MonitorClient 主通道）、
        ``rtas``/``rtas_bs``（Web amrControlBS）与 ``rcms``（旧兜底）。
        需使用下发时返回的完整 ``taskUid``（含 ``_CLS`` 等后缀）。

        属于控制接口，调用方必须先经过界面确认。
        """
        uid = str(task_uid or "").strip()
        if not uid:
            raise Rcs4ApiError("取消任务缺少 taskUid")
        code = str(map_code or cfg.get("rcms.map_code") or "").strip()
        payload = build_cancel_task_payload(uid, code)
        return self.amr_control(
            payload["requestMsg"],
            code,
            payload["content"],
            channel=channel,
        )

    # ------------------------------------------------------------------
    # 任务
    # ------------------------------------------------------------------
    def find_task_status_map(self) -> dict[str, str]:
        data = self._request(
            "POST", f"{RTAS_WEB}/subTask/findTaskStatus", json_body={}
        )
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
        return {}

    def find_task_chains(
        self,
        *,
        page_num: int = 1,
        page_size: int = 20,
        amr_code: str = "",
        task_status: str = "",
        task_chain_code: str = "",
        create_time: list[str] | tuple[str, str] | None = None,
        sort: str = "",
    ) -> dict:
        payload = {
            "pageNum": page_num,
            "pageSize": page_size,
            "sort": sort,
        }
        if amr_code:
            payload["amrCode"] = amr_code
        if task_status != "":
            payload["taskStatus"] = str(task_status)
        if task_chain_code:
            payload["taskChainCode"] = task_chain_code
        if create_time and len(create_time) == 2:
            payload["createTime"] = [str(create_time[0]), str(create_time[1])]
        data = self._request(
            "POST", f"{RTAS_WEB}/taskChain/list", json_body=payload
        )
        if isinstance(data, dict):
            return {
                "total": _to_int(data.get("total"), 0),
                "data": [item for item in (data.get("data") or []) if isinstance(item, dict)],
            }
        return {"total": 0, "data": []}

    def find_sub_tasks(
        self,
        *,
        page_num: int = 1,
        page_size: int = 20,
        amr_code: str = "",
        task_status: str = "",
        sub_task_code: str = "",
        task_chain_code: str = "",
        business_key: str = "",
        sort: str = "",
    ) -> dict:
        payload = {
            "pageNum": page_num,
            "pageSize": page_size,
            "sort": sort,
        }
        if amr_code:
            payload["amrCode"] = amr_code
        if task_status != "":
            payload["taskStatus"] = str(task_status)
        if sub_task_code:
            payload["subTaskCode"] = sub_task_code
        if task_chain_code:
            payload["taskChainCode"] = task_chain_code
        if business_key:
            payload["businessKey"] = business_key
        data = self._request(
            "POST", f"{RTAS_WEB}/subTask/page", json_body=payload
        )
        if isinstance(data, dict):
            return {
                "total": _to_int(data.get("total"), 0),
                "data": [item for item in (data.get("data") or []) if isinstance(item, dict)],
            }
        return {"total": 0, "data": []}

    def find_sub_tasks_by_chain(self, task_chain_code: str) -> list[dict]:
        data = self._request(
            "POST",
            f"{RTAS_WEB}/subTask/getByTaskChainCode",
            json_body={"taskChainCode": task_chain_code},
        )
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            data = data["data"]
        if isinstance(data, dict):
            return [data]
        return [item for item in _as_list(data) if isinstance(item, dict)]

    # ------------------------------------------------------------------
    # 任务取消（RCS 4.x taskChain）
    # ------------------------------------------------------------------
    def get_cancel_type_map(self) -> dict[str, str]:
        """取消类型：CANCEL=软取消(回区域)，DROP=强制取消。"""
        data = self._request(
            "POST", f"{RTAS_WEB}/taskChain/getCancelTypeMap", json_body={}
        )
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def get_cancel_return_types(self) -> dict[str, str]:
        """软取消可选的返回任务流程。"""
        data = self._request(
            "POST", f"{RTAS_WEB}/taskChain/getReturnTypeMap", json_body={}
        )
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def get_cancel_reasons(self) -> dict[str, str]:
        """强制取消预设原因。"""
        data = self._request(
            "POST", f"{RTAS_WEB}/taskChain/getCancelReasonMap", json_body={}
        )
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def query_derive_relation_task(self, task_chain_codes: list[str]):
        """查询取消任务时会一并影响的关联任务。"""
        return self._request(
            "POST",
            f"{RTAS_WEB}/taskChain/queryDeriveRelationTask",
            json_body=[str(code) for code in task_chain_codes],
        )

    def query_task_chain_device_type(self, task_chain_codes: list[str]) -> dict:
        """任务是否涉及 CMR 车辆（isCMR）。"""
        data = self._request(
            "POST",
            f"{RTAS_WEB}/taskChain/queryDeviceType",
            json_body=[str(code) for code in task_chain_codes],
        )
        return data if isinstance(data, dict) else {}

    def cancel_task_chain(
        self,
        task_chain_codes: list[str],
        cancel_type: str = "CANCEL",
        area_code: str = "",
        return_task_type: str = "",
        reason: str = "",
        auto_handle_msg: int = 0,
        cancel_relation_task: int = 0,
    ):
        """取消 RCS 4.x 任务链。

        参考 RCS 4.4 Portal ``/portal/subSystem/rcs/job/taskChain`` 的
        ``taskChain/cancel``：返回值为失败任务列表，空列表表示全部提交成功。
        ``cancelType`` 取 ``CANCEL``（软取消，可带 areaCode/returnTaskType）
        或 ``DROP``（强制取消，可带 reason）。属于控制接口，调用方必须先
        经过界面确认。
        """
        codes = [str(code).strip() for code in task_chain_codes if str(code).strip()]
        if not codes:
            raise Rcs4ApiError("取消任务缺少 taskChainCode")
        kind = str(cancel_type or "CANCEL").strip().upper()
        if len(codes) > 1:
            # Portal 对多任务只允许强制取消
            kind = "DROP"
        payload = {
            "taskChainCodes": codes,
            "cancelType": kind,
            "autoHandleMsg": 1 if auto_handle_msg else 0,
            "cancelRelationTask": 1 if cancel_relation_task else 0,
        }
        if kind == "CANCEL":
            payload["areaCode"] = str(area_code or "")
            payload["returnTaskType"] = str(return_task_type or "")
        if reason:
            payload["reason"] = str(reason)
        return self._request(
            "POST",
            f"{RTAS_WEB}/taskChain/cancel",
            json_body=payload,
            timeout=max(self.timeout, 120.0),
        )

    # ------------------------------------------------------------------
    # 任务派发（Portal /portal/subSystem/rcs/control/taskDispatch）
    # ------------------------------------------------------------------
    def find_focus_processes(self, page_size: int = 500) -> list[dict]:
        """项目关注的流程定义（process 页面「项目关注」）。

        对应 ``processDefinition/page``，``focusFlag=1`` 即为项目关注；
        返回项的 ``key`` 是生成任务时要提交的英文任务类型，``name`` 是中文名。
        """
        payload = {
            "key": "",
            "name": "",
            "pageNum": 1,
            "pageSize": int(page_size or 500),
            "defTypes": [],
            "codeOrName": "",
            "sort": "updateTime desc",
            "focusFlag": 1,
            "deleteFlag": 0,
        }
        data = self._request(
            "POST", f"{RTAS_WEB}/processDefinition/page", json_body=payload
        )
        items = data.get("data") if isinstance(data, dict) else data
        return [item for item in _as_list(items) if isinstance(item, dict)]

    def bind_storage_carrier(self, payload: dict):
        """存储对象与搬运对象绑定/解绑（``schedule/bind``）。

        报文来自 taskDispatch 页面 ``storeQueryParams``：绑定类型
        ``invoke`` 取 BIND / UNBIND / UNION_BIND / UNION_UNBIND。
        属于控制接口，调用方必须先经过界面确认。
        """
        if not isinstance(payload, dict) or not payload:
            raise Rcs4ApiError("绑定参数为空")
        return self._request(
            "POST",
            f"{RTAS_WEB}/schedule/bind",
            json_body=payload,
            timeout=max(self.timeout, 15.0),
        )

    def submit_task(self, payload: dict):
        """生成任务（``schedule/submit``）。

        ``payload`` 为 SubmitParam：taskType + targetRoute 等；任务类型取
        项目关注流程的 ``key``。属于控制接口，调用方必须先经过界面确认。
        """
        if not isinstance(payload, dict) or not payload:
            raise Rcs4ApiError("任务参数为空")
        return self._request(
            "POST",
            f"{RTAS_WEB}/schedule/submit",
            json_body=payload,
            timeout=max(self.timeout, 30.0),
        )

    # ------------------------------------------------------------------
    # 报警
    # ------------------------------------------------------------------
    def find_alarm_logs(
        self,
        *,
        page_num: int = 1,
        page_size: int = 20,
        alarm_module: int = 1,
        **filters,
    ) -> dict:
        payload = {
            "alarmModule": alarm_module,
            "pageNum": page_num,
            "pageSize": page_size,
            "sort": "",
        }
        payload.update({k: v for k, v in filters.items() if v not in (None, "")})
        data = self._request(
            "POST", f"{RCMS_WEB}/alarmLog/page", json_body=payload
        )
        if isinstance(data, dict):
            return {
                "total": _to_int(data.get("total"), 0),
                "data": [item for item in (data.get("data") or []) if isinstance(item, dict)],
            }
        return {"total": 0, "data": []}

    def find_alarm_type_tree(self, alarm_module: int = 1) -> list[dict]:
        data = self._request(
            "GET",
            f"{RCMS_WEB}/alarmLog/alarmTypeTree",
            params={"alarmModule": alarm_module},
        )
        return [item for item in _as_list(data) if isinstance(item, dict)]

    def find_alarm_type_names(self, alarm_module: int = 1) -> dict[str, str]:
        """展平报警类型树 → {code: 名称}。"""
        result: dict[str, str] = {}

        def walk(nodes: list[dict]) -> None:
            for node in nodes:
                code = str(node.get("alarmTypeCode") or "")
                label = str(node.get("label") or "")
                if code:
                    result[code] = label
                children = node.get("children")
                if isinstance(children, list):
                    walk([item for item in children if isinstance(item, dict)])

        walk(self.find_alarm_type_tree(alarm_module))
        return result

    # ------------------------------------------------------------------
    # 设备类型
    # ------------------------------------------------------------------
    def find_device_types(self) -> dict[str, str]:
        data = self._request(
            "POST", f"{RTAS_WEB}/schedule/findDeviceType", json_body={}
        )
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
        return {}


def build_move_amr_payload(
    amr_code: str,
    map_code: str,
    x_mm: int | str,
    y_mm: int | str,
    amr_category: str = "LMR",
    task_uid: str | None = None,
) -> dict:
    """构造 RCS 4.x ``clientService/amrControlBS`` 的 MOVE_AMR 报文。

    参考现场 HAR（``/portal/subSystem/rcs/client`` 页面）::

        {"content": "AMR移动16771", "mapCode": "BB",
         "requestMsg": "{\"msgType\":\"TASK_REQ\",\"mapCode\":\"BB\",
                         \"task\":{\"taskUid\":\"...\",\"taskType\":\"MOVE_AMR\"},
                         \"amr\":{\"amrCategory\":\"LMR\",\"amrCode\":\"16771\"},
                         \"end\":{\"cooX\":\"379355\",\"cooY\":\"367870\"},
                         \"report\":{\"reportType\":\"\"}}"}
    """
    request_msg = {
        "msgType": "TASK_REQ",
        "mapCode": map_code,
        "task": {
            "taskUid": task_uid or uuid.uuid4().hex,
            "taskType": "MOVE_AMR",
        },
        "amr": {
            "amrCategory": amr_category or "LMR",
            "amrCode": amr_code,
        },
        "end": {
            "cooX": str(x_mm),
            "cooY": str(y_mm),
        },
        "report": {"reportType": ""},
    }
    return {
        "content": f"AMR移动{amr_code}",
        "mapCode": map_code,
        "requestMsg": json.dumps(request_msg, ensure_ascii=False, separators=(",", ":")),
    }


def build_cancel_task_payload(task_uid: str, map_code: str) -> dict:
    """构造 RCS 4.x 取消任务报文（``CANCEL_TASK_REQ``）。

    参考 MonitorClient 4.4.2 实测报文（``/amrControl``）::

        {"content": "AMR任务取消:<taskUid>", "mapCode": "BB",
         "requestMsg": "{\"data\":[{\"taskUid\":\"...\"}],
                         \"mapCode\":\"BB\",\"msgType\":\"CANCEL_TASK_REQ\"}"}

    ``taskUid`` 必须使用下发任务时返回的完整编号（MonitorClient 生成的
    任务带 ``_CLS`` 后缀，agvmon 下发的为 32 位十六进制）。
    """
    uid = str(task_uid or "").strip()
    request_msg = {
        "data": [{"taskUid": uid}],
        "mapCode": map_code,
        "msgType": "CANCEL_TASK_REQ",
    }
    return {
        "content": f"AMR任务取消:{uid}",
        "mapCode": map_code,
        "requestMsg": json.dumps(
            request_msg, ensure_ascii=False, separators=(",", ":")
        ),
    }


def build_lift_amr_payload(
    amr_code: str,
    map_code: str,
    operation: int = 1,
) -> dict:
    """构造 RCS 4.x 举起/放下报文（``clientService/amrControlBS``）。

    参考 RCS 4.4 客户端监控页面（``/portal/subSystem/rcs/client``）::

        {"content": "AMR举升16771", "mapCode": "BB",
         "requestMsg": "{\"msgType\":\"DIRECT_CONTROL_AMR_REQ\",
                         \"mapCode\":\"BB\",\"operation\":\"1\",
                         \"data\":[{\"amrCode\":\"16771\"}]}"}

    ``operation=1`` 举起，``operation=2`` 放下（报文内为字符串）。
    """
    op = "2" if str(operation).strip() == "2" else "1"
    action = "AMR举升" if op == "1" else "AMR下放"
    request_msg = {
        "msgType": "DIRECT_CONTROL_AMR_REQ",
        "mapCode": map_code,
        "operation": op,
        "data": [{"amrCode": str(amr_code)}],
    }
    return {
        "content": f"{action}{amr_code}",
        "mapCode": map_code,
        "requestMsg": json.dumps(request_msg, ensure_ascii=False, separators=(",", ":")),
    }


def build_sharemap_from_rcs4(map_json: dict) -> dict:
    """把 RCS 4.x 拓扑地图的区域转换为旧 MapComponent 使用的 MapRetCfg 结构。

    4.x 的 ``areaList[].attribute`` 通常为::

        {"areaCode": "2", "areaName": "2", "backColor": "#4cff8400",
         "areaShape": {"areaRect": [{"startX":..,"startY":..,"endX":..,"endY":..}]}}

    旧结构::

        {"MapRetCfg": {"MapRet": [{"Point": [...], "Area": {...}}], "RetName": [...]}}
    """
    map_ret: list[dict] = []
    ret_names: list[str] = []
    for area in map_json.get("areaList") or []:
        if not isinstance(area, dict):
            continue
        attr = area.get("attribute") if isinstance(area.get("attribute"), dict) else {}
        name = str(attr.get("areaName") or attr.get("areaCode") or "")
        if name:
            ret_names.append(name)
        shape = attr.get("areaShape") if isinstance(attr.get("areaShape"), dict) else {}
        rects = shape.get("areaRect") if isinstance(shape.get("areaRect"), list) else []
        color = _parse_area_color(str(attr.get("backColor") or ""))
        for rect in rects:
            if not isinstance(rect, dict):
                continue
            x1 = _to_float(rect.get("startX"))
            y1 = _to_float(rect.get("startY"))
            x2 = _to_float(rect.get("endX"))
            y2 = _to_float(rect.get("endY"))
            map_ret.append(
                {
                    "Point": [
                        {"@xpos": _fmt_coord(x1), "@ypos": _fmt_coord(y1)},
                        {"@xpos": _fmt_coord(x2), "@ypos": _fmt_coord(y1)},
                        {"@xpos": _fmt_coord(x2), "@ypos": _fmt_coord(y2)},
                        {"@xpos": _fmt_coord(x1), "@ypos": _fmt_coord(y2)},
                    ],
                    "Area": {
                        "@color_a": str(color[0]),
                        "@color_r": str(color[1]),
                        "@color_g": str(color[2]),
                        "@color_b": str(color[3]),
                    },
                }
            )
    return {"MapRetCfg": {"MapRet": map_ret, "RetName": ret_names}}


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _fmt_coord(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _parse_area_color(raw: str) -> tuple[int, int, int, int]:
    """解析 ``#AARRGGBB`` / ``#RRGGBB`` / ``#RRGGBBAA``，返回 (a, r, g, b)。"""
    text = str(raw or "").strip()
    if text.startswith("#"):
        text = text[1:]
    try:
        if len(text) == 8:
            return (
                int(text[0:2], 16),
                int(text[2:4], 16),
                int(text[4:6], 16),
                int(text[6:8], 16),
            )
        if len(text) == 6:
            return (
                255,
                int(text[0:2], 16),
                int(text[2:4], 16),
                int(text[4:6], 16),
            )
    except ValueError:
        pass
    return 255, 99, 102, 241


__all__ = [
    "Rcs4Api",
    "Rcs4ApiError",
    "build_cancel_task_payload",
    "build_move_amr_payload",
    "build_sharemap_from_rcs4",
    "control_response_ok",
    "extract_control_task_uid",
    "parse_control_response",
]
