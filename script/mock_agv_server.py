#!/usr/bin/env python3
"""测试用 AGV 模拟后端（RoboLink 协议）。

模拟一台可被「AGV 控制」页面连接的小车，默认支持新协议：
    TCP 9000：协议探测（返回挑战包）
    TLS 9002：登录 + 控制长连接（HKMV 帧 + JSON）

也支持旧协议测试（--protocol old）：
    TCP 9000：探测 + HMAC 登录；TCP 8060：长连接注册 + AGV 回连本机端口

用法：
    uv run python script/mock_agv_server.py
    uv run python script/mock_agv_server.py --protocol old
    uv run python script/mock_agv_server.py --host 0.0.0.0 --robot-id 1001
    uv run python script/mock_agv_server.py --user admin --password Hik@456++

默认账号密码与 config.toml 的 [agv_control] 一致：admin / Hik@456++。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import queue
import socket
import ssl
import struct
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from util.net.agv_control import (  # noqa: E402
    HEADER_LEN,
    MAGIC,
    MOVE_STOP_CAR0,
    MOVE_STOP_CAR1,
    MSG_LEGACY_HEARTBEAT,
    MSG_LEGACY_LONG_CONNECT,
    MSG_LEGACY_LOGOUT,
    MSG_NEW_AVD,
    MSG_NEW_CONNECT,
    MSG_NEW_EMERGENCY,
    MSG_NEW_EXECUTE,
    MSG_NEW_GET_CAP,
    MSG_NEW_GET_STATUS,
    MSG_NEW_HEARTBEAT,
    MSG_NEW_LOGIN,
    MSG_PROBE,
    build_new_json_frame,
    frame40,
    parse_challenge_payload,
    recv_frame40,
)

CERT_DIR = ROOT / "certs" / "agv"


def now() -> str:
    return time.strftime("%H:%M:%S")


def log(msg: str) -> None:
    print(f"[{now()}] {msg}", flush=True)


def send_first(sock: socket.socket, payload: bytes) -> None:
    sock.sendall(MAGIC + struct.pack(">I", 8 + len(payload)) + payload)


def recv_first(sock: socket.socket) -> bytes:
    head = b""
    while len(head) < 8:
        chunk = sock.recv(8 - len(head))
        if not chunk:
            raise ConnectionError("socket closed")
        head += chunk
    if head[:4] != MAGIC:
        raise ValueError(f"bad magic: {head[:4]!r}")
    total = struct.unpack_from(">I", head, 4)[0]
    data = b""
    while len(data) < total - 8:
        chunk = sock.recv(total - 8 - len(data))
        if not chunk:
            raise ConnectionError("socket closed")
        data += chunk
    return data


def local_ips() -> list[str]:
    ips: list[str] = []
    try:
        for item in socket.gethostbyname_ex(socket.gethostname())[2]:
            if item not in ips and not item.startswith("127."):
                ips.append(item)
    except Exception:
        pass
    for probe_host in ("223.5.5.5", "8.8.8.8", "10.255.255.255"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.settimeout(0.5)
            s.connect((probe_host, 80))
            ip = s.getsockname()[0]
            if ip and ip not in ips and not ip.startswith("127."):
                ips.append(ip)
            break
        except Exception:
            continue
        finally:
            s.close()
    return ips


def hmac_md5_b64(data: bytes, challenge_b64: str) -> bytes:
    key = base64.b64decode(challenge_b64)
    return hmac.new(key, data, hashlib.md5).digest()


class MockState:
    def __init__(self, robot_id: str, agv_type: str, battery: int):
        self.robot_id = robot_id
        self.agv_type = agv_type
        self.battery = battery
        self.x = 0.0
        self.y = 0.0
        self.theta = 0.0
        self.vel_x = 0
        self.vel_y = 0
        self.omg = 0
        self.avd = True
        self.estop = False
        self.status_seq = 0
        self.motion_frames = 0
        self.command_count = 0
        self.lock = threading.Lock()
        self.control_socks: set[socket.socket] = set()
        self.send_locks: dict[int, threading.Lock] = {}

    def send_control(self, sock: socket.socket, msg_type: int, text: str = "") -> bool:
        lock = self.send_locks.setdefault(id(sock), threading.Lock())
        try:
            with lock:
                sock.sendall(build_new_json_frame(66, msg_type, text))
            return True
        except Exception:
            return False

    def broadcast_heartbeat(self) -> None:
        while True:
            time.sleep(2.0)
            with self.lock:
                socks = list(self.control_socks)
            payload = json.dumps({"secondary_confirm": "1"})
            for sock in socks:
                if not self.send_control(sock, MSG_NEW_HEARTBEAT, payload):
                    with self.lock:
                        self.control_socks.discard(sock)


class MockNewAgv:
    def __init__(self, args, state: MockState):
        self.args = args
        self.state = state
        self.stop = False
        self.challenge = base64.b64encode(b"mock-agv-challenge-01234567").decode()
        self.status_queue: queue.Queue = queue.Queue(maxsize=1)

    # ---- 端口监听 ----
    def serve_probe(self) -> None:
        s = self._listen(self.args.probe_port)
        log(f"探测端口已监听 TCP {self.args.host}:{self.args.probe_port}")
        s.settimeout(0.5)
        while not self.stop:
            try:
                conn, addr = s.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._probe_conn, args=(conn, addr), daemon=True).start()
        s.close()

    def serve_tls(self) -> None:
        cert = CERT_DIR / "kclient.cert.pem"
        key = CERT_DIR / "kclient.key.pem"
        if not cert.exists() or not key.exists():
            log(f"错误：找不到 TLS 证书 {cert} / {key}")
            return
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        try:
            ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
        except ssl.SSLError:
            pass
        ctx.load_cert_chain(str(cert), str(key))
        s = self._listen(self.args.tls_port)
        log(f"TLS 控制端口已监听 {self.args.host}:{self.args.tls_port}")
        s.settimeout(0.5)
        while not self.stop:
            try:
                conn, addr = s.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(
                target=self._tls_conn, args=(conn, ctx, addr), daemon=True
            ).start()
        s.close()

    def _listen(self, port: int) -> socket.socket:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.args.host, port))
        s.listen(16)
        return s

    # ---- 9000 探测 ----
    def _challenge_payload(self, legacy: bool = False) -> bytes:
        payload = bytearray(68)
        payload[0:4] = bytes([0, 0, 0 if legacy else 1, 1 if legacy else 7])
        ch = self.challenge.encode()
        payload[4 : 4 + len(ch)] = ch
        return bytes(payload)

    def _probe_conn(self, conn: socket.socket, addr) -> None:
        try:
            conn.settimeout(3)
            frame = recv_frame40(conn)
            if frame["msg_type"] != MSG_PROBE:
                return
            send_first(conn, self._challenge_payload(legacy=False))
            log(f"收到协议探测 {addr[0]} -> 新协议 v7")
        except Exception as exc:  # noqa: BLE001
            log(f"探测连接异常: {exc}")
        finally:
            conn.close()

    # ---- TLS 9002 登录 + 控制 ----
    def _tls_conn(self, raw: socket.socket, ctx: ssl.SSLContext, addr) -> None:
        conn = None
        try:
            raw.settimeout(5)
            conn = ctx.wrap_socket(raw, server_side=True)
            conn.settimeout(1.0)
            while not self.stop:
                try:
                    frame = recv_frame40(conn)
                except socket.timeout:
                    continue
                except Exception:
                    break
                msg_type = frame["msg_type"]
                payload = frame["payload"]
                if msg_type == MSG_NEW_LOGIN:
                    if not self._login(conn, payload, addr):
                        break
                    continue
                with self.state.lock:
                    is_control = conn in self.state.control_socks
                if not is_control and msg_type == MSG_NEW_CONNECT:
                    code = self._check_login_payload(payload) if False else None
                    with self.state.lock:
                        self.state.control_socks.add(conn)
                    log(f"控制连接建立 {addr[0]} -> robot_id={self.state.robot_id}")
                    resp = json.dumps(
                        {
                            "robot_id": self.state.robot_id,
                            "agv_type": self.state.agv_type,
                            "msg_param": [{"code": "0", "errinfo": ""}],
                        },
                        ensure_ascii=False,
                    )
                    self.state.send_control(conn, MSG_NEW_CONNECT, resp)
                    continue
                self._handle_control(conn, msg_type, payload)
        except Exception as exc:  # noqa: BLE001
            if not isinstance(exc, (ConnectionError, OSError, ssl.SSLError)):
                log(f"TLS 连接异常: {type(exc).__name__}: {exc}")
        finally:
            with self.state.lock:
                self.state.control_socks.discard(conn) if conn is not None else None
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass

    def _login(self, conn: socket.socket, payload: bytes, addr) -> bool:
        try:
            obj = json.loads(payload.decode("gb2312", "replace"))
            challenge = obj.get("challenge", "")
            expected_user = base64.b64encode(
                hmac_md5_b64(self.args.user.encode(), challenge)
            ).decode()
            expected_pass = base64.b64encode(
                hmac_md5_b64(self.args.password.encode(), challenge)
            ).decode()
        except Exception as exc:  # noqa: BLE001
            resp = json.dumps({"errCode": 4096, "errinfo": str(exc), "usrid": 0})
            conn.sendall(build_new_json_frame(0, MSG_NEW_LOGIN, resp))
            return False
        if obj.get("username") != expected_user or obj.get("password") != expected_pass:
            log(f"登录失败 {addr[0]}：账号或密码错误")
            resp = json.dumps(
                {"errCode": 4097, "errinfo": "wrong username/password", "usrid": 0}
            )
            conn.sendall(build_new_json_frame(0, MSG_NEW_LOGIN, resp))
            return False
        log(f"登录成功 {addr[0]} -> usrId=66")
        resp = json.dumps(
            {"client_ip": obj.get("client_ip", addr[0]), "errCode": 0, "usrid": 66}
        )
        conn.sendall(build_new_json_frame(66, MSG_NEW_LOGIN, resp))
        return True

    def _capability_json(self) -> str:
        return json.dumps(
            {
                "robot_id": self.state.robot_id,
                "lan_type": "0",
                "chassis_cap": {
                    "drive_type": "1",
                    "speed_param": [
                        {"name": "low", "value": 300, "max": 2},
                        {"name": "middle", "value": 600, "max": 4},
                        {"name": "high", "value": 1000, "max": 8},
                    ],
                },
                "execute_cap": [],
                "msg_param": [{"code": "0", "errinfo": ""}],
            },
            ensure_ascii=False,
        )

    def _status_json(self) -> str:
        with self.state.lock:
            self.state.status_seq += 1
            data = {
                "robot_id": self.state.robot_id,
                "seq": self.state.status_seq,
                "battery": self.state.battery,
                "position": {"x": round(self.state.x, 1), "y": round(self.state.y, 1)},
                "theta": round(self.state.theta, 2),
                "velocity": {
                    "vel_x": self.state.vel_x,
                    "vel_y": self.state.vel_y,
                    "omg": self.state.omg,
                },
                "avd": self.state.avd,
                "estop": self.state.estop,
                "status_cap": [
                    {"base_tag_name": "电量", "value": f"{self.state.battery}%"},
                    {"base_tag_name": "状态", "value": "急停" if self.state.estop else "正常"},
                    {"base_tag_name": "避障", "value": "开" if self.state.avd else "关"},
                ],
            }
        return json.dumps(data, ensure_ascii=False)

    def _handle_control(self, conn: socket.socket, msg_type: int, payload: bytes) -> None:
        if msg_type == MSG_NEW_HEARTBEAT:
            return
        if msg_type == MSG_NEW_GET_CAP:
            self.state.send_control(conn, MSG_NEW_GET_CAP, self._capability_json())
            return
        if msg_type == MSG_NEW_GET_STATUS:
            self.state.send_control(conn, MSG_NEW_GET_STATUS, self._status_json())
            return
        if msg_type == MSG_NEW_EXECUTE:
            text = payload.decode("utf-8", "replace")
            try:
                obj = json.loads(text)
            except Exception:
                obj = {}
            param = (obj.get("msg_param") or [{}])[0]
            cmd_type = param.get("cmd_type", "")
            with self.state.lock:
                self.state.command_count += 1
                if cmd_type == "PARAM_CHASSIS":
                    self.state.motion_frames += 1
                    self.state.vel_x = int(float(param.get("vel_x", 0) or 0))
                    self.state.vel_y = int(float(param.get("vel_y", 0) or 0))
                    self.state.omg = int(float(param.get("omg", 0) or 0))
                    moving = self.state.vel_x or self.state.vel_y or self.state.omg
                    self.state.estop = False if not moving else self.state.estop
                    if self.state.motion_frames <= 3 or self.state.motion_frames % 20 == 0:
                        log(
                            f"运动 {'vx=%s vy=%s omg=%s' % (self.state.vel_x, self.state.vel_y, self.state.omg)}"
                        )
                else:
                    log(f"能力指令 {cmd_type} {param}")
            reply = json.dumps({"msg_param": [{"code": "0", "errinfo": "OK"}]})
            self.state.send_control(conn, MSG_NEW_EXECUTE, reply)
            return
        if msg_type == MSG_NEW_EMERGENCY:
            with self.state.lock:
                self.state.estop = True
                self.state.vel_x = self.state.vel_y = self.state.omg = 0
            log("收到急停 PARAM_EMERGE_STOP")
            self.state.send_control(conn, MSG_NEW_EMERGENCY, "")
            return
        if msg_type == MSG_NEW_AVD:
            text = payload.decode("utf-8", "replace")
            try:
                param = (json.loads(text).get("msg_param") or [{}])[0]
                opt = str(param.get("opt_type", "1"))
                with self.state.lock:
                    self.state.avd = opt != "0"
            except Exception:
                pass
            log(f"AVD 开关 -> {'开' if self.state.avd else '关'}")
            self.state.send_control(
                conn,
                MSG_NEW_AVD,
                json.dumps({"msg_param": [{"code": "0", "errinfo": "OK"}]}),
            )
            return
        log(f"收到未知 msgType={msg_type} len={len(payload)}")


class MockOldAgv:
    """旧协议模拟：9000 探测 + HMAC 登录，8060 控制与 AGV 回连。"""

    def __init__(self, args, state: MockState):
        self.args = args
        self.state = state
        self.stop = False
        self.challenge = base64.b64encode(b"mock-old-challenge-012345").decode()
        self.user_id = 7
        self.run_callbacks: list[socket.socket] = []

    def _listen(self, port: int) -> socket.socket:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.args.host, port))
        s.listen(16)
        return s

    def _challenge_payload(self) -> bytes:
        payload = bytearray(68)
        payload[0:4] = bytes([0, 0, 0, 1])  # res2=0 -> 旧协议
        ch = self.challenge.encode()
        payload[4 : 4 + len(ch)] = ch
        return bytes(payload)

    def serve_9000(self) -> None:
        s = self._listen(self.args.probe_port)
        log(f"旧协议探测/登录端口已监听 {self.args.host}:{self.args.probe_port}")
        while not self.stop:
            try:
                conn, addr = s.accept()
            except OSError:
                break
            threading.Thread(target=self._conn_9000, args=(conn, addr), daemon=True).start()
        s.close()

    def _conn_9000(self, conn: socket.socket, addr) -> None:
        try:
            conn.settimeout(3)
            frame = recv_frame40(conn)
            if frame["msg_type"] == MSG_PROBE:
                send_first(conn, self._challenge_payload())
            while True:
                head = b""
                while len(head) < 8:
                    chunk = conn.recv(8 - len(head))
                    if not chunk:
                        return
                    head += chunk
                total = struct.unpack_from(">I", head, 4)[0]
                rest = b""
                while len(rest) < total - 8:
                    chunk = conn.recv(total - 8 - len(rest))
                    if not chunk:
                        return
                    rest += chunk
                raw = head + rest
                if total == 64:
                    h_user = raw[16:32]
                    h_pass = raw[48:64]
                    ok = h_user == hmac_md5_b64(
                        self.args.user.encode(), self.challenge
                    ) and h_pass == hmac_md5_b64(self.args.password.encode(), self.challenge)
                    resp = bytearray(24)
                    if ok:
                        struct.pack_into(">III", resp, 0, 0, 0, self.user_id)
                        log(f"旧协议登录成功 {addr[0]} -> usrId={self.user_id}")
                    else:
                        struct.pack_into(">III", resp, 0, 1, 1, 0)
                        log(f"旧协议登录失败 {addr[0]}")
                    send_first(conn, bytes(resp))
                    if not ok:
                        return
                elif total == 40:
                    send_first(conn, self._challenge_payload())
        except Exception:
            pass
        finally:
            conn.close()

    def serve_8060(self) -> None:
        s = self._listen(self.args.legacy_port)
        log(f"旧协议控制端口已监听 {self.args.host}:{self.args.legacy_port}")
        while not self.stop:
            try:
                conn, addr = s.accept()
            except OSError:
                break
            threading.Thread(target=self._conn_8060, args=(conn, addr), daemon=True).start()
        s.close()

    def _conn_8060(self, cli: socket.socket, addr) -> None:
        agv = None
        try:
            cli.settimeout(3)
            frame = recv_frame40(cli)
            if frame["msg_type"] != MSG_LEGACY_LONG_CONNECT:
                return
            payload = frame["payload"]
            local_ip = socket.inet_ntoa(payload[0:4])
            local_port = struct.unpack_from(">I", payload, 4)[0]
            resp = bytearray(48)
            struct.pack_into(
                ">IIBB2xII6s2xIH",
                resp,
                0,
                frame["msg_type"],
                frame["seq"],
                1,
                0,
                self.user_id,
                0,
                b"\x00" * 6,
                0,
                0,
            )
            send_first(cli, bytes(resp))
            log(f"旧协议长连接注册 {addr[0]}，回连 {local_ip}:{local_port}")
            agv = socket.create_connection((local_ip, local_port), timeout=4)
            agv.settimeout(0.5)
            self.run_callbacks.append(agv)
            with self.state.lock:
                self.state.control_socks.add(agv)
            vehicle = bytearray(16)
            vehicle[0] = 0
            vehicle[1] = 1
            vehicle[2] = 1 if self.state.avd else 0
            struct.pack_into(">I", vehicle, 4, 3)
            struct.pack_into(">I", vehicle, 8, 1000)
            agv.sendall(frame40(1, user_id=self.user_id, seq=0, payload=bytes(vehicle)))
            threading.Thread(target=self._rx_agv, args=(agv,), daemon=True).start()
            threading.Thread(target=self._rx_cli, args=(cli,), daemon=True).start()
            threading.Thread(target=self._heartbeat, args=(agv,), daemon=True).start()
        except Exception as exc:  # noqa: BLE001
            log(f"旧协议控制异常: {exc}")
            try:
                cli.close()
            except Exception:
                pass
            if agv is not None:
                try:
                    agv.close()
                except Exception:
                    pass

    def _heartbeat(self, agv: socket.socket) -> None:
        hb = frame40(2, user_id=self.user_id, seq=0, payload=bytes(40))
        while not self.stop:
            try:
                agv.sendall(hb)
            except Exception:
                return
            time.sleep(1.0)

    def _rx_agv(self, agv: socket.socket) -> None:
        try:
            while not self.stop:
                try:
                    frame = recv_frame40(agv)
                except socket.timeout:
                    continue
                except Exception:
                    break
                msg_type = frame["msg_type"]
                payload = frame["payload"]
                if msg_type == MSG_LEGACY_HEARTBEAT:
                    continue
                if msg_type == MSG_LEGACY_LOGOUT:
                    log("旧协议客户端注销")
                    break
                if msg_type in (MOVE_STOP_CAR0, MOVE_STOP_CAR1):
                    with self.state.lock:
                        self.state.vel_x = self.state.vel_y = self.state.omg = 0
                    log(f"旧协议停止 msgType={msg_type}")
                elif msg_type in (257, 258, 259, 769, 770, 771):
                    if len(payload) >= 24:
                        vx, vy, rot = struct.unpack_from(">iii", payload, 4)
                        with self.state.lock:
                            self.state.vel_x, self.state.vel_y, self.state.omg = vx, vy, rot
                            self.state.motion_frames += 1
                            if self.state.motion_frames <= 3 or self.state.motion_frames % 20 == 0:
                                log(f"旧协议运动 msgType={msg_type} vx={vx} vy={vy} rot={rot}")
                elif 0x520 <= msg_type <= 0x524:
                    value = payload[2] if len(payload) >= 3 else 0
                    log(f"旧协议执行器 0x{msg_type:x} value={value}")
                else:
                    log(f"旧协议收到 msgType={msg_type} len={len(payload)}")
        except Exception:
            pass

    def _rx_cli(self, cli: socket.socket) -> None:
        try:
            while not self.stop:
                try:
                    frame = recv_frame40(cli)
                except socket.timeout:
                    continue
                except Exception:
                    break
                log(f"旧协议短命令 msgType={frame['msg_type']} (0x{frame['msg_type']:x})")
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="测试用 AGV 模拟后端")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--probe-port", type=int, default=9000, help="探测/登录端口")
    parser.add_argument("--tls-port", type=int, default=9002, help="新协议 TLS 端口")
    parser.add_argument("--legacy-port", type=int, default=8060, help="旧协议控制端口")
    parser.add_argument("--protocol", choices=("new", "old"), default="new", help="模拟协议")
    parser.add_argument("--robot-id", default="1001", help="模拟车号 robot_id")
    parser.add_argument("--agv-type", default="CTU", help="模拟车型 agv_type")
    parser.add_argument("--battery", type=int, default=86, help="模拟电量百分比")
    parser.add_argument("--user", default="admin", help="控制登录用户名")
    parser.add_argument("--password", default="Hik@456++", help="控制登录密码")
    args = parser.parse_args()

    state = MockState(args.robot_id, args.agv_type, args.battery)
    threading.Thread(target=state.broadcast_heartbeat, daemon=True).start()

    if args.protocol == "new":
        server = MockNewAgv(args, state)
        threading.Thread(target=server.serve_probe, daemon=True).start()
        threading.Thread(target=server.serve_tls, daemon=True).start()
    else:
        server = MockOldAgv(args, state)
        threading.Thread(target=server.serve_9000, daemon=True).start()
        threading.Thread(target=server.serve_8060, daemon=True).start()

    print("=" * 60, flush=True)
    print("测试 AGV 模拟后端已启动", flush=True)
    print(f"  协议: {args.protocol}   车号: {args.robot_id}   车型: {args.agv_type}", flush=True)
    print(f"  登录账号: {args.user} / {args.password}", flush=True)
    if args.protocol == "new":
        print(f"  端口: 探测 TCP {args.probe_port} / 控制 TLS {args.tls_port}", flush=True)
    else:
        print(f"  端口: 探测登录 TCP {args.probe_port} / 控制 TCP {args.legacy_port}", flush=True)
    print("  可连接地址：127.0.0.1（本机）", flush=True)
    for ip in local_ips():
        print(f"            {ip}", flush=True)
    print("  按 Ctrl+C 停止", flush=True)
    print("=" * 60, flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        server.stop = True
        print("\n已停止测试 AGV 模拟后端", flush=True)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())