"""AMR 实时激光轮廓（Laser OutLine）WebSocket 接口。

浏览器通过 ``/ws/laser-outline?host=<IP>&port=9011`` 建立连接：
1. 复用 RoboLink 新协议（探测 9000 → TLS 9002 登录）拿到 usrId；
2. 通过 msgType 0x500010 发送 ``PARAM_PCLOUD_SENSOR_DATA`` 启动请求，取得激光数据端口；
3. 连接机器人激光数据端口，按 HKMV -> SLAM_MAP_CLIENT_DATA_NEW 实时解析并推送每帧轮廓。
启动失败时会回退为直连端口（机器人已由其他客户端开启推流时可用）。

客户端可发送 ``{"type":"config","content":"<CFG_LASER JSON>"}`` 覆盖默认激光参数。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from typing import Any

import orjson
from fastapi import WebSocket, WebSocketDisconnect

from util.codec import laser_outline as codec
from util.core.logger import logger

CONNECT_TIMEOUT = 5.0
REQUEST_TIMEOUT = 5.0
READ_TIMEOUT = 15.0
MAX_LASER_PORT = 65535

MSG_JSON_REQUEST = 0x500010
PARAM_SENSOR_DATA = "PARAM_PCLOUD_SENSOR_DATA"
SENSOR_DATA_KEY = "PARAM_SLAM_SENSOR_DATA_FORMAT"
DEFAULT_ATTACH_SIZE = 676
DEFAULT_SEND_INTERVAL = 200


async def _ws_send(websocket: WebSocket, lock: asyncio.Lock, obj: dict[str, Any]) -> None:
    text = orjson.dumps(obj).decode("utf-8")
    async with lock:
        await websocket.send_text(text)


def _status(state: str, message: str = "") -> dict[str, Any]:
    return {"type": "status", "state": state, "message": message}


def _start_scan_blocking(
    host: str,
    uids: list[int],
    send_interval: int,
    attach_size: int,
) -> dict[str, Any]:
    """登录机器人并通过 JSON 请求启动激光传感器数据流，返回数据端口等信息。"""
    from util.net import agv_control as ac

    probe = ac.probe_agv(host, timeout=REQUEST_TIMEOUT)
    if probe.get("protocol") != "new":
        raise RuntimeError(f"机器人协议不支持新协议激光流（protocol={probe.get('protocol')!r}）")
    challenge = probe.get("challenge")
    if not challenge:
        raise RuntimeError("机器人探测响应缺少 challenge")

    sess = ac.AgvControlSession(host, protocol="new", auto_reconnect=False)
    try:
        local_ip = ac.detect_local_ip(host, sess._tls_port, sess._local_ip_override)
        login_json = ac.build_new_login_json(
            sess.username, sess.password, challenge, sess._client_info, local_ip
        )
        sock = sess._tls_connect()
        try:
            sock.settimeout(REQUEST_TIMEOUT)
            sock.sendall(ac.build_new_login_frame(login_json))
            frame = ac.recv_frame40(sock)
        finally:
            with contextlib.suppress(Exception):
                sock.close()
        login_resp = json.loads(ac.decode_text(frame["payload"]))
        err = int(login_resp.get("errCode", login_resp.get("errcode", 0)) or 0)
        if err != 0:
            extra = (
                login_resp.get("errinfo")
                or login_resp.get("errInfo")
                or login_resp.get("msg")
                or ""
            )
            raise RuntimeError(f"机器人登录失败 errCode={err} {extra}".strip())
        usr_id = int(login_resp.get("usrid", 0) or 0)
        if usr_id == 0:
            raise RuntimeError("登录响应缺少 usrId")

        request = {
            "data": [
                {
                    PARAM_SENSOR_DATA: {
                        "key": SENSOR_DATA_KEY,
                        "uids": [int(u) for u in uids],
                        "attach_type": 2,
                        "attach_size": int(attach_size),
                        "send_interval": int(send_interval),
                    }
                }
            ]
        }
        payload_text = json.dumps(request, separators=(",", ":"))
        req = sess._tls_connect()
        try:
            req.settimeout(REQUEST_TIMEOUT)
            req.sendall(
                ac.frame40(
                    MSG_JSON_REQUEST,
                    user_id=usr_id,
                    payload=payload_text.encode("utf-8"),
                    seq=0,
                    version=1,
                )
            )
            reply = ac.recv_frame40(req)
        finally:
            with contextlib.suppress(Exception):
                req.close()
        reply_text = ac.decode_text(reply["payload"])
        try:
            reply_obj = json.loads(reply_text)
        except Exception as e:
            raise RuntimeError(f"启动响应不是 JSON：{reply_text[:160]}") from e
        # result 可能是 [{key, errCode, port}] 或 [{PARAM_PCLOUD_SENSOR_DATA: [{key, errCode, port}]}]
        result = reply_obj.get("result") if isinstance(reply_obj, dict) else None
        candidates: list[dict[str, Any]] = []
        if isinstance(result, list):
            for entry in result:
                if not isinstance(entry, dict):
                    continue
                if entry.get("key") == PARAM_SENSOR_DATA:
                    candidates.append(entry)
                for val in entry.values():
                    if isinstance(val, dict):
                        candidates.append(val)
                    elif isinstance(val, list):
                        candidates.extend(x for x in val if isinstance(x, dict))
        for item in candidates:
            if item.get("key") != PARAM_SENSOR_DATA:
                continue
            err_code = int(item.get("errCode", item.get("errcode", 0)) or 0)
            port = int(item.get("port", 0) or 0)
            if err_code != 0:
                raise RuntimeError(f"启动激光数据流失败 errCode={err_code}")
            if port <= 0:
                raise RuntimeError("启动激光数据流响应缺少 port")
            return {"port": port, "usr_id": usr_id, "reply": reply_text}
        raise RuntimeError(f"启动激光数据流响应无法识别：{reply_text[:200]}")
    finally:
        with contextlib.suppress(Exception):
            sess.close()


def _parse_uids(raw: str) -> list[int]:
    out: list[int] = []
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(int(part))
        except ValueError:
            continue
    return out


async def laser_outline_stream_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    send_lock = asyncio.Lock()
    host = (websocket.query_params.get("host") or "").strip()
    raw_port = websocket.query_params.get("port") or "9011"
    raw_uids = websocket.query_params.get("uids") or ""
    raw_interval = websocket.query_params.get("interval") or str(DEFAULT_SEND_INTERVAL)
    skip_start = websocket.query_params.get("start") in ("0", "false", "no")

    try:
        port = int(raw_port)
    except ValueError:
        port = 0
    try:
        send_interval = max(10, int(raw_interval))
    except ValueError:
        send_interval = DEFAULT_SEND_INTERVAL
    uids = _parse_uids(raw_uids)

    if not host or not (0 < port <= MAX_LASER_PORT):
        await _ws_send(websocket, send_lock, _status("error", "主机或端口无效"))
        with contextlib.suppress(Exception):
            await websocket.close()
        return

    await _ws_send(
        websocket,
        send_lock,
        _status("connecting", f"正在连接机器人 {host} …"),
    )

    data_port = port
    started_by_us = False
    start_error = ""
    if not skip_start:
        await _ws_send(
            websocket,
            send_lock,
            _status("connecting", f"已连接 {host}，正在登录并启动激光数据流…"),
        )
        try:
            info = await asyncio.wait_for(
                asyncio.to_thread(
                    _start_scan_blocking,
                    host,
                    uids,
                    send_interval,
                    DEFAULT_ATTACH_SIZE,
                ),
                timeout=12.0,
            )
            data_port = int(info.get("port") or port)
            started_by_us = True
        except Exception as e:  # noqa: BLE001
            start_error = str(e)
            logger.warning(f"启动激光数据流失败，回退直连 {host}:{port}：{start_error}")

    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, data_port), timeout=CONNECT_TIMEOUT
        )
    except Exception as e:  # noqa: BLE001
        msg = f"连接激光数据端口 {host}:{data_port} 失败：{e}"
        if start_error:
            msg += f"（启动请求失败：{start_error}）"
        logger.warning(f"激光轮廓实时连接失败 {host}:{data_port}: {e}")
        await _ws_send(websocket, send_lock, _status("error", msg))
        with contextlib.suppress(Exception):
            await websocket.close()
        return

    await _ws_send(
        websocket,
        send_lock,
        _status(
            "connected",
            f"已连接 {host}:{data_port}（数据流已启动），等待激光数据…"
            if started_by_us
            else f"已连接 {host}:{data_port}，等待激光数据…",
        ),
    )

    cfg_map: dict[int, codec.LaserCfg] = {}
    auto_state: dict[str, Any] = {"cfgs": {}, "tries": {}}
    frame_index = 0

    async def read_loop() -> None:
        nonlocal frame_index
        framer = codec.HkmvFramer()
        first_frame = True
        first_timeout = READ_TIMEOUT if started_by_us else 4.0
        while True:
            try:
                data = await asyncio.wait_for(
                    reader.read(65536), timeout=first_timeout if first_frame else READ_TIMEOUT
                )
            except asyncio.TimeoutError:
                msg = (
                    f"接收超时（{first_timeout:.0f}s 未收到机器人数据，"
                    "请确认机器人激光流已开启）"
                )
                if start_error and first_frame:
                    msg += f"；启动请求失败：{start_error}"
                await _ws_send(websocket, send_lock, _status("error", msg))
                return
            except (asyncio.CancelledError, GeneratorExit):
                raise
            except Exception as e:  # noqa: BLE001
                await _ws_send(websocket, send_lock, _status("error", f"读取数据失败：{e}"))
                return
            if not data:
                await _ws_send(websocket, send_lock, _status("closed", "机器人已关闭激光数据连接"))
                return

            for raw in framer.feed(data):
                if not codec.is_laser_frame(raw):
                    continue
                ts_ms = time.time() * 1000.0
                eff_cfg = {**auto_state["cfgs"], **cfg_map}
                try:
                    frame = codec.decode_frame(raw, frame_index, ts_ms, None, eff_cfg)
                except Exception as e:  # noqa: BLE001
                    logger.debug(f"激光轮廓帧解析失败：{e}")
                    continue
                # 未提供 CFG_LASER 时，根据障碍物轮廓自动估计激光安装标定
                updated = False
                for laser in frame.get("lasers") or []:
                    idx = laser["index"]
                    if idx in cfg_map or idx in auto_state["cfgs"]:
                        continue
                    if auto_state["tries"].get(idx, 0) >= 8:
                        continue
                    auto_state["tries"][idx] = auto_state["tries"].get(idx, 0) + 1
                    est = await asyncio.to_thread(
                        codec.estimate_laser_calib,
                        laser["x"],
                        laser["y"],
                        frame.get("obstacles") or [],
                    )
                    if not est:
                        continue
                    auto_cfg = codec.LaserCfg(
                        index=idx,
                        sample=max(1, laser["count"]),
                        source="auto",
                        calib_x=est["x"],
                        calib_y=est["y"],
                        calib_theta=est["theta"],
                    ).finalize()
                    auto_state["cfgs"][idx] = auto_cfg
                    updated = True
                    logger.info(
                        f"激光 {idx} 自动标定对齐 x={est['x']}mm y={est['y']}mm "
                        f"θ={est['theta']}° inlier={est['inlier']} median={est['median']}mm"
                    )
                if updated:
                    try:
                        frame = codec.decode_frame(
                            raw,
                            frame_index,
                            ts_ms,
                            None,
                            {**auto_state["cfgs"], **cfg_map},
                        )
                    except Exception as e:  # noqa: BLE001
                        logger.debug(f"激光轮廓帧重新解析失败：{e}")
                        continue
                frame["type"] = "frame"
                frame["live"] = True
                frame["first"] = first_frame
                if first_frame:
                    first_frame = False
                    await _ws_send(
                        websocket,
                        send_lock,
                        _status("connected", f"实时接收中 · {host}:{data_port}"),
                    )
                frame_index += 1
                try:
                    await _ws_send(websocket, send_lock, frame)
                except (WebSocketDisconnect, RuntimeError):
                    return
                except Exception:
                    return

    async def control_loop() -> None:
        nonlocal cfg_map
        while True:
            try:
                raw_msg = await websocket.receive_text()
            except WebSocketDisconnect:
                return
            except Exception:
                return
            try:
                msg = json.loads(raw_msg)
            except Exception:
                continue
            if not isinstance(msg, dict):
                continue
            mtype = msg.get("type")
            if mtype == "config":
                text = str(msg.get("content") or "").strip()
                try:
                    cfg_map = codec.parse_cfg_laser(text) if text else {}
                except ValueError as e:
                    await _ws_send(
                        websocket,
                        send_lock,
                        {"type": "config_ack", "ok": False, "message": str(e)},
                    )
                    continue
                auto_state["cfgs"].clear()
                auto_state["tries"].clear()
                lasers = [cfg_map[i].to_json() for i in sorted(cfg_map)]
                await _ws_send(
                    websocket,
                    send_lock,
                    {
                        "type": "config_ack",
                        "ok": True,
                        "applied": bool(text),
                        "lasers": lasers,
                    },
                )
            elif mtype == "ping":
                await _ws_send(
                    websocket, send_lock, {"type": "pong", "ts": time.time() * 1000.0}
                )

    read_task = asyncio.create_task(read_loop())
    ctrl_task = asyncio.create_task(control_loop())
    try:
        done, pending = await asyncio.wait(
            {read_task, ctrl_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*pending)
        with contextlib.suppress(Exception):
            done.pop().result()
    finally:
        with contextlib.suppress(Exception):
            writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        with contextlib.suppress(Exception):
            await websocket.close()
