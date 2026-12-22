"""通用 AGV 日志解析（潜伏机器人 + 料箱机器人 CTU）。

解析解压后的 AGV_* 文本日志（carServer/CTU），覆盖：
- 潜伏机器人手册 7.2/7.3：任务接收、任务执行、货架信息、状态上报、告警、精度方案、激光方案
- 料箱机器人手册 5.2-5.11：plat_move_req_v2、任务分解、CTU 状态机/动作、执行机构校验、
  识别与举升计算、仓位/容器配置、物料检测、异常退出
- 原有 PIO 信号（agv_check_pio_input）分析，合并到统一结果中
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from datetime import datetime

from util.logs.agv_reference import alarm_info, status_meta, status_name
from util.logs.agvlog import merge_pio_records, parse_agv_logs

MOVE_TYPE = {
    0: "前进",
    1: "后退",
    2: "弧线",
    3: "斜线前进",
    4: "斜线后退",
    5: "原地旋转",
    6: "顺时针旋转",
    7: "逆时针旋转",
    8: "保持原地停止",
    9: "弧线后退",
}

TASK_TYPE = {
    0: "停车任务",
    1: "取消任务",
    2: "单纯移动任务",
    3: "充电任务",
    4: "背货架移动任务",
    5: "辊筒任务",
    6: "货架探测任务",
    7: "机械臂任务",
    8: "剪叉任务",
    14: "CTU 原地取放货任务",
    15: "CTU 移动至仓位任务",
    16: "CTU 原地预调度取放货任务",
    17: "CTU 原地探测任务",
    18: "CTU 前往工作站对接任务",
    19: "CTU 退出工作站对接任务",
    20: "CTU 单独执行机构控制任务",
}

MISSION_TYPE = {
    1: "充电",
    2: "切地图",
    3: "动态进货架",
    58: "转盘需垂直于车体动作",
    81: "进出电梯任务",
    256: "仓储业务",
    257: "去储位取货",
    258: "去储位取货",
    259: "搬货回储位",
}

TASK_SRC = {
    0: "RCS 添加的任务",
    1: "任务分解模块添加的任务",
    2: "告警模块添加的任务",
    3: "急停/碰撞条触发的停车",
    4: "SDK 模块添加的任务",
}

RACK_ACT = {1: "举货架", 2: "放货架"}

RACK_TYPE = {
    0: "正方形",
    1: "长方形",
    2: "盲举",
    3: "正方形托盘",
    4: "长方形托盘",
}

ADJUST_TYPE = {
    0: "能相对货架旋转，举升盘能旋转（与货架长边平行）",
    1: "不能在货架下旋转，可相对货架小角度调整，举升盘不能旋转",
    2: "不能相对货架旋转，举升盘不能旋转",
    3: "能相对货架旋转，举升盘不能旋转",
    4: "不能相对货架旋转，举升盘能旋转",
    5: "不能相对货架旋转，可相对货架小角度调整，举升盘能旋转",
}

ACTION_TYPE = {
    0: "无动作；V2 移动",
    1: "取货架（V2 为单独动作）",
    2: "放货架（V2 为单独动作）",
    3: "开始充电",
    4: "断开充电",
    5: "静止",
    6: "取消任务",
    7: "旋转",
    8: "后退",
    9: "升降梯处背货架任务",
    10: "曲线任务",
    11: "速度 0 开始弧线",
    12: "弧线完成后速度为 0",
    13: "弧线完成后速度为 0 并翻盖",
    14: "U 型弧线行走",
    15: "单纯移动",
    32: "单独货架控制",
    33: "移动带货架",
    48: "单独充电控制",
    49: "移动带充电",
    50: "换电任务",
    64: "单独辊筒控制",
    65: "移动带滚筒",
    256: "原地取放货业务",
    257: "提前抬叉业务",
    258: "联动业务",
}

ACT = {
    1: "取货",
    2: "放货",
    3: "单独执行机构控制",
    4: "货架到执行机构",
    5: "执行机构到储位（车身储位）",
    6: "储位到执行机构（车身储位）",
    7: "执行机构到货架",
    8: "单独料箱码探测上传动作",
}

CTU_ACT = {
    1: "CTU 对接前对齐",
    2: "CTU 对接前调整",
    3: "CTU 仓位到机构",
    4: "CTU 机构到储位",
    5: "CTU 机构到仓位",
    6: "CTU 储位到机构",
    7: "CTU 探测",
    8: "单独执行机构控制",
    9: "维保动作",
    10: "工作站对接",
}

CTU_CMD = {
    0: "举升",
    1: "旋转",
    2: "纵向伸缩移动/归零",
    3: "纵向伸缩移动/归零",
    12: "拨叉下放/收起",
    17: "识别调整",
    18: "夹抱机构中物料到位确认",
    19: "小车储位中物料到位确认",
    22: "货架上物料到位确认",
    28: "更新容器缓存信息",
}

CTU_SM_STATE = {
    0: "空闲",
    1: "检查状态",
    2: "分解动作",
    3: "执行动作",
    4: "调整申请锁格",
    5: "调整",
    6: "搜索对接码",
    7: "异常恢复",
}

DOCK_SCH = {
    0: "默认通用方案",
    1: "客户多种仓位对接方案",
    2: "扫码后同列对接方案",
    3: "先扫仓位码再扫容器码，校验偏差方案",
    4: "双目识别流理架对接方案",
}

CODE_MAIN_TYPE = {0: "DM码", 1: "QR码", 2: "CR码", 3: "信标码", 4: "条形码"}
CODE_SUB_TYPE = {2: "DM12", 3: "DM14", 4: "DM16", 5: "DM18", 6: "DM20"}
BIN_CFG_CODE_TYPE = {0: "没有码", 1: "DM码", 2: "信标码", 3: "十字码", 4: "QR码", 5: "一维码"}
BIN_CFG_CODE_Z_TYPE = {0: "未下发", 1: "绝对高度", 2: "相对高度"}

CTU_STATUS = {
    200: "原地取放料箱动作状态",
    201: "提前抬叉动作状态",
    202: "移动与取放料箱联动动作状态",
    203: "移动与取放货任务中的空车移动",
    205: "举升动作执行失败",
    206: "纵向伸缩动作执行失败",
    207: "横向伸缩动作执行失败",
    208: "旋转动作执行失败",
    209: "拨叉动作执行失败",
    210: "找货架码失败",
    211: "对接货架码偏差超限",
    212: "对接货架码移动失败",
    213: "料箱个数不匹配",
    214: "夹抱机构中已有料箱",
    215: "夹抱机构中没有料箱",
    216: "机器人储位中已有料箱",
    217: "机器人储位中没有料箱",
    218: "货架中已有料箱",
    219: "货架中没有料箱",
    220: "双目识别料箱姿态失败",
    221: "双目识别料箱偏差超限",
    222: "双目对接货架料箱调整失败",
    223: "滚筒动作执行失败",
    224: "滚筒机构中已有料箱",
    225: "滚筒机构中没有料箱",
    226: "找料箱码失败",
    227: "料箱 ID 错误",
    228: "执行机构遇障",
    229: "拨叉状态异常",
    230: "机器人角度调整失败",
    231: "举升动作逻辑冲突",
    232: "双目识别料箱尺寸超限",
    233: "恢复时小车状态发生改变",
    234: "储位料箱未知",
    235: "储位料箱丢失",
    236: "CTU 联动类型错误",
    240: "取消恢复任务请求中",
    241: "信标识别动作执行失败",
    242: "CTU 料盘状态异常",
    243: "平台下发目标料箱信息错误",
}

CTU_RUN_EXIT = {
    0: "取放料箱任务完成",
    1: "取消退出",
    2: "动作分解失败",
    3: "机构运动中",
    4: "机构运动中",
    5: "继续任务机构位置改变",
    10: "举升动作执行失败",
    11: "纵向伸缩动作执行失败",
    12: "横向伸缩动作执行失败",
    13: "旋转动作执行失败",
    14: "拨叉动作执行失败",
    15: "滚筒动作执行失败",
    16: "侧移动作执行失败",
    17: "推杆动作执行失败",
    18: "挤压动作执行失败",
    19: "随动伸缩动作执行失败",
    20: "伸缩动作中拨叉状态异常",
    21: "伸缩动作遇障",
    30: "微调前识别失败",
    31: "微调中调整失败",
    32: "微调中找码失败",
    33: "微调前识别偏差超限",
    34: "微调前锁格申请失败",
    40: "料箱 ID 识别失败",
    41: "料箱 ID 错误",
    42: "料箱识别尺寸超限",
    43: "仓位中已有料箱",
    44: "仓位中没有料箱",
    45: "仓位深度探测失败",
    50: "执行机构中已有料箱",
    51: "执行机构中没有料箱",
    52: "车上储位中已有料箱",
    53: "车上储位中没有料箱",
    54: "滚筒机构中已有料箱",
    55: "滚筒机构中没有料箱",
    56: "料箱状态异常",
}

PIO_INFO_MAP = [
    "正常状态",
    "上仓位",
    "下仓位",
    "上料请求",
    "下料请求",
    "滚动信号",
    "完成信号",
    "tray盘大小",
]

_CHECK_LABELS = {
    "ctu_sm_check_lenthways_plate_done": "纵向伸缩校验",
    "ctu_sm_check_lengthways_plate_done": "纵向伸缩校验",
    "ctu_sm_check_lift_done": "举升校验",
    "ctu_sm_check_rot_done": "旋转校验",
    "ctu_sm_check_block_done": "拨叉校验",
}

_TIME_FMT = "%Y-%m-%d %H:%M:%S"
_LINE_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?\]\[([^\]]+)\]\[([^\]]+)\]\[([^\]]+)\](.*)$"
)


def _parse_dt(text):
    if not text:
        return None
    value = str(text).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", _TIME_FMT):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None
_KV_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)\s*(?:[:=]\s*|\s+)(-?(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?))"
)

_SPACED_KEYS = [
    ("bin offset_low", "bin_offset_low"),
    ("bin offset_h", "bin_offset_h"),
    ("bin height", "bin_height"),
    ("bin theta", "bin_theta"),
    ("bin length", "bin_length"),
    ("bin width", "bin_width"),
    ("bin_loc type", "bin_loc_type"),
    ("code_main_type", "code_main_type"),
    ("code main_type", "code_main_type"),
    ("code sub_type", "code_sub_type"),
    ("code z_type", "code_z_type"),
    ("code size", "code_size"),
    ("code type", "code_type"),
    ("code pos x", "code_pos_x"),
    ("code pos y", "code_pos_y"),
    ("code pos z", "code_pos_z"),
    ("bot_size l", "bot_size_l"),
    ("bot_size w", "bot_size_w"),
    ("size l", "size_l"),
    ("size w", "size_w"),
    ("size h", "size_h"),
    ("pos x", "pos_x"),
    ("pos y", "pos_y"),
    ("pos z", "pos_z"),
    ("low offset", "low_offset"),
    ("high offset", "high_offset"),
    ("grid size", "grid_size"),
    ("grid_size", "grid_size"),
    ("act exist", "act_exist"),
    ("act material_id", "act_material_id"),
    ("bin l", "bin_l"),
    ("bin w", "bin_w"),
    ("bin h", "bin_h"),
]

_FAST_KEYWORDS = (
    "Send up ",
    "send task to sched",
    "new_task",
    "task rack info",
    "ALARM_PROC",
    "trig_event",
    "precs params",
    "set obs threshold",
    "agv_obs_outp_log",
    "agv_check_pio_input",
    "plat_move_req_v2",
    "ctu",
    "search_bin_type_code",
    "search_ctnr_type_code",
    "bin_load_cfg_xml_data",
    "ctnr_load_cfg_xml_data",
    "storage_grid_exist",
    "check_storage_whether_exist_material",
    "get_shelf_code_calib",
    "target_height",
    "lifter_zero_height",
)

_STATUS_KEYS = {
    "robotID", "tid", "s_tid", "sid", "status", "x", "y", "thea", "theta",
    "vel", "rot", "soc", "lifter_status", "code",
}

MAX_RECO_RECORDS = 2000
MAX_CTU_ACTIONS = 5000
MAX_CTU_EVENTS = 5000
MAX_ACTUATOR_RECENT = 500


def _label(mapping: dict, value):
    if value is None:
        return None
    return mapping.get(value)


def _to_num(text: str):
    if text.lower().startswith(("0x", "-0x")):
        return int(text, 16)
    if "." in text:
        return float(text)
    return int(text)


def _normalize_kv_text(text: str) -> str:
    for old, new in _SPACED_KEYS:
        if old == new:
            continue
        if old in text:
            text = re.sub(
                r"(?<![A-Za-z0-9_])" + re.escape(old) + r"(?![A-Za-z0-9_])",
                new,
                text,
            )
    return text


def _parse_kv(text: str) -> dict:
    fields = {}
    for m in _KV_RE.finditer(_normalize_kv_text(text)):
        key, val = m.group(1), m.group(2)
        try:
            fields[key] = _to_num(val)
        except ValueError:
            fields[key] = val
    return fields


def _signature(obj) -> str:
    return repr(obj)


def _duration(start: str | None, end: str | None):
    start_dt = _parse_dt(start)
    end_dt = _parse_dt(end)
    if start_dt is None or end_dt is None:
        return None
    return round((end_dt - start_dt).total_seconds(), 3)


def _apply_alarm_catalog(rec: dict, m_type: int, s_type: int) -> None:
    info = alarm_info(m_type, s_type)
    if not info:
        return
    rec["main_type_name"] = info.get("main_type_name")
    rec["sub_type_name"] = info.get("sub_type_name")
    rec["alarm_category"] = info.get("category")
    rec["alarm_category_label"] = info.get("category_label")
    rec["catalog_description"] = info.get("description")
    rec["catalog_solution"] = info.get("solution")
    rec["catalog_grade"] = info.get("grade")
    rec["hardware_fault"] = info.get("hardware_fault")
    rec["filter_seconds"] = info.get("filter_seconds")
    rec["end_seconds"] = info.get("end_seconds")
    rec["manual_recover"] = info.get("manual_recover")
    rec["maintenance"] = info.get("maintenance")
    rec["lcd"] = info.get("lcd")


class _AgvLogParser:
    def __init__(self):
        self.total_lines = 0
        self.start_time = None
        self.end_time = None
        self.robot_ids = set()
        self.carid = None
        self.features = {"latent": 0, "ctu": 0}

        self.dispatch_total = 0
        self.dispatches = []
        self._last_dispatch_key = None
        self.executions = []
        self.rack_infos = []

        self.alarm_events = 0
        self.alarms = []
        self._open_alarms = {}
        self.trig_events = []

        self.status_lines = 0
        self.status_latest = None
        self.status_segments = []
        self._cur_seg = None
        self._cur_seg_key = None
        self.status_distribution = Counter()
        self.status_label_map = {}

        self.pio_lines = 0
        self.pio_records = []

        self.precs_params = []
        self._last_precs_sig = None
        self.laser_plans = []
        self._last_laser_sig = None
        self.obs_outputs = []
        self._last_obs_sig = None

        self.ctu_move_reqs = []
        self.ctu_move_req_total = 0
        self.ctu_act_sends = []
        self.ctu_act_send_total = 0
        self.ctu_sm_posts = []
        self.ctu_sm_post_total = 0
        self.ctu_decomps = []
        self.ctu_decomp_total = 0
        self.ctu_actions = []
        self.ctu_action_total = 0
        self.ctu_sm_states = []
        self.ctu_sm_state_total = 0
        self._last_sm_sig = None
        self.ctu_exits = []
        self.ctu_exit_total = 0
        self.actuator_cmds = {}
        self.actuator_cmd_total = 0
        self.actuator_recent = []
        self.checks = {}
        self.ctu_params = {
            "reco_dock": [],
            "reco_dock_code": [],
            "plate_calc": [],
            "lift_calc": [],
            "lift_zero": [],
            "misc": [],
        }
        self._last_param_sig = {}
        self.reco_outputs = []
        self.reco_output_total = 0
        self.bins = []
        self.ctnrs = []
        self._last_cfg_sig = {"bin": None, "ctnr": None}
        self.bin_matches = []
        self.ctnr_matches = []
        self.clamp_states = []
        self._last_clamp_sig = None
        self.protrude_checks = []
        self._last_protrude_sig = None
        self.storage_grids = []
        self.storage_grid_total = 0
        self._last_grid_sig = None
        self.storage_grid_events = []
        self._last_grid_occ_sig = None
        self.storage_checks = []
        self.storage_check_total = 0
        self._last_storage_chk_sig = None
        self.storage_floor_events = []
        self.storage_floor_event_total = 0

    def _touch_time(self, ts):
        if not ts:
            return
        if self.start_time is None or ts < self.start_time:
            self.start_time = ts
        if self.end_time is None or ts > self.end_time:
            self.end_time = ts

    def parse_file(self, path: str):
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for raw_no, raw_line in enumerate(fh, 1):
                self.total_lines += 1
                if not any(k in raw_line for k in _FAST_KEYWORDS):
                    continue
                line = raw_line.rstrip("\r\n")
                m = _LINE_RE.match(line)
                if m:
                    base_ts, frac, seq, _level, _module, body = m.groups()
                    # 新固件时间戳带微秒：统一保留毫秒，兼容旧的按秒格式
                    ts = (
                        f"{base_ts}.{frac[:3].ljust(3, '0')}"
                        if frac
                        else base_ts
                    )
                    self._touch_time(ts)
                else:
                    ts, seq, body = None, str(raw_no), line.strip()
                self._dispatch(ts, seq, body, raw_no, line)

    def _dispatch(self, ts, seq, body, raw_no, raw_line):
        if "agv_check_pio_input" in body:
            self._handle_pio(ts, seq, body)
        if "Send up " in body:
            self._handle_send_up(ts, seq, body)
        if "send task to sched" in body:
            self._handle_dispatch(ts, body)
        if "new_task" in body:
            self._handle_new_task(ts, body)
        if "task rack info" in body:
            self._handle_rack_info(ts, body)
        if "ALARM_PROC" in body:
            self._handle_alarm(ts, body)
        if "trig_event" in body:
            self._handle_trig_event(ts, body)
        if "precs params" in body:
            self._handle_precs(ts, body)
        if "set obs threshold" in body:
            self._handle_laser_plan(ts, body)
        if "agv_obs_outp_log" in body:
            self._handle_obs_output(ts, body)
        if "plat_move_req_v2" in body:
            self._handle_plat_move_req(ts, body)
        if "ctu_act_send" in body:
            self._handle_ctu_act_send(ts, body)
        if "ctu_sm_post" in body:
            self.ctu_sm_post_total += 1
            if len(self.ctu_sm_posts) < MAX_CTU_EVENTS:
                f = _parse_kv(body)
                self.ctu_sm_posts.append({"time": ts, **f})
        if "ctu sm machine" in body:
            self._handle_sm_state(ts, body)
        if "ctu act_queue" in body:
            self._handle_ctu_decomp(ts, body)
        if "enter_ctu_run" in body:
            self._handle_ctu_action(ts, body)
        if "ctu_run_exit" in body:
            self._handle_ctu_exit(ts, body)
        if "ctu_sm_check" in body:
            self._handle_ctu_check(ts, body)
        if "ctu ctrl tsk post" in body:
            self._handle_actuator_cmd(ts, body)
        if "ctu_get_reco_dock_param" in body:
            self._handle_reco_dock(ts, body)
        if "ctu_run_vmd_detect" in body:
            self._handle_reco_result(ts, "vmd_detect", body)
        if "ctu_run_reco" in body:
            self._handle_reco_result(ts, "reco", body)
        if "get_shelf_code_calib" in body:
            self._handle_reco_result(ts, "shelf_calib", body)
        if "ctu_vmd_cam_hal_output" in body:
            self._handle_reco_result(ts, "vmd_cam", body)
        if "ctu_calc_plate_" in body:
            self._handle_plate_calc(ts, body)
        if "ctu_calc_lift_updown" in body:
            self._handle_lift_calc(ts, body)
        if "target_height" in body or "lifter_zero_height" in body:
            self._handle_lift_zero(ts, body)
        if any(
            k in body
            for k in (
                "ctu_get_impr_param",
                "ctu_get_high_dock_param",
                "ctu_calc_sm_mid_param",
                "ctu_get_ctu_ctnr_size_param",
            )
        ):
            self._handle_misc_param(ts, body)
        if "bin_load_cfg_xml_data" in body:
            self._handle_bin_cfg(ts, body)
        if "ctnr_load_cfg_xml_data" in body:
            self._handle_ctnr_cfg(ts, body)
        if "search_bin_type_code" in body:
            self._handle_cfg_match(ts, "bin", body)
        if "search_ctnr_type_code" in body:
            self._handle_cfg_match(ts, "ctnr", body)
        if "ctu_check_clamp_material_state" in body:
            self._handle_clamp(ts, body)
        if "ctu_rt_storage_protrude_check" in body:
            self._handle_protrude(ts, body)
        if "storage_grid_exist" in body:
            self._handle_storage_grid(ts, body)
        if "ctu_check_storage_material_state" in body:
            self._handle_storage_check(ts, body)
        if "check_storage_whether_exist_material" in body:
            self._handle_storage_floor_event(ts, body)

    # ── PIO ──
    def _handle_pio(self, ts, seq, body):
        m = re.search(
            r"agv_check_pio_input\s+result\s+([0-9a-fA-F]+)\s+pio_value\s+([0-9a-fA-F]+)",
            body,
        )
        if not m:
            return
        self.pio_lines += 1
        try:
            line_no = int(seq)
        except (TypeError, ValueError):
            line_no = 0
        self.pio_records.append({
            "time": ts,
            "line_number": line_no,
            "pio_result": int(m.group(1), 16),
            "pio_value": int(m.group(2), 16),
        })

    # ── 潜伏：任务接收/执行 ──
    def _handle_dispatch(self, ts, body):
        m = re.search(
            r"send task to sched,\s*task_id\[(-?\d+)\]\s*sub_task_id\[(-?\d+)\]\s*"
            r"move_type\[(-?\d+)\]\s*task_type\[(-?\d+)\]\s*"
            r"t_x\[(-?\d+)\]\s*t_y\[(-?\d+)\]\s*t_dir\[(-?\d+)\]\s*max_vel\[(-?\d+)\]",
            body,
        )
        if not m:
            return
        self.dispatch_total += 1
        vals = [int(x) for x in m.groups()]
        rec = {
            "task_id": vals[0],
            "sub_task_id": vals[1],
            "move_type": vals[2],
            "task_type": vals[3],
            "t_x": vals[4],
            "t_y": vals[5],
            "t_dir": vals[6],
            "max_vel": vals[7],
        }
        key = (vals[0], vals[1], vals[2], vals[3], vals[4], vals[5], vals[6], vals[7])
        if key == self._last_dispatch_key and self.dispatches:
            cur = self.dispatches[-1]
            cur["end_time"] = ts
            cur["count"] += 1
            return
        self._last_dispatch_key = key
        self.dispatches.append({
            "time": ts,
            "end_time": ts,
            "count": 1,
            **rec,
        })

    def _handle_new_task(self, ts, body):
        if "send task" in body:
            return
        m = re.search(
            r"(?:###)?new_task\s+tid\s+(-?\d+)\s+stid\s+(-?\d+)\s+"
            r"move_type\s+(-?\d+)\s+task_type\s+(-?\d+)\s+"
            r"cur\s+x\s+(-?\d+)\s+y\s+(-?\d+)\s+dir\s+(-?\d+)\s+"
            r"target\s+x\s+(-?\d+)\s+y\s+(-?\d+)\s+dir\s+(-?\d+)\s+"
            r"final_target\s+x\s+(-?\d+)\s+y\s+(-?\d+)\s+dir\s+(-?\d+)\s+"
            r"max_vel\s+(-?\d+)(?:\s+mission_type\s+(-?\d+))?"
            r"(?:\s+task_src\s+(-?\d+))?(?:\s+act\s+(-?\d+))?",
            body,
            re.IGNORECASE,
        )
        if not m:
            return
        g = [int(x) if x is not None else None for x in m.groups()]
        self.executions.append({
            "time": ts,
            "tid": g[0],
            "stid": g[1],
            "move_type": g[2],
            "task_type": g[3],
            "cur": {"x": g[4], "y": g[5], "dir": g[6]},
            "target": {"x": g[7], "y": g[8], "dir": g[9]},
            "final_target": {"x": g[10], "y": g[11], "dir": g[12]},
            "max_vel": g[13],
            "mission_type": g[14],
            "task_src": g[15],
            "act": g[16],
            "rack_info": None,
        })

    def _handle_rack_info(self, ts, body):
        self.features["latent"] += 1
        fields = {}
        for m in re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)\[([^\]]*)\]", body):
            key, val = m.group(1), m.group(2)
            if val == "":
                fields[key] = ""
            elif re.fullmatch(r"-?\d+", val):
                fields[key] = int(val)
            else:
                fields[key] = val
        rec = {"time": ts, **fields}
        if self.executions:
            self.executions[-1]["rack_info"] = rec
        else:
            self.rack_infos.append(rec)

    # ── 潜伏：状态/告警/方案 ──
    def _handle_send_up(self, ts, seq, body):
        text = body.split("Send up", 1)[-1]
        rec = {"time": ts, "line_no": seq}
        m = re.search(r"robotID\s*(\d+)", text)
        if m:
            rec["robot_id"] = int(m.group(1))
            self.robot_ids.add(rec["robot_id"])
        for key, out_key in (
            ("tid", "tid"),
            ("s_tid", "s_tid"),
            ("sid", "s_tid"),
            ("status", "status"),
            ("x", "x"),
            ("y", "y"),
            ("thea", "theta"),
            ("theta", "theta"),
            ("vel", "vel"),
            ("rot", "rot"),
            ("soc", "soc"),
            ("lifter_status", "lifter_status"),
        ):
            m = re.search(
                r"(?<![A-Za-z0-9_])" + key + r"\s*[:=]?\s*(-?(?:0x[0-9a-fA-F]+|\d+))",
                text,
            )
            if not m:
                continue
            raw = m.group(1)
            rec[out_key] = _to_num(raw)
            if out_key == "status":
                rec["status_text"] = raw
        m = re.search(r"(?<![A-Za-z0-9_])code\s+([^\s,]+)(?:\s+([^\s,]+))?", text)
        if m:
            pieces = [m.group(1)]
            nxt = m.group(2)
            if nxt and nxt not in _STATUS_KEYS and not re.fullmatch(r"-?\d+", nxt):
                pieces.append(nxt)
            rec["code"] = " ".join(pieces)
        if "lifter_status" in rec:
            self.features["latent"] += 1

        self.status_lines += 1
        self.status_latest = rec
        status_text = rec.get("status_text") or str(rec.get("status"))
        self.status_distribution[status_text] += 1
        status_val = rec.get("status")
        if status_val in CTU_STATUS:
            self.status_label_map[status_text] = CTU_STATUS[status_val]
        elif isinstance(status_val, int):
            label = status_name(status_val, status_text)
            if label:
                self.status_label_map[status_text] = label

        key = (
            status_text,
            rec.get("tid"),
            rec.get("s_tid"),
            rec.get("code"),
            rec.get("lifter_status"),
        )
        if self._cur_seg is not None and key == self._cur_seg_key:
            seg = self._cur_seg
            seg["end_time"] = ts
            seg["count"] += 1
            seg["end_x"] = rec.get("x")
            seg["end_y"] = rec.get("y")
            seg["end_theta"] = rec.get("theta")
            seg["soc_end"] = rec.get("soc")
            if rec.get("vel") is not None:
                seg["max_abs_vel"] = max(seg["max_abs_vel"], abs(rec["vel"]))
            return
        self._close_status_segment()
        self._cur_seg_key = key
        self._cur_seg = {
            "start_time": ts,
            "end_time": ts,
            "status_text": status_text,
            "status": rec.get("status"),
            "status_label": self.status_label_map.get(status_text),
            "tid": rec.get("tid"),
            "s_tid": rec.get("s_tid"),
            "code": rec.get("code"),
            "lifter_status": rec.get("lifter_status"),
            "start_x": rec.get("x"),
            "start_y": rec.get("y"),
            "start_theta": rec.get("theta"),
            "end_x": rec.get("x"),
            "end_y": rec.get("y"),
            "end_theta": rec.get("theta"),
            "soc_start": rec.get("soc"),
            "soc_end": rec.get("soc"),
            "max_abs_vel": abs(rec.get("vel") or 0),
            "count": 1,
        }

    def _close_status_segment(self):
        if self._cur_seg is None:
            return
        seg = self._cur_seg
        seg["duration"] = _duration(seg["start_time"], seg["end_time"])
        self.status_segments.append(seg)
        self._cur_seg = None
        self._cur_seg_key = None

    def _handle_alarm(self, ts, body):
        m = re.search(
            r"ALARM_PROC\s+m_type\s*[:=]?\s*(\d+)\s*,?\s*s_type\s*[:=]?\s*(\d+)\s*,?\s*"
            r"stat\s*[:=]?\s*(\d+)(?:\s*,?\s*grade\s*[:=]?\s*(\d+))?"
            r"(?:\s*,?\s*str\s*(.*))?$",
            body,
        )
        if not m:
            return
        self.alarm_events += 1
        m_type, s_type, stat = int(m.group(1)), int(m.group(2)), int(m.group(3))
        grade = int(m.group(4)) if m.group(4) is not None else None
        text = (m.group(5) or "").strip()
        if text.lower() in ("null", "nil", "none"):
            text = ""
        key = (m_type, s_type)
        if stat == 1:
            rec = {
                "time": ts,
                "m_type": m_type,
                "s_type": s_type,
                "grade": grade,
                "str": text,
                "active": True,
                "start_time": ts,
                "end_time": None,
                "duration": None,
            }
            _apply_alarm_catalog(rec, m_type, s_type)
            self.alarms.append(rec)
            self._open_alarms.setdefault(key, []).append(rec)
        else:
            stack = self._open_alarms.get(key)
            if stack:
                rec = stack.pop()
                rec["active"] = False
                rec["end_time"] = ts
                rec["duration"] = _duration(rec["start_time"], ts)
                if grade is not None:
                    rec["grade"] = grade
                if text:
                    rec["str"] = text
            else:
                rec = {
                    "time": ts,
                    "m_type": m_type,
                    "s_type": s_type,
                    "grade": grade,
                    "str": text,
                    "active": False,
                    "start_time": None,
                    "end_time": ts,
                    "duration": None,
                    "unmatched_end": True,
                }
                _apply_alarm_catalog(rec, m_type, s_type)
                self.alarms.append(rec)

    def _handle_trig_event(self, ts, body):
        m = re.search(
            r"trig_event\s+m_type\s*[:=]?\s*(\d+)\s*,?\s*s_type\s*[:=]?\s*(\d+)"
            r"(?:\s*,?\s*code\s*[:=]?\s*(\d+))?(?:\s*,?\s*trig\s*[:=]?\s*(\d+))?",
            body,
        )
        if not m:
            return
        m_type, s_type = int(m.group(1)), int(m.group(2))
        rec = {
            "time": ts,
            "m_type": m_type,
            "s_type": s_type,
            "code": int(m.group(3)) if m.group(3) is not None else None,
            "trig": int(m.group(4)) if m.group(4) is not None else None,
        }
        info = alarm_info(m_type, s_type)
        if info:
            rec["main_type_name"] = info.get("main_type_name")
            rec["sub_type_name"] = info.get("sub_type_name")
            rec["alarm_category_label"] = info.get("category_label")
        self.trig_events.append(rec)

    def _handle_precs(self, ts, body):
        self.features["latent"] += 1
        text = body.split("precs params", 1)[-1]
        f = {}
        prefix = ""
        for m in re.finditer(
            r"(?:(rack|put|lift)\s+)?(inway|outway|dir)\[(-?\d+)\]",
            text,
        ):
            scope, key, val = m.groups()
            if scope:
                prefix = scope
            name = f"{prefix}_{key}" if prefix else key
            f[name] = int(val)
        sig = _signature(f)
        if sig == self._last_precs_sig:
            return
        self._last_precs_sig = sig
        self.precs_params.append({"time": ts, **f})

    def _handle_laser_plan(self, ts, body):
        self.features["latent"] += 1
        m = re.search(
            r"set obs threshold\s+(\d+)\s+safe dist\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)"
            r"(?:\s+side_dec_dist\s+(-?\d+))?",
            body,
        )
        if not m:
            return
        vals = [int(x) if x is not None else None for x in m.groups()]
        rec = {
            "time": ts,
            "threshold": vals[0],
            "safe_dist": vals[1:5],
            "side_dec_dist": vals[5],
        }
        sig = _signature((vals[0], tuple(vals[1:5]), vals[5]))
        if sig == self._last_laser_sig:
            return
        self._last_laser_sig = sig
        self.laser_plans.append(rec)

    def _handle_obs_output(self, ts, body):
        self.features["latent"] += 1
        f = _parse_kv(body)
        m = re.search(r"safe_dist\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)", body)
        if not m or "work_mode" not in f:
            return
        safe = [int(m.group(i)) for i in range(1, 5)]
        f.pop("safe_dist", None)
        rec = {"time": ts, **f, "safe_dist": safe}
        sig = _signature((f, tuple(safe)))
        if sig == self._last_obs_sig:
            return
        self._last_obs_sig = sig
        self.obs_outputs.append(rec)

    # ── 料箱：任务 / CTU ──
    def _handle_plat_move_req(self, ts, body):
        self.features["ctu"] += 1
        m = re.search(r"plat_move_req_v2\s+recie?ved,?\s*(.*)$", body)
        if not m:
            return
        self.ctu_move_req_total += 1
        if len(self.ctu_move_reqs) < MAX_CTU_EVENTS:
            f = _parse_kv(m.group(1))
            self.ctu_move_reqs.append({"time": ts, **f})

    def _handle_ctu_act_send(self, ts, body):
        self.features["ctu"] += 1
        fields = {}
        if re.search(r"act\s*\[\s*\d+\s*\]", body):
            for m in re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)\[([^\]]*)\]", body):
                key, val = m.group(1), m.group(2)
                if key in ("line",):
                    continue
                fields[key] = _to_num(val) if re.fullmatch(r"-?(?:0x[0-9a-fA-F]+|\d+)", val) else val
            fields.update({k: v for k, v in _parse_kv(body).items() if k not in fields})
        else:
            if "[ctu_act_send]" in body:
                text = body.split("[ctu_act_send]", 1)[1]
            else:
                text = body.split("ctu_act_send", 1)[1]
            fields = _parse_kv(text)
            m = re.search(r"(?<![A-Za-z0-9_])act\s+(\d+)", text)
            if m and "act" not in fields:
                fields["act"] = int(m.group(1))
            m = re.search(r"(?<![A-Za-z0-9_])seq\s+(\d+)", text)
            if m and "seq" not in fields:
                fields["seq"] = int(m.group(1))
        if not fields:
            fields = _parse_kv(body)
        self.ctu_act_send_total += 1
        if len(self.ctu_act_sends) < MAX_CTU_EVENTS:
            self.ctu_act_sends.append({"time": ts, **fields})

    def _handle_sm_state(self, ts, body):
        self.features["ctu"] += 1
        f = _parse_kv(body)
        sig = _signature(f)
        if sig == self._last_sm_sig:
            return
        self._last_sm_sig = sig
        self.ctu_sm_state_total += 1
        if len(self.ctu_sm_states) < MAX_CTU_EVENTS:
            self.ctu_sm_states.append({"time": ts, **f})

    def _handle_ctu_decomp(self, ts, body):
        self.features["ctu"] += 1
        self.ctu_decomp_total += 1
        f = _parse_kv(body)
        if len(self.ctu_decomps) < MAX_CTU_ACTIONS:
            self.ctu_decomps.append({"time": ts, **f})

    def _handle_ctu_action(self, ts, body):
        self.features["ctu"] += 1
        self.ctu_action_total += 1
        f = _parse_kv(body)
        if len(self.ctu_actions) < MAX_CTU_ACTIONS:
            self.ctu_actions.append({"time": ts, **f})

    def _handle_ctu_exit(self, ts, body):
        self.features["ctu"] += 1
        m = re.search(r"ctu_run_exit\s+(-?\d+)", body)
        if not m:
            return
        code = int(m.group(1))
        self.ctu_exit_total += 1
        if len(self.ctu_exits) < MAX_CTU_EVENTS:
            self.ctu_exits.append({
                "time": ts,
                "code": code,
                "label": CTU_RUN_EXIT.get(code),
                "ok": code == 0,
            })

    def _handle_ctu_check(self, ts, body):
        self.features["ctu"] += 1
        m = re.search(r"(ctu_sm_check_[A-Za-z0-9_]+)", body)
        if not m:
            return
        name = m.group(1)
        f = _parse_kv(body)
        act_cmd = f.get("act_cmd")
        key = (name, act_cmd)
        entry = self.checks.get(key)
        if entry is None:
            entry = {
                "name": name,
                "label": _CHECK_LABELS.get(name, name),
                "act_cmd": act_cmd,
                "count": 0,
                "first_time": ts,
                "last_time": ts,
                "ret_counts": {},
                "latest": {},
            }
            self.checks[key] = entry
        entry["count"] += 1
        entry["last_time"] = ts
        entry["latest"] = f
        ret_key = str(f.get("ret"))
        entry["ret_counts"][ret_key] = entry["ret_counts"].get(ret_key, 0) + 1

    def _handle_actuator_cmd(self, ts, body):
        self.features["ctu"] += 1
        self.actuator_cmd_total += 1
        m = re.search(r"ctu_act\[([^\]]+)\]\[([^\]]+)\]", body)
        if m:
            name, idx = m.group(1), m.group(2)
        else:
            name, idx = body.strip(), ""
        key = (name, idx)
        entry = self.actuator_cmds.get(key)
        if entry is None:
            entry = {
                "name": name,
                "index": idx,
                "count": 0,
                "first_time": ts,
                "last_time": ts,
            }
            self.actuator_cmds[key] = entry
        entry["count"] += 1
        entry["last_time"] = ts
        if len(self.actuator_recent) < MAX_ACTUATOR_RECENT:
            self.actuator_recent.append({"time": ts, "name": name, "index": idx})

    def _append_param(self, kind, ts, f):
        sig = _signature(f)
        if self._last_param_sig.get(kind) == sig:
            return
        self._last_param_sig[kind] = sig
        self.ctu_params[kind].append({"time": ts, **f})

    def _handle_reco_dock(self, ts, body):
        self.features["ctu"] += 1
        if "code_info[" in body or "cam_info[" in body:
            for m in re.finditer(
                r"(code_info|cam_info)\[([^\]]+)\]:\s*(.*?)(?=,\s*(?:code_info|cam_info)\[|$)",
                body,
            ):
                kind, idx, content = m.groups()
                self.ctu_params["reco_dock_code"].append({
                    "time": ts,
                    "kind": kind,
                    "index": idx,
                    **_parse_kv(content),
                })
            return
        text = body.split("ctu_get_reco_dock_param", 1)[-1]
        self._append_param("reco_dock", ts, _parse_kv(text))

    def _handle_reco_result(self, ts, kind, body):
        self.features["ctu"] += 1
        if kind == "vmd_detect":
            text = body.split("ctu_run_vmd_detect", 1)[-1]
        elif kind == "shelf_calib":
            text = body.split("get_shelf_code_calib_axial_offset_output", 1)[-1]
        elif kind == "vmd_cam":
            text = body.split("ctu_vmd_cam_hal_output", 1)[-1]
        else:
            text = body.split("ctu_run_reco", 1)[-1]
        f = _parse_kv(text)
        self.reco_output_total += 1
        if len(self.reco_outputs) < MAX_RECO_RECORDS:
            self.reco_outputs.append({"time": ts, "kind": kind, **f})
        else:
            self.reco_outputs_dropped = getattr(self, "reco_outputs_dropped", 0) + 1

    def _handle_plate_calc(self, ts, body):
        self.features["ctu"] += 1
        text = body.split("ctu_calc_plate_", 1)[-1]
        kind = "get" if text.startswith("get") else "put" if text.startswith("put") else "plate"
        self._append_param("plate_calc", ts, {"kind": kind, **_parse_kv(body)})

    def _handle_lift_calc(self, ts, body):
        self.features["ctu"] += 1
        self._append_param("lift_calc", ts, _parse_kv(body))

    def _handle_lift_zero(self, ts, body):
        self.features["ctu"] += 1
        f = _parse_kv(body)
        if not any(k in f for k in ("target_height", "tmp_target_height", "lifter_zero_height")):
            return
        if "target_height" in f and "tmp_target_height" in f and "target_pos_param" in f:
            try:
                f["zero_height"] = f["tmp_target_height"] - f["target_pos_param"]
            except TypeError:
                pass
        if f:
            self._append_param("lift_zero", ts, f)

    def _handle_misc_param(self, ts, body):
        self.features["ctu"] += 1
        for tag in (
            "ctu_get_impr_param",
            "ctu_get_high_dock_param",
            "ctu_calc_sm_mid_param",
            "ctu_get_ctu_ctnr_size_param",
        ):
            if tag in body:
                text = body.split(tag, 1)[-1]
                self._append_param("misc", ts, {"tag": tag, "raw": text[:600]})
                return

    def _handle_bin_cfg(self, ts, body):
        self.features["ctu"] += 1
        text = re.sub(
            r"bin l\s+(-?\d+),\s*w\s+(-?\d+),\s*h\s+(-?\d+)",
            r"bin_l \1 bin_w \2 bin_h \3",
            body,
        )
        text = re.sub(
            r"pos x\s+(-?\d+),\s*y\s+(-?\d+),\s*z\s+(-?\d+)",
            r"pos_x \1 pos_y \2 pos_z \3",
            text,
        )
        f = _parse_kv(text)
        m = re.search(r"name\s+([^\s,]+)", body)
        if m:
            f["name"] = m.group(1)
        sig = _signature(f)
        if sig == self._last_cfg_sig["bin"]:
            return
        self._last_cfg_sig["bin"] = sig
        if f.get("code_type") in BIN_CFG_CODE_TYPE:
            f["code_type_label"] = BIN_CFG_CODE_TYPE[f["code_type"]]
        if f.get("code_z_type") in BIN_CFG_CODE_Z_TYPE:
            f["code_z_type_label"] = BIN_CFG_CODE_Z_TYPE[f["code_z_type"]]
        self.bins.append({"time": ts, **f})

    def _handle_ctnr_cfg(self, ts, body):
        self.features["ctu"] += 1
        text = re.sub(
            r"(?<![A-Za-z0-9_])size l\s+(-?\d+),\s*w\s+(-?\d+),\s*h\s+(-?\d+)",
            r"size_l \1 size_w \2 size_h \3",
            body,
        )
        text = re.sub(
            r"bot_size l\s+(-?\d+),\s*w\s+(-?\d+)",
            r"bot_size_l \1 bot_size_w \2",
            text,
        )
        text = re.sub(
            r"code pos x\s+(-?\d+),\s*y\s+(-?\d+),\s*z\s+(-?\d+)",
            r"code_pos_x \1 code_pos_y \2 code_pos_z \3",
            text,
        )
        f = _parse_kv(text)
        m = re.search(r"name\s+([^\s,]+)", body)
        if m:
            f["name"] = m.group(1)
        sig = _signature(f)
        if sig == self._last_cfg_sig["ctnr"]:
            return
        self._last_cfg_sig["ctnr"] = sig
        if f.get("code_type") in BIN_CFG_CODE_TYPE:
            f["code_type_label"] = BIN_CFG_CODE_TYPE[f["code_type"]]
        self.ctnrs.append({"time": ts, **f})

    def _handle_cfg_match(self, ts, kind, body):
        self.features["ctu"] += 1
        m = re.search(
            r"search_" + kind + r"_type_code\s+(\S+)\s+" + kind
            + r"_type_code\s+(\d+)\s*,\s*match_idx\s+(\d+)",
            body,
        )
        rec = {"time": ts}
        if m:
            rec.update({
                "found": True,
                "type_code": int(m.group(2)),
                "match_idx": int(m.group(3)),
            })
        else:
            rec.update({"found": False, "raw": body[-300:]})
        target = self.bin_matches if kind == "bin" else self.ctnr_matches
        sig = _signature((rec.get("found"), rec.get("type_code"), rec.get("match_idx"), rec.get("raw")))
        last_sig = self._last_cfg_sig.get(kind + "_match")
        if sig == last_sig:
            return
        self._last_cfg_sig[kind + "_match"] = sig
        target.append(rec)

    def _handle_clamp(self, ts, body):
        self.features["ctu"] += 1
        f = _parse_kv(body)
        sig = _signature(f)
        if sig == self._last_clamp_sig:
            return
        self._last_clamp_sig = sig
        self.clamp_states.append({"time": ts, **f})

    def _handle_protrude(self, ts, body):
        self.features["ctu"] += 1
        m = re.search(
            r"ctu_rt_storage_protrude_check\s+(.*)$", body
        )
        text = (m.group(1).strip() if m else body)
        if text == self._last_protrude_sig:
            return
        self._last_protrude_sig = text
        self.protrude_checks.append({"time": ts, "detail": text})

    def _handle_storage_grid(self, ts, body):
        # VDA 的 storage_grid_exist 是多行日志，首行只有标题，实际内容在后续行
        if not re.search(r"storage_grid_exist:\s*\S", body):
            return
        self.features["ctu"] += 1
        self.storage_grid_total += 1
        f = _parse_kv(body)
        m = re.search(r"act material_id\s+([^,\s]+)", body)
        if m:
            f["act_material_id"] = m.group(1)
        # 日志中 material_exist_mask 可能出现两次（[7] 与 [8] 之间会插一条 0x0），取最前面的真实掩码
        mask_match = re.search(
            r"material_exist_mask\s+(0[xX][0-9a-fA-F]+|\d+)", body
        )
        if mask_match:
            try:
                f["material_exist_mask"] = _to_num(mask_match.group(1))
            except ValueError:
                f["material_exist_mask"] = mask_match.group(1)
        material_spans = list(re.finditer(r"material_info\[(\d+)\]", body))
        materials = []
        for i, mm in enumerate(material_spans):
            idx = int(mm.group(1))
            start = mm.end()
            stop = (
                material_spans[i + 1].start()
                if i + 1 < len(material_spans)
                else len(body)
            )
            chunk = body[start:stop]
            chunk = re.split(
                r",|material_exist_mask|detect_material", chunk, maxsplit=1
            )[0].strip()
            # 料箱编号不应包含空白；残留的字段文本视为空
            if not chunk or any(ch.isspace() for ch in chunk):
                chunk = ""
            materials.append({"index": idx, "value": chunk})
        if materials:
            f["material_info"] = materials
            layers = [f"层{it['index']} {it['value']}" for it in materials if it["value"]]
            f["material_info_text"] = " / ".join(layers) if layers else "无料箱"
        occ = {
            "storage_grid_exist": f.get("storage_grid_exist"),
            "act_exist": f.get("act_exist"),
            "act_material_id": f.get("act_material_id"),
            "material_exist_mask": f.get("material_exist_mask"),
            "material_info": materials,
            "material_info_text": f.get("material_info_text", "无料箱"),
            "material_detect_enable": f.get("material_detect_enable"),
            "cache_dock_enable": f.get("cache_dock_enable"),
        }
        occ_sig = _signature({
            k: occ[k]
            for k in (
                "storage_grid_exist",
                "act_exist",
                "act_material_id",
                "material_exist_mask",
                "material_info",
            )
        })
        if occ_sig != self._last_grid_occ_sig:
            self._last_grid_occ_sig = occ_sig
            if len(self.storage_grid_events) < MAX_CTU_EVENTS:
                self.storage_grid_events.append({"time": ts, **occ})
        sig = _signature(f)
        if sig == self._last_grid_sig:
            return
        self._last_grid_sig = sig
        if len(self.storage_grids) < MAX_CTU_EVENTS:
            self.storage_grids.append({"time": ts, **f})

    def _handle_storage_check(self, ts, body):
        self.features["ctu"] += 1
        if "storage_material_floor" not in body:
            f = _parse_kv(body)
            if self.storage_checks:
                last = self.storage_checks[-1]
                if last.get("floor") == f.get("floor") and last.get("ret") == f.get("ret"):
                    last["expand_stat"] = f.get("expand_stat")
                    last["param"] = f.get("param")
            return
        self.storage_check_total += 1
        f = _parse_kv(body)
        floor = f.get("storage_material_floor")
        rec = {
            "time": ts,
            "floor": floor,
            "target_state": f.get("target_state"),
            "cur_state": f.get("cur_state"),
            "ret": f.get("ret"),
            "wait_cnt": f.get("wait_cnt"),
        }
        sig = (floor, rec["target_state"], rec["cur_state"], rec["ret"])
        if sig == self._last_storage_chk_sig:
            return
        self._last_storage_chk_sig = sig
        if len(self.storage_checks) < MAX_CTU_EVENTS:
            self.storage_checks.append(rec)

    def _handle_storage_floor_event(self, ts, body):
        self.features["ctu"] += 1
        m = re.search(
            r"storage_floor\s+(\d+)\s+status\s+(-?\d+),\s*old_status\s+(-?\d+)", body
        )
        if not m:
            return
        self.storage_floor_event_total += 1
        if len(self.storage_floor_events) < MAX_CTU_EVENTS:
            self.storage_floor_events.append({
                "time": ts,
                "floor": int(m.group(1)),
                "new_status": int(m.group(2)),
                "old_status": int(m.group(3)),
            })

    # ── 结果整理 ──
    def build_result(self, files: list[str]) -> dict:
        self._close_status_segment()

        dispatches = []
        for d in self.dispatches:
            dispatches.append({
                **d,
                "move_type_label": _label(MOVE_TYPE, d.get("move_type")),
                "task_type_label": _label(TASK_TYPE, d.get("task_type")),
                "duration": _duration(d.get("time"), d.get("end_time")),
            })

        executions = []
        for e in self.executions:
            item = dict(e)
            item["move_type_label"] = _label(MOVE_TYPE, e.get("move_type"))
            item["task_type_label"] = _label(TASK_TYPE, e.get("task_type"))
            item["mission_type_label"] = _label(MISSION_TYPE, e.get("mission_type"))
            item["task_src_label"] = _label(TASK_SRC, e.get("task_src"))
            cur = e.get("cur") or {}
            target = e.get("target") or {}
            final_target = e.get("final_target") or {}
            item["cur_text"] = f"{cur.get('x')}, {cur.get('y')}, {cur.get('dir')}"
            item["target_text"] = f"{target.get('x')}, {target.get('y')}, {target.get('dir')}"
            item["final_target_text"] = (
                f"{final_target.get('x')}, {final_target.get('y')}, {final_target.get('dir')}"
            )
            rack = e.get("rack_info")
            if rack:
                rack = dict(rack)
                rack["rack_act_label"] = _label(RACK_ACT, rack.get("rack_act"))
                rack["rack_type_label"] = _label(RACK_TYPE, rack.get("rack_type"))
                rack["adjust_type_label"] = _label(ADJUST_TYPE, rack.get("adjust_type"))
                item["rack_info"] = rack
                item["rack_text"] = (
                    f"id={rack.get('rack_id')} act={rack.get('rack_act')}({rack.get('rack_act_label') or '-'}) "
                    f"type={rack.get('rack_type')}({rack.get('rack_type_label') or '-'}) "
                    f"adjust={rack.get('adjust_type')}"
                )
            else:
                item["rack_text"] = ""
            executions.append(item)

        alarms = []
        for a in self.alarms:
            item = dict(a)
            if a.get("active"):
                item["status_text"] = "活动"
            elif a.get("unmatched_end"):
                item["status_text"] = "未匹配开始"
            else:
                item["status_text"] = "已结束"
            alarms.append(item)
        trig_events = list(self.trig_events)

        status_segments = list(self.status_segments)
        status_distribution = [
            {
                "status_text": status_text,
                "status": None,
                "label": self.status_label_map.get(status_text),
                "count": count,
            }
            for status_text, count in self.status_distribution.most_common()
        ]
        for item in status_distribution:
            try:
                item["status"] = _to_num(item["status_text"])
            except (ValueError, TypeError):
                pass
        latest = None
        if self.status_latest:
            latest = dict(self.status_latest)
            st = latest.get("status")
            latest["status_label"] = CTU_STATUS.get(st) or status_name(st, latest.get("status_text"))

        pio_groups = merge_pio_records(self.pio_records)

        move_reqs = []
        for r in self.ctu_move_reqs:
            item = dict(r)
            item["action_type_label"] = _label(ACTION_TYPE, r.get("action_type"))
            item["act_label"] = _label(ACT, r.get("act"))
            move_reqs.append(item)

        act_sends = []
        for a in self.ctu_act_sends:
            item = dict(a)
            item["act_label"] = _label(ACT, a.get("act"))
            if "bin_type" in a:
                item["bin_type"] = a["bin_type"]
            act_sends.append(item)

        sm_posts = []
        for p in self.ctu_sm_posts:
            item = dict(p)
            item["act_label"] = _label(ACT, p.get("act"))
            sm_posts.append(item)

        decomps = []
        for d in self.ctu_decomps:
            item = dict(d)
            item["act_label"] = _label(CTU_ACT, d.get("act"))
            item["cmd_label"] = _label(CTU_CMD, d.get("cmd"))
            decomps.append(item)

        actions = []
        for a in self.ctu_actions:
            item = dict(a)
            item["cmd_label"] = _label(CTU_CMD, a.get("cmd"))
            actions.append(item)

        sm_states = []
        for s in self.ctu_sm_states:
            item = dict(s)
            item["state_label"] = _label(CTU_SM_STATE, s.get("state"))
            item["convert_state_label"] = _label(CTU_SM_STATE, s.get("convert_state"))
            item["transition_text"] = (
                f"{item['state_label'] or s.get('state')}({s.get('state')}) → "
                f"{item['convert_state_label'] or s.get('convert_state')}({s.get('convert_state')})"
            )
            sm_states.append(item)

        storage_checks = []
        for c in self.storage_checks:
            item = dict(c)
            item["target_state_text"] = STORAGE_STATE_TEXT.get(c.get("target_state"))
            item["cur_state_text"] = STORAGE_STATE_TEXT.get(c.get("cur_state"))
            item["ret_text"] = STORAGE_CHECK_RET_TEXT.get(c.get("ret"))
            storage_checks.append(item)

        ctu_diagnosis = _build_ctu_diagnosis(
            self.ctu_exits,
            storage_checks,
            self.storage_floor_events,
            self.storage_grid_events,
            sm_states,
            move_reqs,
        )

        checks = sorted(
            self.checks.values(),
            key=lambda x: (x["first_time"] or "", x["name"]),
        )
        for c in checks:
            latest_f = c.get("latest", {})
            c["ret"] = latest_f.get("ret")
        actuator_cmds = sorted(
            self.actuator_cmds.values(),
            key=lambda x: (x["first_time"] or "", x["name"]),
        )

        reco_outputs = list(self.reco_outputs)
        for r in reco_outputs:
            if r.get("kind") == "vmd_detect":
                r["reco_success"] = r.get("reco_suc_flag")
            elif r.get("kind") == "reco":
                r["reco_success"] = r.get("reco_flag")

        boot_log = {
            "reco_dock": self.ctu_params["reco_dock"],
            "reco_dock_code": self.ctu_params["reco_dock_code"],
            "plate_calc": self.ctu_params["plate_calc"],
            "lift_calc": self.ctu_params["lift_calc"],
            "lift_zero": self.ctu_params["lift_zero"],
            "misc": self.ctu_params["misc"],
        }
        for item in boot_log["reco_dock"]:
            if "reco_dock_sch" in item:
                item["reco_dock_sch_label"] = _label(DOCK_SCH, item["reco_dock_sch"])
        for item in boot_log["reco_dock_code"]:
            if "code_main_type" in item:
                item["code_main_type_label"] = _label(CODE_MAIN_TYPE, item["code_main_type"])
            if "code_sub_type" in item:
                item["code_sub_type_label"] = _label(CODE_SUB_TYPE, item["code_sub_type"])

        latent = self.features["latent"]
        ctu = self.features["ctu"]
        if ctu and not latent:
            robot_model = "料箱机器人 (CTU)"
        elif latent and not ctu:
            robot_model = "潜伏机器人"
        elif latent and ctu:
            robot_model = "潜伏 / 料箱混合"
        else:
            robot_model = "未知"

        ctu_has_data = any(
            [
                move_reqs,
                act_sends,
                sm_posts,
                decomps,
                actions,
                sm_states,
                self.ctu_exits,
                actuator_cmds,
                checks,
                boot_log["reco_dock"],
                boot_log["reco_dock_code"],
                boot_log["plate_calc"],
                boot_log["lift_calc"],
                boot_log["lift_zero"],
                reco_outputs,
                self.bins,
                self.ctnrs,
                self.bin_matches,
                self.ctnr_matches,
                self.clamp_states,
                self.protrude_checks,
                self.storage_grids,
                self.storage_grid_events,
                self.storage_checks,
                self.storage_floor_events,
            ]
        )

        raw_schemes = {
            "precs_params": self.precs_params,
            "laser_plans": self.laser_plans,
            "obs_outputs": self.obs_outputs,
        }
        schemes_denoised = {
            "precs_params": _denoise_rows(self.precs_params, mode="group"),
            "laser_plans": _denoise_rows(self.laser_plans, mode="group"),
            "obs_outputs": _denoise_rows(self.obs_outputs, mode="group"),
        }

        active_alarms = sum(1 for a in alarms if a.get("active"))
        result = {
            "summary": {
                "files": [os.path.basename(f) for f in files],
                "carid": self.carid,
                "robot_model": robot_model,
                "features": dict(self.features),
                "robot_ids": sorted(self.robot_ids),
                "start_time": self.start_time,
                "end_time": self.end_time,
                "duration": _duration(self.start_time, self.end_time),
                "total_lines": self.total_lines,
                "counts": {
                    "dispatch_lines": self.dispatch_total,
                    "dispatch_groups": len(dispatches),
                    "executions": len(executions),
                    "ctu_move_reqs": self.ctu_move_req_total,
                    "ctu_act_sends": self.ctu_act_send_total,
                    "ctu_actions": self.ctu_action_total,
                    "ctu_exits": self.ctu_exit_total,
                    "ctu_exit_errors": sum(1 for x in self.ctu_exits if not x.get("ok")),
                    "alarm_events": self.alarm_events,
                    "alarms": len(alarms),
                    "alarms_active": active_alarms,
                    "trig_events": len(trig_events),
                    "status_lines": self.status_lines,
                    "status_segments": len(status_segments),
                    "pio_lines": self.pio_lines,
                    "pio_groups": len(pio_groups),
                },
                "pio_info_map": PIO_INFO_MAP,
            },
            "tasks": {
                "dispatches": dispatches,
                "executions": executions,
                "rack_infos": [
                    {
                        **r,
                        "rack_act_label": _label(RACK_ACT, r.get("rack_act")),
                        "rack_type_label": _label(RACK_TYPE, r.get("rack_type")),
                        "adjust_type_label": _label(ADJUST_TYPE, r.get("adjust_type")),
                    }
                    for r in self.rack_infos
                ],
            },
            "alarms": alarms,
            "trig_events": _denoise_rows(trig_events, mode="group"),
            "status": {
                "latest": latest,
                "segments": status_segments,
                "distribution": status_distribution,
            },
            "schemes": schemes_denoised,
            "pio": {
                "groups": pio_groups,
                "info_map": PIO_INFO_MAP,
            },
            "ctu": {
                "has_data": ctu_has_data,
                "move_reqs": _denoise_rows(move_reqs, mode="consecutive"),
                "move_req_total": self.ctu_move_req_total,
                "act_sends": _denoise_rows(act_sends, mode="group", ignore=("seq",)),
                "act_send_total": self.ctu_act_send_total,
                "sm_posts": _denoise_rows(sm_posts, mode="group", ignore=("task_seq",)),
                "sm_post_total": self.ctu_sm_post_total,
                "decomps": _denoise_rows(decomps, mode="group"),
                "decomp_total": self.ctu_decomp_total,
                "actions": _denoise_rows(actions, mode="group"),
                "action_total": self.ctu_action_total,
                "sm_states": _denoise_rows(sm_states, mode="group"),
                "sm_state_total": self.ctu_sm_state_total,
                "exits": _denoise_rows(self.ctu_exits, mode="consecutive"),
                "exit_total": self.ctu_exit_total,
                "actuator_cmds": actuator_cmds,
                "actuator_cmd_total": self.actuator_cmd_total,
                "actuator_recent": _denoise_rows(self.actuator_recent, mode="group"),
                "checks": checks,
                "params": {
                    "reco_dock": _denoise_rows(boot_log["reco_dock"], mode="group"),
                    "reco_dock_code": _denoise_rows(boot_log["reco_dock_code"], mode="group"),
                    "plate_calc": _denoise_rows(boot_log["plate_calc"], mode="group"),
                    "lift_calc": _denoise_rows(boot_log["lift_calc"], mode="group"),
                    "lift_zero": _denoise_rows(boot_log["lift_zero"], mode="group"),
                    "misc": _denoise_rows(boot_log["misc"], mode="group"),
                },
                "reco_outputs": _denoise_rows(reco_outputs, mode="group"),
                "reco_output_total": self.reco_output_total,
                "configs": {
                    "bins": _denoise_rows(self.bins, mode="group"),
                    "ctnrs": _denoise_rows(self.ctnrs, mode="group"),
                    "bin_matches": _denoise_rows(self.bin_matches, mode="group"),
                    "ctnr_matches": _denoise_rows(self.ctnr_matches, mode="group"),
                },
                "materials": {
                    "clamp_states": _denoise_rows(self.clamp_states, mode="group", ignore=("wait_cnt",)),
                    "protrude_checks": self.protrude_checks,
                    "storage_grids": _denoise_rows(
                        self.storage_grids, mode="group",
                        ignore=("lift", "sway", "rot", "act_weight"),
                    ),
                    "storage_grid_total": self.storage_grid_total,
                    "storage_grid_events": self.storage_grid_events,
                    "storage_checks": _denoise_rows(storage_checks, mode="group", ignore=("wait_cnt",)),
                    "storage_check_total": self.storage_check_total,
                    "storage_floor_events": self.storage_floor_events,
                    "storage_floor_event_total": self.storage_floor_event_total,
                },
                "diagnosis": ctu_diagnosis,
            },
        }
        timeline = _build_timeline(result)
        result["timeline"] = timeline
        result["summary"]["counts"]["timeline_events"] = len(timeline)
        result["diagnosis"] = _build_diagnosis(
            alarms,
            status_segments,
            result["tasks"],
            raw_schemes,
            pio_groups,
            ctu_diagnosis,
        )
        result["summary"]["counts"]["diagnosis_issues"] = result["diagnosis"]["counts"]["total"]
        category_counts = Counter(e["category"] for e in timeline)
        result["summary"]["timeline_categories"] = [
            {
                "key": key,
                "label": TIMELINE_CATEGORY_LABELS.get(key, key),
                "count": count,
            }
            for key, count in category_counts.most_common()
        ]
        return result


STORAGE_STATE_TEXT = {0: "无料箱", 1: "有料箱"}
STORAGE_CHECK_RET_TEXT = {0: "等待中", 1: "通过", 2: "超时失败"}


def _parse_ts(text):
    return _parse_dt(text)


def _last_before(items, ts):
    target = _parse_ts(ts)
    if target is None:
        return None
    found = None
    found_dt = None
    for item in items:
        dt = _parse_ts(item.get("time"))
        if dt is None or dt > target:
            continue
        if found_dt is None or dt >= found_dt:
            found_dt = dt
            found = item
    return found


def _events_within(items, ts, seconds, floor=None):
    target = _parse_ts(ts)
    if target is None:
        return []
    out = []
    for item in items:
        dt = _parse_ts(item.get("time"))
        if dt is None:
            continue
        delta = (target - dt).total_seconds()
        if 0 <= delta <= seconds and (floor is None or item.get("floor") == floor):
            out.append(item)
    return out


def _ctu_failure_detail(check, floor_events):
    parts = []
    if check:
        floor = check.get("floor")
        target = check.get("target_state_text")
        cur = check.get("cur_state_text")
        if check.get("ret") == 2:
            parts.append(
                f"储位层 {floor} 状态校验超时：期望{target}，实际{cur}"
                f"（等待 {check.get('wait_cnt')} 次后判定失败）"
            )
        else:
            parts.append(
                f"储位层 {floor} 状态校验：期望{target}，实际{cur}"
                f"（{check.get('ret_text') or check.get('ret')}）"
            )
    if floor_events:
        seq = [floor_events[0].get("old_status")] + [e.get("new_status") for e in floor_events]
        chain = "→".join(
            ("有" if v == 1 else "无") if v in (0, 1) else str(v) for v in seq
        )
        if len(floor_events) > 1:
            parts.append(f"储位存在状态跳变 {len(floor_events)} 次：{chain}")
        else:
            parts.append(
                f"储位存在状态变化（层 {floor_events[0].get('floor')}）：{chain}"
            )
    return "；".join(parts)


def _build_ctu_diagnosis(
    exits, storage_checks, storage_floor_events, storage_grid_events, sm_states, move_reqs
):
    exit_counter = Counter()
    exit_labels = {}
    for x in exits:
        code = x.get("code")
        exit_counter[code] += 1
        exit_labels.setdefault(code, x.get("label"))
    exit_codes = [
        {"code": code, "label": exit_labels.get(code), "count": count, "ok": code == 0}
        for code, count in exit_counter.items()
    ]
    exit_codes.sort(key=lambda c: (c["ok"], -c["count"]))
    ok_count = exit_counter.get(0, 0)
    fail_count = sum(count for code, count in exit_counter.items() if code != 0)

    failures = []
    for x in exits:
        if x.get("ok"):
            continue
        t = x.get("time")
        chk = _last_before(storage_checks, t)
        floor = chk.get("floor") if chk else None
        floors = _events_within(storage_floor_events, t, 5, floor=floor)
        grid = _last_before(storage_grid_events, t)
        state = _last_before(sm_states, t)
        req = _last_before(move_reqs, t)
        failures.append({
            "time": t,
            "code": x.get("code"),
            "label": x.get("label"),
            "detail": _ctu_failure_detail(chk, floors),
            "storage_check": chk,
            "floor_events": floors,
            "grid": grid,
            "state": (
                {
                    "time": state.get("time"),
                    "state": state.get("state"),
                    "state_label": state.get("state_label"),
                }
                if state
                else None
            ),
            "move_req": (
                {
                    "time": req.get("time"),
                    "tid": req.get("tid"),
                    "stid": req.get("stid"),
                    "action_type": req.get("action_type"),
                    "action_type_label": req.get("action_type_label"),
                    "final_mission": req.get("final_mission"),
                }
                if req
                else None
            ),
        })
    return {
        "exit_ok": ok_count,
        "exit_fail": fail_count,
        "exit_codes": exit_codes,
        "failures": failures,
    }


def _fmt_duration(seconds):
    if seconds is None:
        return "-"
    try:
        sec = float(seconds)
    except (TypeError, ValueError):
        return "-"
    if sec < 60:
        return f"{sec:.0f}s"
    if sec < 3600:
        return f"{int(sec // 60)}m{int(sec % 60)}s"
    return f"{int(sec // 3600)}h{int((sec % 3600) // 60)}m"


_SERIOUS_STATUS_RE = re.compile(r"遇障|故障|错误|失败|失联|堵转")


def _build_alarm_diagnosis(alarms):
    groups_map = {}
    for a in alarms:
        key = (a.get("m_type"), a.get("s_type"))
        g = groups_map.get(key)
        if g is None:
            g = {
                "m_type": a.get("m_type"),
                "s_type": a.get("s_type"),
                "main_type_name": a.get("main_type_name"),
                "sub_type_name": a.get("sub_type_name"),
                "alarm_category_label": a.get("alarm_category_label"),
                "grade": a.get("grade") if a.get("grade") is not None else a.get("catalog_grade"),
                "description": a.get("catalog_description"),
                "solution": a.get("catalog_solution"),
                "hardware_fault": bool(a.get("hardware_fault")),
                "count": 0,
                "active_count": 0,
                "unmatched_count": 0,
                "total_duration": 0.0,
                "max_duration": 0.0,
                "first_time": None,
                "last_time": None,
                "active_since": None,
                "unmatched_last": None,
            }
            groups_map[key] = g
        g["count"] += 1
        if a.get("active"):
            g["active_count"] += 1
            start = a.get("start_time") or a.get("time")
            if start and (g["active_since"] is None or start < g["active_since"]):
                g["active_since"] = start
        if a.get("unmatched_end"):
            g["unmatched_count"] += 1
        dur = a.get("duration")
        if isinstance(dur, (int, float)):
            g["total_duration"] += dur
            g["max_duration"] = max(g["max_duration"], dur)
        t = a.get("time")
        if t:
            if not g["first_time"] or t < g["first_time"]:
                g["first_time"] = t
            if not g["last_time"] or t > g["last_time"]:
                g["last_time"] = t
            if a.get("unmatched_end") and (
                not g["unmatched_last"] or t > g["unmatched_last"]
            ):
                g["unmatched_last"] = t
    groups = sorted(
        groups_map.values(),
        key=lambda g: (-g["active_count"], -g["count"], g["first_time"] or ""),
    )
    issues = []
    for g in groups:
        name = g["sub_type_name"] or f'{g["main_type_name"] or "告警"}({g["m_type"]}/{g["s_type"]})'
        desc = g.get("description") or ""
        sol = g.get("solution") or ""
        cat = g.get("alarm_category_label")
        if g["active_count"]:
            detail = f'{g.get("active_since") or g["last_time"]} 开始，日志结束时仍未恢复'
            if desc:
                detail += f"；{desc}"
            issues.append({
                "key": "alarm_active",
                "level": "error",
                "title": f"活动告警（未恢复）：{name}",
                "detail": detail,
                "solution": sol,
                "time": g.get("active_since") or g["last_time"],
                "count": g["active_count"],
            })
        if g["unmatched_count"]:
            unmatched_last = g.get("unmatched_last") or g["last_time"]
            issues.append({
                "key": "alarm_unmatched_start",
                "level": "warning",
                "title": f"仅见结束、未见开始的告警：{name}",
                "detail": f"告警开始记录在日志窗口之外（结束于 {unmatched_last}）",
                "solution": sol,
                "time": unmatched_last,
                "count": g["unmatched_count"],
            })
        if g["active_count"]:
            continue
        if cat == "故障" or g["hardware_fault"]:
            detail = f'共 {g["count"]} 次，首次 {g["first_time"]}，末次 {g["last_time"]}'
            if desc:
                detail += f"；{desc}"
            issues.append({
                "key": "alarm_fault",
                "level": "error",
                "title": f'故障类告警：{name} × {g["count"]}',
                "detail": detail,
                "solution": sol,
                "time": g["last_time"],
                "count": g["count"],
            })
        elif cat != "日志" and g["count"] >= 3:
            detail = (
                f'共 {g["count"]} 次，累计持续 {_fmt_duration(g["total_duration"])}，'
                f'首次 {g["first_time"]}，末次 {g["last_time"]}'
            )
            if desc:
                detail += f"；{desc}"
            issues.append({
                "key": "alarm_frequent",
                "level": "warning",
                "title": f'高频告警：{name} × {g["count"]}',
                "detail": detail,
                "solution": sol,
                "time": g["last_time"],
                "count": g["count"],
            })
    return {"issues": issues, "groups": groups}


def _build_status_diagnosis(segments):
    abnormal_segments = []
    groups_map = {}
    for s in segments or []:
        meta = status_meta(s.get("status"), s.get("status_text"))
        if not meta.get("abnormal"):
            continue
        rec = dict(s)
        rec["status_type"] = meta.get("status_type")
        rec["abnormal"] = True
        abnormal_segments.append(rec)
        key = s.get("status_label") or s.get("status_text")
        g = groups_map.get(key)
        if g is None:
            g = {
                "status_text": s.get("status_text"),
                "label": key,
                "status_type": meta.get("status_type"),
                "count": 0,
                "total_duration": 0.0,
                "max_duration": 0.0,
                "first_time": None,
                "last_time": None,
                "tids": [],
            }
            groups_map[key] = g
        g["count"] += 1
        dur = s.get("duration")
        if isinstance(dur, (int, float)):
            g["total_duration"] += dur
            g["max_duration"] = max(g["max_duration"], dur)
        st = s.get("start_time")
        if st and (not g["first_time"] or st < g["first_time"]):
            g["first_time"] = st
        et = s.get("end_time") or st
        if et and (not g["last_time"] or et > g["last_time"]):
            g["last_time"] = et
        tid = s.get("tid")
        if tid and tid not in g["tids"]:
            g["tids"].append(tid)
    groups = sorted(
        groups_map.values(),
        key=lambda g: (-g["count"], g["first_time"] or ""),
    )
    issues = []
    for g in groups:
        label = g["label"] or g["status_text"]
        serious = bool(_SERIOUS_STATUS_RE.search(str(label)))
        detail = (
            f'{g["count"]} 段，累计 {_fmt_duration(g["total_duration"])}，'
            f'最长 {_fmt_duration(g["max_duration"])}，首次 {g["first_time"]}，末次 {g["last_time"]}'
        )
        if g["tids"]:
            detail += "；涉及任务 tid " + ", ".join(str(t) for t in g["tids"][:5])
        issues.append({
            "key": "status_abnormal",
            "level": "error" if serious else "warning",
            "title": f'异常状态：{label} × {g["count"]} 段',
            "detail": detail,
            "time": g["last_time"],
            "count": g["count"],
        })
    return {"issues": issues, "groups": groups, "abnormal_segments": abnormal_segments}


def _build_task_diagnosis(tasks, ctu_failures=None):
    executions = tasks.get("executions") or []
    issues = []
    stop_execs = [
        e for e in executions
        if "告警" in (e.get("task_src_label") or "") or e.get("task_src") == 2
    ]
    if stop_execs:
        first, last = stop_execs[0].get("time"), stop_execs[-1].get("time")
        issues.append({
            "key": "task_alarm_stop",
            "level": "warning",
            "title": f"告警触发的停车任务 × {len(stop_execs)}",
            "detail": f"{first} ~ {last} 期间执行 {len(stop_execs)} 次停车任务（任务来源：告警模块）",
            "time": first,
            "time_end": last,
            "count": len(stop_execs),
        })
    by_tid = {}
    for e in executions:
        tid = e.get("tid")
        if not tid:
            continue
        by_tid.setdefault(tid, []).append(e)
    for tid, rows in by_tid.items():
        span = _duration(rows[0].get("time"), rows[-1].get("time")) or 0.0
        if span < 300:
            continue
        types = sorted({r.get("task_type_label") or str(r.get("task_type")) for r in rows})
        issues.append({
            "key": "task_long_running",
            "level": "warning",
            "title": f"任务长耗时：tid {tid}（{_fmt_duration(span)}）",
            "detail": (
                f'{rows[0].get("time")} ~ {rows[-1].get("time")}，'
                f'期间上报执行状态 {len(rows)} 次，类型：{" / ".join(types)}'
            ),
            "time": rows[0].get("time"),
            "time_end": rows[-1].get("time"),
            "count": len(rows),
        })
    for f in ctu_failures or []:
        mr = f.get("move_req") or {}
        label = f.get("label") or f'退出码 {f.get("code")}'
        detail = f.get("detail") or ""
        if mr.get("tid") is not None:
            t = f'tid {mr.get("tid")}'
            if mr.get("action_type_label"):
                t += f'（{mr.get("action_type_label")}）'
            detail = f"{t} · {detail}" if detail else t
        issues.append({
            "key": "task_ctu_failure",
            "level": "error",
            "title": f"CTU 任务异常退出：{label}",
            "detail": detail,
            "time": f.get("time"),
            "count": 1,
        })
    return {
        "issues": issues,
        "executions": len(executions),
        "dispatches": len(tasks.get("dispatches") or []),
    }


def _build_scheme_diagnosis(schemes):
    obs = schemes.get("obs_outputs") or []
    laser = schemes.get("laser_plans") or []
    precs = schemes.get("precs_params") or []
    issues = []

    def _range(items):
        times = [x.get("time") for x in items if x.get("time")]
        if not times:
            return None, None
        return min(times), max(times)

    disabled = [o for o in obs if o.get("b_main_disable") in (1, True)]
    if disabled:
        first, last = _range(disabled)
        issues.append({
            "key": "scheme_main_disable",
            "level": "warning",
            "title": f"主避障被禁用 × {len(disabled)}",
            "detail": f"{first} ~ {last} 期间避障输出下发 b_main_disable=1",
            "time": first,
            "time_end": last,
            "count": len(disabled),
        })
    limited = [
        o for o in obs
        if isinstance(o.get("speed_limit"), (int, float)) and o.get("speed_limit") > 0
    ]
    if limited:
        first, last = _range(limited)
        vals = sorted({o.get("speed_limit") for o in limited})
        issues.append({
            "key": "scheme_speed_limit",
            "level": "warning",
            "title": f"避障限速生效 × {len(limited)}",
            "detail": (
                f"{first} ~ {last} 期间 speed_limit 非 0"
                f'（值：{", ".join(str(v) for v in vals[:6])}）'
            ),
            "time": first,
            "time_end": last,
            "count": len(limited),
        })
    neg = []
    for o in obs:
        sd = o.get("safe_dist") or []
        if any(isinstance(v, (int, float)) and v < 0 for v in sd):
            neg.append((o.get("time"), sd))
    if not obs:
        for lp in laser:
            sd = lp.get("safe_dist") or []
            if any(isinstance(v, (int, float)) and v < 0 for v in sd):
                neg.append((lp.get("time"), sd))
    if neg:
        first, last = _range([{"time": t} for t, _ in neg])
        sample = neg[0][1]
        issues.append({
            "key": "scheme_negative_safe_dist",
            "level": "warning",
            "title": f"避障安全距离含负值 × {len(neg)}",
            "detail": (
                f"{first} ~ {last} 期间 safe_dist 出现负值"
                f'（示例：{", ".join(str(v) for v in sample)}）'
            ),
            "time": first,
            "time_end": last,
            "count": len(neg),
        })
    return {
        "issues": issues,
        "precs_params": len(precs),
        "laser_plans": len(laser),
        "obs_outputs": len(obs),
    }


def _build_pio_diagnosis(pio_groups):
    issues = []
    mismatches = 0
    for g in pio_groups or []:
        r = g.get("pio_result")
        v = g.get("pio_value")
        if r is None or v is None or r == v:
            continue
        mismatches += 1
        if len(issues) >= 50:
            continue
        diff = int(r) ^ int(v)
        bits = []
        for i in range(8):
            if diff & (1 << i):
                name = PIO_INFO_MAP[i] if i < len(PIO_INFO_MAP) else f"bit{i}"
                bits.append(f"bit{i} {name}")
        issues.append({
            "key": "pio_mismatch",
            "level": "warning",
            "title": f"PIO 信号不一致：0x{int(r):02X} ≠ 0x{int(v):02X}",
            "detail": (
                f'{g.get("start_time")} ~ {g.get("end_time")}，合并 {g.get("count")} 行；'
                f'不一致位：{"、".join(bits)}'
            ),
            "time": g.get("start_time"),
            "time_end": g.get("end_time"),
            "count": g.get("count"),
        })
    return {"issues": issues, "mismatches": mismatches, "groups": len(pio_groups or [])}


DIAG_SECTION_LABELS = {
    "tasks": "任务",
    "alarms": "告警",
    "status": "状态",
    "schemes": "方案参数",
    "pio": "PIO",
    "ctu": "料箱 CTU",
}
DIAG_LEVEL_ORDER = {"error": 0, "warning": 1, "info": 2}


def _build_diagnosis(alarms, status_segments, tasks, schemes, pio_groups, ctu_diagnosis):
    ctu_failures = (ctu_diagnosis or {}).get("failures") or []
    sections = {
        "tasks": _build_task_diagnosis(tasks, ctu_failures),
        "alarms": _build_alarm_diagnosis(alarms),
        "status": _build_status_diagnosis(status_segments),
        "schemes": _build_scheme_diagnosis(schemes),
        "pio": _build_pio_diagnosis(pio_groups),
        "ctu": {
            "issues": [
                {
                    "key": "ctu_exit_failure",
                    "level": "error",
                    "title": f'CTU 异常退出：{f.get("label") or f.get("code")}（退出码 {f.get("code")}）',
                    "detail": f.get("detail") or "",
                    "time": f.get("time"),
                    "count": 1,
                }
                for f in ctu_failures
            ],
            "exit_ok": (ctu_diagnosis or {}).get("exit_ok", 0),
            "exit_fail": (ctu_diagnosis or {}).get("exit_fail", 0),
        },
    }
    overview = []
    for key in ("tasks", "alarms", "status", "schemes", "pio"):
        for issue in sections[key]["issues"]:
            overview.append({
                **issue,
                "section": key,
                "section_label": DIAG_SECTION_LABELS.get(key, key),
            })
    overview.sort(
        key=lambda it: (
            DIAG_LEVEL_ORDER.get(it.get("level"), 9),
            it.get("time") or "",
        )
    )
    level_counts = Counter(it.get("level") or "info" for it in overview)
    return {
        "overview": overview,
        "sections": sections,
        "counts": {
            "total": len(overview),
            "error": level_counts.get("error", 0),
            "warning": level_counts.get("warning", 0),
            "info": level_counts.get("info", 0),
        },
    }


TIMELINE_CATEGORY_LABELS = {
    "task": "任务",
    "alarm": "告警",
    "status": "状态",
    "pio": "PIO",
    "scheme": "方案",
    "ctu": "CTU",
    "reco": "识别",
    "material": "物料",
}


_DENOISE_TIME_KEYS = ("time", "first_time", "last_time", "end_time", "start_time")


def _denoise_rows(rows, mode="consecutive", ignore=()):
    """Collapse repeated log rows into state-change rows with occurrences and time range.

    mode="consecutive": merge only adjacent identical rows (keeps transition order).
    mode="group": merge identical rows across the whole list (removes repeated cycles).
    """
    if not rows:
        return []
    skip = set(_DENOISE_TIME_KEYS) | set(ignore or ())

    def signature(row):
        payload = {k: v for k, v in row.items() if k not in skip}
        return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)

    def merge(target, row):
        target["occurrences"] = target.get("occurrences", 1) + 1
        t = row.get("time")
        if t:
            target["last_time"] = t

    out = []
    if mode == "group":
        grouped = {}
        for row in rows:
            if not isinstance(row, dict) or "occurrences" in row:
                out.append(row)
                continue
            sig = signature(row)
            if sig in grouped:
                merge(grouped[sig], row)
                continue
            item = dict(row)
            item["occurrences"] = 1
            item["last_time"] = row.get("time")
            grouped[sig] = item
            out.append(item)
        out.sort(key=lambda r: str(r.get("time") or "") if isinstance(r, dict) else "")
        return out

    last_sig = None
    for row in rows:
        if not isinstance(row, dict) or "occurrences" in row:
            out.append(row)
            last_sig = None
            continue
        sig = signature(row)
        if out and sig == last_sig:
            merge(out[-1], row)
            continue
        item = dict(row)
        item["occurrences"] = 1
        item["last_time"] = row.get("time")
        out.append(item)
        last_sig = sig
    return out


def _tl_repeat_suffix(row):
    occ = row.get("occurrences")
    return f" · 重复 {occ} 次" if isinstance(occ, int) and occ > 1 else ""


def _tl_repeat_fields(row):
    occ = row.get("occurrences")
    if not isinstance(occ, int) or occ <= 1:
        return []
    fields = [("重复次数", occ)]
    if row.get("last_time"):
        fields.append(("末次时间", row.get("last_time")))
    return fields


def _tl_value(value):
    if value is None or value == "":
        return None
    if isinstance(value, (list, tuple)):
        return " / ".join(str(v) for v in value)
    if isinstance(value, bool):
        return "是" if value else "否"
    return value


def _tl_fields(*pairs):
    fields = []
    for label, value in pairs:
        value = _tl_value(value)
        if value is not None:
            fields.append({"label": label, "value": value})
    return fields


def _tl_point(point):
    if not point:
        return None
    return f"{point.get('x')}, {point.get('y')}, {point.get('dir')}"


def _tl_hex(value):
    if value is None:
        return "-"
    try:
        return f"0x{int(value):X}"
    except (TypeError, ValueError):
        return str(value)


def _build_timeline(report: dict) -> list[dict]:
    events: list[dict] = []

    def add(
        time,
        category,
        title,
        summary,
        fields=None,
        level="info",
        end_time=None,
        duration=None,
    ):
        if not time:
            return
        events.append({
            "time": time,
            "end_time": end_time,
            "duration": duration,
            "category": category,
            "category_label": TIMELINE_CATEGORY_LABELS.get(category, category),
            "level": level,
            "title": title,
            "summary": summary,
            "fields": fields or [],
        })

    tasks = report.get("tasks", {})
    for d in tasks.get("dispatches", []):
        task_label = d.get("task_type_label") or f"类型 {d.get('task_type')}"
        move_label = d.get("move_type_label") or f"动作 {d.get('move_type')}"
        add(
            d.get("time"),
            "task",
            "任务下发",
            f"task_id {d.get('task_id')} / sub_task_id {d.get('sub_task_id')} · "
            f"{task_label} · 目标 ({d.get('t_x')}, {d.get('t_y')}, {d.get('t_dir')}) · "
            f"最大速度 {d.get('max_vel')}",
            _tl_fields(
                ("task_id", d.get("task_id")),
                ("sub_task_id", d.get("sub_task_id")),
                ("任务类型", f"{d.get('task_type')} {task_label}"),
                ("动作类型", f"{d.get('move_type')} {move_label}"),
                ("目标点 (x, y, dir)", f"{d.get('t_x')}, {d.get('t_y')}, {d.get('t_dir')}"),
                ("最大速度", d.get("max_vel")),
                ("下发次数", d.get("count")),
                ("时间段", f"{d.get('time')} ~ {d.get('end_time')}" if d.get("end_time") else None),
                ("持续时长(s)", d.get("duration")),
            ),
            end_time=d.get("end_time"),
            duration=d.get("duration"),
        )

    for e in tasks.get("executions", []):
        task_label = e.get("task_type_label") or f"类型 {e.get('task_type')}"
        move_label = e.get("move_type_label") or f"动作 {e.get('move_type')}"
        target = e.get("target") or {}
        add(
            e.get("time"),
            "task",
            "任务执行",
            f"tid {e.get('tid')} stid {e.get('stid')} · {task_label} · "
            f"目标 ({target.get('x')}, {target.get('y')}, {target.get('dir')}) · "
            f"最大速度 {e.get('max_vel')}",
            _tl_fields(
                ("tid", e.get("tid")),
                ("stid", e.get("stid")),
                ("任务类型", f"{e.get('task_type')} {task_label}"),
                ("动作类型", f"{e.get('move_type')} {move_label}"),
                ("当前位置 (x, y, dir)", _tl_point(e.get("cur"))),
                ("目标点 (x, y, dir)", _tl_point(e.get("target"))),
                ("最终目标 (x, y, dir)", _tl_point(e.get("final_target"))),
                ("最大速度", e.get("max_vel")),
                ("mission 类型", f"{e.get('mission_type')} {e.get('mission_type_label') or ''}".strip()),
                ("任务来源", f"{e.get('task_src')} {e.get('task_src_label') or ''}".strip()),
                ("货架信息", e.get("rack_text")),
            ),
        )

    for r in tasks.get("rack_infos", []):
        add(
            r.get("time"),
            "task",
            "货架信息",
            f"rack_id {r.get('rack_id')} · {r.get('rack_act_label') or r.get('rack_act')} · "
            f"{r.get('rack_type_label') or r.get('rack_type')}",
            _tl_fields(
                ("rack_id", r.get("rack_id")),
                ("rack_str", r.get("rack_str")),
                ("货架动作", r.get("rack_act_label") or r.get("rack_act")),
                ("货架类型", r.get("rack_type_label") or r.get("rack_type")),
                ("adjust_type", r.get("adjust_type_label") or r.get("adjust_type")),
                ("举货架精度", r.get("lift_precision")),
                ("放货架精度", r.get("put_precision")),
                ("货架长", r.get("rack_length")),
                ("货架宽", r.get("rack_width")),
                ("动态进货架", r.get("dyn_in")),
            ),
        )

    for a in report.get("alarms", []):
        grade = a.get("grade") if a.get("grade") is not None else a.get("catalog_grade")
        level = "error" if (grade or 0) >= 3 else "warning"
        m_type = a.get("m_type")
        s_type = a.get("s_type")
        main_label = a.get("main_type_name") or "-"
        sub_label = a.get("sub_type_name") or "-"
        desc = a.get("str") or a.get("catalog_description") or "无描述"
        catalog_fields = [
            ("主类型", f"{m_type} {main_label}"),
            ("子类型", f"{s_type} {sub_label}"),
            ("等级 grade", grade),
            ("告警分类", a.get("alarm_category_label")),
            ("描述", desc),
        ]
        catalog_desc = a.get("catalog_description")
        if catalog_desc and a.get("str") and catalog_desc != a.get("str"):
            catalog_fields.append(("手册描述", catalog_desc))
        if a.get("catalog_solution"):
            catalog_fields.append(("告警处理方法", a.get("catalog_solution")))
        if a.get("hardware_fault"):
            catalog_fields.append(("硬件故障", True))
        if a.get("start_time"):
            active = bool(a.get("active"))
            add(
                a.get("start_time"),
                "alarm",
                "告警开始（活动）" if active else "告警开始",
                f"主类型 {m_type}（{main_label}） / 子类型 {s_type}（{sub_label}） · "
                f"等级 {grade if grade is not None else '-'} · {desc}",
                _tl_fields(
                    *catalog_fields,
                    ("状态", "活动" if active else "已结束"),
                    ("开始时间", a.get("start_time")),
                    ("结束时间", a.get("end_time")),
                    ("持续时长(s)", a.get("duration")),
                ),
                level=level,
                end_time=a.get("end_time"),
                duration=a.get("duration"),
            )
        if a.get("end_time"):
            add(
                a.get("end_time"),
                "alarm",
                "告警结束（无开始记录）" if a.get("unmatched_end") else "告警结束",
                f"主类型 {m_type}（{main_label}） / 子类型 {s_type}（{sub_label}） 已结束"
                + (f" · 持续 {a.get('duration')}s" if a.get("duration") is not None else ""),
                _tl_fields(
                    *catalog_fields,
                    ("状态", "未匹配开始" if a.get("unmatched_end") else "已结束"),
                    ("持续时长(s)", a.get("duration")),
                ),
                level="warning" if a.get("unmatched_end") else "success",
            )

    for t in report.get("trig_events", []):
        m_type, s_type = t.get("m_type"), t.get("s_type")
        add(
            t.get("time"),
            "alarm",
            "告警触发事件",
            f"主类型 {m_type}（{t.get('main_type_name') or '-'}） "
            f"子类型 {s_type}（{t.get('sub_type_name') or '-'}） · "
            f"code {t.get('code')} · trig {t.get('trig')}" + _tl_repeat_suffix(t),
            _tl_fields(
                ("主类型", f"{m_type} {t.get('main_type_name') or ''}".strip()),
                ("子类型", f"{s_type} {t.get('sub_type_name') or ''}".strip()),
                ("code", t.get("code")),
                ("trig", t.get("trig")),
                *_tl_repeat_fields(t),
            ),
            level="warning" if t.get("trig") else "info",
        )

    for seg in report.get("status", {}).get("segments", []):
        label = seg.get("status_label")
        status_text = seg.get("status_text") or str(seg.get("status"))
        bad = bool(label and any(k in label for k in ("失败", "异常", "错误", "超限", "丢失")))
        add(
            seg.get("start_time"),
            "status",
            "状态切换",
            f"status {status_text}{f'（{label}）' if label else ''} · "
            f"tid {seg.get('tid')}/{seg.get('s_tid')} · "
            f"位置 ({seg.get('start_x')}, {seg.get('start_y')}, {seg.get('start_theta')}) · "
            f"最大速度 {seg.get('max_abs_vel')} · "
            f"电量 {seg.get('soc_start')}→{seg.get('soc_end')}% · 持续 {seg.get('duration')}s",
            _tl_fields(
                ("status", f"{status_text}{f'（{label}）' if label else ''}"),
                ("tid / s_tid", f"{seg.get('tid')} / {seg.get('s_tid')}"),
                ("地码", seg.get("code")),
                ("举升状态", seg.get("lifter_status")),
                ("起始位置", f"{seg.get('start_x')}, {seg.get('start_y')}, {seg.get('start_theta')}"),
                ("结束位置", f"{seg.get('end_x')}, {seg.get('end_y')}, {seg.get('end_theta')}"),
                ("电量变化", f"{seg.get('soc_start')}% → {seg.get('soc_end')}%"),
                ("最大速度绝对值", seg.get("max_abs_vel")),
                ("持续时长(s)", seg.get("duration")),
                ("上报行数", seg.get("count")),
            ),
            level="warning" if bad else "info",
            end_time=seg.get("end_time"),
            duration=seg.get("duration"),
        )

    for g in report.get("pio", {}).get("groups", []):
        result_val = int(g.get("pio_result") or 0)
        value_val = int(g.get("pio_value") or 0)
        mismatches = [
            PIO_INFO_MAP[pos]
            for pos in range(8)
            if ((result_val >> pos) & 1) != ((value_val >> pos) & 1)
        ]
        add(
            g.get("start_time"),
            "pio",
            "PIO 信号",
            f"result {_tl_hex(result_val)} / value {_tl_hex(value_val)} · "
            f"合并 {g.get('count')} 行 · "
            f"不一致位: {'、'.join(mismatches) if mismatches else '无'}",
            _tl_fields(
                ("PIO Result", _tl_hex(result_val)),
                ("PIO Value", _tl_hex(value_val)),
                ("Result 二进制", g.get("pio_result_bin")),
                ("Value 二进制", g.get("pio_value_bin")),
                ("不一致位", "、".join(mismatches) or "无"),
                ("时间段", f"{g.get('start_time')} ~ {g.get('end_time')}"),
                ("合并行数", g.get("count")),
            ),
            level="warning" if mismatches else "info",
            end_time=g.get("end_time"),
        )

    schemes = report.get("schemes", {})
    for p in schemes.get("precs_params", []):
        parts = []
        for key, label in (
            ("inway", "空车行进"),
            ("outway", "空车非行进"),
            ("dir", "空车角度"),
            ("rack_inway", "背货行进"),
            ("rack_outway", "背货非行进"),
            ("rack_dir", "背货角度"),
            ("put_inway", "放货行进"),
            ("put_outway", "放货非行进"),
            ("lift_inway", "举升行进"),
            ("lift_outway", "举升非行进"),
        ):
            if p.get(key) is not None:
                parts.append(f"{label} {p[key]}")
        add(
            p.get("time"),
            "scheme",
            "精度方案",
            (" · ".join(parts) if parts else "精度参数更新") + _tl_repeat_suffix(p),
            _tl_fields(
                *[(k, v) for k, v in p.items() if k not in ("time", "occurrences", "last_time")],
                *_tl_repeat_fields(p),
            ),
        )

    for p in schemes.get("laser_plans", []):
        add(
            p.get("time"),
            "scheme",
            "平台激光方案",
            f"threshold {p.get('threshold')} · safe_dist {_tl_value(p.get('safe_dist')) or '-'}"
            + (f" · side_dec_dist {p.get('side_dec_dist')}" if p.get("side_dec_dist") is not None else "")
            + _tl_repeat_suffix(p),
            _tl_fields(
                ("threshold", p.get("threshold")),
                ("safe_dist 前/后/左/右", p.get("safe_dist")),
                ("side_dec_dist", p.get("side_dec_dist")),
                *_tl_repeat_fields(p),
            ),
        )

    for p in schemes.get("obs_outputs", []):
        add(
            p.get("time"),
            "scheme",
            "机器人激光方案",
            f"work_mode {p.get('work_mode')} · speed_limit {p.get('speed_limit')} · "
            f"laser_sche {p.get('laser_sche')} · safe_dist {_tl_value(p.get('safe_dist')) or '-'}"
            + _tl_repeat_suffix(p),
            _tl_fields(
                ("work_mode", p.get("work_mode")),
                ("speed_limit", p.get("speed_limit")),
                ("laser_sche", p.get("laser_sche")),
                ("safe_dist 前/后/左/右", p.get("safe_dist")),
                ("b_main_disable", p.get("b_main_disable")),
                ("b_rot_sw", p.get("b_rot_sw")),
                ("b_filter_pod_leg", p.get("b_filter_pod_leg")),
                ("recover_obs_dly", p.get("recover_obs_dly")),
                *_tl_repeat_fields(p),
            ),
        )

    ctu = report.get("ctu", {})
    if ctu.get("has_data"):
        for m in ctu.get("move_reqs", []):
            add(
                m.get("time"),
                "ctu",
                "CTU 移动请求",
                f"action_type {m.get('action_type')}（{m.get('action_type_label') or '-'}） · "
                f"tid {m.get('tid')}/{m.get('stid')} · move_type {m.get('move_type')} · "
                f"最大速度 {m.get('max_vel')} · 避障级别 {m.get('barrier_level')} · "
                f"禁用避障 {m.get('obs_sens_disable')}" + _tl_repeat_suffix(m),
                _tl_fields(
                    *[
                        (k, v) for k, v in m.items()
                        if k not in ("time", "occurrences", "last_time", "fields")
                    ],
                    *_tl_repeat_fields(m),
                ),
            )

        for a in ctu.get("act_sends", []):
            parts = [f"act {a.get('act')}（{a.get('act_label') or '-'}）"]
            if a.get("bin_height") is not None:
                parts.append(f"仓位高度 {a.get('bin_height')} · 仓位角度 {a.get('bin_theta')}")
            if a.get("ctnr_length") is not None:
                parts.append(
                    f"料箱 {a.get('ctnr_length')}×{a.get('width')}×{a.get('height')}"
                )
            add(
                a.get("time"),
                "ctu",
                "CTU 动作下发",
                " · ".join(parts)
                + (f" · ret {a.get('ret')} · mode {a.get('mode')}" if a.get("ret") is not None else "")
                + _tl_repeat_suffix(a),
                _tl_fields(
                    *[
                        (k, v) for k, v in a.items()
                        if k not in ("time", "occurrences", "last_time", "fields")
                    ],
                    *_tl_repeat_fields(a),
                ),
            )

        diag_fail = {
            (f.get("time"), f.get("code")): f
            for f in ctu.get("diagnosis", {}).get("failures", [])
        }
        for x in ctu.get("exits", []):
            ok = bool(x.get("ok"))
            fail = diag_fail.get((x.get("time"), x.get("code")))
            fields = [
                ("code", x.get("code")),
                ("含义", x.get("label")),
                ("结果", "正常" if ok else "异常"),
            ]
            if fail and fail.get("detail"):
                fields.append(("诊断", fail.get("detail")))
            fields.extend(_tl_repeat_fields(x))
            add(
                x.get("time"),
                "ctu",
                "CTU 任务退出",
                f"code {x.get('code')} · {x.get('label') or '未知'}"
                + (f" · {fail.get('detail')}" if fail and fail.get("detail") else "")
                + _tl_repeat_suffix(x),
                _tl_fields(*fields),
                level="success" if ok else "error",
            )

        for r in ctu.get("reco_outputs", []):
            failed = (
                (r.get("ret") not in (None, 0))
                or (r.get("reco_success") in (0, "0"))
                or (r.get("match_flag") in (0, "0"))
            )
            if not failed:
                continue
            kind = r.get("kind")
            add(
                r.get("time"),
                "reco",
                "CTU 识别异常",
                f"{kind} · ret {r.get('ret')} · axis_x {r.get('axis_x')} · "
                f"axis_y {r.get('axis_y', r.get('depth_y'))} · depth {r.get('depth', r.get('axis_z'))}"
                + _tl_repeat_suffix(r),
                _tl_fields(
                    *[
                        (k, v) for k, v in r.items()
                        if k not in ("time", "occurrences", "last_time", "fields")
                    ],
                    *_tl_repeat_fields(r),
                ),
                level="warning",
            )

        for p in ctu.get("materials", {}).get("protrude_checks", []):
            add(
                p.get("time"),
                "material",
                "料箱突出检测",
                p.get("detail") or "触发",
                _tl_fields(("检测内容", p.get("detail"))),
                level="warning",
            )

    events.sort(key=lambda e: e["time"] or "")
    for idx, event in enumerate(events):
        event["id"] = idx
    return events


def parse_agv_text_files(txt_files: list[str], carid: str | None = None) -> dict:
    parser = _AgvLogParser()
    parser.carid = carid
    for path in txt_files:
        parser.parse_file(path)
    return parser.build_result(txt_files)


def parse_agv_log_files(filenames: list[str]) -> dict:
    txt_files, carid = parse_agv_logs(filenames)
    report = parse_agv_text_files(txt_files, carid=carid)
    report["summary"]["files"] = list(filenames)
    return report


def format_report_text(report: dict) -> str:
    s = report["summary"]
    counts = s["counts"]
    lines = [
        f"车型: {s['robot_model']}  carid: {s['carid'] or '-'}  robotID: {', '.join(map(str, s['robot_ids'])) or '-'}",
        f"时间: {s['start_time']} ~ {s['end_time']}  行数: {s['total_lines']}",
        f"任务下发: {counts['dispatch_lines']} 行 / {counts['dispatch_groups']} 组  任务执行: {counts['executions']}",
        f"告警: {counts['alarms']} 条（活动 {counts['alarms_active']}） trig_event: {counts['trig_events']}",
        f"状态上报: {counts['status_lines']} 行 / {counts['status_segments']} 段  PIO: {counts['pio_groups']} 组",
        f"CTU: move_req {counts['ctu_move_reqs']}, act_send {counts['ctu_act_sends']}, "
        f"动作 {counts['ctu_actions']}, 异常退出 {counts['ctu_exit_errors']}",
    ]
    return "\n".join(lines)