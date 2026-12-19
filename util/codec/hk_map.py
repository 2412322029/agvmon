#!/usr/bin/env python3
"""海康 SLAM 激光地图包（.hk）解析器。

.hk 实际上是一个 ZIP 压缩包，内含（二进制成员为 zlib 压缩流）：
  *.lmap  HKP# v1.0 基础地图：1 bit/格 的位压缩栅格 + 矢量层 JSON
  *.hkb   HKP# v1.1 栅格地图：1 字节/格（0 空闲 / 128 未知 / 254 占用）
  *.hka   HKP$ 膨胀代价图：u16/格（低 8 位为代价值，高 8 位为标志位）
  *.hkk   未压缩：关键帧激光扫描（每帧位姿 + N 束激光）+ 关键帧关系附表
  *.png   1/4 下采样 RGBA 预览图（空闲=浅灰，未知=透明，占用=黑）
  pic_info.xml  地图中心/尺寸、反光板列表、地图评分

坐标模型（单位 mm）：
  世界/位姿坐标系 P ：机器人位姿（hkk）、pic_info 的 FbInfo 均使用此坐标系
  栅格像素 (c, r)   ：P = (world_x0 + 20*c, world_y0 + 20*r)，其中 world_x0=24639, world_y0=1580
  矢量层坐标系 L    ：相对栅格左上角的 mm 坐标，像素 = floor(L / 20)
  hka 栅格数组      ：行与 hkb 相同，但列整体偏移 HKA_X_SHIFT（-792）：
                      hka[r, c] 对应 hkb[r, c + 792]

依赖 numpy；仅 `export-png` 子命令需要 Pillow。

示例：
  python hk_map.py SLAM_EE_....hk info
  python hk_map.py SLAM_EE_....hk verify
  python hk_map.py SLAM_EE_....hk layer --layer 300 --stats
  python hk_map.py SLAM_EE_....hk vector --layer REFLECTOR
  python hk_map.py SLAM_EE_....hk frames --limit 10
  python hk_map.py SLAM_EE_....hk frame 0
  python hk_map.py SLAM_EE_....hk tail
  python hk_map.py SLAM_EE_....hk sample 313342 213873
  python hk_map.py SLAM_EE_....hk export-png preview.png --scale 4
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

import numpy as np

# 栅格分辨率 20 mm/格；栅格左上角在世界（位姿）坐标系中的坐标
RASTER_SIZE_MM = 20
WORLD_X0_MM = 24639
WORLD_Y0_MM = 1580
# hka 栅格相对 hkb 栅格在列方向的偏移（hka 列 = hkb 列 - 792）
HKA_X_SHIFT = -792
HKA_HEADER_SIZE = 0x1334

# hkb 栅格单字节取值
FREE = 0
UNKNOWN = 128
OCCUPIED = 254

# classes() 返回的类别编码
CELL_FREE, CELL_UNKNOWN, CELL_OCCUPIED = 0, 1, 2

# hka u16 值高位的标志位（原始值域）
FLAG_INVALID_AREA = 0x0100      # 无效激光区（Invalid Area）
FLAG_STABLE_OBSTACLE = 0x0200   # 稳定区内的障碍格（Stable Area）
FLAG_UPDATABLE_AREA = 0x1000    # 可更新区域（Updatable Area）

# hkk 关键帧波束方位角模型（相对机器人朝向），按贴图命中率拟合。
# 781 束约覆盖 260° 视场；方位角模型为近似值（约 29% 的投影点落在栅格障碍附近，
# 其余多落在栅格地图的空闲/未知边界上）。
BEAM_START_DEG = -127.3
BEAM_STEP_DEG = 0.33

HKK_HEADER_SIZE = 456
HKK_SENTINEL_RANGES = (50000, 60000)   # 表示“无回波/无效”的距离哨兵值
HKK_RECORD_KINDS = (414, 418)          # 记录头里的 kind 取值


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #

def _maybe_decompress(raw: bytes) -> bytes:
    """ZIP 成员（.lmap/.hkb/.hka）通常是 4 字节固定标记 + 原始 zlib 流
    （有些导出省略了 4 字节标记）；也兼容已经解压好的 HKP 负载。"""
    import zlib
    z = (0x01, 0x5E, 0x9C, 0xDA)
    if len(raw) > 2 and raw[0] == 0x78 and raw[1] in z:
        return zlib.decompress(raw)
    if len(raw) > 6 and raw[4] == 0x78 and raw[5] in z:
        return zlib.decompress(raw[4:])
    return raw


def decode_hka_value(v: int) -> dict:
    """把 hka 栅格的单个 u16 值拆成代价值与各标志位。"""
    v = int(v)
    return {
        "raw": v,
        "cost": v & 0xFF,
        "invalid_area": bool(v & FLAG_INVALID_AREA),
        "stable_obstacle": bool(v & FLAG_STABLE_OBSTACLE),
        "updatable_area": bool(v & FLAG_UPDATABLE_AREA),
        "flag": v & ~0xFF,
    }


def world_to_pixel(x_mm: float, y_mm: float) -> tuple[float, float]:
    """世界/位姿坐标（mm）→ 连续的 hkb/lmap 栅格像素 (列, 行)。"""
    return ((x_mm - WORLD_X0_MM) / RASTER_SIZE_MM,
            (y_mm - WORLD_Y0_MM) / RASTER_SIZE_MM)


def pixel_to_world(col: float, row: float) -> tuple[float, float]:
    """hkb/lmap 栅格像素 → 世界/位姿坐标（mm）。"""
    return (WORLD_X0_MM + col * RASTER_SIZE_MM,
            WORLD_Y0_MM + row * RASTER_SIZE_MM)


def vector_to_pixel(x_mm: float, y_mm: float) -> tuple[float, float]:
    """lmap 矢量层坐标（相对栅格左上角的 mm）→ hkb/lmap 栅格像素。"""
    return (x_mm / RASTER_SIZE_MM, y_mm / RASTER_SIZE_MM)


# --------------------------------------------------------------------------- #
# HKP#（lmap / hkb）
# --------------------------------------------------------------------------- #

@dataclass
class Layer:
    layer_id: int
    name: str
    type: str
    private: dict

    def is_raster_like(self) -> bool:
        """该层是否带有栅格描述字段（w/h/offset/len）。"""
        p = self.private
        return all(k in p for k in ("w", "h", "offset", "len"))


class HkpMap:
    """已解压 HKP# 文件（.lmap / .hkb）的解析器。"""

    def __init__(self, raw: bytes | str | Path):
        if isinstance(raw, (str, Path)):
            raw = Path(raw).read_bytes()
        self.raw_file = raw
        self.payload = _maybe_decompress(raw)
        if self.payload[:4] != b"HKP#":
            raise ValueError(f"not an HKP# map: magic={self.payload[:4]!r}")
        self.map_id = self.payload[4:36].decode("ascii", "replace")
        # 偏移 36..39 为 0 填充，随后是 u32 json_offset、u32 json_len
        self.json_offset, self.json_len = struct.unpack_from("<II", self.payload, 40)
        tail = self.payload[self.json_offset:self.json_offset + self.json_len].rstrip(b"\x00")
        try:
            text = tail.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = tail.decode("gb18030")
            except UnicodeDecodeError:
                text = tail.decode("utf-8", "replace")
        self.meta = json.loads(text)
        self.layers: list[Layer] = [
            Layer(int(x["layer_id"]), x["name"], x["type"], x.get("private", {}))
            for x in self.meta.get("layer", [])
        ]
        self.overview: dict = self.meta.get("overview", {})

    # ---- 查找层 -----------------------------------------------------------
    def layer(self, key) -> Layer:
        """按 layer_id（int）或名称（str，大小写不敏感）查找图层。"""
        for L in self.layers:
            if isinstance(key, int) and L.layer_id == key:
                return L
            if isinstance(key, str) and L.name.lower() == key.lower():
                return L
        raise KeyError(f"no layer {key!r}; available: {[L.name for L in self.layers]}")

    def raster_layer(self) -> Layer:
        """主栅格层（hkb 的 300 RASTER；lmap 的 300 RASTER）。"""
        for L in self.layers:
            if L.type == "TYPE_RASTER" or (L.is_raster_like() and L.private.get("w") == L.private.get("stride")):
                return L
        raise KeyError("no raster layer")

    def vector(self, name: str) -> dict:
        """按名称取矢量层的 private 字典（REFLECTOR、TAG、Invalid Area 等）。"""
        return self.layer(name).private

    def reflectors(self) -> list[tuple[int, int, int]]:
        """反光板位姿列表 [(x, y, th)]，矢量层坐标系，单位 mm / 0.001°。"""
        return [tuple(p) for p in self.vector("REFLECTOR").get("pose", [])]

    def tags(self) -> list[tuple[int, int, int]]:
        """标签（TAG）位姿列表 [(x, y, th)]。"""
        return [tuple(p) for p in self.vector("TAG").get("pose", [])]

    def invalid_lines(self) -> list[tuple[int, int, int, int, int]]:
        """无效激光区的线段列表 [(x1, y1, x2, y2, 线宽mm)]。"""
        return [tuple(x) for x in self.vector("Invalid Area").get("line", [])]

    def stable_rects(self) -> list[tuple[int, int, int, int]]:
        """稳定区矩形列表 [(x1, y1, x2, y2)]。"""
        return [tuple(r) for r in self.vector("Stable Area").get("rectangle", [])]

    def updatable_rects(self) -> list[tuple[int, int, int, int]]:
        """可更新区矩形列表 [(x1, y1, x2, y2)]（层名原文拼写为 Updatale Area）。"""
        L = [l for l in self.layers if l.name.lower().startswith("updat")]
        return [tuple(r) for r in (L[0].private.get("rectangle", []) if L else [])]

    # ---- 栅格 -------------------------------------------------------------
    def layer_array(self, key) -> np.ndarray:
        """解码一个类栅格图层。

        - 1 字节/格的层（hkb）：返回 uint8 数组，形状 (h, w)；
        - 位压缩的层（lmap）：返回 bool 数组，形状 (h, w)，True 表示对应 bit=1。
        位压缩层按行存储，行内为 LSB-first 打包。
        """
        L = key if isinstance(key, Layer) else self.layer(key)
        p = L.private
        w, h, off, ln = int(p["w"]), int(p["h"]), int(p["offset"]), int(p["len"])
        stride = int(p.get("stride", w))
        buf = self.payload
        if off + ln > len(buf):
            raise ValueError(f"layer {L.name}: data out of range")
        if ln == w * h:
            return np.frombuffer(buf, dtype=np.uint8, count=w * h, offset=off).reshape(h, w)
        bpr = (stride + 7) // 8
        if ln == bpr * h and stride >= w:
            packed = np.frombuffer(buf, dtype=np.uint8, count=bpr * h, offset=off).reshape(h, bpr)
            bits = np.unpackbits(packed, axis=1, bitorder="little")[:, :w]
            return bits.astype(bool)
        raise ValueError(f"layer {L.name}: unexpected raster length {ln} for {w}x{h}")

    def raster(self) -> np.ndarray:
        """主栅格：hkb 返回 uint8（0/128/254），lmap 返回 bool（True=占用）。"""
        return self.layer_array(self.raster_layer())

    def unknown_mask(self) -> np.ndarray:
        """未知区域掩码（bool，True=未知）。"""
        rl = self.raster_layer()
        r = self.layer_array(rl)
        if r.dtype == np.uint8:
            return r == UNKNOWN
        for L in self.layers:
            if "UNKNOWN" in L.name.upper() and L.is_raster_like():
                return self.layer_array(L)
        raise KeyError("unknown layer not found")

    def occupied_mask(self) -> np.ndarray:
        """占用/障碍掩码（bool，True=占用）。"""
        r = self.layer_array(self.raster_layer())
        if r.dtype == np.uint8:
            return r == OCCUPIED
        return r.astype(bool)

    def free_mask(self) -> np.ndarray:
        """空闲区域掩码（bool，True=空闲）。"""
        return ~(self.occupied_mask() | self.unknown_mask())

    def classes(self) -> np.ndarray:
        """把栅格归类为 uint8 数组：0=空闲，1=未知，2=占用。"""
        out = np.full(self.occupied_mask().shape, CELL_FREE, dtype=np.uint8)
        out[self.unknown_mask()] = CELL_UNKNOWN
        out[self.occupied_mask()] = CELL_OCCUPIED
        return out

    def sample_class(self, x_mm: float, y_mm: float) -> str | None:
        """查询世界坐标（mm）处的栅格类别：'free' / 'unknown' / 'occupied'，越界返回 None。"""
        c, r = world_to_pixel(x_mm, y_mm)
        c, r = int(math.floor(c)), int(math.floor(r))
        h, w = self.occupied_mask().shape
        if not (0 <= c < w and 0 <= r < h):
            return None
        cm = self.classes()
        return ("free", "unknown", "occupied")[int(cm[r, c])]

    def preview_rgba(self, scale: int = 4) -> np.ndarray:
        """生成下采样的 RGBA 预览图，行方向与包内自带 PNG 一致（上下翻转）：
        PNG 第 y 行 <-> 栅格行 H-1-scale*y，第 x 列 <-> 栅格列 scale*x。"""
        cls = self.classes()
        H, W = cls.shape
        out_h = (H + scale - 1) // scale
        out_w = (W + scale - 1) // scale
        rows = np.arange(out_h) * scale
        cols = np.arange(out_w) * scale
        src_r = (H - 1 - rows) % H
        src_c = cols % W
        sub = cls[np.ix_(src_r, src_c)]
        rgba = np.zeros((out_h, out_w, 4), dtype=np.uint8)
        rgba[sub == CELL_FREE] = (239, 240, 242, 255)      # 空闲：浅灰不透明
        rgba[sub == CELL_OCCUPIED] = (0, 0, 0, 255)        # 占用：黑色不透明
        return rgba                                        # 未知：透明 (0,0,0,0)


# --------------------------------------------------------------------------- #
# HKP$（hka 膨胀代价图）
# --------------------------------------------------------------------------- #

class HkaMap:
    """已解压 HKP$ 膨胀代价图（.hka）的解析器。"""

    def __init__(self, raw: bytes | str | Path):
        if isinstance(raw, (str, Path)):
            raw = Path(raw).read_bytes()
        self.raw_file = raw
        self.payload = _maybe_decompress(raw)
        p = self.payload
        if p[:4] != b"HKP$":
            raise ValueError(f"not an HKP$ map: magic={p[:4]!r}")
        u32 = lambda off: struct.unpack_from("<I", p, off)[0]
        self.version = u32(0x08)
        # 各矢量层在头部的计数与字节数（仅计数，几何数据在 lmap/hkb 的 JSON 中）
        self.counts = {
            "reflector": (u32(0x38), u32(0x3C)),
            "stable": (u32(0x94), u32(0x98)),
            "invalid": (u32(0xB0), u32(0xB4)),
            "updatable": (u32(0x104), u32(0x108)),
        }
        # 头部 0x50/0x54 存的是以米为单位的 org_x/org_y（float32）
        self.org_x_mm_f, self.org_y_mm_f = struct.unpack_from("<ff", p, 0x50)
        self.raster_size_mm = u32(0x58)
        self.w = u32(0x5C)
        self.h = u32(0x60)
        self.raster_nbytes = u32(0x64)
        # 0x68/0x6C 为栅格左上角世界坐标（mm）×1000
        self.offset_x_mm = u32(0x68) / 1000.0
        self.offset_y_mm = u32(0x6C) / 1000.0
        n_ref = self.counts["reflector"][0]
        # 反光板记录：x、y 为整数微米（带 float32 舍入痕迹），theta 单位 0.001°
        rec_dtype = np.dtype([("x", "<u4"), ("y", "<u4"), ("th", "<i4")])
        self._reflectors = np.frombuffer(p, dtype=rec_dtype, count=n_ref, offset=0x158)
        # 0xF94 起为 102 个 u16 的膨胀核查找表（距离 0..50 格的代价曲线）
        self.kernel_lut = np.frombuffer(p, dtype="<u2", count=102, offset=0xF94).astype(np.int32)
        n = self.w * self.h
        if HKA_HEADER_SIZE + n * 2 > len(p):
            raise ValueError("hka raster truncated")
        self.raster = np.frombuffer(p, dtype="<u2", count=n, offset=HKA_HEADER_SIZE).reshape(self.h, self.w)

    # ---- 头部数据 ---------------------------------------------------------
    def reflectors(self) -> list[tuple[float, float, int]]:
        """反光板列表 [(x_mm, y_mm, theta)]，世界/位姿坐标系。"""
        return [(float(r["x"]) / 1000.0, float(r["y"]) / 1000.0, int(r["th"]))
                for r in self._reflectors]

    # ---- 栅格访问 ---------------------------------------------------------
    def hkb_to_hka_pixel(self, col: float, row: float) -> tuple[float, float]:
        """hkb/lmap 像素坐标 → hka 栅格像素坐标。"""
        return (col + HKA_X_SHIFT, row)

    def hka_to_hkb_pixel(self, col: float, row: float) -> tuple[float, float]:
        """hka 栅格像素坐标 → hkb/lmap 像素坐标。"""
        return (col - HKA_X_SHIFT, row)

    def world_to_pixel(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        """世界/位姿坐标（mm）→ 连续的 hka 栅格像素 (列, 行)。"""
        c, r = world_to_pixel(x_mm, y_mm)
        return self.hkb_to_hka_pixel(c, r)

    def pixel_to_world(self, col: float, row: float) -> tuple[float, float]:
        """hka 栅格像素 → 世界/位姿坐标（mm）。"""
        c, r = self.hka_to_hkb_pixel(col, row)
        return pixel_to_world(c, r)

    def sample(self, x_mm: float, y_mm: float) -> dict | None:
        """查询世界坐标（mm）处的 hka 值（已解码为 dict），越界返回 None。"""
        c, r = self.world_to_pixel(x_mm, y_mm)
        c, r = int(math.floor(c)), int(math.floor(r))
        if not (0 <= c < self.w and 0 <= r < self.h):
            return None
        return decode_hka_value(int(self.raster[r, c]))

    def raster_at_hkb_pixel(self, col: int, row: int) -> dict | None:
        """按 hkb 像素坐标查询 hka 值（内部自动处理列偏移）。"""
        c = col + HKA_X_SHIFT
        if not (0 <= c < self.w and 0 <= row < self.h):
            return None
        return decode_hka_value(int(self.raster[row, c]))

    def cost_map(self) -> np.ndarray:
        """代价值图（低 8 位，0..254）。"""
        return (self.raster & 0xFF).astype(np.uint8)

    def flag_map(self) -> np.ndarray:
        """高位标志图（原始值域：0x0100 / 0x0200 / 0x1000）。"""
        return (self.raster & np.uint16(0xFF00)).astype(np.uint16)


# --------------------------------------------------------------------------- #
# pic_info.xml
# --------------------------------------------------------------------------- #

@dataclass
class PicInfo:
    xpos: int
    ypos: int
    width: int
    height: int
    fb_infos: list[tuple[int, int, int]]
    scores: dict = field(default_factory=dict)


def parse_pic_info(xml_text: str | bytes) -> PicInfo:
    """解析 pic_info.xml：地图中心/尺寸、反光板列表、地图评分。"""
    root = ET.fromstring(xml_text)
    pos = root.find("position")
    sz = root.find("size")
    fb = []
    for node in root.findall("./FbInfos/FbInfo"):
        fb.append((int(node.attrib["x"]), int(node.attrib["y"]), int(node.attrib["th"])))
    scores = {}
    ms = root.find("MapScoreInfo")
    if ms is not None:
        for child in ms:
            try:
                scores[child.tag] = int((child.text or "").strip())
            except ValueError:
                scores[child.tag] = (child.text or "").strip()
    return PicInfo(int(pos.attrib["xpos"]), int(pos.attrib["ypos"]),
                   int(sz.attrib["width"]), int(sz.attrib["height"]), fb, scores)


# --------------------------------------------------------------------------- #
# hkk（关键帧激光扫描 + 关键帧关系表）
# --------------------------------------------------------------------------- #

@dataclass
class HkkFrame:
    index: int
    offset: int
    kind: int
    sub: int
    laser_param: int
    beam_count: int
    beams: np.ndarray                 # (N, 2) uint16：[:,0]=距离(mm)，[:,1]=强度
    pose: tuple[float, float, float] | None  # 世界坐标 x,y（米）、theta（弧度）
    counter: int | None

    def valid_mask(self) -> np.ndarray:
        """有效波束掩码：距离小于哨兵值（50000）的为有效回波。"""
        d = self.beams[:, 0].astype(np.int64)
        return d < HKK_SENTINEL_RANGES[0]

    def to_points(self, x_mm: float | None = None, y_mm: float | None = None,
                  start_deg: float = BEAM_START_DEG,
                  step_deg: float = BEAM_STEP_DEG) -> np.ndarray:
        """用近似方位角模型把有效波束投影成世界坐标（mm）。

        x_mm/y_mm 可覆盖帧自带位姿（世界 mm）。返回 (K, 2) 浮点数组。
        注意：该方位角模型只在前约 300 束上做过校验。
        """
        if x_mm is None or y_mm is None:
            if self.pose is None:
                raise ValueError("frame has no pose")
            x_mm, y_mm = self.pose[0] * 1000.0, self.pose[1] * 1000.0
        theta = self.pose[2] if self.pose else 0.0
        m = self.valid_mask()
        idx = np.nonzero(m)[0]
        d = self.beams[idx, 0].astype(np.float64)
        ang = theta + np.radians(start_deg + idx * step_deg)
        x = x_mm + d * np.cos(ang)
        y = y_mm + d * np.sin(ang)
        return np.column_stack([x, y])


@dataclass
class HkkEdge:
    """hkk 尾部附表中的一条 64 字节槽位（关键帧连接/约束边）。"""
    index: int
    a: int
    b: int
    flag: int
    kind: int
    floats: tuple[float, ...]
    extra_floats: tuple[float, ...]

    def __repr__(self) -> str:
        rp = "" if not any(self.floats) else f" rel={tuple(round(x, 4) for x in self.floats)}"
        return f"HkkEdge(a={self.a}, b={self.b}, kind={self.kind}, flag={self.flag}{rp})"


class HkkFile:
    """未压缩关键帧文件（.hkk）的解析器。

    文件布局：
      [0, 456)              456 字节文件头
      [456, tail_offset)    定长关键帧记录：44 字节头 + N×4 字节波束 + 28 字节尾
      [tail_offset, EOF)    128 字节头 + 64 字节槽位组成的关键帧关系表
    """

    def __init__(self, raw: bytes | str | Path):
        if isinstance(raw, (str, Path)):
            raw = Path(raw).read_bytes()
        self.data = raw
        n = len(raw)
        if n < HKK_HEADER_SIZE:
            raise ValueError("hkk too small")
        u32 = lambda off: struct.unpack_from("<I", raw, off)[0]
        self.header_u32 = list(struct.unpack_from("<%dI" % (HKK_HEADER_SIZE // 4), raw, 0))
        self.beam_count = u32(0x04)          # 每帧波束数（781）
        self.record_count = u32(0x38)        # 记录数（10141）
        self.file_size_minus_44 = u32(0x20)  # 文件大小 - 44

        # ---- 扫描关键帧记录 -------------------------------------------------
        self._frames: list[dict] = []
        pos = HKK_HEADER_SIZE
        while pos + 44 <= n:
            hdr = struct.unpack_from("<11I", raw, pos)
            if hdr[0] not in HKK_RECORD_KINDS:
                break
            nb = hdr[10]
            if nb == 0 or nb > 100000:
                break
            beams_end = pos + 44 + nb * 4
            if beams_end + 28 > n:
                break
            self._frames.append({
                "offset": pos, "kind": hdr[0], "sub": hdr[1], "laser": hdr[5],
                "n": nb, "trailer": beams_end,
            })
            pos = beams_end + 28
        self.tail_offset = pos
        self.tail = raw[pos:]

    # ---- 关键帧 -----------------------------------------------------------
    def __len__(self) -> int:
        return len(self._frames)

    def frame(self, index: int) -> HkkFrame:
        """按序号读取一帧（含 781 个波束的 (距离, 强度) 和尾部位姿）。"""
        f = self._frames[index]
        off = f["offset"]
        nb = f["n"]
        beams = np.frombuffer(self.data, dtype="<u2", count=nb * 2,
                              offset=off + 44).reshape(nb, 2)
        trailer = struct.unpack_from("<7I", self.data, f["trailer"])
        x, y, th = struct.unpack_from("<3f", self.data, f["trailer"])
        # 最后一帧的尾部不是位姿（形如 (1001,0,...)），要求 x/y 落在合理米制范围内才算有效
        ok_pose = (math.isfinite(x) and math.isfinite(y) and math.isfinite(th)
                   and 1.0 < abs(x) < 1e5 and 1.0 <= abs(y) < 1e5 and abs(th) <= 10.0)
        pose = (x, y, th) if ok_pose else None
        counter = trailer[5] if pose is not None and trailer[6] == 0 else None
        return HkkFrame(index, off, f["kind"], f["sub"], f["laser"], nb, beams, pose, counter)

    def frames(self, limit: int | None = None) -> Iterator[HkkFrame]:
        """按顺序迭代关键帧，可限制数量。"""
        m = len(self._frames) if limit is None else min(limit, len(self._frames))
        for i in range(m):
            yield self.frame(i)

    def frame_stats(self) -> dict:
        """关键帧统计：总帧数、各类记录头变体数量、波束数集合、尾部偏移与大小。"""
        kinds: dict[tuple[int, int, int], int] = {}
        for f in self._frames:
            k = (f["kind"], f["sub"], f["laser"])
            kinds[k] = kinds.get(k, 0) + 1
        return {"count": len(self._frames), "variants": kinds,
                "beam_counts": sorted({f["n"] for f in self._frames}),
                "tail_offset": self.tail_offset, "tail_size": len(self.tail)}

    # ---- 尾部关系表 -------------------------------------------------------
    def tail_edges(self) -> list[HkkEdge]:
        """解析尾部 128 字节头之后的 64 字节槽位（关键帧连接/回环约束边）。"""
        edges: list[HkkEdge] = []
        t = self.tail
        n = len(t)
        i = 0
        for off in range(128, n - 63, 64):
            w = struct.unpack_from("<16I", t, off)
            a, b = w[6], w[7]          # 槽位内 u32[6]、u32[7] 为关键帧编号对
            if a == 0 or b == 0:
                continue
            kind = w[9]
            flag = w[8]
            # 普通相邻边：u32[3..5] 存 3 个 float（相对位姿）；type 16 约束边：u32[2..5] 存 4 个 float
            if kind == 16 or any(w[2:6]):
                floats = struct.unpack_from("<4f", t, off + 8)
            elif any(w[3:6]):
                floats = struct.unpack_from("<3f", t, off + 12)
            else:
                floats = ()
            # type 16 槽位在 u32[10..15] 还有 6 个 float 的附加数据
            extra = struct.unpack_from("<6f", t, off + 40) if any(w[10:16]) else ()
            edges.append(HkkEdge(i, a, b, flag, kind,
                                 tuple(float(x) for x in floats),
                                 tuple(float(x) for x in extra)))
            i += 1
        return edges


# --------------------------------------------------------------------------- #
# 地图包封装
# --------------------------------------------------------------------------- #

class HkPackage:
    """打开一个 .hk ZIP 包（或解包后的目录），按需解析各成员。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._members: dict[str, str] = {}
        self._cache: dict[str, object] = {}
        self._zip: zipfile.ZipFile | None = None
        if self.path.is_dir():
            for f in self.path.iterdir():
                self._members[f.suffix.lower()] = f.name
                if f.name.lower() == "pic_info.xml":
                    self._members[".xml"] = f.name
        else:
            self._zip = zipfile.ZipFile(self.path)
            for name in self._zip.namelist():
                ext = Path(name).suffix.lower()
                self._members[ext] = name
                if Path(name).name.lower() == "pic_info.xml":
                    self._members[".xml"] = name

    def read(self, ext: str) -> bytes:
        """按扩展名（如 '.hkb'）读取成员的原始字节。"""
        name = self._members[ext]
        if self._zip is not None:
            return self._zip.read(name)
        return (self.path / name).read_bytes()

    def has(self, ext: str) -> bool:
        return ext in self._members

    @property
    def lmap(self) -> HkpMap:
        if "lmap" not in self._cache:
            self._cache["lmap"] = HkpMap(self.read(".lmap"))
        return self._cache["lmap"]  # type: ignore[return-value]

    @property
    def hkb(self) -> HkpMap:
        if "hkb" not in self._cache:
            self._cache["hkb"] = HkpMap(self.read(".hkb"))
        return self._cache["hkb"]  # type: ignore[return-value]

    @property
    def hka(self) -> HkaMap:
        if "hka" not in self._cache:
            self._cache["hka"] = HkaMap(self.read(".hka"))
        return self._cache["hka"]  # type: ignore[return-value]

    @property
    def hkk(self) -> HkkFile:
        if "hkk" not in self._cache:
            self._cache["hkk"] = HkkFile(self.read(".hkk"))
        return self._cache["hkk"]  # type: ignore[return-value]

    @property
    def pic_info(self) -> PicInfo:
        if "pic_info" not in self._cache:
            self._cache["pic_info"] = parse_pic_info(self.read(".xml"))
        return self._cache["pic_info"]  # type: ignore[return-value]


# --------------------------------------------------------------------------- #
# 一致性校验
# --------------------------------------------------------------------------- #

def verify(pkg: HkPackage) -> list[tuple[str, bool, str]]:
    """对地图包做关键一致性检查，返回 [(检查项, 是否通过, 说明)]。"""
    checks: list[tuple[str, bool, str]] = []

    def add(name: str, ok: bool, detail: str = ""):
        checks.append((name, bool(ok), detail))

    hkb, lmap, hka, hkk = pkg.hkb, pkg.lmap, pkg.hka, pkg.hkk

    # 头部 / JSON
    add("hkb is byte raster", hkb.raster().dtype == np.uint8,
        f"shape={hkb.raster().shape}")
    add("lmap rasters are bit-packed", lmap.raster().dtype == bool,
        f"shape={lmap.raster().shape}")
    add("overview hkb.lmap_md5 == lmap id", hkb.overview.get("lmap_md5") == lmap.map_id,
        f"{hkb.overview.get('lmap_md5')} vs {lmap.map_id}")

    # 栅格等价性：lmap <-> hkb（抽样若干行）
    occ_l, unk_l = lmap.occupied_mask(), lmap.unknown_mask()
    hh, ww = occ_l.shape
    rows = np.arange(0, hh, 97)
    hk_occ = hkb.occupied_mask()[rows]
    hk_unk = hkb.unknown_mask()[rows]
    add("lmap<->hkb occupied masks match (sampled rows)", bool((occ_l[rows] == hk_occ).all()),
        f"{int(occ_l.sum())} occupied cells")
    add("lmap<->hkb unknown masks match (sampled rows)", bool((unk_l[rows] == hk_unk).all()),
        f"{int(unk_l.sum())} unknown cells")

    # hka 对齐：hkb 占用格对应 hka 列号 -792 处的代价应为 254
    rng = np.random.default_rng(0)
    sample_rows = rng.choice(np.arange(2000, hh - 10), size=300, replace=False)
    hit = tot = 0
    for r in sample_rows:
        cs = np.nonzero(hkb.occupied_mask()[int(r)])[0]
        if len(cs) == 0:
            continue
        cs = cs[cs >= -HKA_X_SHIFT]
        if len(cs) == 0:
            continue
        v = hka.raster[int(r), cs + HKA_X_SHIFT] & 0xFF
        hit += int((v == OCCUPIED).sum())
        tot += len(cs)
    add("hka cost==254 on hkb obstacles (shift -792px)", tot > 0 and hit == tot,
        f"{hit}/{tot} sampled obstacle cells")

    # hka 标志位与矢量层对照：0x1000 应覆盖 Updatable 矩形
    def flag_rect_ratio(flag_bit: int, rects: list[tuple[int, int, int, int]]) -> float:
        if not rects or hka.w == 0:
            return 0.0
        mask = np.zeros((hka.h, hka.w), dtype=bool)
        for x1, y1, x2, y2 in rects:
            xa, xb = sorted((x1, x2))
            ya, yb = sorted((y1, y2))
            # 矢量坐标为相对栅格的 mm，先 /20 得 hkb 像素，再加 hka 列偏移
            c1 = int(xa // RASTER_SIZE_MM) + HKA_X_SHIFT
            c2 = int(xb // RASTER_SIZE_MM) + HKA_X_SHIFT
            r1, r2 = int(ya // RASTER_SIZE_MM), int(yb // RASTER_SIZE_MM)
            mask[max(0, r1):min(hka.h, r2 + 1), max(0, c1):min(hka.w, c2 + 1)] = True
        inside = (hka.flag_map() & flag_bit) != 0
        n = int(mask.sum())
        return float((inside & mask).sum() / n) if n else 0.0

    ratio = flag_rect_ratio(FLAG_UPDATABLE_AREA, lmap.updatable_rects())
    add("hka 0x1000 flag covers updatable rects", ratio > 0.97, f"ratio={ratio:.3f}")

    # hkk 结构
    st = hkk.frame_stats()
    add("hkk frame count", len(hkk) > 0, f"{len(hkk)} frames = {st['variants']}")
    f0 = hkk.frame(0)
    nvalid = int(f0.valid_mask().sum())
    add("hkk first frame has beams", f0.beam_count == hkk.beam_count and nvalid > 0,
        f"beams={f0.beam_count}, valid={nvalid}, pose={f0.pose}, counter={f0.counter}")
    edges = hkk.tail_edges()
    add("hkk tail edges parsed", len(edges) > 0, f"{len(edges)} edge slots")

    return checks


# --------------------------------------------------------------------------- #
# 命令行接口
# --------------------------------------------------------------------------- #

def _cmd_info(pkg: HkPackage, args):
    print(f"package: {pkg.path}")
    print("members:", ", ".join(sorted(k for k in pkg._members if k != ".xml")))
    for tag, m in (("lmap", pkg.lmap), ("hkb", pkg.hkb)):
        print(f"\n[{tag}] id={m.map_id} overview={m.overview}")
        for L in m.layers:
            p = L.private
            if L.is_raster_like():
                print(f"  layer {L.layer_id:4d} {L.name:14s} {L.type:14s} "
                      f"{p['w']}x{p['h']} offset={p['offset']} len={p['len']}")
            else:
                counts = {k: len(v) for k, v in p.items() if isinstance(v, list)}
                print(f"  layer {L.layer_id:4d} {L.name:14s} {L.type:14s} {counts}")
    hka = pkg.hka
    print(f"\n[hka] version={hka.version} {hka.w}x{hka.h} raster_size={hka.raster_size_mm} "
          f"offset=({hka.offset_x_mm:.0f},{hka.offset_y_mm:.0f}) org=({hka.org_x_mm_f},{hka.org_y_mm_f}) "
          f"counts={hka.counts}")
    if pkg.has(".hkk"):
        hkk = pkg.hkk
        st = hkk.frame_stats()
        print(f"\n[hkk] {st['count']} frames, beams={st['beam_counts']}, "
              f"variants={st['variants']}, tail_offset={st['tail_offset']} tail_size={st['tail_size']}")
    if pkg.has(".xml"):
        pi = pkg.pic_info
        print(f"\n[pic_info] center=({pi.xpos},{pi.ypos}) size={pi.width}x{pi.height} "
              f"fb_infos={len(pi.fb_infos)} scores={pi.scores}")


def _cmd_layer(pkg: HkPackage, args):
    tag = args.map
    m = pkg.hka if tag == "hka" else getattr(pkg, tag)
    if tag == "hka":
        # hka 直接打印指定行列区域的原始 u16 值
        for r in range(args.row, args.row + args.rows):
            vals = m.raster[r, args.col:args.col + args.cols]
            print(f"hka row {r} cols {args.col}..{args.col + args.cols - 1}: {vals.tolist()}")
        return
    L = m.layer(int(args.layer)) if args.layer.lstrip("-").isdigit() else m.layer(args.layer)
    print(f"{tag} layer {L.layer_id} {L.name} {L.type}: {L.private}")
    if args.stats and L.is_raster_like():
        a = m.layer_array(L)
        if a.dtype == np.uint8:
            vals, cnt = np.unique(a, return_counts=True)
            print("  value counts:", dict(zip(vals.tolist(), cnt.tolist())))
        else:
            print(f"  bit=1 count: {int(a.sum())} of {a.size}")


def _cmd_vector(pkg: HkPackage, args):
    m = pkg.hkb if pkg.has(".hkb") else pkg.lmap
    names = [L.name for L in m.layers if not L.is_raster_like()]
    if not args.layer:
        print("vector layers:", names)
        return
    p = m.vector(args.layer)
    print(f"{args.layer}: {json.dumps(p, ensure_ascii=False)}")


def _cmd_frames(pkg: HkPackage, args):
    hkk = pkg.hkk
    for f in hkk.frames(limit=args.limit):
        pose = None if f.pose is None else tuple(round(v, 4) for v in f.pose)
        print(f"#{f.index:5d} off={f.offset:9d} kind={f.kind} sub={f.sub} laser={f.laser_param} "
              f"beams={f.beam_count} valid={int(f.valid_mask().sum()):3d} "
              f"pose={pose} counter={f.counter}")


def _cmd_frame(pkg: HkPackage, args):
    f = pkg.hkk.frame(args.index)
    print(f"frame {f.index}: offset={f.offset} kind={f.kind} sub={f.sub} laser={f.laser_param} "
          f"beams={f.beam_count}")
    print(f"pose(world m / rad)={f.pose} counter={f.counter}")
    print(f"valid beams={int(f.valid_mask().sum())} / {f.beam_count}")
    print("first 12 beams (distance_mm, value):", f.beams[:12].tolist())
    d = f.beams[:, 0].astype(np.int64)
    print(f"distance stats: min={d[d < 50000].min() if (d < 50000).any() else None} "
          f"max={d[d < 50000].max() if (d < 50000).any() else None} sentinel={int((d >= 50000).sum())}")
    if args.points:
        pts = f.to_points()
        print("projected world points (mm), first 10:")
        for p in pts[:10]:
            print("  ", np.round(p, 1).tolist())


def _cmd_tail(pkg: HkPackage, args):
    hkk = pkg.hkk
    edges = hkk.tail_edges()
    print(f"tail offset={hkk.tail_offset} size={len(hkk.tail)} edge_slots={len(edges)}")
    plain = [e for e in edges if not any(e.floats)]
    with_pose = [e for e in edges if any(e.floats)]
    print(f"  plain adjacent slots: {len(plain)}, slots with float data: {len(with_pose)}")
    seq = [(e.a, e.b) for e in edges]
    # 统计前后槽位首尾相接的次数（a 等于上一条的 b）
    chain = 0
    prev_b = None
    for a, b in seq:
        if prev_b is not None and a == prev_b:
            chain += 1
        prev_b = b
    print(f"  consecutive links a==prev.b: {chain}, range a/b: {min(seq, key=lambda t: t[0])} .. "
          f"max b={max(t[1] for t in seq)}")
    limit = args.limit or 10
    print("first slots:")
    for e in edges[:limit]:
        print("  ", e)
    if args.verbose:
        print("all slots:")
        for e in edges:
            print("  ", e)


def _cmd_sample(pkg: HkPackage, args):
    x, y = args.x, args.y
    m = pkg.hkb if pkg.has(".hkb") else pkg.lmap
    c, r = world_to_pixel(x, y)
    ci, ri = int(math.floor(c)), int(math.floor(r))
    print(f"world=({x},{y}) mm -> raster pixel (col={ci}, row={ri})")
    if pkg.has(".hkb"):
        cls = ("free", "unknown", "occupied")[int(m.classes()[ri, ci])]
        print(f"  hkb value={int(m.raster()[ri, ci])} ({cls})")
    if pkg.has(".lmap"):
        lm = pkg.lmap
        print(f"  lmap occupied={bool(lm.occupied_mask()[ri, ci])} "
              f"unknown={bool(lm.unknown_mask()[ri, ci])}")
    if pkg.has(".hka"):
        hk = pkg.hka
        hc, hr = hk.hkb_to_hka_pixel(ci, ri)
        v = hk.raster_at_hkb_pixel(ci, ri)
        print(f"  hka pixel (col={hc}, row={hr}) value={v['raw']} -> {decode_hka_value(v['raw'])}"
              if v else "  hka pixel out of range")


def _cmd_export_png(pkg: HkPackage, args):
    from PIL import Image
    m = pkg.hkb if pkg.has(".hkb") else pkg.lmap
    rgba = m.preview_rgba(scale=args.scale)
    Image.fromarray(rgba, "RGBA").save(args.out)
    print(f"wrote {args.out}: {rgba.shape[1]}x{rgba.shape[0]} RGBA (scale 1/{args.scale})")


def _cmd_verify(pkg: HkPackage, args):
    ok_all = True
    for name, ok, detail in verify(pkg):
        ok_all &= ok
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    sys.exit(0 if ok_all else 1)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="解析海康 .hk SLAM 激光地图包")
    ap.add_argument("path", help=".hk 压缩包，或已解包的文件目录")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("info", help="总览：各成员概要信息")
    p.set_defaults(func=_cmd_info)

    p = sub.add_parser("verify", help="运行关键一致性校验")
    p.set_defaults(func=_cmd_verify)

    p = sub.add_parser("layer", help="查看某个栅格层")
    p.add_argument("--map", choices=("hkb", "lmap", "hka"), default="hkb")
    p.add_argument("--layer", default="300", help="图层编号或名称（hkb/lmap）")
    p.add_argument("--stats", action="store_true", help="打印取值/bit 统计")
    p.add_argument("--row", type=int, default=12000, help="仅 hka：起始行")
    p.add_argument("--rows", type=int, default=1, help="仅 hka：行数")
    p.add_argument("--col", type=int, default=8000, help="仅 hka：起始列")
    p.add_argument("--cols", type=int, default=32, help="仅 hka：列数")
    p.set_defaults(func=_cmd_layer)

    p = sub.add_parser("vector", help="打印矢量层内容")
    p.add_argument("--layer", help="图层名称，如 REFLECTOR、TAG、'Invalid Area'、'Stable Area'、'Updatale Area'")
    p.set_defaults(func=_cmd_vector)

    p = sub.add_parser("frames", help="列出 hkk 关键帧")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=_cmd_frames)

    p = sub.add_parser("frame", help="查看单个 hkk 关键帧")
    p.add_argument("index", type=int)
    p.add_argument("--points", action="store_true", help="同时用近似方位角模型把波束投影成世界坐标点")
    p.set_defaults(func=_cmd_frame)

    p = sub.add_parser("tail", help="汇总 hkk 尾部关键帧关系表")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(func=_cmd_tail)

    p = sub.add_parser("sample", help="按世界坐标（mm）查询各图层取值")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    p.set_defaults(func=_cmd_sample)

    p = sub.add_parser("export-png", help="导出栅格预览 PNG")
    p.add_argument("out")
    p.add_argument("--scale", type=int, default=4)
    p.set_defaults(func=_cmd_export_png)

    args = ap.parse_args(argv)
    pkg = HkPackage(args.path)
    args.func(pkg, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())