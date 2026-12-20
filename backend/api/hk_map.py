"""海康 SLAM 激光地图包（.hk）查看 / 回放接口（低内存版）。

.hkb / .hka 解压后可达数百 MB，因此后端全程采用流式处理：
  - 读取元信息 / hka 头时边解压边丢弃，只保留需要的尾部 JSON 或头部字段；
  - 渲染栅格 PNG 时流式解压并按需抽取采样行 / 列，不保留完整栅格；
  - 点击采样所需的随机访问改为按 4MB 分块重新压缩的紧凑缓存（约 20MB）；
  - 每个包仅保留元信息、矢量、PNG 缓存与回放数据。
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import struct
import threading
import uuid
import zipfile
import zlib
from collections import OrderedDict
from pathlib import Path

import numpy as np
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from PIL import Image

from util.codec import hk_map as hk
from util.codec import laser_log
from util.core.projects import project_data_dir

hk_router = APIRouter(prefix="/hk", tags=["hk"])

_LEGACY_DATA_DIR = Path(__file__).parent.parent.parent / "util" / "data" / "hk"
_LEGACY_LASER_DIR = Path(__file__).parent.parent.parent / "util" / "data" / "hk_laser"


def _migrate_legacy_dir(legacy: Path, target: Path) -> None:
    """把旧版全局目录中的文件迁移到当前项目的数据目录。"""
    target.mkdir(parents=True, exist_ok=True)
    if not legacy.is_dir():
        return
    for f in legacy.iterdir():
        if not f.is_file():
            continue
        dest = target / f.name
        if not dest.exists():
            shutil.move(str(f), str(dest))


DATA_DIR = project_data_dir() / "hk"
LASER_DIR = project_data_dir() / "hk_laser"
_migrate_legacy_dir(_LEGACY_DATA_DIR, DATA_DIR)
_migrate_legacy_dir(_LEGACY_LASER_DIR, LASER_DIR)

_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_MAX_OUT_PIXELS = 30_000_000
_ZLIB_HEADS = (0x01, 0x5E, 0x9C, 0xDA)
_BLOCK_SIZE = 4 << 20


# --------------------------------------------------------------------------- #
# 流式解压 / 随机读取
# --------------------------------------------------------------------------- #

def _compressed_view(raw: bytes) -> bytes | None:
    """与 hk_map._maybe_decompress 一致：识别可选的 4 字节前缀 + zlib 流。"""
    if len(raw) > 2 and raw[0] == 0x78 and raw[1] in _ZLIB_HEADS:
        return raw
    if len(raw) > 6 and raw[4] == 0x78 and raw[5] in _ZLIB_HEADS:
        return raw[4:]
    return None


def _iter_decompressed(raw: bytes, in_chunk: int = 1 << 16, out_chunk: int = 1 << 21):
    """流式解压 zip 成员，按约 out_chunk 大小产出解压结果，峰值内存很小。"""
    comp = _compressed_view(raw)
    if comp is None:
        for i in range(0, len(raw), out_chunk):
            yield raw[i:i + out_chunk]
        return
    dec = zlib.decompressobj()
    pos = 0
    n = len(comp)
    while pos < n:
        data = comp[pos:pos + in_chunk]
        pos += len(data)
        out = dec.decompress(data, out_chunk)
        while True:
            if out:
                yield out
            if not dec.unconsumed_tail:
                break
            out = dec.decompress(dec.unconsumed_tail, out_chunk)
            if not out and not dec.unconsumed_tail:
                break
    tail = dec.flush()
    if tail:
        yield tail


class _PayloadReader:
    """对解压流做顺序随机区间读取，跳过不需要的数据时不保留在内存里。"""

    def __init__(self, raw_member: bytes):
        self._it = _iter_decompressed(raw_member)
        self._buf = bytearray()
        self._off = 0
        self._cur = 0
        self._eof = False

    def _abs_end(self) -> int:
        return self._off + len(self._buf)

    def _compact(self):
        if self._cur > (1 << 20):
            del self._buf[:self._cur]
            self._off += self._cur
            self._cur = 0

    def _pull(self) -> bool:
        if self._eof:
            return False
        try:
            chunk = next(self._it)
        except StopIteration:
            self._eof = True
            return False
        self._buf.extend(chunk)
        return True

    def _drop_before(self, idx: int):
        if idx <= 0:
            return
        del self._buf[:idx]
        self._off += idx
        self._cur = 0

    def skip_to(self, target: int):
        if target < self._off + self._cur:
            raise ValueError("stream cannot seek backwards")
        # 目标在当前缓冲之外：整块丢弃继续向后抽流，缓冲区始终只有一小块
        while self._abs_end() < target and not self._eof:
            self._off += len(self._buf)
            self._buf.clear()
            self._cur = 0
            self._pull()
        if target >= self._off:
            self._cur = max(self._cur, min(target - self._off, len(self._buf)))
        self._compact()

    def read(self, offset: int, n: int) -> bytes:
        if offset < self._off + self._cur:
            raise ValueError("stream cannot seek backwards")
        self.skip_to(offset)
        while self._abs_end() - offset < n and not self._eof:
            self._drop_before(offset - self._off)
            self._pull()
        start = offset - self._off
        if start < 0 or start > len(self._buf):
            return b""
        end = min(len(self._buf), start + n)
        data = bytes(self._buf[start:end])
        self._cur = end
        self._compact()
        return data


# --------------------------------------------------------------------------- #
# 解析辅助
# --------------------------------------------------------------------------- #

def _decode_json_bytes(tail: bytes) -> dict:
    """部分旧固件生成的 JSON 元信息含 GBK 中文图层名，UTF-8 失败时回退 GB18030。"""
    tail = tail.rstrip(b"\x00")
    try:
        text = tail.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = tail.decode("gb18030")
        except UnicodeDecodeError:
            text = tail.decode("utf-8", "replace")
    return json.loads(text)


def _parse_hkp_meta(raw_member: bytes) -> dict:
    """.lmap / .hkb 的 JSON 元信息在 payload 尾部：流式跳到尾部读取，不保留栅格。"""
    reader = _PayloadReader(raw_member)
    head = reader.read(0, 48)
    if head[:4] != b"HKP#":
        raise ValueError(f"not an HKP# map: magic={head[:4]!r}")
    map_id = head[4:36].decode("ascii", "replace")
    json_offset, json_len = struct.unpack_from("<II", head, 40)
    meta = _decode_json_bytes(reader.read(json_offset, json_len))
    layers = [
        {
            "layer_id": int(x["layer_id"]),
            "name": x["name"],
            "type": x["type"],
            "private": x.get("private", {}),
        }
        for x in meta.get("layer", [])
    ]
    return {"map_id": map_id, "overview": meta.get("overview", {}), "layers": layers}


def _parse_hka_header(raw_member: bytes) -> dict:
    """.hka 头部字段都在起始 0x158 字节内，读完即可停止解压。"""
    reader = _PayloadReader(raw_member)
    p = reader.read(0, 0x158)
    if p[:4] != b"HKP$":
        raise ValueError(f"not an HKP$ map: magic={p[:4]!r}")
    u32 = lambda off: struct.unpack_from("<I", p, off)[0]
    counts = {
        "reflector": [u32(0x38), u32(0x3C)],
        "stable": [u32(0x94), u32(0x98)],
        "invalid": [u32(0xB0), u32(0xB4)],
        "updatable": [u32(0x104), u32(0x108)],
    }
    org_x, org_y = struct.unpack_from("<ff", p, 0x50)
    return {
        "version": u32(0x08),
        "w": u32(0x5C),
        "h": u32(0x60),
        "raster_size_mm": u32(0x58),
        "offset_x_mm": u32(0x68) / 1000.0,
        "offset_y_mm": u32(0x6C) / 1000.0,
        "org_x_m": round(float(org_x), 3),
        "org_y_m": round(float(org_y), 3),
        "counts": counts,
    }


def _is_raster_layer(layer: dict) -> bool:
    p = layer["private"]
    return all(k in p for k in ("w", "h", "offset", "len"))


def _raster_layer(meta: dict) -> dict:
    for L in meta["layers"]:
        if L["type"] == "TYPE_RASTER" or (
            _is_raster_layer(L) and L["private"].get("w") == L["private"].get("stride")
        ):
            return L
    raise ValueError("no raster layer")


def _check_scale(w: int, h: int, scale: int) -> tuple[int, int]:
    if scale < 1 or scale > 64 or (scale & (scale - 1)):
        raise ValueError("scale 必须是 1~64 之间的 2 的幂")
    out_w = (w + scale - 1) // scale
    out_h = (h + scale - 1) // scale
    if out_w * out_h > _MAX_OUT_PIXELS:
        raise ValueError(f"scale={scale} 时图像过大（{out_w}x{out_h}），请使用更大的 scale（如 4/8/16）")
    return out_w, out_h


# --------------------------------------------------------------------------- #
# 栅格渲染 LUT / 流式采样
# --------------------------------------------------------------------------- #

_BASE_PALETTE = np.array(
    [
        [239, 240, 242, 255],  # 0 空闲：浅灰
        [0, 0, 0, 0],          # 1 未知：透明
        [0, 0, 0, 255],        # 2 占用：黑
    ],
    dtype=np.uint8,
)


def _build_cost_lut() -> np.ndarray:
    lut = np.zeros((256, 4), dtype=np.uint8)
    stops = [
        (0.00, (60, 140, 255, 90)),
        (0.35, (60, 210, 190, 150)),
        (0.65, (250, 210, 80, 190)),
        (0.85, (255, 110, 70, 215)),
        (1.00, (255, 40, 40, 240)),
    ]
    for v in range(1, 256):
        t = v / 255.0
        i = 0
        while i < len(stops) - 2 and t > stops[i + 1][0]:
            i += 1
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        f = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
        lut[v] = [int(c0[j] + (c1[j] - c0[j]) * f) for j in range(4)]
    return lut


_COST_LUT = _build_cost_lut()

_FLAG_BITS = {
    "hka_invalid": (hk.FLAG_INVALID_AREA, (255, 80, 80, 170)),
    "hka_stable": (hk.FLAG_STABLE_OBSTACLE, (255, 210, 70, 180)),
    "hka_updatable": (hk.FLAG_UPDATABLE_AREA, (60, 220, 120, 180)),
}

_IMAGE_LAYERS = ("base", "lmap", "hka_cost", "hka_flags", *_FLAG_BITS)
_HKA_LAYERS = ("hka_cost", "hka_flags", *_FLAG_BITS)


def _png_bytes(rgba: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, format="PNG", compress_level=3)
    return buf.getvalue()


def _rows_plan(h: int, scale: int) -> tuple[int, int, int]:
    """输出图像行数、最底行对应的栅格行、相邻输出行间隔（均为栅格行）。"""
    out_h = (h + scale - 1) // scale
    r_min = h - 1 - (out_h - 1) * scale
    return out_h, r_min, scale


def _read_byte_row(reader: _PayloadReader, priv: dict, row: int) -> bytes | None:
    w, h, off, ln = int(priv["w"]), int(priv["h"]), int(priv["offset"]), int(priv["len"])
    if row < 0 or row >= h:
        return None
    if off + ln > 0 and ln == w * h:
        return reader.read(off + row * w, w)
    return None


def _sample_bit_layer(raw_member: bytes, priv: dict, scale: int) -> np.ndarray:
    """位压缩（或 1 字节/格）布尔栅格：流式按输出行抽样。"""
    w, h, off, ln = int(priv["w"]), int(priv["h"]), int(priv["offset"]), int(priv["len"])
    stride = int(priv.get("stride", w))
    out_w, out_h = _check_scale(w, h, scale)
    out = np.zeros((out_h, out_w), dtype=bool)
    cols = np.arange(out_w, dtype=np.int64) * scale
    out_h, r_min, step = _rows_plan(h, scale)
    reader = _PayloadReader(raw_member)
    if ln == w * h:
        for k in range(out_h):
            r = r_min + k * step
            row = reader.read(off + r * w, w)
            if len(row) < w:
                break
            out[out_h - 1 - k] = np.frombuffer(row, dtype=np.uint8)[cols] != 0
    else:
        bpr = (stride + 7) // 8
        byte_idx = cols // 8
        bit_mask = (1 << (cols % 8)).astype(np.uint8)
        for k in range(out_h):
            r = r_min + k * step
            row = reader.read(off + r * bpr, bpr)
            if len(row) < bpr:
                break
            arr = np.frombuffer(row, dtype=np.uint8)
            out[out_h - 1 - k] = (arr[byte_idx] & bit_mask) != 0
    return out


# --------------------------------------------------------------------------- #
# 包句柄与缓存
# --------------------------------------------------------------------------- #

_MAX_IMAGE_CACHE_ENTRIES = 12
_MAX_IMAGE_CACHE_BYTES = 20 << 20


class _Handle:
    def __init__(self, file_id: str, path: Path):
        self.id = file_id
        self.path = path
        self.name = path.name.split("__", 1)[1] if "__" in path.name else path.name
        self.lock = threading.RLock()
        self._zip: zipfile.ZipFile | None = None
        self._members: dict[str, str] = {}
        self._meta: dict[str, dict] = {}
        self._hka_header: dict | None = None
        self._hkk: hk.HkkFile | None = None
        self._pic_info: hk.PicInfo | None = None
        self._scan: dict | None = None
        self._replay: tuple[dict, bytes] | None = None
        self._images: "OrderedDict[tuple[str, int], bytes]" = OrderedDict()
        self._image_bytes = 0
        self._info: dict | None = None
        self._vectors: dict | None = None

    def close(self):
        with self.lock:
            if self._zip is not None:
                try:
                    self._zip.close()
                except Exception:
                    pass
                self._zip = None
            self._images.clear()
            self._image_bytes = 0
            self._replay = None
            self._scan = None
            self._hkk = None
            self._meta.clear()
            self._info = None
            self._vectors = None
            self._pic_info = None
            self._hka_header = None

    def _cached_image(self, key: tuple[str, int]) -> bytes | None:
        data = self._images.get(key)
        if data is not None:
            self._images.move_to_end(key)
        return data

    def _store_image(self, key: tuple[str, int], data: bytes) -> None:
        old = self._images.pop(key, None)
        if old is not None:
            self._image_bytes -= len(old)
        self._images[key] = data
        self._image_bytes += len(data)
        while len(self._images) > _MAX_IMAGE_CACHE_ENTRIES or (
            len(self._images) > 1 and self._image_bytes > _MAX_IMAGE_CACHE_BYTES
        ):
            _, dropped = self._images.popitem(last=False)
            self._image_bytes -= len(dropped)

    # ---- ZIP 读取 ---------------------------------------------------------
    def _ensure_zip(self) -> zipfile.ZipFile:
        if self._zip is None:
            self._zip = zipfile.ZipFile(self.path)
            self._members = {}
            for name in self._zip.namelist():
                ext = Path(name).suffix.lower()
                self._members.setdefault(ext, name)
                if Path(name).name.lower() == "pic_info.xml":
                    self._members[".xml"] = name
        return self._zip

    def has(self, ext: str) -> bool:
        with self.lock:
            self._ensure_zip()
            return ext in self._members

    def read_raw(self, ext: str) -> bytes:
        with self.lock:
            z = self._ensure_zip()
            return z.read(self._members[ext])

    # ---- 轻量解析 ---------------------------------------------------------
    def meta(self, ext: str) -> dict:
        with self.lock:
            if ext not in self._meta:
                self._meta[ext] = _parse_hkp_meta(self.read_raw(ext))
            return self._meta[ext]

    def hkk(self) -> hk.HkkFile:
        with self.lock:
            if self._hkk is None:
                self._hkk = hk.HkkFile(self.read_raw(".hkk"))
            return self._hkk

    def pic_info(self) -> hk.PicInfo:
        with self.lock:
            if self._pic_info is None:
                self._pic_info = hk.parse_pic_info(self.read_raw(".xml"))
            return self._pic_info

    def hka_header(self) -> dict:
        with self.lock:
            if self._hka_header is None:
                self._hka_header = _parse_hka_header(self.read_raw(".hka"))
            return self._hka_header

    def _frame_scan(self) -> dict:
        with self.lock:
            if self._scan is None:
                hkk = self.hkk()
                indices, poses, counts = [], [], []
                for i in range(len(hkk)):
                    f = hkk.frame(i)
                    if f.pose is None:
                        continue
                    indices.append(i)
                    poses.append(f.pose)
                    counts.append(int(f.counter or 0))
                diffs = np.diff(np.asarray(counts, dtype=np.int64))
                good = diffs[(diffs > 0) & (diffs < 100000)]
                real_frame_sec = float(np.median(good) / 1000.0) if len(good) else 0.61
                self._scan = {
                    "indices": indices,
                    "poses": poses,
                    "counts": counts,
                    "real_frame_sec": real_frame_sec,
                }
            return self._scan

    # ---- 汇总信息 ---------------------------------------------------------
    def _layers_summary(self, meta: dict) -> list[dict]:
        out = []
        for L in meta["layers"]:
            p = L["private"]
            item = {"layer_id": L["layer_id"], "name": L["name"], "type": L["type"]}
            if _is_raster_layer(L):
                item.update(
                    {
                        "raster": True,
                        "w": int(p["w"]),
                        "h": int(p["h"]),
                        "len": int(p["len"]),
                        "stride": int(p.get("stride", p["w"])),
                    }
                )
            else:
                item["raster"] = False
                item["counts"] = {k: len(v) for k, v in p.items() if isinstance(v, list)}
                if "width" in p:
                    item["board_width"] = p["width"]
                if "unit" in p:
                    item["unit"] = p["unit"]
            out.append(item)
        return out

    def info(self) -> dict:
        if self._info is not None:
            return self._info
        with self.lock:
            if self._info is not None:
                return self._info
            has_hkb = self.has(".hkb")
            has_lmap = self.has(".lmap")
            has_hka = self.has(".hka")
            has_hkk = self.has(".hkk")
            has_xml = self.has(".xml")

            hkb_meta = self.meta(".hkb") if has_hkb else None
            lmap_meta = self.meta(".lmap") if has_lmap else None
            base_meta = hkb_meta or lmap_meta
            if base_meta is None:
                raise ValueError("地图包缺少 .hkb / .lmap")
            rl = _raster_layer(base_meta)
            raster_w = int(rl["private"]["w"])
            raster_h = int(rl["private"]["h"])

            hkk_info = None
            if has_hkk:
                hkk = self.hkk()
                st = hkk.frame_stats()
                scan = self._frame_scan()
                hkk_info = {
                    "frames": len(hkk),
                    "beam_count": int(hkk.beam_count),
                    "beam_counts": st["beam_counts"],
                    "variants": [
                        {"kind": k[0], "sub": k[1], "laser": k[2], "count": v}
                        for k, v in st["variants"].items()
                    ],
                    "tail_offset": st["tail_offset"],
                    "tail_size": st["tail_size"],
                    "pose_frames": len(scan["indices"]),
                    "real_frame_sec": round(scan["real_frame_sec"], 3),
                }

            pic = None
            if has_xml:
                pi = self.pic_info()
                pic = {
                    "center": [pi.xpos, pi.ypos],
                    "size": [pi.width, pi.height],
                    "fb_count": len(pi.fb_infos),
                    "fb_infos": [[x, y, th] for x, y, th in pi.fb_infos],
                    "scores": pi.scores,
                }

            vectors = self._vectors_meta(base_meta, has_xml)
            self._info = {
                "id": self.id,
                "name": self.name,
                "size": self.path.stat().st_size,
                "members": sorted(
                    {k for k in self._members if k != ".xml"}
                    | ({".xml"} if has_xml else set())
                ),
                "world": {
                    "x0": hk.WORLD_X0_MM,
                    "y0": hk.WORLD_Y0_MM,
                    "cell_mm": hk.RASTER_SIZE_MM,
                    "raster_w": raster_w,
                    "raster_h": raster_h,
                    "hka_x_shift": hk.HKA_X_SHIFT,
                },
                "hkb": {
                    "map_id": hkb_meta["map_id"],
                    "overview": hkb_meta["overview"],
                    "layers": self._layers_summary(hkb_meta),
                } if hkb_meta else None,
                "lmap": {
                    "map_id": lmap_meta["map_id"],
                    "overview": lmap_meta["overview"],
                    "layers": self._layers_summary(lmap_meta),
                } if lmap_meta else None,
                "hka": self.hka_header() if has_hka else None,
                "hkk": hkk_info,
                "pic_info": pic,
                "vectors": vectors,
            }
        return self._info

    # ---- 矢量层 -----------------------------------------------------------
    def _vectors_meta(self, meta: dict, has_xml: bool) -> dict:
        ox, oy = hk.WORLD_X0_MM, hk.WORLD_Y0_MM
        layers = [L for L in meta["layers"] if not _is_raster_layer(L)]

        def _find(*keywords: str, ids: tuple[int, ...] = ()) -> dict:
            # 新固件图层名为英文，旧固件为 GBK 中文（如「激光无效区」），按名称关键词与 layer_id 兼容
            for L in layers:
                nm = L["name"].lower()
                if any(k in nm for k in keywords) or L["layer_id"] in ids:
                    return L["private"]
            return {}

        def _poses(priv: dict):
            p = priv.get("pose", [])
            if not isinstance(p, list):
                return []
            return [[float(r[0]) + ox, float(r[1]) + oy, int(r[2])] for r in p]

        def _rects(priv: dict):
            p = priv.get("rectangle", [])
            if not isinstance(p, list):
                return []
            return [
                [float(r[0]) + ox, float(r[1]) + oy, float(r[2]) + ox, float(r[3]) + oy]
                for r in p
            ]

        def _lines(priv: dict):
            p = priv.get("line", [])
            if not isinstance(p, list):
                return []
            return [
                [float(r[0]) + ox, float(r[1]) + oy, float(r[2]) + ox, float(r[3]) + oy, float(r[4])]
                for r in p
            ]

        refl = _find("reflector", ids=(500,))
        tag = _find("tag", ids=(502,))
        invalid = _find("invalid", "无效", ids=(301,))
        stable = _find("stable", "稳定", ids=(302,))
        updatable = _find("updat", "可更新", ids=(305,))
        out = {
            "reflectors": _poses(refl),
            "reflector_width": float(refl.get("width", 100) or 100),
            "tags": _poses(tag),
            "invalid_lines": _lines(invalid),
            "stable_rects": _rects(stable),
            "updatable_rects": _rects(updatable),
            "pic_fb": [],
        }
        if has_xml:
            pi = self.pic_info()
            out["pic_fb"] = [[x, y, th] for x, y, th in pi.fb_infos]
        return out

    def vectors(self) -> dict:
        if self._vectors is None:
            with self.lock:
                if self._vectors is None:
                    meta = self.meta(".hkb") if self.has(".hkb") else self.meta(".lmap")
                    self._vectors = self._vectors_meta(meta, self.has(".xml"))
        return self._vectors

    # ---- 栅格渲染（全流式） -----------------------------------------------
    def render_image(self, layer: str, scale: int) -> bytes:
        if layer not in _IMAGE_LAYERS:
            raise ValueError(f"未知图层 {layer!r}，可选：{', '.join(_IMAGE_LAYERS)}")
        key = (layer, scale)
        cached = self._cached_image(key)
        if cached is not None:
            return cached
        with self.lock:
            cached = self._cached_image(key)
            if cached is not None:
                return cached
            self.info()
            if layer in _HKA_LAYERS:
                self._render_all_hka(scale)
            elif layer == "base":
                self._store_image(key, self._render_hkb(scale))
            elif layer == "lmap":
                self._store_image(key, self._render_lmap(scale))
            return self._cached_image(key) or b""

    def _base_dims(self) -> tuple[int, int]:
        meta = self.meta(".hkb") if self.has(".hkb") else self.meta(".lmap")
        rl = _raster_layer(meta)
        return int(rl["private"]["w"]), int(rl["private"]["h"])

    def _render_hkb(self, scale: int) -> bytes:
        priv = _raster_layer(self.meta(".hkb"))["private"]
        w, h, off, ln = int(priv["w"]), int(priv["h"]), int(priv["offset"]), int(priv["len"])
        out_w, out_h = _check_scale(w, h, scale)
        out_h, r_min, step = _rows_plan(h, scale)
        cols = np.arange(out_w, dtype=np.int64) * scale
        cls = np.empty((out_h, out_w), dtype=np.uint8)
        reader = _PayloadReader(self.read_raw(".hkb"))
        if ln == w * h:
            for k in range(out_h):
                r = r_min + k * step
                row = reader.read(off + r * w, w)
                if len(row) < w:
                    cls[out_h - 1 - k] = 1
                    continue
                vals = np.frombuffer(row, dtype=np.uint8)[cols]
                cls[out_h - 1 - k] = np.where(vals == 0, 0, np.where(vals == 128, 1, 2))
        else:
            # 位压缩兜底（hkb 通常为 1 字节/格）
            bools = _sample_bit_layer(self.read_raw(".hkb"), priv, scale)
            cls[:] = np.where(bools, 2, 0)
        return _png_bytes(_BASE_PALETTE[cls])

    def _render_lmap(self, scale: int) -> bytes:
        raw = self.read_raw(".lmap")
        meta = self.meta(".lmap")
        rl = _raster_layer(meta)
        w, h = int(rl["private"]["w"]), int(rl["private"]["h"])
        _check_scale(w, h, scale)
        occ = _sample_bit_layer(raw, rl["private"], scale)
        unk_layer = next(
            (
                L
                for L in meta["layers"]
                if "UNKNOWN" in L["name"].upper() and _is_raster_layer(L)
            ),
            None,
        )
        cls = np.zeros(occ.shape, dtype=np.uint8)
        if unk_layer is not None:
            cls[_sample_bit_layer(raw, unk_layer["private"], scale)] = 1
        cls[occ] = 2
        return _png_bytes(_BASE_PALETTE[cls])

    def _render_all_hka(self, scale: int) -> None:
        remaining = [(l, scale) for l in _HKA_LAYERS if (l, scale) not in self._images]
        if not remaining:
            return
        hdr = self.hka_header()
        hka_w, hka_h = hdr["w"], hdr["h"]
        w, h = self._base_dims()
        out_w, out_h = _check_scale(w, h, scale)
        out_h, r_min, step = _rows_plan(h, scale)

        hka_cols = np.arange(out_w, dtype=np.int64) * scale + hk.HKA_X_SHIFT
        valid_c = (hka_cols >= 0) & (hka_cols < hka_w)
        c_idx = np.nonzero(valid_c)[0]
        hc_valid = hka_cols[valid_c]

        sub = np.zeros((out_h, out_w), dtype=np.uint16)
        row_bytes = hka_w * 2
        reader = _PayloadReader(self.read_raw(".hka"))
        if len(c_idx):
            for k in range(out_h):
                r = r_min + k * step
                if r >= hka_h:
                    continue
                raw_row = reader.read(hk.HKA_HEADER_SIZE + r * row_bytes, row_bytes)
                if len(raw_row) < row_bytes:
                    break
                rowarr = np.frombuffer(raw_row, dtype="<u2")
                sub[out_h - 1 - k, c_idx] = rowarr[hc_valid]

        want = {l for l, _ in remaining}
        if "hka_cost" in want:
            self._store_image(("hka_cost", scale), _png_bytes(
                _COST_LUT[(sub & 0xFF).astype(np.uint8)]
            ))
        if "hka_flags" in want:
            r = np.zeros(sub.shape, dtype=np.uint16)
            g = np.zeros(sub.shape, dtype=np.uint16)
            b = np.zeros(sub.shape, dtype=np.uint16)
            hit = np.zeros(sub.shape, dtype=bool)
            for bit, (cr, cg, cb, _a) in _FLAG_BITS.values():
                m = (sub & bit) != 0
                hit |= m
                r[m] += cr
                g[m] += cg
                b[m] += cb
            rgba = np.zeros((*sub.shape, 4), dtype=np.uint8)
            rgba[..., 0] = np.minimum(r, 255)
            rgba[..., 1] = np.minimum(g, 255)
            rgba[..., 2] = np.minimum(b, 255)
            rgba[hit, 3] = 170
            self._store_image(("hka_flags", scale), _png_bytes(rgba))
        for layer in _FLAG_BITS:
            if layer not in want:
                continue
            bit, color = _FLAG_BITS[layer]
            hit = (sub & bit) != 0
            rgba = np.zeros((*sub.shape, 4), dtype=np.uint8)
            rgba[hit] = color
            self._store_image((layer, scale), _png_bytes(rgba))

    # ---- 回放 -------------------------------------------------------------
    def replay_meta(self) -> dict:
        if not self.has(".hkk"):
            raise ValueError("该地图包不含 .hkk 关键帧数据")
        hkk = self.hkk()
        scan = self._frame_scan()
        return {
            "frames": len(scan["indices"]),
            "beams": int(hkk.beam_count),
            "indices": scan["indices"],
            "start_deg": hk.BEAM_START_DEG,
            "step_deg": hk.BEAM_STEP_DEG,
            "real_frame_sec": round(scan["real_frame_sec"], 3),
        }

    def replay_blob(self) -> bytes:
        if self._replay is None:
            with self.lock:
                if self._replay is None:
                    if not self.has(".hkk"):
                        raise ValueError("该地图包不含 .hkk 关键帧数据")
                    hkk = self.hkk()
                    nb = int(hkk.beam_count)
                    scan = self._frame_scan()
                    n = len(scan["indices"])
                    poses = np.asarray(scan["poses"], dtype="<f4").reshape(n, 3)
                    counts = np.asarray(scan["counts"], dtype="<u4")
                    beams = np.zeros((n, nb), dtype="<u2")
                    for k, idx in enumerate(scan["indices"]):
                        beams[k] = hkk.frame(idx).beams[:, 0].astype("<u2")
                    self._replay = (
                        self.replay_meta(),
                        poses.tobytes() + counts.tobytes() + beams.tobytes(),
                    )
        return self._replay[1]


_handles: "OrderedDict[str, _Handle]" = OrderedDict()
_MAX_HANDLES = 1


def _find_file(file_id: str) -> Path | None:
    if not _ID_RE.fullmatch(file_id or ""):
        return None
    matches = sorted(DATA_DIR.glob(f"{file_id}__*"))
    matches = [m for m in matches if not m.name.endswith(".part")]
    return matches[0] if matches else None


def _get_handle(file_id: str) -> _Handle:
    if file_id in _handles:
        _handles.move_to_end(file_id)
        return _handles[file_id]
    path = _find_file(file_id)
    if path is None:
        raise HTTPException(status_code=404, detail="文件不存在或已被删除，请重新上传")
    while _handles:
        _, old = _handles.popitem(last=False)
        old.close()
    handle = _Handle(file_id, path)
    _handles[file_id] = handle
    return handle


def _safe_filename(name: str) -> str:
    name = Path(name or "map.hk").name
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name)
    if not name.lower().endswith(".hk"):
        name += ".hk"
    if len(name) > 80:
        name = name[-80:]
    return name


# --------------------------------------------------------------------------- #
# 文件内容去重（相同文件重复上传时复用已有记录）
# --------------------------------------------------------------------------- #

_hash_cache: dict[Path, tuple[int, int, str]] = {}
_upload_lock = threading.Lock()


def _file_sha256(path: Path) -> str:
    st = path.stat()
    cached = _hash_cache.get(path)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    digest = h.hexdigest()
    if len(_hash_cache) > 512:
        _hash_cache.clear()
    _hash_cache[path] = (st.st_mtime_ns, st.st_size, digest)
    return digest


def _find_duplicate(directory: Path, digest: str, size: int) -> dict | None:
    """在目录中查找与 (size, digest) 完全相同的已有文件，返回最早的一个。"""
    matches = []
    for f in directory.glob("*__*"):
        if f.name.endswith(".part"):
            continue
        file_id, _, name = f.name.partition("__")
        if not _ID_RE.fullmatch(file_id):
            continue
        try:
            st = f.stat()
            if st.st_size != size:
                continue
            if _file_sha256(f) != digest:
                continue
        except OSError:
            continue
        matches.append((st.st_mtime_ns, file_id, f, name, st))
    if not matches:
        return None
    matches.sort(key=lambda x: (x[0], x[1]))
    _, file_id, _, name, st = matches[0]
    return {
        "id": file_id,
        "name": name,
        "size": st.st_size,
        "mtime": st.st_mtime,
    }


def _dedupe_dir(directory: Path, handles: dict) -> None:
    """清理目录中内容完全相同的重复文件，保留最早上传的一份。"""
    with _upload_lock:
        files = []
        for f in directory.glob("*__*"):
            if f.name.endswith(".part"):
                continue
            file_id = f.name.split("__", 1)[0]
            if not _ID_RE.fullmatch(file_id):
                continue
            try:
                files.append((f.stat().st_mtime_ns, file_id, f))
            except OSError:
                continue
        files.sort(key=lambda x: (x[0], x[1]))
        seen: dict[tuple[int, str], Path] = {}
        for _, file_id, f in files:
            try:
                st = f.stat()
                key = (st.st_size, _file_sha256(f))
            except OSError:
                continue
            if key in seen:
                handle = handles.pop(file_id, None)
                if handle is not None and hasattr(handle, "close"):
                    try:
                        handle.close()
                    except Exception:
                        pass
                f.unlink(missing_ok=True)
                _hash_cache.pop(f, None)
            else:
                seen[key] = f


# --------------------------------------------------------------------------- #
# HTTP 接口
# --------------------------------------------------------------------------- #

@hk_router.post("/upload")
async def hk_upload(file: UploadFile = File(...)):
    """上传 .hk 地图包（分块落盘），返回文件 id 供后续查看/回放。"""
    original = Path(file.filename or "map.hk").name
    if not original.lower().endswith(".hk"):
        raise HTTPException(status_code=400, detail="只支持 .hk 地图包文件")
    file_id = uuid.uuid4().hex[:12]
    safe = _safe_filename(original)
    tmp = DATA_DIR / f"{file_id}__.part"
    size = 0
    hasher = hashlib.sha256()
    try:
        with open(tmp, "wb") as out:
            while True:
                chunk = await file.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                hasher.update(chunk)
                size += len(chunk)
        try:
            with zipfile.ZipFile(tmp) as z:
                exts = {Path(n).suffix.lower() for n in z.namelist()}
            if ".hkb" not in exts and ".lmap" not in exts:
                raise ValueError("压缩包内缺少 .hkb / .lmap 地图成员")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"不是有效的 .hk 地图包：{e}")
        digest = hasher.hexdigest()
        with _upload_lock:
            dup = _find_duplicate(DATA_DIR, digest, size)
            if dup is not None:
                tmp.unlink(missing_ok=True)
                return {
                    "id": dup["id"],
                    "name": dup["name"],
                    "size": dup["size"],
                    "duplicated": True,
                }
            final = DATA_DIR / f"{file_id}__{safe}"
            tmp.replace(final)
    except HTTPException:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"保存文件失败：{e}")
    return {"id": file_id, "name": original, "size": size, "duplicated": False}


@hk_router.get("/files")
def hk_files():
    """已上传并保留在服务器上的 .hk 文件列表（按修改时间倒序）。"""
    _dedupe_dir(DATA_DIR, _handles)
    items = []
    for f in DATA_DIR.glob("*__*"):
        if f.name.endswith(".part"):
            continue
        file_id, _, name = f.name.partition("__")
        if not _ID_RE.fullmatch(file_id):
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        items.append(
            {
                "id": file_id,
                "name": name,
                "size": st.st_size,
                "mtime": st.st_mtime,
            }
        )
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return {"files": items}


@hk_router.get("/files/{file_id}/download")
def hk_download(file_id: str):
    if not _ID_RE.fullmatch(file_id or ""):
        raise HTTPException(status_code=400, detail="无效的文件 id")
    path = _find_file(file_id)
    if path is None:
        raise HTTPException(status_code=404, detail="文件不存在")
    name = path.name.split("__", 1)[1] if "__" in path.name else path.name
    return FileResponse(path, filename=name, media_type="application/octet-stream")


@hk_router.delete("/files/{file_id}")
def hk_delete(file_id: str):
    if not _ID_RE.fullmatch(file_id or ""):
        raise HTTPException(status_code=400, detail="无效的文件 id")
    handle = _handles.pop(file_id, None)
    if handle is not None:
        handle.close()
    path = _find_file(file_id)
    if path is None:
        raise HTTPException(status_code=404, detail="文件不存在")
    path.unlink(missing_ok=True)
    return {"deleted": True, "id": file_id}


@hk_router.get("/{file_id}/info")
def hk_info(file_id: str):
    handle = _get_handle(file_id)
    try:
        return handle.info()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析地图包失败：{e}")


@hk_router.get("/{file_id}/vectors")
def hk_vectors(file_id: str):
    handle = _get_handle(file_id)
    try:
        return handle.vectors()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"读取矢量层失败：{e}")


@hk_router.get("/{file_id}/image")
def hk_image(
    file_id: str,
    layer: str = Query("base", description="base | lmap | hka_cost | hka_flags | hka_invalid | hka_stable | hka_updatable"),
    scale: int = Query(8, description="下采样倍数（2 的幂，如 4/8/16）"),
):
    handle = _get_handle(file_id)
    try:
        png = handle.render_image(layer, scale)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"渲染失败：{e}")
    return Response(content=png, media_type="image/png")


@hk_router.get("/{file_id}/replay/meta")
def hk_replay_meta(file_id: str):
    handle = _get_handle(file_id)
    try:
        return handle.replay_meta()
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析关键帧失败：{e}")


@hk_router.get("/{file_id}/replay/data")
def hk_replay_data(file_id: str):
    """二进制回放数据：poses(f32[n,3]) + counts(u32[n]) + beams(u16[n,nb])，小端。"""
    handle = _get_handle(file_id)
    try:
        blob = handle.replay_blob()
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析关键帧失败：{e}")
    return Response(content=blob, media_type="application/octet-stream")

# --------------------------------------------------------------------------- #
# 外部激光日志（.hiklog / SLM_*）回放
# --------------------------------------------------------------------------- #

class _LaserHandle:
    def __init__(self, file_id: str, path: Path):
        self.id = file_id
        self.path = path
        self.name = path.name.split("__", 1)[1] if "__" in path.name else path.name
        self.lock = threading.RLock()
        self._meta: dict | None = None
        self._blob: bytes | None = None

    def _base_meta(self, meta: dict) -> dict:
        return {
            **meta,
            "id": self.id,
            "name": self.name,
            "size": self.path.stat().st_size,
        }

    def meta(self) -> dict:
        if self._meta is None:
            with self.lock:
                if self._meta is None:
                    meta, _blob = laser_log.load_laser_log(self.path, with_blob=False)
                    self._meta = self._base_meta(meta)
        return self._meta

    def blob(self) -> bytes:
        if self._blob is None:
            with self.lock:
                if self._blob is None:
                    meta, blob = laser_log.load_laser_log(self.path)
                    if self._meta is None:
                        self._meta = self._base_meta(meta)
                    self._blob = blob
                    _trim_laser_handles(self.id)
        return self._blob


_laser_handles: "OrderedDict[str, _LaserHandle]" = OrderedDict()
_MAX_LASER_HANDLES = 8
_MAX_LASER_BLOB_BYTES = 24 << 20


def _trim_laser_handles(keep_id: str | None = None) -> None:
    """回放数据体积较大，按 blob 总大小淘汰旧句柄（元信息可保留）。"""
    while len(_laser_handles) > 1:
        total = sum(len(h._blob) for h in _laser_handles.values() if h._blob)
        if total <= _MAX_LASER_BLOB_BYTES:
            break
        victims = [fid for fid in _laser_handles if fid != keep_id and _laser_handles[fid]._blob]
        if not victims:
            break
        _laser_handles[victims[0]]._blob = None


def _find_laser_file(file_id: str) -> Path | None:
    if not _ID_RE.fullmatch(file_id or ""):
        return None
    matches = sorted(LASER_DIR.glob(f"{file_id}__*"))
    matches = [m for m in matches if not m.name.endswith(".part")]
    return matches[0] if matches else None


def _get_laser_handle(file_id: str) -> _LaserHandle:
    if file_id in _laser_handles:
        _laser_handles.move_to_end(file_id)
        return _laser_handles[file_id]
    path = _find_laser_file(file_id)
    if path is None:
        raise HTTPException(status_code=404, detail="激光日志不存在或已被删除，请重新上传")
    while len(_laser_handles) >= _MAX_LASER_HANDLES:
        _laser_handles.popitem(last=False)
    handle = _LaserHandle(file_id, path)
    _laser_handles[file_id] = handle
    return handle


def _safe_laser_filename(name: str) -> str:
    name = Path(name or "laser.log").name
    name = re.sub(r'[\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    if not name:
        name = "laser.log"
    if len(name) > 100:
        name = name[:100]
    return name


async def import_laser_log_stream(original: str, chunks) -> dict:
    """把外部来源（如 SSH 远程文件）的分块流保存进激光日志目录，自动校验与去重。"""
    file_id = uuid.uuid4().hex[:12]
    safe = _safe_laser_filename(original)
    tmp = LASER_DIR / f"{file_id}__.part"
    size = 0
    hasher = hashlib.sha256()
    try:
        with open(tmp, "wb") as out:
            async for chunk in chunks:
                if not chunk:
                    continue
                out.write(chunk)
                hasher.update(chunk)
                size += len(chunk)
        try:
            kind = laser_log.detect_type(tmp)
        except Exception as e:
            raise ValueError(str(e))
        digest = hasher.hexdigest()
        with _upload_lock:
            dup = _find_duplicate(LASER_DIR, digest, size)
            if dup is not None:
                tmp.unlink(missing_ok=True)
                return {**dup, "type": kind, "duplicated": True}
            final = LASER_DIR / f"{file_id}__{safe}"
            tmp.replace(final)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return {
        "id": file_id,
        "name": original,
        "size": size,
        "type": kind,
        "duplicated": False,
    }


@hk_router.get("/laser/files")
def laser_files():
    """已上传的外部激光日志列表（按修改时间倒序）。"""
    _dedupe_dir(LASER_DIR, _laser_handles)
    items = []
    for f in LASER_DIR.glob("*__*"):
        if f.name.endswith(".part"):
            continue
        file_id, _, name = f.name.partition("__")
        if not _ID_RE.fullmatch(file_id):
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        items.append(
            {
                "id": file_id,
                "name": name,
                "size": st.st_size,
                "mtime": st.st_mtime,
            }
        )
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return {"files": items}


@hk_router.post("/laser/upload")
async def laser_upload(file: UploadFile = File(...)):
    """上传 .hiklog 或 SLM_* 激光日志，返回文件 id。"""
    original = Path(file.filename or "laser.log").name
    file_id = uuid.uuid4().hex[:12]
    safe = _safe_laser_filename(original)
    tmp = LASER_DIR / f"{file_id}__.part"
    size = 0
    hasher = hashlib.sha256()
    try:
        with open(tmp, "wb") as out:
            while True:
                chunk = await file.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                hasher.update(chunk)
                size += len(chunk)
        try:
            kind = laser_log.detect_type(tmp)
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))
        digest = hasher.hexdigest()
        with _upload_lock:
            dup = _find_duplicate(LASER_DIR, digest, size)
            if dup is not None:
                tmp.unlink(missing_ok=True)
                return {
                    "id": dup["id"],
                    "name": dup["name"],
                    "size": dup["size"],
                    "type": kind,
                    "duplicated": True,
                }
            final = LASER_DIR / f"{file_id}__{safe}"
            tmp.replace(final)
    except HTTPException:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"保存文件失败：{e}")
    return {"id": file_id, "name": original, "size": size, "type": kind, "duplicated": False}


@hk_router.get("/laser/files/{file_id}/download")
def laser_download(file_id: str):
    if not _ID_RE.fullmatch(file_id or ""):
        raise HTTPException(status_code=400, detail="无效的文件 id")
    path = _find_laser_file(file_id)
    if path is None:
        raise HTTPException(status_code=404, detail="激光日志不存在")
    name = path.name.split("__", 1)[1] if "__" in path.name else path.name
    return FileResponse(path, filename=name, media_type="application/octet-stream")


@hk_router.delete("/laser/files/{file_id}")
def laser_delete(file_id: str):
    if not _ID_RE.fullmatch(file_id or ""):
        raise HTTPException(status_code=400, detail="无效的文件 id")
    _laser_handles.pop(file_id, None)
    path = _find_laser_file(file_id)
    if path is None:
        raise HTTPException(status_code=404, detail="激光日志不存在")
    path.unlink(missing_ok=True)
    return {"deleted": True, "id": file_id}


@hk_router.get("/laser/{file_id}/meta")
def laser_meta(file_id: str):
    handle = _get_laser_handle(file_id)
    try:
        return handle.meta()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析激光日志失败：{e}")


@hk_router.get("/laser/{file_id}/replay/data")
def laser_replay_data(file_id: str):
    """二进制回放数据：times(f32[n]) + poses(f32[n,3], x/y mm + theta rad) + beams(u16[n,nb])。"""
    handle = _get_laser_handle(file_id)
    try:
        blob = handle.blob()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析激光日志失败：{e}")
    return Response(content=blob, media_type="application/octet-stream")
