"""AMR 实时激光轮廓（Laser OutLine）协议解析。

对应《MapStudioPro_AMR实时激光轮廓_逆向分析.md》：
  pcap/pcapng/原始 HKMV 流 -> HKMV 帧 -> SLAM_MAP_CLIENT_DATA_NEW
  -> 变长段 B(pObs) / C(pScan 点集) -> 每支激光的 (x, y) 轮廓点

抓包/流解析与纯协议解码，不依赖 FastAPI。
"""

from __future__ import annotations

import bisect
import math
import socket
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HKMV_MAGIC = b"HKMV"
HKMV_HDR_SIZE = 0x64
PAYLOAD_FIXED_SIZE = 0x2A4
ATTACH_SIZES = {0: 0, 1: 0x54, 2: 0x2A4}
MAX_FRAME_LEN = 0xF00000
OBS_SIZE = 0x38
SCREEN_SIZE = 0x16C
BOX3D_SIZE = 0x18
COLLISION_SIZE = 0x28

DEFAULT_STEP_MDEG = 250  # 未提供 CFG_LASER 时按 0.25° 步进猜测（实测抓包吻合）

SENSOR_TYPE_NAMES = {
    0: "pf-R2000",
    2: "hokuyo-ust20",
    4: "hokuyo-uam05",
    9: "sick-nano3",
    12: "livox-mid360",
}
SENSOR_TYPE_IDS = {v: k for k, v in SENSOR_TYPE_NAMES.items()}
SENSOR_COLORS = {
    0: "#00CED1",
    2: "#169DEC",
    4: "#169DEC",
    9: "#00aff0",
    12: "#F574ED",
}
FALLBACK_COLORS = [
    "#00CED1", "#FFB347", "#7B68EE", "#98F5FF", "#F574ED",
    "#AEFD00", "#FED175", "#FF7F7F", "#5A0F98", "#30766F",
]


def clz32(x: int) -> int:
    x &= 0xFFFFFFFF
    return 32 if x == 0 else 32 - x.bit_length()


def _idiv(a: int, b: int) -> int:
    """C 风格整数除法（向零截断），对应 SDK 的 range/1000 等换算。"""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


def _num(v: Any, default: float = 0.0) -> float:
    if v is None:
        return default
    if isinstance(v, bool):
        return float(int(v))
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return default


def _int(v: Any, default: int = 0) -> int:
    try:
        return int(round(_num(v, default)))
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- #
# 激光参数
# --------------------------------------------------------------------------- #

@dataclass
class LaserCfg:
    index: int = 0
    sample: int = 0
    range_mdeg: int = 0
    start_mdeg: int = 0
    end_mdeg: int = 0
    sensor_type: int = 0xFF
    sensor_name: str = ""
    usage: int = 0
    rssi_threshold: int = 0
    reflect_threshold: int = -1
    shift: int = 32
    uid: int = 0
    fps: int = 0
    seq: int = 1
    is_disorder: int = 0
    main_type: int = 0
    calib_x: float = 0.0       # mm
    calib_y: float = 0.0
    calib_z: float = 0.0
    calib_theta: float = 0.0   # deg
    calib_roll: float = 0.0
    calib_pitch: float = 0.0
    source: str = "default"
    # 派生量
    points_per_deg: float = 0.0
    span_deg: int = 0
    start_deg: int = 0
    end_deg: int = 0

    def finalize(self, sample_hint: int = 0) -> "LaserCfg":
        if self.sample <= 0:
            self.sample = max(1, sample_hint or 1)
        if self.range_mdeg <= 0:
            self.range_mdeg = self.sample * DEFAULT_STEP_MDEG
        if self.start_mdeg == 0 and self.end_mdeg == 0:
            half = _idiv(self.range_mdeg, 2)
            self.start_mdeg = -half
            self.end_mdeg = self.start_mdeg + self.range_mdeg
        self.shift = clz32(self.rssi_threshold)
        if self.range_mdeg:
            self.points_per_deg = self.sample * 1000.0 / self.range_mdeg
        self.span_deg = _idiv(self.range_mdeg, 1000)
        self.start_deg = _idiv(self.start_mdeg, 1000)
        self.end_deg = _idiv(self.end_mdeg, 1000)
        return self

    @property
    def color(self) -> str:
        return SENSOR_COLORS.get(self.sensor_type, FALLBACK_COLORS[self.index % len(FALLBACK_COLORS)])

    @property
    def type_name(self) -> str:
        return SENSOR_TYPE_NAMES.get(self.sensor_type, "未知")

    def to_json(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "sample": self.sample,
            "range_mdeg": self.range_mdeg,
            "start_mdeg": self.start_mdeg,
            "end_mdeg": self.end_mdeg,
            "range_deg": self.span_deg,
            "start_deg": self.start_deg,
            "end_deg": self.end_deg,
            "step_deg": round(1.0 / self.points_per_deg, 4) if self.points_per_deg else 0.0,
            "sensor_type": self.sensor_type,
            "sensor_type_name": self.type_name,
            "sensor_name": self.sensor_name,
            "rssi_threshold": self.rssi_threshold,
            "reflect_threshold": self.reflect_threshold,
            "shift": self.shift,
            "uid": self.uid,
            "fps": self.fps,
            "seq": self.seq,
            "calib": {
                "x": round(self.calib_x, 3),
                "y": round(self.calib_y, 3),
                "z": round(self.calib_z, 3),
                "theta": round(self.calib_theta, 3),
                "roll": round(self.calib_roll, 3),
                "pitch": round(self.calib_pitch, 3),
            },
            "color": self.color,
            "source": self.source,
        }


def default_cfg(index: int, sample: int) -> LaserCfg:
    return LaserCfg(index=index, sample=max(1, sample), source="default").finalize()


def parse_cfg_laser(text: str) -> dict[int, LaserCfg]:
    """解析 CFG_LASER JSON（或简化 lasers 列表），返回 {index: LaserCfg}。"""
    import json

    try:
        obj = json.loads(text)
    except Exception as e:
        raise ValueError(f"配置 JSON 解析失败：{e}") from e

    params: list[Any] | None = None
    if isinstance(obj, dict):
        if isinstance(obj.get("lasers"), list):
            params = obj["lasers"]
        elif isinstance(obj.get("param"), list):
            params = obj["param"]
        elif isinstance(obj.get("data"), list):
            for item in obj["data"]:
                if not isinstance(item, dict):
                    continue
                if item.get("paramType") == "CFG_LASER" or "param" in item:
                    if isinstance(item.get("param"), list):
                        params = item["param"]
                        break
    elif isinstance(obj, list):
        params = obj
    if not params:
        raise ValueError("未找到 CFG_LASER 的 param 列表")

    out: dict[int, LaserCfg] = {}
    for i, p in enumerate(params):
        if not isinstance(p, dict):
            continue
        st = p.get("sensor_type")
        if isinstance(st, str):
            sensor_type = SENSOR_TYPE_IDS.get(st.strip(), 0xFF)
        else:
            sensor_type = _int(st, 0xFF) & 0xFF
        seq_raw = _int(p.get("seq"), 0)
        reflect_raw = p.get("reflect_threshold")
        cfg = LaserCfg(
            index=i,
            sample=max(0, _int(p.get("sample"), 0)),
            range_mdeg=_int(p.get("range"), 0),
            start_mdeg=_int(p.get("start_angle"), 0),
            end_mdeg=_int(p.get("end_angle"), 0),
            sensor_type=sensor_type,
            sensor_name=str(p.get("sensor_name") or ""),
            usage=_int(p.get("usage"), 0),
            rssi_threshold=_int(p.get("rssi_threshold"), 0),
            reflect_threshold=-1 if reflect_raw is None else _int(reflect_raw, -1),
            uid=_int(p.get("uid"), 0),
            fps=_int(p.get("fps"), 0),
            seq=1 if seq_raw == 0 else -1,
            is_disorder=_int(p.get("is_disorder"), 0),
            main_type=_int(p.get("main_type"), 0),
            calib_x=_num(p.get("calib_x"), 0.0),
            calib_y=_num(p.get("calib_y"), 0.0),
            calib_z=_num(p.get("calib_z"), 0.0),
            calib_theta=_num(p.get("calib_theta"), 0.0) / 1000.0,
            calib_roll=_num(p.get("calib_roll"), 0.0) / 1000.0,
            calib_pitch=_num(p.get("calib_pitch"), 0.0) / 1000.0,
            source="config",
        )
        cfg.finalize()
        out[i] = cfg
    if not out:
        raise ValueError("CFG_LASER 中没有激光参数")
    return out


# --------------------------------------------------------------------------- #
# HKMV 拆帧
# --------------------------------------------------------------------------- #

def scan_frames(buf: bytes) -> list[tuple[int, bytes]]:
    """从连续字节流中切出所有 HKMV 帧，返回 [(offset, frame_bytes)]。"""
    out: list[tuple[int, bytes]] = []
    pos = 0
    n = len(buf)
    while pos < n:
        i = buf.find(HKMV_MAGIC, pos)
        if i < 0 or i + 8 > n:
            break
        flen = struct.unpack_from(">I", buf, i + 4)[0]
        if flen < HKMV_HDR_SIZE or flen > MAX_FRAME_LEN:
            pos = i + 4
            continue
        if i + flen > n:
            break
        out.append((i, buf[i:i + flen]))
        pos = i + flen
    return out


class HkmvFramer:
    """流式拆帧器：实时 TCP 流中增量切出完整 HKMV 帧。"""

    def __init__(self) -> None:
        self.buf = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        if not data:
            return []
        self.buf += data
        frames: list[bytes] = []
        while True:
            i = self.buf.find(HKMV_MAGIC)
            if i < 0:
                if len(self.buf) > 3:
                    del self.buf[:-3]
                break
            if i > 0:
                del self.buf[:i]
            if len(self.buf) < HKMV_HDR_SIZE:
                break
            flen = struct.unpack_from(">I", self.buf, 4)[0]
            if flen < HKMV_HDR_SIZE or flen > MAX_FRAME_LEN:
                del self.buf[:4]
                continue
            if len(self.buf) < flen:
                break
            frames.append(bytes(self.buf[:flen]))
            del self.buf[:flen]
        return frames


def frame_crc_ok(raw: bytes) -> bool | None:
    """校验 HKMV 头 0x20 校验和。

    文档公式（frame+0x64+0x2A4）在实测抓包上不匹配；实测数据的高 4 字节校验为
    LE32(pScan 起始处) XOR LE32(帧尾 4 字节)。两种规则都接受。
    """
    n = len(raw)
    if n < HKMV_HDR_SIZE or n < 4:
        return None
    want = struct.unpack_from(">I", raw, 0x20)[0]
    tail = struct.unpack_from("<I", raw, n - 4)[0]
    # 文档静态 attach_size
    off_doc = HKMV_HDR_SIZE + PAYLOAD_FIXED_SIZE
    if off_doc + 4 <= n:
        a = struct.unpack_from("<I", raw, off_doc)[0]
        if (a ^ tail) == want:
            return True
    # 实测：变长段 B 之后的 pScan 起点
    off_blob = HKMV_HDR_SIZE + PAYLOAD_FIXED_SIZE
    if off_blob + 4 <= n:
        b_cnt = struct.unpack_from(">I", raw, HKMV_HDR_SIZE + 0x2A0)[0]
        b_off = off_blob + b_cnt * OBS_SIZE
        if b_off + 4 <= n:
            a = struct.unpack_from("<I", raw, b_off)[0]
            if (a ^ tail) == want:
                return True
    return False


def is_laser_frame(raw: bytes) -> bool:
    if len(raw) < HKMV_HDR_SIZE + PAYLOAD_FIXED_SIZE:
        return False
    if raw[:4] != HKMV_MAGIC:
        return False
    if raw[0x0F] != 2:
        return False
    return True


# --------------------------------------------------------------------------- #
# 抓包文件解析（pcap / pcapng）与 TCP 流重组
# --------------------------------------------------------------------------- #

@dataclass
class RawStream:
    index: int
    src: str
    sport: int
    dst: str
    dport: int
    frames: list[tuple[float | None, bytes]] = field(default_factory=list)

    @property
    def label(self) -> str:
        if not self.src:
            return f"HKMV 原始流 #{self.index + 1}"
        return f"{self.src}:{self.sport} -> {self.dst}:{self.dport}"

    @property
    def key(self) -> str:
        if not self.src:
            return "raw"
        return f"{self.src}:{self.sport}>{self.dst}:{self.dport}"


def _iter_capture_packets(data: bytes):
    """产出 (timestamp_ms, linktype, packet_bytes)。"""
    if len(data) < 4:
        return
    magic_le = struct.unpack_from("<I", data, 0)[0]
    if magic_le in (0xA1B2C3D4, 0xA1B23C4D):
        nano = magic_le == 0xA1B23C4D
        if len(data) < 24:
            return
        linktype = struct.unpack_from("<I", data, 20)[0]
        off = 24
        while off + 16 <= len(data):
            ts_sec, ts_sub, incl, _orig = struct.unpack_from("<4I", data, off)
            off += 16
            pkt = data[off:off + incl]
            off += incl
            ts_ms = ts_sec * 1000.0 + ts_sub / (1e6 if nano else 1e3)
            yield ts_ms, linktype, pkt
        return
    if magic_le in (0xD4C3B2A1, 0x4D3CB2A1):
        nano = magic_le == 0x4D3CB2A1
        if len(data) < 24:
            return
        linktype = struct.unpack_from(">I", data, 20)[0]
        off = 24
        while off + 16 <= len(data):
            ts_sec, ts_sub, incl, _orig = struct.unpack_from(">4I", data, off)
            off += 16
            pkt = data[off:off + incl]
            off += incl
            ts_ms = ts_sec * 1000.0 + ts_sub / (1e6 if nano else 1e3)
            yield ts_ms, linktype, pkt
        return
    if magic_le == 0x0A0D0D0A:
        linktypes: list[int] = []
        resolutions: list[float] = []  # 每秒单位数
        endian = "<"
        off = 0
        n = len(data)
        while off + 12 <= n:
            btype, blen = struct.unpack_from(endian + "II", data, off)
            if blen < 12 or off + blen > n:
                break
            body = data[off + 8:off + blen - 4]
            if btype == 0x0A0D0D0A:  # SHB
                bor = body[:4]
                endian = "<" if bor == b"\x4d\x3c\x2b\x1a" else ">"
                if endian == ">":
                    btype, blen = struct.unpack_from(">II", data, off)
                    body = data[off + 8:off + blen - 4]
                linktypes = []
                resolutions = []
            elif btype == 0x00000001 and len(body) >= 8:  # IDB
                linktypes.append(struct.unpack_from(endian + "H", body, 0)[0])
                res = 1e6  # 默认微秒
                o = 8
                while o + 4 <= len(body):
                    code, olen = struct.unpack_from(endian + "HH", body, o)
                    o += 4
                    val = body[o:o + olen]
                    o += (olen + 3) // 4 * 4
                    if code == 0:
                        break
                    if code == 9 and olen >= 1:
                        v = val[0]
                        if v & 0x80:
                            res = float(2 ** (v & 0x7F))
                        else:
                            res = float(10 ** v)
                resolutions.append(res)
            elif btype == 0x00000006 and len(body) >= 20:  # EPB
                iface, ts_hi, ts_lo, cap, _orig = struct.unpack_from(endian + "5I", body, 0)
                raw_ts = (ts_hi << 32) | ts_lo
                res = resolutions[iface] if iface < len(resolutions) else 1e6
                ts_ms = raw_ts * 1000.0 / res
                pkt = body[20:20 + cap]
                lt = linktypes[iface] if iface < len(linktypes) else 1
                yield ts_ms, lt, pkt
            elif btype == 0x00000003 and len(body) >= 4:  # SPB
                orig = struct.unpack_from(endian + "I", body, 0)[0]
                pkt = body[4:4 + orig]
                lt = linktypes[0] if linktypes else 1
                yield None, lt, pkt
            off += blen


def _extract_ipv4_tcp(linktype: int, pkt: bytes):
    """返回 (src_ip, sport, dst_ip, dport, seq, payload) 或 None。"""
    if linktype == 1:  # Ethernet
        if len(pkt) < 14:
            return None
        et = struct.unpack_from(">H", pkt, 12)[0]
        off = 14
        while et == 0x8100 and len(pkt) >= off + 4:
            et = struct.unpack_from(">H", pkt, off + 2)[0]
            off += 4
        if et != 0x0800:
            return None
    elif linktype == 113:  # Linux SLL
        if len(pkt) < 16 or struct.unpack_from(">H", pkt, 14)[0] != 0x0800:
            return None
        off = 16
    elif linktype in (101, 228):  # raw IP
        off = 0
    elif linktype == 0:  # BSD null/loopback
        off = 4
    else:
        return None
    if len(pkt) < off + 20:
        return None
    vihl = pkt[off]
    if vihl >> 4 != 4:
        return None
    ihl = (vihl & 0x0F) * 4
    total = struct.unpack_from(">H", pkt, off + 2)[0]
    if pkt[off + 9] != 6:
        return None
    src_ip = socket.inet_ntoa(pkt[off + 12:off + 16])
    dst_ip = socket.inet_ntoa(pkt[off + 16:off + 20])
    tcp = off + ihl
    if len(pkt) < tcp + 20:
        return None
    sport, dport, seq = struct.unpack_from(">HHI", pkt, tcp)
    doff = (pkt[tcp + 12] >> 4) * 4
    ip_end = min(len(pkt), off + total) if total >= ihl else len(pkt)
    payload = pkt[tcp + doff:ip_end]
    return src_ip, sport, dst_ip, dport, seq, payload


def _reassemble_flow(chunks: list[tuple[int, float | None, bytes]]) -> tuple[bytes, list[tuple[int, float | None]]]:
    out = bytearray()
    marks: list[tuple[int, float | None]] = []
    next_seq: int | None = None
    for seq, ts, payload in chunks:
        if not payload:
            continue
        if next_seq is None:
            next_seq = seq
        if seq < next_seq:
            overlap = (next_seq - seq) & 0xFFFFFFFF
            if overlap >= len(payload):
                continue
            payload = payload[overlap:]
            seq = (seq + overlap) & 0xFFFFFFFF
        out += payload
        next_seq = (seq + len(payload)) & 0xFFFFFFFF
        marks.append((len(out), ts))
    return bytes(out), marks


def _frames_with_ts(buf: bytes, marks: list[tuple[int, float | None]]) -> list[tuple[float | None, bytes]]:
    if not marks:
        return [(None, raw) for _off, raw in scan_frames(buf)]
    ends = [m[0] for m in marks]
    out: list[tuple[float | None, bytes]] = []
    for off, raw in scan_frames(buf):
        idx = bisect.bisect_left(ends, off + len(raw))
        ts = marks[min(idx, len(marks) - 1)][1]
        out.append((ts, raw))
    return out


def extract_streams(data: bytes) -> list[RawStream]:
    """从 pcap / pcapng / 原始 HKMV 字节流中提取激光数据流。"""
    if not data:
        return []
    magic_le = struct.unpack_from("<I", data, 0)[0]
    is_capture = magic_le in (0xA1B2C3D4, 0xA1B23C4D, 0xD4C3B2A1, 0x4D3CB2A1, 0x0A0D0D0A)
    if not is_capture:
        frames = [(None, raw) for _off, raw in scan_frames(data)]
        frames = [(ts, raw) for ts, raw in frames if is_laser_frame(raw)]
        if not frames:
            return []
        return [RawStream(index=0, src="", sport=0, dst="", dport=0, frames=frames)]

    flows: dict[tuple[str, int, str, int], list[tuple[float | None, int, bytes]]] = {}
    for ts_ms, linktype, pkt in _iter_capture_packets(data):
        r = _extract_ipv4_tcp(linktype, pkt)
        if r is None:
            continue
        src, sport, dst, dport, seq, payload = r
        if not payload:
            continue
        key = (src, sport, dst, dport)
        flows.setdefault(key, []).append((ts_ms, seq, payload))

    streams: list[RawStream] = []
    for (src, sport, dst, dport), segs in flows.items():
        if not any(HKMV_MAGIC in pl for _ts, _seq, pl in segs[:64]):
            continue
        chunks = [(seq, ts, payload) for ts, seq, payload in segs]
        buf, marks = _reassemble_flow(chunks)
        if HKMV_MAGIC not in buf:
            continue
        frames = _frames_with_ts(buf, marks)
        frames = [(ts, raw) for ts, raw in frames if is_laser_frame(raw)]
        if not frames:
            continue
        streams.append(RawStream(index=0, src=src, sport=sport, dst=dst, dport=dport, frames=frames))

    streams.sort(key=lambda s: (s.frames[0][0] is None, s.frames[0][0] or 0.0))
    for i, s in enumerate(streams):
        s.index = i
    return streams


# --------------------------------------------------------------------------- #
# 负载解析
# --------------------------------------------------------------------------- #

def _parse_fixed(payload: bytes) -> dict[str, Any]:
    if len(payload) < PAYLOAD_FIXED_SIZE:
        raise ValueError(f"payload 长度 {len(payload)} 小于固定段 {PAYLOAD_FIXED_SIZE:#x}")
    u32 = lambda o: struct.unpack_from(">I", payload, o)[0]
    sub_count = min(u32(0x2C), 4)
    subs = [payload[0x30 + i * OBS_SIZE:0x30 + (i + 1) * OBS_SIZE] for i in range(sub_count)]
    body_raw = struct.unpack_from(">8i", payload, 0x13C)
    pose_x, pose_y, pose_yaw = struct.unpack_from(">3i", payload, 0x14)
    return {
        "f000": list(struct.unpack_from(">4I", payload, 0)),
        "u16_10": struct.unpack_from(">H", payload, 0x10)[0],
        "u16_12": struct.unpack_from(">H", payload, 0x12)[0],
        "pose": {"x": pose_x, "y": pose_y, "yaw_mdeg": pose_yaw},
        "sub_count": sub_count,
        "subs": subs,
        "f110": u32(0x110),
        "raw_114": payload[0x114:0x13C],
        "body_raw": list(body_raw),
        "f15c": u32(0x15C),
        "raw_160": payload[0x160:0x16C],
        "f16c": u32(0x16C),
        "g_cnt": u32(0x280),
        "f_cnt": u32(0x290),
        "e_cnt": u32(0x298),
        "d_cnt": u32(0x29C),
        "b_cnt": u32(0x2A0),
    }


def _parse_obstacles(raw: bytes, pose: dict[str, int]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    px, py, yaw_mdeg = pose.get("x", 0), pose.get("y", 0), pose.get("yaw_mdeg", 0)
    has_pose = (px != 0 or py != 0)
    th = math.radians(yaw_mdeg / 1000.0)
    c, s = math.cos(th), math.sin(th)
    for i in range(0, len(raw) - OBS_SIZE + 1, OBS_SIZE):
        vals = struct.unpack_from(">14i", raw, i)
        corners_world = [[vals[1], vals[2]], [vals[3], vals[4]], [vals[5], vals[6]], [vals[7], vals[8]]]
        item: dict[str, Any] = {
            "type": vals[0],
            "world": corners_world,
            "size": [vals[9], vals[10]],
        }
        if has_pose:
            local = []
            for x, y in corners_world:
                dx, dy = x - px, y - py
                local.append([round(dx * c + dy * s, 1), round(-dx * s + dy * c, 1)])
            item["local"] = local
        out.append(item)
    return out


def estimate_laser_calib(
    xs: list[float],
    ys: list[float],
    obstacles: list[dict[str, Any]],
) -> dict[str, float] | None:
    """根据车体系障碍物轮廓自动估计激光安装标定（传感器系 -> 车体系）。

    障碍物多边形来自地图坐标经机器人位姿变换，激光点来自传感器原始极坐标；
    两者之间存在安装偏移 (calib_x, calib_y, calib_theta)。这里用点到障碍物
    边线的稳健距离做由粗到细的刚体配准，返回 ``{"x", "y", "theta"}``
    （mm / mm / deg，变换公式与 ``_decode_segment`` 一致）。
    """
    try:
        import numpy as np
    except Exception:
        return None
    pts = [
        (x, y)
        for x, y in zip(xs, ys)
        if 250.0 * 250.0 <= x * x + y * y <= 6000.0 * 6000.0
    ]
    if len(pts) < 40:
        return None
    if len(pts) > 600:
        step = len(pts) / 600.0
        pts = [pts[int(i * step)] for i in range(600)]
    P = np.asarray(pts, dtype=np.float64)

    A: list[tuple[float, float]] = []
    B: list[tuple[float, float]] = []
    for ob in obstacles or []:
        poly = ob.get("local")
        if not poly or len(poly) < 2:
            continue
        n = len(poly)
        for i in range(n):
            ax, ay = poly[i]
            bx, by = poly[(i + 1) % n]
            if math.hypot(bx - ax, by - ay) >= 120.0:
                A.append((ax, ay))
                B.append((bx, by))
    if len(A) < 3:
        return None
    A_np = np.asarray(A, dtype=np.float64)
    B_np = np.asarray(B, dtype=np.float64)
    V = B_np - A_np
    L2 = (V * V).sum(axis=1)

    def evaluate(
        tx: float, ty: float, deg: float, pts_use: Any
    ) -> tuple[float, float, float]:
        th = math.radians(deg)
        c, s = math.cos(th), math.sin(th)
        q0 = pts_use[:, 0] * c - pts_use[:, 1] * s + tx
        q1 = pts_use[:, 0] * s + pts_use[:, 1] * c + ty
        w0 = q0[:, None] - A_np[None, :, 0]
        w1 = q1[:, None] - A_np[None, :, 1]
        t = (w0 * V[None, :, 0] + w1 * V[None, :, 1]) / L2[None, :]
        np.clip(t, 0.0, 1.0, out=t)
        d0 = w0 - t * V[None, :, 0]
        d1 = w1 - t * V[None, :, 1]
        dd = np.sqrt((d0 * d0 + d1 * d1).min(axis=1))
        score = float(np.minimum(dd, 250.0).mean()) - 0.6 * float((dd < 100.0).mean())
        return score, float((dd < 80.0).mean()), float(np.median(dd))

    # 粗搜索：先降采样点云，避免首帧卡顿
    sub = P[:: max(1, len(P) // 220)]
    best_score, best_params = None, (0.0, 0.0, 0.0)
    for tx in range(-300, 601, 150):
        for ty in range(-300, 301, 100):
            for deg in np.arange(-5.0, 5.01, 1.25):
                sc = evaluate(float(tx), float(ty), float(deg), sub)[0]
                if best_score is None or sc < best_score:
                    best_score = sc
                    best_params = (float(tx), float(ty), float(deg))

    # 由粗到细两轮精化（全量点）
    for pos_step, deg_step in ((50.0, 0.5), (15.0, 0.15)):
        tx0, ty0, d0 = best_params
        for tx in np.arange(tx0 - 2 * pos_step, tx0 + 2 * pos_step + 0.01, pos_step):
            for ty in np.arange(ty0 - 2 * pos_step, ty0 + 2 * pos_step + 0.01, pos_step):
                for deg in np.arange(d0 - 2 * deg_step, d0 + 2 * deg_step + 0.001, deg_step):
                    sc, _inl, _med = evaluate(float(tx), float(ty), float(deg), P)
                    if sc < best_score:
                        best_score = sc
                        best_params = (float(tx), float(ty), float(deg))

    tx, ty, deg = best_params
    _sc, inlier, median = evaluate(tx, ty, deg, P)
    _sc0, inlier0, _med0 = evaluate(0.0, 0.0, 0.0, P)
    if inlier < 0.42 or inlier - inlier0 < 0.12 or median > 80.0:
        return None
    return {
        "x": round(tx, 1),
        "y": round(ty, 1),
        "theta": round(deg, 3),
        "inlier": round(inlier, 3),
        "median": round(median, 1),
    }


def _split_segments(blob: bytes) -> list[list[int]]:
    """pScan 原始格式：各激光点集连续拼接，每段以 0x00000000 结尾。"""
    n = len(blob) // 4
    if n <= 0:
        return []
    words = struct.unpack_from(f"<{n}I", blob, 0)
    segments: list[list[int]] = []
    cur: list[int] = []
    for w in words:
        if w == 0:
            if cur:
                segments.append(cur)
                cur = []
        else:
            cur.append(w)
    if cur:
        segments.append(cur)
    return segments


def _parse_payload(payload: bytes) -> dict[str, Any]:
    fixed = _parse_fixed(payload)
    n = len(payload)
    b_cnt, d_cnt, e_cnt, f_cnt, g_cnt = (
        fixed["b_cnt"], fixed["d_cnt"], fixed["e_cnt"], fixed["f_cnt"], fixed["g_cnt"],
    )
    obs_len = b_cnt * OBS_SIZE
    tail = d_cnt * SCREEN_SIZE + e_cnt * BOX3D_SIZE + f_cnt * COLLISION_SIZE + g_cnt * BOX3D_SIZE
    blob_start = PAYLOAD_FIXED_SIZE + obs_len
    blob_end = n - tail
    if blob_start > n or blob_end < blob_start:
        raise ValueError("payload 长度与各段计数不一致")
    obs_raw = payload[PAYLOAD_FIXED_SIZE:blob_start]
    blob = payload[blob_start:blob_end]
    segments = _split_segments(blob)
    return {
        "fixed": fixed,
        "obs_raw": obs_raw,
        "segments": segments,
        "blob_bytes": len(blob),
        "counts": {
            "obs": b_cnt,
            "screen": d_cnt,
            "sensor_filter": e_cnt,
            "collision": f_cnt,
            "adjust_filter": g_cnt,
        },
    }


def summarize_frame(raw: bytes, ts_ms: float | None = None) -> dict[str, Any]:
    """轻量解析：帧头 + 固定段 + 各激光点数（不解点）。"""
    flen = len(raw)
    attach_type = raw[0x0F] if flen > 0x0F else 0
    hdr = {
        "frame_len": struct.unpack_from(">I", raw, 4)[0],
        "attach_type": attach_type,
        "hdr_ts1": struct.unpack_from(">I", raw, 0x10)[0],
        "hdr_ts2": struct.unpack_from(">I", raw, 0x18)[0],
        "crc_field": struct.unpack_from(">I", raw, 0x20)[0],
        "crc_ok": frame_crc_ok(raw),
    }
    payload = raw[HKMV_HDR_SIZE:]
    parsed = _parse_payload(payload)
    fixed = parsed["fixed"]
    return {
        "ts_ms": ts_ms,
        "hdr": hdr,
        "pose": fixed["pose"],
        "counts": parsed["counts"],
        "blob_bytes": parsed["blob_bytes"],
        "laser_counts": [len(seg) for seg in parsed["segments"]],
    }


def _decode_segment(words: list[int], cfg: LaserCfg) -> dict[str, Any]:
    n = len(words)
    f38 = cfg.points_per_deg
    a0, a1, a2 = cfg.span_deg, cfg.start_deg, cfg.end_deg
    linear = abs(a2 - a1 - a0) <= 0.01 and int(a0) != 0 and f38 > 0
    shift = cfg.shift & 31
    thr = cfg.reflect_threshold
    use_calib = not (
        cfg.calib_x == 0.0 and cfg.calib_y == 0.0 and cfg.calib_theta == 0.0
    )
    ct = cs = 0.0
    if use_calib:
        th = math.radians(cfg.calib_theta)
        ct, cs = math.cos(th), math.sin(th)

    xs: list[float] = []
    ys: list[float] = []
    refls: list[int] = []
    his: list[int] = []
    pi = math.pi

    for i, w in enumerate(words):
        dist = w & 0xFFFF
        if dist == 0 or dist == 0xFFFF:
            continue
        if f38 <= 0:
            continue
        ang = (a1 + i / f38) if linear else ((i - n / 2.0) / f38)
        rad = ang * pi / 180.0
        x = dist * math.cos(rad)
        y = dist * math.sin(rad)
        if use_calib:
            x, y = cfg.calib_x + x * ct - y * cs, cfg.calib_y + x * cs + y * ct
        raw_refl = (w >> 24) & 0xFF
        if thr > 0:
            hi_val = w >> shift
            if hi_val >= thr:
                his.append(len(xs))
        xs.append(round(x, 1))
        ys.append(round(y, 1))
        refls.append(raw_refl)
    return {"count": n, "valid": len(xs), "x": xs, "y": ys, "refl": refls, "hi": his}


def decode_frame(
    raw: bytes,
    frame_index: int,
    ts_ms: float | None = None,
    start_ms: float | None = None,
    cfg_map: dict[int, LaserCfg] | None = None,
) -> dict[str, Any]:
    """完整解码一帧为前端可绘制数据（机器人局部坐标系，单位 mm）。"""
    cfg_map = cfg_map or {}
    payload = raw[HKMV_HDR_SIZE:]
    parsed = _parse_payload(payload)
    fixed = parsed["fixed"]

    body: list[list[int]] = []
    br = fixed["body_raw"]
    for i in range(0, 8, 2):
        if br[i] or br[i + 1]:
            body.append([br[i], br[i + 1]])

    segments = parsed["segments"]
    lasers: list[dict[str, Any]] = []
    lasers_meta: list[dict[str, Any]] = []
    for idx, words in enumerate(segments):
        cfg = cfg_map.get(idx)
        if cfg is None:
            cfg = default_cfg(idx, len(words))
        decoded = _decode_segment(words, cfg)
        decoded["index"] = idx
        lasers.append(decoded)
        lasers_meta.append(cfg.to_json())

    obstacles = _parse_obstacles(parsed["obs_raw"], fixed["pose"])
    pose = fixed["pose"]
    out = {
        "frame": frame_index,
        "ts_ms": ts_ms,
        "t_ms": (ts_ms - start_ms) if (ts_ms is not None and start_ms is not None) else None,
        "hdr": {
            "frame_len": struct.unpack_from(">I", raw, 4)[0],
            "attach_type": raw[0x0F],
            "hdr_ts1": struct.unpack_from(">I", raw, 0x10)[0],
            "hdr_ts2": struct.unpack_from(">I", raw, 0x18)[0],
            "crc_ok": frame_crc_ok(raw),
        },
        "pose": {
            "x": pose["x"],
            "y": pose["y"],
            "yaw": round(pose["yaw_mdeg"] / 1000.0, 3),
        },
        "body": body,
        "lasers": lasers,
        "lasers_meta": lasers_meta,
        "obstacles": obstacles,
        "counts": parsed["counts"],
        "blob_bytes": parsed["blob_bytes"],
    }
    return out


def build_cfg_map(
    discovered_samples: list[int],
    cfg_map: dict[int, LaserCfg] | None = None,
) -> dict[int, LaserCfg]:
    cfg_map = cfg_map or {}
    out: dict[int, LaserCfg] = {}
    for i, sample in enumerate(discovered_samples):
        if i in cfg_map:
            out[i] = cfg_map[i]
        else:
            out[i] = default_cfg(i, sample or 1)
    # 配置里多出的激光也保留（可能后续帧出现）
    for i, cfg in cfg_map.items():
        if i not in out:
            out[i] = cfg
    return out


def parse_capture(data: bytes) -> list[RawStream]:
    return extract_streams(data)


def read_capture_bytes(path: str | Path) -> bytes:
    return Path(path).read_bytes()
