"""外部激光日志解析：小车 .hiklog 与 SLM_* 原始扫描日志。

输出统一为回放用元信息 + 紧凑二进制：
    times  f32[n]        相对 start_ms 的毫秒偏移
    poses  f32[n, 3]     世界坐标 mm + 朝向 rad；无位姿时为 0
    beams  u16[n, beams] 每束距离 mm（0 / >=50000 视为无效）
"""

from __future__ import annotations

import math
import re
import struct
from datetime import datetime
from pathlib import Path

import numpy as np

from util.codec.hiklog_core import (
    HIK_MAGIC,
    ChunkStream,
    HiklogError,
    Schema,
    decode_json_bytes,
    read_schema_record,
)
from util.logs import parse_agvlog

SLM_MARK = b"### DATA ###"
INVALID_DIST_MM = 50000

# hiklog 记录类型（由文件内 schema 记录定义）
_KIND_DATE = 3
_KIND_TIME = 2
_KIND_SRC_TS = 1001
_KIND_SRC_DATA = 1003
_KIND_FLC_OUT = 999

_SLM_HEADER_SIZE = 736


class LaserLogError(ValueError):
    """日志无法解析。"""


# --------------------------------------------------------------------------- #
# 检测 / 通用工具
# --------------------------------------------------------------------------- #

def detect_type(path: str | Path) -> str:
    """识别日志类型，返回 ``hiklog`` 或 ``slm``。"""
    p = Path(path)
    try:
        with open(p, "rb") as fh:
            head = fh.read(8192)
    except OSError as e:
        raise LaserLogError(f"读取文件失败：{e}")

    if SLM_MARK in head and head.lstrip(b"\xef\xbb\xbf\r\n\t ").startswith(b"{"):
        return "slm"
    if head[:4] in (b"$AGV", b"#AGV"):
        try:
            with open(p, "rb") as fh:
                for i, chunk in enumerate(parse_agvlog.iter_chunks(fh)):
                    if b"sensor_info" in chunk:
                        return "hiklog"
                    if i >= 3:
                        break
        except Exception:
            pass
    if head.lstrip(b"\xef\xbb\xbf\r\n\t ").startswith(b"{"):
        if SLM_MARK in head:
            return "slm"
        raise LaserLogError("JSON 头缺少 ### DATA ### 分隔符，不是受支持的 SLM 日志")
    raise LaserLogError("无法识别的激光日志格式（支持 .hiklog 与 SLM_*）")


def _decode_json(raw: bytes) -> dict:
    try:
        return decode_json_bytes(raw)
    except HiklogError as e:
        raise LaserLogError(str(e))


def _parse_dt_epoch_ms(text: str, fmt: str) -> float | None:
    try:
        return datetime.strptime(text, fmt).timestamp() * 1000.0
    except ValueError:
        return None


def _median_step(times: np.ndarray, fallback_ms: float) -> float:
    if len(times) > 1:
        d = np.diff(times)
        d = d[d > 0]
        if len(d):
            return float(np.median(d))
    return float(fallback_ms)


# --------------------------------------------------------------------------- #
# 边界估算 / 打包
# --------------------------------------------------------------------------- #

def _compute_bounds(
    poses: np.ndarray,
    beams: np.ndarray,
    nb: int,
    start_deg: float,
    step_deg: float,
    extrinsics: dict | None,
    pose_valid: bool,
) -> list[int] | None:
    """抽样把几帧激光投到世界坐标，估计数据覆盖范围（mm）。"""
    n = len(beams)
    if n == 0 or nb == 0:
        return None
    sample_idx = np.unique(
        np.linspace(0, n - 1, min(n, 160), dtype=np.int64)
    )
    angles = np.deg2rad(start_deg + np.arange(nb, dtype=np.float64) * step_deg)
    ca = np.cos(angles).astype(np.float32)
    sa = np.sin(angles).astype(np.float32)
    xs: list[np.ndarray] = []
    ys: list[np.ndarray] = []
    for i in sample_idx:
        b = beams[i]
        mask = (b > 0) & (b < INVALID_DIST_MM)
        if not mask.any():
            continue
        d = b[mask].astype(np.float32)
        if pose_valid:
            px, py, th = (float(poses[i, 0]), float(poses[i, 1]), float(poses[i, 2]))
            if extrinsics:
                ex = float(extrinsics.get("x_mm", 0.0))
                ey = float(extrinsics.get("y_mm", 0.0))
                et = float(extrinsics.get("theta_rad", 0.0))
                lx = px + math.cos(th) * ex - math.sin(th) * ey
                ly = py + math.sin(th) * ex + math.cos(th) * ey
                lth = th + et
            else:
                lx, ly, lth = px, py, th
        else:
            lx = ly = lth = 0.0
        ct, st = math.cos(lth), math.sin(lth)
        cm = ca[mask]
        sm = sa[mask]
        xs.append(lx + d * (ct * cm - st * sm))
        ys.append(ly + d * (st * cm + ct * sm))
    if not xs:
        if pose_valid:
            px = poses[:, 0]
            py = poses[:, 1]
            return [
                int(np.floor(px.min())) - 1000,
                int(np.floor(py.min())) - 1000,
                int(np.ceil(px.max())) + 1000,
                int(np.ceil(py.max())) + 1000,
            ]
        return None
    ax = np.concatenate(xs)
    ay = np.concatenate(ys)
    return [
        int(math.floor(np.percentile(ax, 1))),
        int(math.floor(np.percentile(ay, 1))),
        int(math.ceil(np.percentile(ax, 99))),
        int(math.ceil(np.percentile(ay, 99))),
    ]


def _pack_blob(rel_times: np.ndarray, poses: np.ndarray, beams: np.ndarray) -> bytes:
    t = np.ascontiguousarray(rel_times, dtype="<f4")
    p = np.ascontiguousarray(poses, dtype="<f4").reshape(-1, 3)
    b = np.ascontiguousarray(beams, dtype="<u2")
    return t.tobytes() + p.tobytes() + b.tobytes()


# --------------------------------------------------------------------------- #
# hiklog
# --------------------------------------------------------------------------- #

def _schema_roles(schemas: dict[int, Schema]) -> dict[str, int | None]:
    """按 schema 名称/字段定位各类记录，不依赖固定 topic id。"""
    roles: dict[str, int | None] = {
        "date": None,
        "time": None,
        "sensor_ts": None,
        "local_ts": None,
        "data": None,
        "flc": None,
    }
    for sid, sch in schemas.items():
        nm = sch.name
        fields = [str(f) for f in (sch.fields or [])]
        if nm == "date" and roles["date"] is None:
            roles["date"] = sid
        elif nm == "time" and roles["time"] is None:
            roles["time"] = sid
        elif nm == "flc_out" and roles["flc"] is None:
            roles["flc"] = sid
        elif nm == "src":
            if "sensor_ts" in fields and roles["sensor_ts"] is None:
                roles["sensor_ts"] = sid
            elif "local_ts" in fields and roles["local_ts"] is None:
                roles["local_ts"] = sid
            elif "data" in fields and roles["data"] is None:
                roles["data"] = sid
    for key, legacy in (
        ("date", _KIND_DATE),
        ("time", _KIND_TIME),
        ("sensor_ts", _KIND_SRC_TS),
        ("data", _KIND_SRC_DATA),
        ("flc", _KIND_FLC_OUT),
    ):
        if roles.get(key) is None and legacy in schemas:
            roles[key] = legacy
    return roles


def _load_hiklog(path: Path, with_blob: bool = True) -> tuple[dict, bytes]:
    frame_sensor_ts: list[int | None] = []
    frame_local_ts: list[int | None] = []
    frame_beams: list[np.ndarray] = []
    flc_ts: list[int] = []
    flc_x: list[float] = []
    flc_y: list[float] = []
    flc_th: list[float] = []

    anchor_wall_ms: float | None = None
    anchor_clock_ms: int | None = None
    pending_date_ms: float | None = None
    last_time_ms: int | None = None
    cur_sensor_ts: int | None = None
    cur_local_ts: int | None = None
    sensor: dict | None = None
    nb = 0

    with open(path, "rb") as fh:
        stream = ChunkStream(fh)
        header = stream.read(16)
        if header is None:
            raise LaserLogError("hiklog 文件为空")
        raw_json = stream.read_nul_string()
        meta_json = _decode_json(raw_json)
        sensor_list = (meta_json.get("info") or {}).get("sensor_info") or []
        if not sensor_list:
            raise LaserLogError("hiklog 缺少 sensor_info")
        sensor = dict(sensor_list[0])
        nb = int(sensor.get("sample") or 0)
        if nb <= 0:
            raise LaserLogError("hiklog sensor_info 缺少 sample")

        schemas: dict[int, Schema] = {}
        hdr = stream.read(2)
        first_kind: int | None = None
        while hdr == HIK_MAGIC:
            kb = stream.read(2)
            if kb is None or len(kb) < 2:
                break
            kind = struct.unpack("<H", kb)[0]
            if kind != 1:
                first_kind = kind
                break
            try:
                sch = read_schema_record(stream)
            except HiklogError as e:
                raise LaserLogError(str(e))
            schemas[sch.id] = sch
            hdr = stream.read(2)

        roles = _schema_roles(schemas)
        date_sid = roles["date"]
        time_sid = roles["time"]
        sensor_sid = roles["sensor_ts"]
        local_sid = roles["local_ts"]
        data_sid = roles["data"]
        flc_sid = roles["flc"]

        kind = first_kind
        while kind is not None:
            sch = schemas.get(kind)
            if sch is None:
                break
            payload = stream.read(sch.size)
            if payload is None:
                break
            if kind == date_sid:
                text = payload.split(b"\x00", 1)[0].decode("ascii", "replace").strip()
                epoch = _parse_dt_epoch_ms(text, "%Y_%m_%d_%H_%M_%S")
                if epoch is not None and anchor_wall_ms is None:
                    if last_time_ms is not None:
                        anchor_wall_ms = epoch
                        anchor_clock_ms = last_time_ms
                    else:
                        pending_date_ms = epoch
            elif kind == time_sid and len(payload) >= 8:
                ts = struct.unpack_from("<Q", payload, 0)[0]
                last_time_ms = int(ts)
                if anchor_wall_ms is None and pending_date_ms is not None:
                    anchor_wall_ms = pending_date_ms
                    anchor_clock_ms = last_time_ms
            elif kind == sensor_sid and len(payload) >= 4:
                cur_sensor_ts = int(struct.unpack_from("<I", payload, 0)[0])
            elif kind == local_sid and len(payload) >= 4:
                cur_local_ts = int(struct.unpack_from("<I", payload, 0)[0])
            elif kind == data_sid:
                arr = np.frombuffer(payload, dtype="<u2")
                if arr.size < nb * 2:
                    raise LaserLogError("hiklog 激光帧长度与 sample 不一致")
                frame_beams.append(arr[0:nb * 2:2].copy())
                frame_sensor_ts.append(cur_sensor_ts)
                frame_local_ts.append(cur_local_ts)
            elif kind == flc_sid and len(payload) >= 20:
                ts, gx, gy, gth = struct.unpack_from("<Ifff", payload, 0)
                flc_ts.append(int(ts))
                flc_x.append(float(gx))
                flc_y.append(float(gy))
                flc_th.append(float(gth))
            hdr = stream.read(2)
            if hdr != HIK_MAGIC:
                break
            kb = stream.read(2)
            if kb is None or len(kb) < 2:
                break
            kind = struct.unpack("<H", kb)[0]

    n = len(frame_beams)
    if n == 0:
        raise LaserLogError("hiklog 中没有找到激光帧")
    beams = np.stack(frame_beams).astype("<u2", copy=False)

    # 帧时间使用车体本地时钟 local_ts（与 flc_out、time 同源）；缺失时由
    # sensor_ts 加偏移估算，避免传感器时钟与车体时钟混用。
    sensor_arr = np.asarray(
        [v if v is not None else np.nan for v in frame_sensor_ts], dtype=np.float64
    )
    local_arr = np.asarray(
        [v if v is not None else np.nan for v in frame_local_ts], dtype=np.float64
    )
    if np.isfinite(local_arr).all():
        frame_clock = local_arr
    else:
        if np.isfinite(local_arr).any() and np.isfinite(sensor_arr).any():
            valid = np.isfinite(local_arr) & np.isfinite(sensor_arr)
            offset = float(np.median(local_arr[valid] - sensor_arr[valid])) if valid.any() else 0.0
        else:
            offset = 0.0
        base = np.where(np.isfinite(sensor_arr), sensor_arr, 0.0)
        frame_clock = base + offset
        if np.isfinite(local_arr).any():
            frame_clock = np.where(np.isfinite(local_arr), local_arr, frame_clock)
    ts_arr = frame_clock
    ts_arr = np.maximum.accumulate(ts_arr)

    # 位姿：用 flc_out 的 gpse 轨迹按帧时间戳线性插值
    pose_valid = len(flc_ts) > 0
    poses = np.zeros((n, 3), dtype=np.float32)
    if pose_valid:
        fts = np.asarray(flc_ts, dtype=np.float64)
        order = np.argsort(fts, kind="stable")
        fts = fts[order]
        fx = np.asarray(flc_x, dtype=np.float64)[order]
        fy = np.asarray(flc_y, dtype=np.float64)[order]
        th_rad = np.unwrap(np.deg2rad(np.asarray(flc_th, dtype=np.float64)[order] / 1000.0))
        poses[:, 0] = np.interp(ts_arr, fts, fx).astype(np.float32)
        poses[:, 1] = np.interp(ts_arr, fts, fy).astype(np.float32)
        th_interp = np.interp(ts_arr, fts, th_rad)
        poses[:, 2] = (((th_interp + math.pi) % (2 * math.pi)) - math.pi).astype(np.float32)

    start_ms = 0.0
    if anchor_wall_ms is not None and anchor_clock_ms is not None:
        start_ms = anchor_wall_ms + (float(ts_arr[0]) - float(anchor_clock_ms))
    rel_times = ts_arr - ts_arr[0]

    start_deg = float(sensor.get("start", -130000)) / 1000.0
    end_deg = float(sensor.get("end", 130000)) / 1000.0
    hor_res = float(sensor.get("hor_res") or 0.0)
    step_deg = hor_res if hor_res > 0 else (end_deg - start_deg) / max(1, nb - 1)
    fps = float(sensor.get("fps") or 0.0)
    dt = _median_step(rel_times, 1000.0 / fps if fps > 0 else 35.0)
    duration_ms = float(rel_times[-1] + dt) if n else 0.0

    extrinsics = {
        "x_mm": float(sensor.get("x", 0.0)),
        "y_mm": float(sensor.get("y", 0.0)),
        "theta_rad": math.radians(float(sensor.get("theta", 0.0)) / 1000.0),
    }
    bounds = _compute_bounds(
        poses, beams, nb, start_deg, step_deg, extrinsics, pose_valid
    )

    meta = {
        "type": "hiklog",
        "pose_valid": pose_valid,
        "frames": n,
        "beams": nb,
        "fps": round(fps, 3) if fps else None,
        "start_deg": start_deg,
        "step_deg": step_deg,
        "start_ms": round(start_ms, 3),
        "duration_ms": round(duration_ms, 3),
        "end_ms": round(start_ms + duration_ms, 3),
        "extrinsics": extrinsics,
        "sensor": {
            "type": sensor.get("type"),
            "sample": nb,
            "fps": sensor.get("fps"),
            "start_mdeg": sensor.get("start"),
            "end_mdeg": sensor.get("end"),
            "range_mm": sensor.get("range"),
            "x_mm": sensor.get("x"),
            "y_mm": sensor.get("y"),
            "theta_mdeg": sensor.get("theta"),
            "hor_res": sensor.get("hor_res"),
        },
        "bounds": bounds,
        "blob_layout": "times f32[n] + poses f32[n,3] + beams u16[n,beams]",
    }
    blob = _pack_blob(rel_times, poses, beams) if with_blob else b""
    return meta, blob


# --------------------------------------------------------------------------- #
# SLM_*
# --------------------------------------------------------------------------- #

_SLM_NAME_RE = re.compile(r"SLM_(\d{4})_(\d{2})_(\d{2})_(\d{2})_(\d{2})_(\d{2})_")
_SLM_HDR_RE = re.compile(r"^(\d{2})_(\d{2})_(\d{2})_(\d{2})$")


def _fps_step_ms(fps: float) -> float:
    return 1000.0 / fps if fps > 0 else 100.0


def _slm_wall_start(path: Path, hdr_text: str) -> float:
    epoch = _parse_dt_epoch_ms(hdr_text, "%Y_%m_%d_%H_%M_%S")
    if epoch is not None:
        return epoch
    m = _SLM_NAME_RE.search(path.name)
    base: datetime | None = None
    if m:
        try:
            base = datetime(
                int(m.group(1)), int(m.group(2)), int(m.group(3)),
                int(m.group(4)), int(m.group(5)), int(m.group(6)),
            )
        except ValueError:
            base = None
    hm = _SLM_HDR_RE.match(hdr_text.strip())
    if hm:
        day, hour, minute, sec = (int(x) for x in hm.groups())
        if base is not None:
            try:
                return datetime(
                    base.year, base.month, day, hour, minute, sec
                ).timestamp() * 1000.0
            except ValueError:
                pass
        try:
            now = datetime.now()
            return datetime(now.year, now.month, day, hour, minute, sec).timestamp() * 1000.0
        except ValueError:
            pass
    if base is not None:
        return base.timestamp() * 1000.0
    return path.stat().st_mtime * 1000.0


def _load_slm(path: Path, with_blob: bool = True) -> tuple[dict, bytes]:
    # 先读 JSON 配置头
    raw_head = bytearray()
    mark_pos = -1
    with open(path, "rb") as fh:
        while len(raw_head) < (1 << 20):
            chunk = fh.read(1 << 16)
            if not chunk:
                break
            raw_head.extend(chunk)
            mark_pos = raw_head.find(SLM_MARK)
            if mark_pos >= 0:
                break
    if mark_pos < 0:
        raise LaserLogError("SLM 日志缺少 ### DATA ### 分隔符")
    cfg = _decode_json(bytes(raw_head[:mark_pos]))
    laser_infos = cfg.get("laser_info") or []
    if not laser_infos:
        raise LaserLogError("SLM 配置缺少 laser_info")
    li = dict(laser_infos[0])

    agv_pos = raw_head.find(b"$AGV", mark_pos)
    if agv_pos < 0:
        agv_pos = raw_head.find(b"#AGV", mark_pos)
    if agv_pos < 0:
        raise LaserLogError("SLM 日志未找到 $AGV 数据块")

    sample = int(li.get("sample") or 7200)
    fps = float(li.get("fps") or 10.0)
    scan_dt = _fps_step_ms(fps)
    scans_per_block = 4
    block_dt = scan_dt * scans_per_block

    times: list[float] = []
    frames: list[np.ndarray] = []
    first_us: int | None = None
    first_ms: int | None = None
    first_hdr_text = ""
    rel_base: float | None = None

    with open(path, "rb") as fh:
        fh.seek(agv_pos)
        for blk in parse_agvlog.iter_chunks(fh):
            if len(blk) < _SLM_HEADER_SIZE:
                continue
            hdr = blk[:_SLM_HEADER_SIZE]
            body = blk[_SLM_HEADER_SIZE:]
            if not first_hdr_text:
                first_hdr_text = hdr[:12].split(b"\x00", 1)[0].decode("ascii", "replace")
            ms_field = struct.unpack_from("<I", hdr, 32)[0]
            us_field = struct.unpack_from("<I", hdr, 164)[0]
            if first_us is None:
                first_us = us_field
                first_ms = ms_field
                rel_base = 0.0
            else:
                if us_field:
                    rel_base = ((us_field - first_us) & 0xFFFFFFFF) / 1000.0
                else:
                    rel_base = float((ms_field - first_ms) & 0xFFFFFFFF)
            rows = len(body) // 16
            if rows == 0:
                continue
            arr = np.frombuffer(body, dtype="<u2", count=rows * 8).reshape(rows, 8)
            dists = arr[:, 0::2]
            if rows % scans_per_block != 0:
                # 非常规块：争取按 sample 切分
                per = rows // scans_per_block
                if per <= 0:
                    continue
                dists = dists[:per * scans_per_block]
            scans = dists.reshape(scans_per_block, -1)
            if scans.shape[1] != sample:
                sample = int(scans.shape[1])
            flat = scans.astype("<u2", copy=True)
            for s in range(scans_per_block):
                times.append(rel_base + s * scan_dt)
                frames.append(flat[s])

    n = len(frames)
    if n == 0:
        raise LaserLogError("SLM 日志中没有扫描数据")
    beams = np.stack(frames).astype("<u2", copy=False)
    nb = int(beams.shape[1])
    rel_times = np.asarray(times, dtype=np.float64) - float(times[0])
    start_ms = _slm_wall_start(path, first_hdr_text)
    poses = np.zeros((n, 3), dtype=np.float32)
    start_deg = float(li.get("start", -180000)) / 1000.0
    end_deg = float(li.get("end", 180000)) / 1000.0
    step_deg = (end_deg - start_deg) / max(1, nb)
    duration_ms = float(rel_times[-1] + scan_dt) if n else 0.0
    bounds = _compute_bounds(
        poses, beams, nb, start_deg, step_deg, None, False
    )

    meta = {
        "type": "slm",
        "pose_valid": False,
        "frames": n,
        "beams": nb,
        "fps": round(fps, 3),
        "start_deg": start_deg,
        "step_deg": step_deg,
        "start_ms": round(start_ms, 3),
        "duration_ms": round(duration_ms, 3),
        "end_ms": round(start_ms + duration_ms, 3),
        "extrinsics": None,
        "sensor": {
            "type": li.get("type"),
            "sample": nb,
            "fps": li.get("fps"),
            "start_mdeg": li.get("start"),
            "end_mdeg": li.get("end"),
            "range_mm": li.get("range"),
            "x_mm": li.get("x"),
            "y_mm": li.get("y"),
            "theta_mdeg": li.get("theta"),
        },
        "bounds": bounds,
        "blob_layout": "times f32[n] + poses f32[n,3] + beams u16[n,beams]",
        "note": "SLM 日志不含世界位姿，回放时以机器人/激光为中心显示",
    }
    blob = _pack_blob(rel_times, poses, beams) if with_blob else b""
    return meta, blob


# --------------------------------------------------------------------------- #
# 统一入口
# --------------------------------------------------------------------------- #

def load_laser_log(path: str | Path, *, with_blob: bool = True) -> tuple[dict, bytes]:
    """解析日志并返回 ``(meta, blob)``；只要元信息时传 ``with_blob=False``。"""
    p = Path(path)
    kind = detect_type(p)
    if kind == "hiklog":
        return _load_hiklog(p, with_blob=with_blob)
    return _load_slm(p, with_blob=with_blob)