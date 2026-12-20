"""海康 .hiklog（$AGV 容器 + topic 记录流）共用解析。

RCD 日志与激光日志（lidar_keli-ls_*.hiklog）使用同一套容器格式::

    $AGV 块: "$AGV" | u32 reserved | u32 compressed_len | zlib(payload)

解压流由文件头（16 B）、NUL 结尾的 JSON 元数据、若干 schema 记录
（``a5 5a 01 00``）与会话头（``a5 5a 03 00`` + 64 B 会话名）组成，其后是
连续数据流::

    a5 5a | u16 topic_id | payload(size 由 schema 给出)

schema 记录净荷::

    u32 id | u32 size | u32 name_len | u32 layout_len | u32 fields_len
    name\\0 | layout\\0 | fields(csv)\\0

layout 为 Python struct 风格压缩表示（``i[4]``、``c[64]`` 为数组），``Z`` 表示
C 字符串。本模块只负责容器、schema 与解码，具体 topic 语义由调用方处理。
"""

from __future__ import annotations

import json
import re
import struct
from typing import BinaryIO, Iterator

from util.logs import parse_agvlog

AGV_MAGIC = parse_agvlog.MAGIC_COMPRESSED
HIK_MAGIC = b"\xa5\x5a"
SCHEMA_MAGIC = b"\xa5\x5a\x01\x00"
SESSION_MAGIC = b"\xa5\x5a\x03\x00"
FILE_HEADER_LEN = 16
SESSION_HEADER_LEN = 68  # 4B magic + 64B 会话名

_TOKEN_RE = re.compile(r"([a-zA-Z])(?:\[(\d+)\])?")
# hiklog 自定义定长字符串类型：n=4B、N=16B、Z=64B、T=256B
_CHAR_LEN = {"n": 4, "N": 16, "Z": 64, "T": 256}


class HiklogError(ValueError):
    """hiklog 容器或 schema 无法解析。"""


# --------------------------------------------------------------------------- #
# 流式解压读取
# --------------------------------------------------------------------------- #

class ChunkStream:
    """顺序读取 ``$AGV`` 解压块拼接成的字节流。

    ``allow_tail_truncation=True`` 时，文件末尾被截断的数据块也会尽量解压并
    参与读取（``truncated_tail`` 置位），用于 RCD 日志导出中断的场景。
    """

    def __init__(self, fh: BinaryIO, *, allow_tail_truncation: bool = False):
        if allow_tail_truncation:
            self._it: Iterator[tuple[bytes, bool]] = parse_agvlog.iter_chunks_detailed(fh)
        else:
            self._it = ((blob, False) for blob in parse_agvlog.iter_chunks(fh))
        self._buf = bytearray()
        self._off = 0
        self._eof = False
        self.blocks_read = 0
        self.truncated_tail = False

    def _avail(self) -> int:
        return len(self._buf) - self._off

    def _pull(self) -> bool:
        if self._eof:
            return False
        try:
            chunk, truncated = next(self._it)
        except StopIteration:
            self._eof = True
            return False
        self.blocks_read += 1
        if truncated:
            self.truncated_tail = True
        self._buf.extend(chunk)
        return True

    def read(self, n: int) -> bytes | None:
        while self._avail() < n and not self._eof:
            self._pull()
        if self._avail() < n:
            return None
        out = bytes(self._buf[self._off:self._off + n])
        self._off += n
        if self._off > (1 << 20):
            del self._buf[:self._off]
            self._off = 0
        return out

    def read_nul_string(self, limit: int = 1 << 20) -> bytes:
        out = bytearray()
        while len(out) < limit:
            b = self.read(1)
            if b is None or b == b"\x00":
                break
            out.extend(b)
        return bytes(out)

    def read_remaining(self) -> bytes:
        """读取当前缓冲剩余部分以及之后所有解压块。"""
        parts: list[bytes] = []
        if self._avail() > 0:
            parts.append(bytes(self._buf[self._off:]))
        self._buf.clear()
        self._off = 0
        while self._pull():
            if self._avail() > 0:
                parts.append(bytes(self._buf[self._off:]))
                self._buf.clear()
                self._off = 0
        return b"".join(parts)


# --------------------------------------------------------------------------- #
# JSON / Schema
# --------------------------------------------------------------------------- #

def decode_json_bytes(raw: bytes) -> dict:
    """解析 JSON 元数据；部分旧固件含 GBK 中文，UTF-8 失败时回退 GB18030。"""
    trimmed = raw.rstrip(b"\x00\r\n\t ")
    try:
        text = trimmed.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = trimmed.decode("gb18030")
        except UnicodeDecodeError as e:
            raise HiklogError(f"解析 JSON 头失败：{e}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise HiklogError(f"解析 JSON 头失败：{e}")


def _decode_text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("gbk")
        except UnicodeDecodeError:
            return raw.decode("latin-1")


class Schema:
    def __init__(self, sid: int, name: str, size: int, layout: str, fields: list[str]):
        self.id = sid
        self.name = name
        self.size = size
        self.layout = layout
        self.fields = fields
        self.columns = self._parse_columns()
        self.labels = self._build_labels()
        fmt = "<" + re.sub(
            r"([a-zA-Z])(?:\[(\d+)\])?",
            lambda m: (
                f"{_CHAR_LEN[m.group(1)] * int(m.group(2) or 1)}s"
                if m.group(1) in _CHAR_LEN
                else f"{m.group(2) or 1}{m.group(1)}"
            ),
            layout,
        )
        try:
            self.struct = struct.Struct(fmt)
        except struct.error as e:
            raise HiklogError(f"topic {name} 0x{sid:04x} 的 layout 无法解析：{e}")
        if self.struct.size != size:
            raise HiklogError(
                f"topic {name} 0x{sid:04x} 长度不匹配：layout={self.struct.size} schema={size}"
            )

    def _parse_columns(self) -> list[tuple[str, int | None, str]]:
        if self.layout == "Z":
            return [(self.fields[0] if self.fields else "value", None, "Z")]
        # 'c' 是 char 数组，自定义定长字符串（n/N/Z/T）按单字段处理
        toks = [
            (m.group(1), int(m.group(2) or 1) if m.group(1) == "c" else 1)
            for m in _TOKEN_RE.finditer(self.layout)
        ]
        n_scalar = sum(c for _, c in toks)
        cols: list[tuple[str, int | None, str]] = []
        if len(self.fields) == n_scalar:
            it = iter(self.fields)
            for ch, cnt in toks:
                for _ in range(cnt):
                    cols.append((next(it), None, ch))
        else:
            names = list(self.fields) + [f"f{i}" for i in range(len(self.fields), len(toks))]
            for (ch, cnt), nm in zip(toks, names):
                if cnt == 1:
                    cols.append((nm, None, ch))
                else:
                    for k in range(cnt):
                        cols.append((nm, k, ch))
        return cols

    def _build_labels(self) -> list[str]:
        out: list[str] = []
        i = 0
        cols = self.columns
        while i < len(cols):
            nm, sub, ch = cols[i]
            if ch == "c":
                while i < len(cols) and cols[i][0] == nm and cols[i][2] == "c":
                    i += 1
                out.append(nm)
            else:
                out.append(nm if sub is None else f"{nm}[{sub}]")
                i += 1
        seen: dict[str, int] = {}
        labels: list[str] = []
        for nm in out:
            k = seen.get(nm, 0) + 1
            seen[nm] = k
            labels.append(nm if k == 1 else f"{nm}#{k}")
        return labels

    def decode(self, payload: bytes | memoryview) -> list[object]:
        if self.layout == "Z":
            raw = bytes(payload).split(b"\x00", 1)[0]
            return [_decode_text(raw)]
        vals = self.struct.unpack(payload)
        cols = self.columns
        out: list[object] = []
        i = 0
        while i < len(cols):
            nm, _sub, ch = cols[i]
            if ch == "c":
                buf = bytearray()
                while i < len(cols) and cols[i][0] == nm and cols[i][2] == "c":
                    buf += vals[i]
                    i += 1
                out.append(_decode_text(bytes(buf).split(b"\x00", 1)[0]))
            elif ch in _CHAR_LEN:
                out.append(_decode_text(vals[i].split(b"\x00", 1)[0]))
                i += 1
            else:
                out.append(vals[i])
                i += 1
        return out

    def meta(self) -> dict:
        return {
            "id": self.id,
            "id_hex": f"0x{self.id:04x}",
            "name": self.name,
            "size": self.size,
            "layout": self.layout,
            "fields": self.fields,
            "labels": self.labels,
        }


def read_schema_record(stream: ChunkStream) -> Schema:
    """在已读取 ``a5 5a 01 00`` 之后，从流中读出一条 schema 记录。"""
    head = stream.read(20)
    if head is None:
        raise HiklogError("schema 记录截断")
    sid, size, nl, ll, fl = struct.unpack("<5I", head)
    strings = stream.read(nl + ll + fl)
    if strings is None:
        raise HiklogError("schema 字符串截断")
    o = 0
    name = strings[o:o + nl].split(b"\x00", 1)[0].decode("utf-8", "replace")
    o += nl
    layout = strings[o:o + ll].split(b"\x00", 1)[0].decode("ascii", "replace")
    o += ll
    fields_raw = strings[o:o + fl].split(b"\x00", 1)[0].decode("utf-8", "replace")
    fields = [f for f in fields_raw.split(",") if f]
    return Schema(sid, name, size, layout, fields)


# --------------------------------------------------------------------------- #
# 归档头部（文件头 + JSON 元数据 + schemas + 会话头）
# --------------------------------------------------------------------------- #

def read_hiklog_intro(
    stream: ChunkStream,
) -> tuple[bytes, dict, dict[int, Schema], str]:
    """读取 hiklog 归档头部，返回 (file_header, meta, schemas, session)。

    读取结束后流位置正好在连续数据流起点。若流中不是 RCD/hiklog 头部则抛出
    :class:`HiklogError`。
    """
    header = stream.read(FILE_HEADER_LEN)
    if header is None:
        raise HiklogError("hiklog 文件为空")
    raw_json = stream.read_nul_string()
    if not raw_json:
        raise HiklogError("hiklog 缺少 JSON 元数据")
    try:
        meta = decode_json_bytes(raw_json)
    except HiklogError:
        raise
    except Exception as e:
        raise HiklogError(f"解析 JSON 元数据失败：{e}")
    if not isinstance(meta, dict):
        raise HiklogError("hiklog JSON 元数据格式错误")

    schemas: dict[int, Schema] = {}
    while True:
        magic = stream.read(2)
        if magic != HIK_MAGIC:
            raise HiklogError("hiklog schema 区格式错误")
        kb = stream.read(2)
        if kb is None or len(kb) < 2:
            raise HiklogError("hiklog schema 记录截断")
        kind = struct.unpack("<H", kb)[0]
        if kind == 1:
            s = read_schema_record(stream)
            schemas[s.id] = s
        elif kind == 3:
            break
        else:
            raise HiklogError(f"hiklog 头部记录类型异常：{kind}")
    if not schemas:
        raise HiklogError("hiklog 中没有任何 topic schema")

    sess = stream.read(SESSION_HEADER_LEN - 4)
    if sess is None:
        raise HiklogError("hiklog 会话头截断")
    session = sess.split(b"\x00", 1)[0].decode("ascii", "replace")
    return header, meta, schemas, session


def is_laser_meta(meta: dict) -> bool:
    """激光日志（lidar）的 JSON 元数据包含 info.sensor_info。"""
    info = meta.get("info")
    return isinstance(info, dict) and bool(info.get("sensor_info"))