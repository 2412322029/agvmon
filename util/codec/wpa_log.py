"""AGV 车载 WPA（wpa_supplicant）日志解析。

解析 ``/mnt/wpa`` 下的 ``WPA_YYYY_MM_DD_HH_MM_SS_<carid>.log`` 文本日志。
日志每行形如 ``[HH:MM:SS:usec]: 内容``（日期与车号来自文件名），同一车号同一天
的多个文件通常是连续片段，可合并成一条会话。

解析结果面向无线网络故障排查：连接/断线事件、断线原因码、四次握手/密钥失败、
漫游切换与漫游评估、RSSI 采样曲线、已连接 AP 汇总、扫描到的周边 AP，以及自动
诊断结论。日志中的 PSK/PMK/KCK 等敏感行不会进入解析结果，原始日志查看时也会
被屏蔽。
"""

from __future__ import annotations

import datetime
import re
import statistics
from collections import Counter
from pathlib import Path
from typing import Any, Iterator

_CST = datetime.timezone(datetime.timedelta(hours=8))
_FILENAME_RE = re.compile(
    r"^WPA_(\d{4})_(\d{2})_(\d{2})_(\d{2})_(\d{2})_(\d{2})_(.+)\.log$", re.I
)
_LINE_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2}):(\d{1,6})\]:\s?(.*)$")
_STATE_RE = re.compile(r"\bState:\s*([A-Z_]+)\s*->\s*([A-Z_]+)")
_TRY_RE = re.compile(
    r"Trying to associate with ([0-9a-fA-F:]{17}) \(SSID='([^']*)' freq=(\d+) MHz\)"
)
_CONNECTED_RE = re.compile(
    r"CTRL-EVENT-CONNECTED - Connection to ([0-9a-fA-F:]{17}) completed"
)
_DISCONNECTED_RE = re.compile(
    r"CTRL-EVENT-DISCONNECTED bssid=([0-9a-fA-F:]{17}) reason=(\d+)"
    r"(?: locally_generated=(\d+))?"
)
_TEMP_DISABLED_RE = re.compile(
    r'CTRL-EVENT-SSID-TEMP-DISABLED id=\d+ ssid="([^"]*)" '
    r"auth_failures=(\d+) duration=(\d+) reason=(\S+)"
)
_REENABLED_RE = re.compile(r'CTRL-EVENT-SSID-REENABLED id=\d+ ssid="([^"]*)"')
_SCAN_FAIL_RE = re.compile(r"CTRL-EVENT-SCAN-FAILED ret=(-?\d+)(?: retry=(\d+))?")
_CURRENT_BSS_RE = re.compile(
    r"Current BSS:\s*([0-9a-fA-F:]{17}) level=(-?\d+) snr=(-?\d+)"
)
_SELECTED_BSS_RE = re.compile(
    r"Selected BSS:\s*([0-9a-fA-F:]{17}) level=(-?\d+) snr=(-?\d+)"
)
_RSSI_RE = re.compile(r"^current rssi :: (-?\d+) (-?\d+) (\d+)")
_BSS_ADD_RE = re.compile(
    r"BSS: Add new id \d+ BSSID ([0-9a-fA-F:]{17}) SSID '([^']*)'"
)
_SCAN_RES_RE = re.compile(
    r"^([0-9a-fA-F:]{17})\s+freq=(\d+)\s+qual=(-?\d+)\s+noise=(-?\d+)~?\s+"
    r"level=(-?\d+)\s+snr=(-?\d+)"
)
_IE_RE = re.compile(r"^IEs - hexdump\(len=\d+\):\s*(.*)$")

_SENSITIVE_RE = re.compile(
    r"(PSK\s*\(|passphrase|\bPMK\b|\bKCK\b|\bKEK\b|\bwpa_psk\b|\bpsk\s*=|"
    r"SET_NETWORK\s+\d+\s+psk\b|name='psk')",
    re.I,
)
_SENSITIVE_START_RE = re.compile(r"SET_NETWORK\s+\d+\s+psk\b|name='psk'", re.I)
_MASKED_TEXT = "[已隐藏敏感信息]"

_DISCONNECT_REASONS: dict[int, str] = {
    1: "未指定原因",
    2: "先前认证失效",
    3: "本地主动断开",
    4: "AP 超时无响应",
    5: "AP 忙碌",
    6: "未认证客户端发送 Class2 帧",
    7: "未关联客户端发送 Class3 帧",
    8: "离开 BSS",
    9: "客户端未关联",
    13: "MIC 校验失败",
    14: "四次握手超时",
    15: "四次握手失败（密钥可能不匹配）",
    16: "组密钥握手超时",
    17: "RSN IE 不一致",
    18: "组加密套件无效",
    19: "成对加密套件无效",
    20: "AKMP 无效",
    23: "802.1X 认证失败",
    24: "加密套件被安全策略拒绝",
}

_AUTH_REASON_LABELS: dict[str, str] = {
    "WRONG_KEY": "预共享密钥错误",
    "AUTH_FAILED": "认证失败",
    "ASSOC_REJECT": "关联被拒绝",
    "TIMEOUT": "认证超时",
}

_SCAN_ERR_LABELS: dict[int, str] = {
    -16: "EBUSY（驱动忙碌）",
    -11: "EAGAIN（资源暂不可用）",
    -19: "ENODEV（网卡不可用）",
    -22: "EINVAL（参数错误）",
}

_SKIP_ROAM_MARK = "Skip roam - too small difference"
_HANDSHAKE_FAIL_MARK = "4-Way Handshake failed"


class WpaLogError(ValueError):
    """不是可解析的 WPA 日志。"""


def detect_wpa(path: str | Path) -> bool:
    p = Path(path)
    if _FILENAME_RE.match(p.name):
        return True
    try:
        with open(p, "rb") as fh:
            head = fh.read(8192).decode("utf-8", "ignore")
    except OSError:
        return False
    return any(
        marker in head
        for marker in ("CTRL-EVENT-CONNECTED", "CTRL-EVENT-DISCONNECTED", "wpa_supplicant")
    )


def _freq_info(freq: int | None) -> dict[str, Any]:
    if not freq:
        return {"channel": None, "band": ""}
    f = int(freq)
    if 2400 <= f <= 2500:
        ch = 14 if f == 2484 else max(1, (f - 2407) // 5)
        return {"channel": ch, "band": "2.4GHz"}
    if 4900 <= f <= 5925:
        return {"channel": max(1, (f - 5000) // 5), "band": "5GHz"}
    return {"channel": None, "band": ""}


def _fmt_time(ms: int | float | None) -> str:
    if ms is None:
        return ""
    d = datetime.datetime.fromtimestamp(float(ms) / 1000.0, _CST)
    return d.strftime("%H:%M:%S")


def _fmt_time_ms(ms: int | float | None) -> str:
    if ms is None:
        return ""
    d = datetime.datetime.fromtimestamp(float(ms) / 1000.0, _CST)
    return d.strftime("%H:%M:%S.") + f"{d.microsecond // 1000:03d}"


def _fmt_datetime(ms: int | float | None) -> str:
    if ms is None:
        return ""
    d = datetime.datetime.fromtimestamp(float(ms) / 1000.0, _CST)
    return d.strftime("%Y-%m-%d %H:%M:%S")


def _filename_meta(name: str) -> tuple[datetime.datetime | None, str]:
    m = _FILENAME_RE.match(name)
    if not m:
        return None, ""
    y, mo, d, h, mi, s, carid = m.groups()
    try:
        start = datetime.datetime(int(y), int(mo), int(d), int(h), int(mi), int(s), tzinfo=_CST)
    except ValueError:
        return None, carid
    return start, carid


def is_sensitive_line(text: str) -> bool:
    """判断是否为包含 PSK/PMK 等密钥材料的日志行。"""
    return bool(_SENSITIVE_RE.search(text))


def filename_meta(name: str) -> dict[str, Any]:
    """从 WPA 文件名解析车号与起始时间。"""
    start, carid = _filename_meta(name)
    return {
        "carid": carid,
        "start_ms": start.timestamp() * 1000.0 if start else None,
        "date_text": start.strftime("%Y-%m-%d") if start else "",
        "time_text": start.strftime("%H:%M:%S") if start else "",
    }


def iter_masked_lines(path: str | Path) -> Iterator[tuple[int, str]]:
    """逐行读取 WPA 日志，屏蔽密钥材料行及其后续续行。返回 (行号, 文本)。"""
    mask_cont = False
    psk_value = False
    with open(path, "rb") as fh:
        for idx, raw in enumerate(fh, start=1):
            line = raw.decode("utf-8", "ignore").replace("\x00", "").rstrip("\r\n")
            if line.startswith("["):
                hide = is_sensitive_line(line) or (psk_value and "hexdump" in line)
                if hide:
                    if _SENSITIVE_START_RE.search(line):
                        psk_value = True
                    mask_cont = True
                    yield idx, _MASKED_TEXT
                else:
                    psk_value = False
                    mask_cont = False
                    yield idx, line
            elif mask_cont or psk_value:
                yield idx, _MASKED_TEXT
            else:
                yield idx, line


def read_raw_lines(
    path: str | Path,
    filename: str,
    search: str = "",
    page: int = 1,
    page_size: int = 200,
    around_line: int | None = None,
) -> dict[str, Any]:
    """分页读取（已脱敏的）原始日志行，支持关键词过滤与定位到指定行。"""
    keyword = (search or "").strip().lower()
    lines: list[dict[str, Any]] = []
    masked_count = 0
    for line_no, text in iter_masked_lines(path):
        if text == _MASKED_TEXT:
            masked_count += 1
        if keyword and keyword not in text.lower():
            continue
        lines.append({"line_no": line_no, "text": text})
    total = len(lines)
    page_size = max(1, min(int(page_size or 200), 500))
    page = max(1, int(page or 1))
    if around_line:
        idx = 0
        for i, item in enumerate(lines):
            if item["line_no"] >= int(around_line) - 8:
                idx = i
                break
        page = idx // page_size + 1
    start = (page - 1) * page_size
    page_items = lines[start : start + page_size]
    total_pages = max(1, (total + page_size - 1) // page_size)
    return {
        "filename": filename,
        "search": search or "",
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "masked_count": masked_count,
        "lines": page_items,
    }


def _parse_file(path: Path) -> dict[str, Any]:
    """解析单个 WPA 日志文件，返回按文件顺序排列的时间戳记录。"""
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    base_start, carid = _filename_meta(path.name)
    if base_start is not None:
        base_date = base_start.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        try:
            mtime = datetime.datetime.fromtimestamp(path.stat().st_mtime, _CST)
        except OSError:
            mtime = datetime.datetime.now(_CST)
        base_date = mtime.replace(hour=0, minute=0, second=0, microsecond=0)

    records: list[tuple[float, str, str, int]] = []
    day_offset = 0
    prev_tod: float | None = None
    min_t: float | None = None
    max_t: float | None = None
    try:
        fh = open(path, "rb")
    except OSError as e:
        raise WpaLogError(f"读取文件失败：{e}")

    with fh:
        for line_no, raw in enumerate(fh, start=1):
            line = raw.decode("utf-8", "ignore").replace("\x00", "").rstrip("\r\n")
            m = _LINE_RE.match(line)
            if not m:
                continue
            hh, mm, ss, usec, text = m.groups()
            micro = int(usec.ljust(6, "0")[:6])
            tod = int(hh) * 3600 + int(mm) * 60 + int(ss) + micro / 1_000_000
            if prev_tod is not None and tod < prev_tod - 12 * 3600:
                day_offset += 1
            prev_tod = tod
            wall = (
                base_date
                + datetime.timedelta(days=day_offset, hours=int(hh), minutes=int(mm), seconds=int(ss), microseconds=micro)
            )
            t = wall.timestamp() * 1000.0
            records.append((t, text, path.name, line_no))
            if min_t is None or t < min_t:
                min_t = t
            if max_t is None or t > max_t:
                max_t = t

    if not records:
        raise WpaLogError(f"文件 {path.name} 中未找到 WPA 日志行")

    return {
        "filename": path.name,
        "size": size,
        "carid": carid,
        "start_ms": min_t,
        "end_ms": max_t,
        "line_count": len(records),
        "records": records,
    }


def _parse_ie_ssid(hex_text: str) -> str | None:
    tokens = hex_text.split()
    if len(tokens) < 2 or tokens[0].lower() != "00":
        return None
    try:
        length = int(tokens[1], 16)
    except ValueError:
        return None
    if length <= 0 or length > 32 or len(tokens) < 2 + length:
        return None
    try:
        raw = bytes(int(tok, 16) for tok in tokens[2 : 2 + length])
    except ValueError:
        return None
    return raw.decode("utf-8", "replace").replace("\x00", "")


def parse_wpa_logs(paths: list[str | Path]) -> dict[str, Any]:
    """解析并合并多个 WPA 日志文件，输出供前端展示的分析结果。"""
    if not paths:
        raise WpaLogError("请选择至少一个 WPA 日志文件")

    file_results = [_parse_file(Path(p)) for p in paths]
    file_results.sort(key=lambda f: (f["start_ms"] or 0, f["filename"]))

    # ── 会话状态 ──────────────────────────────────────────────────────
    events: list[dict[str, Any]] = []
    rssi_samples: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    aps: dict[str, dict[str, Any]] = {}
    neighbors: dict[str, dict[str, Any]] = {}
    bss_ssid: dict[str, str] = {}

    state = "DISCONNECTED"
    active_seg: dict[str, Any] | None = None
    pending_try: dict[str, Any] | None = None
    current_bss: dict[str, Any] | None = None
    selected_bss: dict[str, Any] | None = None
    last_bssid: str | None = None
    last_ssid = ""
    last_fail_event: dict[str, Any] | None = None
    pending_scan: dict[str, Any] | None = None
    t_min: float | None = None
    t_max: float | None = None

    def touch_t(t: float) -> None:
        nonlocal t_min, t_max
        if t_min is None or t < t_min:
            t_min = t
        if t_max is None or t > t_max:
            t_max = t

    def touch_ap(bssid: str, *, ssid: str | None = None, freq: int | None = None, t: float | None = None) -> dict[str, Any]:
        ap = aps.get(bssid)
        if ap is None:
            ap = {
                "bssid": bssid,
                "ssid": "",
                "freq": None,
                "connect_count": 0,
                "disconnect_count": 0,
                "auth_fail_count": 0,
                "assoc_attempt_count": 0,
                "first_ms": None,
                "last_ms": None,
            }
            aps[bssid] = ap
        if ssid and not ap["ssid"]:
            ap["ssid"] = ssid
        elif ssid:
            ap["ssid"] = ssid
        if freq:
            ap["freq"] = int(freq)
        if t is not None:
            if ap["first_ms"] is None or t < ap["first_ms"]:
                ap["first_ms"] = t
            if ap["last_ms"] is None or t > ap["last_ms"]:
                ap["last_ms"] = t
        return ap

    def add_event(
        t: float,
        etype: str,
        severity: str,
        message: str,
        *,
        filename: str = "",
        line_no: int = 0,
        bssid: str | None = None,
        ssid: str | None = None,
        freq: int | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        ev: dict[str, Any] = {
            "t": t,
            "type": etype,
            "severity": severity,
            "message": message,
            "filename": filename,
            "line_no": line_no,
        }
        if bssid:
            ev["bssid"] = bssid
        if ssid:
            ev["ssid"] = ssid
        if freq:
            ev["freq"] = int(freq)
            ev.update(_freq_info(int(freq)))
        ev.update(extra)
        events.append(ev)
        return ev

    def close_segment(t: float, reason: str, label: str, to_bssid: str | None = None) -> None:
        nonlocal active_seg
        if active_seg is None:
            return
        active_seg["end_ms"] = t
        active_seg["end_reason"] = reason
        active_seg["end_reason_label"] = label
        if to_bssid:
            active_seg["end_to_bssid"] = to_bssid
        active_seg = None

    # ── 主循环 ────────────────────────────────────────────────────────
    for fr in file_results:
        fname = fr["filename"]
        for t, text, _fn, line_no in fr["records"]:
            touch_t(t)

            # 1. 连接状态机
            sm = _STATE_RE.search(text)
            if sm:
                state = sm.group(2)
                continue

            # 2. 尝试关联 / 漫游 / 重关联
            tm = _TRY_RE.search(text)
            if tm:
                bssid, ssid, freq_s = tm.groups()
                bssid = bssid.lower()
                freq = int(freq_s)
                last_bssid = bssid
                if ssid:
                    last_ssid = ssid
                touch_ap(bssid, ssid=ssid, freq=freq, t=t)
                ap = aps[bssid]
                ap["assoc_attempt_count"] += 1

                was_connected = active_seg is not None
                if was_connected:
                    from_bssid = active_seg["bssid"]
                    from_level = (
                        current_bss["level"]
                        if current_bss and current_bss["bssid"] == from_bssid
                        else None
                    )
                    to_level = (
                        selected_bss["level"]
                        if selected_bss and selected_bss["bssid"] == bssid
                        else None
                    )
                    is_roam = bssid != from_bssid
                    if is_roam:
                        close_segment(t, "roam", "漫游切换", to_bssid=bssid)
                        add_event(
                            t, "roam", "info",
                            f"漫游切换：{from_bssid} → {bssid}（{ssid}，{freq} MHz / 信道 {_freq_info(freq)['channel']}）",
                            filename=fname, line_no=line_no, bssid=bssid, ssid=ssid, freq=freq,
                            from_bssid=from_bssid, from_level=from_level, to_level=to_level,
                        )
                    else:
                        close_segment(t, "reassoc", "重关联")
                        add_event(
                            t, "reassoc", "info",
                            f"尝试重关联同一 AP {bssid}（{ssid}，{freq} MHz / 信道 {_freq_info(freq)['channel']}）",
                            filename=fname, line_no=line_no, bssid=bssid, ssid=ssid, freq=freq,
                        )
                else:
                    is_roam = False
                    add_event(
                        t, "associate", "info",
                        f"尝试关联 {ssid}（{bssid}，{freq} MHz / 信道 {_freq_info(freq)['channel']}）",
                        filename=fname, line_no=line_no, bssid=bssid, ssid=ssid, freq=freq,
                    )
                pending_try = {
                    "t": t, "bssid": bssid, "ssid": ssid, "freq": freq,
                    "is_roam": is_roam,
                }
                continue

            # 3. 连接成功
            cm = _CONNECTED_RE.search(text)
            if cm:
                bssid = cm.group(1).lower()
                last_bssid = bssid
                ssid = (pending_try or {}).get("ssid") or last_ssid or bss_ssid.get(bssid, "")
                freq = (pending_try or {}).get("freq") or aps.get(bssid, {}).get("freq")
                ap = touch_ap(bssid, ssid=ssid, freq=freq, t=t)
                ap["connect_count"] += 1
                if active_seg is not None:
                    close_segment(t, "replaced", "新连接替换")
                latency = None
                if pending_try and pending_try["bssid"] == bssid:
                    latency = max(0.0, t - pending_try["t"])
                seg = {
                    "id": len(segments),
                    "bssid": bssid,
                    "ssid": ssid,
                    "freq": int(freq) if freq else None,
                    "start_ms": t,
                    "end_ms": None,
                    "end_reason": None,
                    "end_reason_label": None,
                    "assoc_ms": round(latency, 1) if latency is not None else None,
                    "start_filename": fname,
                    "start_line_no": line_no,
                    "rssi_avg": None,
                    "rssi_min": None,
                    "rssi_max": None,
                    "rssi_count": 0,
                }
                seg.update(_freq_info(seg["freq"]))
                segments.append(seg)
                active_seg = seg
                fi = _freq_info(seg["freq"])
                msg = f"连接成功 {ssid}（{bssid}，{seg['freq']} MHz / 信道 {fi['channel']}）"
                if latency is not None:
                    msg += f"，关联耗时 {latency:.0f} ms"
                add_event(
                    t, "connected", "success", msg,
                    filename=fname, line_no=line_no, bssid=bssid, ssid=ssid, freq=seg["freq"],
                    assoc_ms=round(latency, 1) if latency is not None else None,
                )
                pending_try = None
                last_fail_event = None
                continue

            # 4. 断开
            dm = _DISCONNECTED_RE.search(text)
            if dm:
                bssid, reason_s, local_s = dm.groups()
                bssid = bssid.lower()
                reason = int(reason_s)
                locally = local_s == "1"
                last_bssid = bssid
                reason_label = _DISCONNECT_REASONS.get(reason, f"未知原因（{reason}）")
                freq = (
                    (pending_try or {}).get("freq")
                    if pending_try and pending_try.get("bssid") == bssid
                    else None
                ) or (active_seg or {}).get("freq") or aps.get(bssid, {}).get("freq")
                ap = touch_ap(bssid, freq=freq, t=t)
                ap["disconnect_count"] += 1
                close_segment(
                    t, "disconnected", f"断线：{reason_label}", to_bssid=bssid
                )
                severity = "error" if reason in (2, 13, 14, 15, 23, 24) else "warn"
                msg = f"连接断开：{reason_label}（reason={reason}"
                if locally:
                    msg += "，本地发起"
                msg += "）"
                add_event(
                    t, "disconnected", severity, msg,
                    filename=fname, line_no=line_no, bssid=bssid,
                    ssid=(pending_try or {}).get("ssid") or last_ssid or ap.get("ssid") or "",
                    freq=freq, reason=reason, locally_generated=locally,
                    reason_label=reason_label,
                )
                pending_try = None
                continue

            # 5. 四次握手失败
            if _HANDSHAKE_FAIL_MARK in text:
                bssid = (
                    (pending_try or {}).get("bssid")
                    or last_bssid
                    or (active_seg or {}).get("bssid")
                )
                freq = (
                    (pending_try or {}).get("freq")
                    or (aps.get(bssid or "", {}) or {}).get("freq")
                )
                if bssid:
                    touch_ap(bssid, freq=freq, t=t)["auth_fail_count"] += 1
                last_fail_event = add_event(
                    t, "auth_fail", "error",
                    "四次握手失败：预共享密钥可能不正确",
                    filename=fname, line_no=line_no, bssid=bssid,
                    ssid=(pending_try or {}).get("ssid") or last_ssid,
                    freq=freq, reason="WRONG_KEY",
                    reason_label=_AUTH_REASON_LABELS["WRONG_KEY"],
                )
                continue

            # 6. SSID 临时禁用 / 重新启用
            td = _TEMP_DISABLED_RE.search(text)
            if td:
                ssid, failures_s, duration_s, reason_code = td.groups()
                if ssid:
                    last_ssid = ssid
                failures = int(failures_s)
                duration = int(duration_s)
                reason_label = _AUTH_REASON_LABELS.get(reason_code, reason_code)
                msg = (
                    f"认证失败（{reason_label}）：SSID「{ssid}」临时禁用 {duration}s"
                    f"（累计失败 {failures} 次）"
                )
                bssid = (
                    (pending_try or {}).get("bssid")
                    or last_bssid
                    or (active_seg or {}).get("bssid")
                )
                freq = (
                    (pending_try or {}).get("freq")
                    or (aps.get(bssid or "", {}) or {}).get("freq")
                )
                if last_fail_event and 0 <= t - last_fail_event["t"] <= 2000:
                    last_fail_event.update({
                        "t": last_fail_event["t"],
                        "type": "auth_fail",
                        "severity": "error",
                        "message": msg,
                        "reason": reason_code,
                        "reason_label": reason_label,
                        "auth_failures": failures,
                        "temp_disabled_s": duration,
                    })
                else:
                    if bssid:
                        touch_ap(bssid, freq=freq, t=t)["auth_fail_count"] += 1
                    last_fail_event = add_event(
                        t, "auth_fail", "error", msg,
                        filename=fname, line_no=line_no, bssid=bssid,
                        ssid=ssid, freq=freq, reason=reason_code,
                        reason_label=reason_label,
                        auth_failures=failures, temp_disabled_s=duration,
                    )
                continue

            rm = _REENABLED_RE.search(text)
            if rm:
                ssid = rm.group(1)
                if ssid:
                    last_ssid = ssid
                add_event(
                    t, "ssid_reenabled", "info",
                    f"SSID「{ssid}」重新启用",
                    filename=fname, line_no=line_no, ssid=ssid,
                )
                continue

            # 7. 漫游评估
            cb = _CURRENT_BSS_RE.search(text)
            if cb:
                mac, level, snr = cb.groups()
                current_bss = {"bssid": mac.lower(), "level": int(level), "snr": int(snr)}
                continue
            sb = _SELECTED_BSS_RE.search(text)
            if sb:
                mac, level, snr = sb.groups()
                selected_bss = {"bssid": mac.lower(), "level": int(level), "snr": int(snr)}
                continue
            if _SKIP_ROAM_MARK in text:
                bssid = (current_bss or {}).get("bssid") or (active_seg or {}).get("bssid")
                msg = "漫游评估：候选 AP 信号差不足，保持当前连接"
                if current_bss and selected_bss:
                    msg = (
                        f"漫游评估：{current_bss['bssid']}（{current_bss['level']} dBm）→ "
                        f"{selected_bss['bssid']}（{selected_bss['level']} dBm）信号差不足，保持当前连接"
                    )
                add_event(
                    t, "roam_skip", "info", msg,
                    filename=fname, line_no=line_no, bssid=bssid,
                    current_level=(current_bss or {}).get("level"),
                    selected_level=(selected_bss or {}).get("level"),
                    selected_bssid=(selected_bss or {}).get("bssid"),
                )
                continue

            # 8. 扫描失败
            sf = _SCAN_FAIL_RE.search(text)
            if sf:
                ret = int(sf.group(1))
                err_label = _SCAN_ERR_LABELS.get(ret, f"ret={ret}")
                add_event(
                    t, "scan_fail", "warn", f"扫描失败：{err_label}",
                    filename=fname, line_no=line_no, ret=ret,
                )
                continue

            # 9. RSSI 采样
            rs = _RSSI_RE.match(text)
            if rs:
                rssi, noise, freq_s = rs.groups()
                freq = int(freq_s)
                bssid = None
                if active_seg is not None:
                    bssid = active_seg["bssid"]
                elif pending_try is not None:
                    bssid = pending_try["bssid"]
                elif current_bss is not None:
                    bssid = current_bss["bssid"]
                rssi_samples.append({
                    "t": t,
                    "rssi": int(rssi),
                    "noise": int(noise),
                    "freq": freq,
                    "bssid": bssid,
                })
                continue

            # 10. 扫描结果 / 周边 AP
            ba = _BSS_ADD_RE.search(text)
            if ba:
                mac, ssid = ba.groups()
                if ssid:
                    bss_ssid[mac.lower()] = ssid
                continue
            sr = _SCAN_RES_RE.match(text)
            if sr:
                mac, freq_s, _qual, noise_s, level_s, snr_s = sr.groups()
                mac = mac.lower()
                freq = int(freq_s)
                level = int(level_s)
                snr = int(snr_s)
                nb = neighbors.get(mac)
                if nb is None:
                    nb = {
                        "bssid": mac,
                        "ssid": bss_ssid.get(mac, ""),
                        "freq": freq,
                        "best_level": level,
                        "best_snr": snr,
                        "last_level": level,
                        "count": 0,
                        "first_ms": t,
                        "last_ms": t,
                    }
                    neighbors[mac] = nb
                nb["freq"] = freq
                nb["best_level"] = max(nb["best_level"], level)
                nb["best_snr"] = max(nb["best_snr"], snr)
                nb["last_level"] = level
                nb["last_ms"] = t
                nb["count"] += 1
                if not nb["ssid"]:
                    nb["ssid"] = bss_ssid.get(mac, "")
                pending_scan = nb
                continue
            ie = _IE_RE.match(text)
            if ie and pending_scan is not None:
                ssid = _parse_ie_ssid(ie.group(1))
                if ssid:
                    pending_scan["ssid"] = ssid
                    bss_ssid[pending_scan["bssid"]] = ssid
                pending_scan = None
                continue

    if t_min is None or t_max is None:
        raise WpaLogError("未找到有效的 WPA 日志时间戳")

    # ── 收尾：补全最后一段连接、统计段内 RSSI ──────────────────────────
    if active_seg is not None:
        close_segment(t_max, "log_end", "日志结束")

    for seg in segments:
        if seg["end_ms"] is None:
            seg["end_ms"] = t_max
        seg["duration_ms"] = max(0.0, seg["end_ms"] - seg["start_ms"])
        samples = [
            s for s in rssi_samples
            if seg["start_ms"] <= s["t"] <= seg["end_ms"]
            and (s["bssid"] == seg["bssid"] or s["bssid"] is None)
        ]
        if samples:
            values = [s["rssi"] for s in samples]
            seg["rssi_avg"] = round(statistics.mean(values), 1)
            seg["rssi_min"] = min(values)
            seg["rssi_max"] = max(values)
            seg["rssi_count"] = len(values)

    # ── 补全事件频率 / 信道信息 ────────────────────────────────────────
    for ev in events:
        bssid = ev.get("bssid")
        if not ev.get("freq") and bssid:
            ap = aps.get(bssid)
            if ap and ap.get("freq"):
                ev["freq"] = ap["freq"]
        if ev.get("freq") and "channel" not in ev:
            ev.update(_freq_info(ev["freq"]))
        ev["time_text"] = _fmt_time_ms(ev["t"])

    # ── AP 汇总 ────────────────────────────────────────────────────────
    ap_list: list[dict[str, Any]] = []
    for bssid, ap in aps.items():
        segs = [s for s in segments if s["bssid"] == bssid]
        values: list[int] = []
        for s in segs:
            if s["rssi_count"] and s["rssi_avg"] is not None:
                values.extend([round(s["rssi_avg"])] * s["rssi_count"])
        freqs = Counter(
            int(s["freq"]) for s in segs if s.get("freq")
        )
        if ap.get("freq"):
            freqs[int(ap["freq"])] += 1
        freq = freqs.most_common(1)[0][0] if freqs else ap.get("freq")
        fi = _freq_info(freq)
        ap_out = dict(ap)
        ap_out["freq"] = freq
        ap_out["channel"] = fi["channel"]
        ap_out["band"] = fi["band"]
        ap_out["total_connected_ms"] = round(sum(s["duration_ms"] for s in segs), 1)
        if values:
            ap_out["avg_rssi"] = round(statistics.mean(values), 1)
            ap_out["min_rssi"] = min(values)
            ap_out["max_rssi"] = max(values)
        else:
            ap_out["avg_rssi"] = None
            ap_out["min_rssi"] = None
            ap_out["max_rssi"] = None
        ap_list.append(ap_out)
    ap_list.sort(key=lambda a: (a.get("last_ms") or 0), reverse=True)

    # ── 周边 AP 列表 ──────────────────────────────────────────────────
    neighbor_list: list[dict[str, Any]] = []
    for nb in neighbors.values():
        item = dict(nb)
        if not item.get("ssid"):
            item["ssid"] = bss_ssid.get(item["bssid"], "")
        item.update(_freq_info(item.get("freq")))
        item["first_text"] = _fmt_time_ms(item.get("first_ms"))
        item["last_text"] = _fmt_time_ms(item.get("last_ms"))
        neighbor_list.append(item)
    neighbor_list.sort(key=lambda n: (-(n.get("best_level") or -999), n["bssid"]))

    # ── 汇总指标 ──────────────────────────────────────────────────────
    rssi_values = [s["rssi"] for s in rssi_samples]
    rssi_min_sample = min(rssi_samples, key=lambda s: s["rssi"]) if rssi_samples else None
    ssid_counter: Counter[str] = Counter()
    for ev in events:
        if ev.get("ssid"):
            ssid_counter[ev["ssid"]] += 1
    for ap in ap_list:
        if ap.get("ssid"):
            ssid_counter[ap["ssid"]] += 1
    main_ssid = ssid_counter.most_common(1)[0][0] if ssid_counter else ""

    connected_bssids = {s["bssid"] for s in segments}
    band_counter = Counter(s.get("band") for s in segments if s.get("band"))

    # 认证/四次握手失败：auth_fail 事件，以及没有伴随 auth_fail 的握手类断线
    auth_fails = [e for e in events if e["type"] == "auth_fail"]
    failure_events: list[dict[str, Any]] = list(auth_fails)
    for e in events:
        if e["type"] == "disconnected" and e.get("reason") in (2, 13, 14, 15, 23, 24):
            if not any(abs(f["t"] - e["t"]) <= 1000 for f in auth_fails):
                failure_events.append(e)
    failure_events.sort(key=lambda e: e["t"])

    summary: dict[str, Any] = {
        "files": len(file_results),
        "lines": sum(f["line_count"] for f in file_results),
        "duration_ms": max(0.0, t_max - t_min),
        "ssid": main_ssid,
        "carid": next((f["carid"] for f in file_results if f.get("carid")), ""),
        "connect_count": sum(1 for e in events if e["type"] == "connected"),
        "disconnect_count": sum(1 for e in events if e["type"] == "disconnected"),
        "roam_count": sum(1 for e in events if e["type"] == "roam"),
        "reassoc_count": sum(1 for e in events if e["type"] == "reassoc"),
        "auth_fail_count": len(failure_events),
        "scan_fail_count": sum(1 for e in events if e["type"] == "scan_fail"),
        "roam_skip_count": sum(1 for e in events if e["type"] == "roam_skip"),
        "segment_count": len(segments),
        "ap_count": len(connected_bssids),
        "assoc_ap_count": len(ap_list),
        "neighbor_count": len(neighbor_list),
        "rssi_count": len(rssi_values),
        "rssi_avg": round(statistics.mean(rssi_values), 1) if rssi_values else None,
        "rssi_min": min(rssi_values) if rssi_values else None,
        "rssi_max": max(rssi_values) if rssi_values else None,
        "rssi_min_time_ms": rssi_min_sample["t"] if rssi_min_sample else None,
        "rssi_min_time_text": _fmt_time_ms(rssi_min_sample["t"]) if rssi_min_sample else "",
        "weak_rssi_count": sum(1 for v in rssi_values if v <= -70),
        "bands": sorted(b for b in band_counter if b),
    }

    # ── 自动诊断结论 ──────────────────────────────────────────────────
    findings: list[dict[str, Any]] = []

    def add_finding(severity: str, title: str, detail: str, **extra: Any) -> None:
        item: dict[str, Any] = {
            "severity": severity,
            "title": title,
            "detail": detail,
        }
        if extra.get("t") is not None:
            item["t"] = extra.pop("t")
            item["time_text"] = _fmt_time(extra.pop("time_ms", None) or item["t"])
        item.update(extra)
        findings.append(item)

    # 认证失败 / 四次握手失败
    for ev in failure_events:
        bssid = ev.get("bssid") or ""
        freq = ev.get("freq")
        fi = _freq_info(freq)
        loc = f"{bssid}（{freq} MHz / 信道 {fi['channel']}）" if bssid and freq else (bssid or "未知 AP")
        if ev["type"] == "auth_fail":
            msg = ev.get("message", "")
        else:
            msg = f"连接断开：{ev.get('reason_label', '')}（reason={ev.get('reason')}）"
        detail = f"{ev.get('time_text', '')} 在 {loc}：{msg}"
        # 查找随后是否切换/重连成功
        later = [
            e for e in events
            if e["type"] == "connected" and 0 <= e["t"] - ev["t"] <= 20000
        ]
        if later:
            nxt = min(later, key=lambda e: e["t"])
            dt = (nxt["t"] - ev["t"]) / 1000.0
            if nxt.get("bssid") and nxt["bssid"] != bssid:
                nfi = _freq_info(nxt.get("freq"))
                detail += (
                    f"；{dt:.1f}s 后切换到 {nxt['bssid']}"
                    f"（{nxt.get('freq')} MHz / 信道 {nfi['channel']}）连接成功，"
                    "疑似该 AP 密钥或配置异常"
                )
            elif nxt.get("bssid") == bssid:
                detail += f"；{dt:.1f}s 后重新连接同一 AP 成功"
        add_finding("error", "认证失败 / 四次握手失败", detail, t=ev["t"], bssid=bssid, freq=freq)

    # 扫描失败连续段
    scan_fails = [e for e in events if e["type"] == "scan_fail"]
    i = 0
    while i < len(scan_fails):
        j = i
        while j + 1 < len(scan_fails) and scan_fails[j + 1]["t"] - scan_fails[j]["t"] <= 3000:
            j += 1
        group = scan_fails[i : j + 1]
        ret = group[0].get("ret")
        err = _SCAN_ERR_LABELS.get(ret, f"ret={ret}")
        add_finding(
            "warn" if len(group) >= 2 else "info",
            f"连续扫描失败 {len(group)} 次",
            f"{_fmt_time_ms(group[0]['t'])} ~ {_fmt_time(group[-1]['t'])}：{err}，"
            "通常发生在启动或重连阶段，驱动暂时忙碌",
            t=group[0]["t"],
        )
        i = j + 1

    # 漫游统计
    roam_events = [e for e in events if e["type"] == "roam"]
    if roam_events:
        pairs: Counter[tuple[str, str]] = Counter()
        for ev in roam_events:
            pairs[(ev.get("from_bssid") or "", ev.get("bssid") or "")] += 1
        chain = "、".join(f"{a} → {b}" for a, b in pairs)
        add_finding(
            "info",
            f"发生 {len(roam_events)} 次漫游切换",
            f"涉及 {len({p for pair in pairs for p in pair})} 个 AP：{chain}",
            t=roam_events[0]["t"],
        )
        # 60 秒内 >= 3 次漫游判定为频繁
        times = [e["t"] for e in roam_events]
        for k in range(len(times)):
            burst = [x for x in times[k:] if x - times[k] <= 60000]
            if len(burst) >= 3:
                add_finding(
                    "warn",
                    "短时间内频繁漫游",
                    f"{_fmt_time(times[k])} 起 60 秒内发生 {len(burst)} 次漫游切换，"
                    "可能导致业务短时抖动，建议检查 AP 覆盖与漫游阈值",
                    t=times[k],
                )
                break

    # 弱信号
    if rssi_values:
        weak_count = summary["weak_rssi_count"]
        weak_pct = weak_count / len(rssi_values) * 100
        if summary["rssi_min"] <= -75 or weak_pct >= 5:
            add_finding(
                "warn",
                "存在弱信号时段",
                f"最低 RSSI {summary['rssi_min']} dBm（{summary['rssi_min_time_text']}），"
                f"共 {weak_count} 个采样 ≤ -70 dBm（占 {weak_pct:.1f}%），"
                "建议结合漫游/断线时间点检查现场 AP 覆盖",
                t=summary.get("rssi_min_time_ms"),
                time_ms=summary.get("rssi_min_time_ms"),
            )
        else:
            add_finding(
                "info",
                "信号整体良好",
                f"最低 RSSI {summary['rssi_min']} dBm，平均 {summary['rssi_avg']} dBm，"
                f"{weak_count} 个采样 ≤ -70 dBm",
            )

    # 2.4G 使用
    spec_24 = [s for s in segments if s.get("band") == "2.4GHz"]
    if spec_24:
        freqs = sorted({s["freq"] for s in spec_24 if s.get("freq")})
        chans = sorted({s.get("channel") for s in spec_24 if s.get("channel")})
        freq_text = "/".join(str(f) for f in freqs)
        chan_text = "/".join(str(c) for c in chans)
        add_finding(
            "info",
            "使用过 2.4GHz 频段",
            f"共 {len(spec_24)} 段连接使用 2.4GHz（{freq_text} MHz / 信道 {chan_text}），"
            "2.4GHz 干扰多、速率低，建议优先固定 5GHz",
            t=spec_24[0]["start_ms"],
        )

    # 漫游评估次数
    skip_events = [e for e in events if e["type"] == "roam_skip"]
    if skip_events:
        add_finding(
            "info",
            f"漫游评估 {len(skip_events)} 次均保持当前连接",
            "当前 AP 与候选 AP 信号差不足（Skip roam - too small difference），"
            "若现场持续弱信号未切换，可适当调整漫游触发阈值",
            t=skip_events[0]["t"],
        )

    # 重关联失败提示
    reassoc = [e for e in events if e["type"] == "reassoc"]
    if reassoc:
        fails = 0
        for ev in reassoc:
            failed = any(
                e["type"] == "auth_fail" and 0 <= e["t"] - ev["t"] <= 15000
                for e in events
            )
            if failed:
                fails += 1
            else:
                later_ok = any(
                    e["type"] == "connected" and 0 <= e["t"] - ev["t"] <= 15000
                    for e in events
                )
                if not later_ok:
                    fails += 1
        if fails:
            add_finding(
                "warn",
                "重关联失败",
                f"共 {fails} 次重关联同一 AP 未成功（可能触发四次握手失败），"
                "建议检查该 AP 的密钥配置或无线驱动状态",
                t=reassoc[0]["t"],
            )

    findings.sort(key=lambda f: (
        {"error": 0, "warn": 1, "info": 2}.get(f.get("severity"), 9),
        f.get("t") or 0,
    ))

    for idx, ev in enumerate(events):
        ev["id"] = idx

    files_out = [
        {
            "filename": fr["filename"],
            "size": fr["size"],
            "carid": fr["carid"],
            "start_ms": fr["start_ms"],
            "end_ms": fr["end_ms"],
            "line_count": fr["line_count"],
            "start_text": _fmt_datetime(fr["start_ms"]),
            "end_text": _fmt_datetime(fr["end_ms"]),
        }
        for fr in file_results
    ]

    return {
        "files": files_out,
        "time_range": {
            "start_ms": t_min,
            "end_ms": t_max,
            "duration_ms": max(0.0, t_max - t_min),
            "start_text": _fmt_datetime(t_min),
            "end_text": _fmt_datetime(t_max),
        },
        "summary": summary,
        "segments": segments,
        "events": events,
        "rssi": rssi_samples,
        "aps": ap_list,
        "neighbors": neighbor_list,
        "findings": findings,
    }