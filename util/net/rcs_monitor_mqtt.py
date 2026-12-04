"""RCS 4.x 仓储绑定实时消息（MQTT/EMQX）。

MonitorClient 通过 ``/rcs/rtas/web/client/getMqttConfig`` 获取 EMQX 连接信息，
订阅 ``/rtas/status/info``（dataType=3 为站点/库位绑定变化）与
``/rcms/monitor/resource``。绑定消息示例::

    {"dataType":"3","data":{"bindType":"1","mapCode":"BB",
     "siteCode":"0388397BB0364095","carrierCode":"1001",
     "carrierCategory":"BOX","carrierDir":"0","strCarrierType":"2"},
     "dataBatch":[]}

本模块只维护内存中的绑定快照，连接失败不影响按站点查询的兜底逻辑。
"""

from __future__ import annotations

import json
import logging
import ssl
import threading
import time
import uuid

import paho.mqtt.client as mqtt

from util.net.rcs4_api import Rcs4Api

logger = logging.getLogger(__name__)

TOPICS = ("/rcms/monitor/resource", "/rtas/status/info")
# 监控客户端使用 32107；getMqttConfig 的 wsport 在不同登录方式下可能不同
FALLBACK_PORTS = (32107, 32109)
RECONNECT_DELAY = 30.0


class MonitorBindingFeed:
    """订阅 MQTT 绑定消息，维护 siteCode/binCode → carrier 的内存快照。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._bindings: dict[str, dict] = {}
        self._updated_at = 0.0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def ensure_started(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, name="rcs-binding-mqtt", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> dict[str, dict]:
        with self._lock:
            return {key: dict(value) for key, value in self._bindings.items()}

    @property
    def updated_at(self) -> float:
        with self._lock:
            return self._updated_at

    # ------------------------------------------------------------------
    # 消息处理
    # ------------------------------------------------------------------
    def _apply(self, raw: bytes) -> None:
        try:
            payload = json.loads(raw)
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        if str(payload.get("dataType")) != "3":
            return
        entries: list[dict] = []
        data = payload.get("data")
        if isinstance(data, dict):
            entries.append(data)
        batch = payload.get("dataBatch")
        if isinstance(batch, list):
            entries.extend(item for item in batch if isinstance(item, dict))

        now = time.time()
        with self._lock:
            for item in entries:
                key = str(item.get("binCode") or item.get("siteCode") or "").strip()
                if not key:
                    continue
                carrier = item.get("carrierCode")
                bind_type = str(item.get("bindType") or "")
                if (
                    bind_type == "0"
                    or not carrier
                    or str(carrier).strip().lower() in ("none", "null")
                ):
                    self._bindings.pop(key, None)
                    continue
                self._bindings[key] = {
                    "key": key,
                    "binCode": str(item.get("binCode") or ""),
                    "siteCode": str(item.get("siteCode") or ""),
                    "mapCode": str(item.get("mapCode") or ""),
                    "carrierCode": str(carrier).strip(),
                    "carrierCategory": item.get("carrierCategory"),
                    "carrierType": item.get("strCarrierType") or item.get("carrierType"),
                    "carrierDir": item.get("carrierDir"),
                    "bindType": bind_type,
                    "updatedAt": now,
                }
            self._updated_at = now

    # ------------------------------------------------------------------
    # 连接
    # ------------------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._session()
            except Exception as exc:
                logger.warning("绑定 MQTT 订阅失败: %s", exc)
            self._stop.wait(RECONNECT_DELAY)

    def _session(self) -> None:
        api = Rcs4Api(client_type="monitor")
        api.login()
        cfg = api.get_mqtt_config()
        host = str(cfg.get("ip") or "").strip()
        # 实测 EMQX JWT 需要用户名和密码都传 token
        token = str(cfg.get("password") or "").strip()
        if not host or not token:
            raise RuntimeError("MQTT 配置为空")

        ports: list[int] = []
        for value in (*FALLBACK_PORTS, cfg.get("wsport")):
            try:
                port = int(value)
            except (TypeError, ValueError):
                continue
            if port and port not in ports:
                ports.append(port)

        for port in ports:
            if self._stop.is_set():
                return
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"agvmon-{uuid.uuid4().hex[:12]}",
                protocol=mqtt.MQTTv311,
            )
            client.username_pw_set(token, token)
            client.tls_set(cert_reqs=ssl.CERT_NONE)
            client.tls_insecure_set(True)
            connected = threading.Event()

            def on_connect(c, userdata, flags, reason_code, properties):
                if str(reason_code) != "Success":
                    logger.warning("绑定 MQTT 连接被拒绝: %s", reason_code)
                    return
                for topic in TOPICS:
                    c.subscribe(topic, qos=1)
                logger.info("绑定 MQTT 已连接 %s:%s", host, port)
                connected.set()

            def on_disconnect(c, userdata, flags, reason_code, properties):
                connected.clear()

            client.on_connect = on_connect
            client.on_disconnect = on_disconnect
            client.on_message = lambda c, u, message: self._apply(message.payload)
            try:
                client.connect(host, port, keepalive=60)
            except Exception as exc:
                logger.debug("绑定 MQTT %s:%s 连接失败: %s", host, port, exc)
                continue
            client.loop_start()
            if not connected.wait(8):
                client.loop_stop()
                try:
                    client.disconnect()
                except Exception:
                    pass
                continue
            while connected.is_set() and not self._stop.is_set():
                time.sleep(1)
            client.loop_stop()
            try:
                client.disconnect()
            except Exception:
                pass
            return


_FEED: MonitorBindingFeed | None = None
_FEED_LOCK = threading.Lock()


def get_binding_feed() -> MonitorBindingFeed:
    global _FEED
    if _FEED is None:
        with _FEED_LOCK:
            if _FEED is None:
                _FEED = MonitorBindingFeed()
    return _FEED