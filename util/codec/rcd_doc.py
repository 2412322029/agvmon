"""RCD 日志解析说明书（2023-12-26）字段、枚举与诊断规则。

本模块把说明书里分散在表格中的字段含义、单位、枚举与排查规则固化为：

- ``DOC_EXTRA_ITEMS``：补充到 :class:`util.codec.rcd_mapping.RcdMapping` 的字段
  定义，既覆盖说明书中的原始字段名（``gcode.*``、``motor[].*``、``car.*``、
  ``mc_tar.*``、``sens.*`` 等），也覆盖新版本 RCD 二进制日志里的等价字段
  （``cam*_tdcl``、``wheel_*_motor[*]``、``car_odom``、``decs_sens_inp`` 等）；
- ``DOC_ENUMS`` / ``DOC_BITS``：枚举与位掩码翻译表；
- :func:`run_doc_checks`：按说明书中的判定阈值对日志做设备自检（电机过流/堵转/
  速度跟随、地码角度跳变、安全 PLC DI 状态、举升/转盘异常、遇障状态、感知盲区等）。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Iterable

SOURCE_TITLE = "RCD 日志解析说明书"


def _enum(entries: Iterable[tuple]) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for entry in entries:
        if len(entry) == 2:
            key, text = entry
            level = "normal"
        else:
            key, text, level = entry
        out[str(int(key))] = (text, level)
    return out


# --------------------------------------------------------------------------- #
# 枚举 / 位掩码表
# --------------------------------------------------------------------------- #

DOC_ENUMS: dict[str, dict[str, tuple[str, str]]] = {
    # 第 1 章 地码货码
    "gcode_decode_flag": _enum(
        [(0, "读码失败", "alarm"), (1, "读码成功", "normal")]
    ),
    "gcode_location_flag": _enum(
        [(0, "译码失败", "alarm"), (1, "译码成功", "normal")]
    ),
    "gcode_roll_flag": _enum(
        [(0, "未滚码", "normal"), (1, "滚码", "normal")]
    ),
    # 第 2 章 电机
    "motor_mode": _enum(
        [(1, "正常", "normal"), (3, "Freerun 失控", "alarm")]
    ),
    # 第 3 章 RCU：碰撞条 / 急停
    "rcu_switch": _enum(
        [(0, "未触发", "normal"), (1, "触发", "error")]
    ),
    "rcu_bool": _enum(
        [(0, "否", "normal"), (1, "是", "normal")]
    ),
    # 3.2.2 举升器状态（0~13）
    "rcu_lifter_state": _enum(
        [
            (0, "未知状态", "error"),
            (1, "上升完成，在最顶部", "normal"),
            (2, "下降完成，在最底部", "normal"),
            (3, "中间状态强制停止", "alarm"),
            (4, "处理过程中", "normal"),
            (5, "异常，顶部脱离", "error"),
            (6, "异常，底部脱离", "error"),
            (7, "异常，举升时上传感器超时未检测到", "error"),
            (8, "异常，下发时下传感器超时未检测到", "error"),
            (9, "异常，上下传感器都未检测到", "error"),
            (10, "转盘归零过程", "normal"),
            (11, "转盘归零出错", "error"),
            (12, "连续举升，上次上举完成，这次还未执行", "alarm"),
            (13, "连续举升，上次下举完成，这次还未执行", "alarm"),
        ]
    ),
    # 3.2.3 CTU 执行机构
    "ctu_extend_button_status": _enum(
        [
            (0, "启停按钮"),
            (1, "复位按钮"),
            (2, "手自切换按钮"),
            (3, "纵向伸缩正向按钮"),
            (4, "纵向伸缩负向按钮"),
            (5, "横向伸缩正向按钮"),
            (6, "横向伸缩负向按钮"),
            (7, "举升按钮"),
            (8, "下降按钮"),
            (9, "拨叉上拨按钮"),
            (10, "拨叉下拨按钮"),
            (11, "转盘顺时针转动"),
            (12, "转盘逆时针转动"),
            (13, "托举正向按钮"),
            (14, "托举负向按钮"),
        ]
    ),
    "ctu_bin_superhigh": _enum(
        [(0, "未检测到", "normal"), (1, "检测到超高", "alarm")]
    ),
    "ctu_workbin_detect": _enum(
        [(0, "未检测到", "normal"), (1, "检测到", "normal")]
    ),
    # CB_FORK_LIFTER_STATE_*
    "ctu_lifter_state": _enum(
        [
            (0, "未知状态", "error"),
            (1, "非零位目标位置到达", "normal"),
            (2, "零位位置到达", "normal"),
            (3, "处理过程中", "normal"),
            (4, "异常，举升强制停止", "error"),
            (5, "异常，超时未到达目标位置", "error"),
            (6, "异常，举升机构脱离零位位置", "error"),
            (7, "异常，举升机构脱离目标位置", "error"),
            (8, "异常，传感器检测异常", "error"),
            (9, "正在位置初始化", "normal"),
            (10, "异常，算法库运行异常", "error"),
        ]
    ),
    # CB_SWAY_PLATE_STATE_*
    "ctu_lengthways_state": _enum(
        [
            (0, "未知状态", "error"),
            (1, "完成指定动作", "normal"),
            (2, "零位到达", "normal"),
            (3, "强制停止", "alarm"),
            (4, "处理过程中", "normal"),
            (5, "异常，脱离目标位置", "error"),
            (6, "异常，脱离零位位置", "error"),
            (7, "异常，运行超时", "error"),
            (8, "异常，归零超时", "error"),
            (9, "传感器检测错误", "error"),
            (10, "零位时副侧零位未检测到", "error"),
            (11, "正在位置初始化", "normal"),
            (12, "异常，算法库运行异常", "error"),
        ]
    ),
    # CB_BLOCK_STATE_*
    "ctu_block_state": _enum(
        [
            (0, "未初始化的未知状态", "error"),
            (1, "外放动作完成", "normal"),
            (2, "内收动作完成", "normal"),
            (3, "强制停止", "alarm"),
            (4, "正在动作中", "normal"),
            (5, "外传感器突然检测不到", "error"),
            (6, "内传感器突然检测不到", "error"),
            (7, "外放超时", "error"),
            (8, "内收超时", "error"),
            (9, "上下传感器都检测到", "error"),
            (10, "舵机自由状态", "alarm"),
            (11, "舵机离线", "error"),
            (12, "舵机状态堵转等错误", "error"),
        ]
    ),
    # 第 5 章 运动库
    "motion_cmd_type": _enum(
        [
            (0, "任务最小命令号（任务空闲）"),
            (9, "测试命令"),
            (10, "原地转向"),
            (11, "旋转微调"),
            (20, "直线运动"),
            (21, "直线微调"),
            (22, "斜线前进"),
            (30, "直线后退"),
            (32, "斜线后退"),
            (40, "曲线前进"),
            (42, "曲线贝塞尔形式"),
            (50, "停车"),
            (60, "曲线后退"),
            (62, "曲线后退贝塞尔形式"),
            (70, "原地旋转校正到地码中心（相当坐标货码）"),
            (71, "原地旋转校正到货码中心（相当坐标地码）"),
            (72, "充电调整"),
            (81, "恢复到最近拓扑点（SLAM）"),
            (82, "巡线命令（牵引车应用）"),
        ]
    ),
    "mc_lib_mode_car": _enum(
        [
            (10, "原地旋转"),
            (20, "直线前进"),
            (30, "直线后退"),
            (40, "曲线前进"),
            (41, "曲线后退"),
            (64, "动态进货架/对接弧线+直线"),
            (65, "动态进货架/对接旋转+直线"),
        ]
    ),
    "mc_lib_mode_avoid": _enum(
        [
            (0, "正常状态", "normal"),
            (5, "前进方向遇障中", "alarm"),
            (7, "侧边遇障中", "alarm"),
            (55, "前方遇障停止", "alarm"),
            (56, "后方遇障停止", "alarm"),
            (57, "左侧遇障停止", "alarm"),
            (58, "右侧遇障停止", "alarm"),
        ]
    ),
    # 第 6 章 感知库
    "sens_res0": _enum(
        [(3, "动态进货架未开启成功", "alarm")]
    ),
}

# 表格级附加规则
DOC_ENUM_META: dict[str, dict[str, Any]] = {
    # mc_tar.cmd_type：数值 / 10 取整后等同于 AGV 日志 motion_cmd_type
    "motion_cmd_type": {"try_div10": True},
}

DOC_BITS: dict[str, dict[str, Any]] = {
    # 3.2.1 安全 PLC di_status
    "safety_di_status": {
        "bits": [
            (0, "急停按键", "error"),
            (1, "启停按键", "normal"),
            (2, "手自动按键", "normal"),
            (3, "复位按键", "normal"),
            (4, "左侧激光", "normal"),
            (5, "右侧激光", "normal"),
        ],
        "zero_text": "无按键/激光输入",
    },
    # 3.2.2 转盘状态 tt_stat.sensor_status
    "tt_rot_sensor_status": {
        "bits": [
            (0, "物理零位", "normal"),
            (1, "虚拟零位", "normal"),
        ],
        "required_mask": 3,
        "incomplete_level": "alarm",
        "incomplete_suffix": "（未全部检测到）",
        "zero_text": "物理/虚拟零位均未检测到",
    },
    # CTU 避障/货物/限位光电
    "ctu_sway_plate_obstacle": {
        "bits": [
            (0, "伸缩正向1障碍物检测传感器", "normal"),
            (1, "伸缩正向2障碍物检测传感器", "normal"),
            (2, "伸缩负向1障碍物检测传感器", "normal"),
            (3, "伸缩负向2障碍物检测传感器", "normal"),
        ],
        "zero_text": "无触发",
    },
    "ctu_sway_plate_cargo": {
        "bits": [
            (0, "伸缩货物光电0传感器", "normal"),
            (1, "伸缩货物光电1传感器", "normal"),
            (2, "伸缩货物光电2传感器", "normal"),
            (3, "伸缩货物光电3传感器", "normal"),
            (4, "伸缩限位光电0传感器", "normal"),
            (5, "伸缩限位光电1传感器", "normal"),
            (6, "伸缩限位光电2传感器", "normal"),
        ],
        "zero_text": "无触发",
    },
    # 6.2.3 感知库障碍来源 sens_dgb[].src
    "sens_src": {
        "bits": [
            (0, "激光雷达遇障", "normal"),
            (1, "超声遇障", "normal"),
            (2, "单点TOF遇障", "normal"),
            (7, "区域激光遇障", "normal"),
            (8, "光电传感器遇障", "normal"),
            (11, "双目遇障", "normal"),
        ],
        "zero_text": "无遇障来源",
    },
}


def _norm_key(value: Any) -> str | None:
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return str(int(value)) if value.is_integer() else str(value)
    text = str(value).strip()
    return text or None


def _severity(level: str) -> int:
    return {"error": 3, "alarm": 2, "normal": 1, "info": 0}.get(level, 0)


def resolve_doc_enum(mapping: Any, spec: Any, value: Any) -> Any:
    from util.codec.rcd_mapping import ResolvedEvent

    enum_key = (spec.item or {}).get("enum_key")
    table = DOC_ENUMS.get(str(enum_key or ""))
    if not table:
        return ResolvedEvent()
    key = _norm_key(value)
    if key is None:
        return ResolvedEvent()
    found = table.get(key)
    if found is None:
        meta = DOC_ENUM_META.get(str(enum_key), {})
        if meta.get("try_div10"):
            try:
                iv = int(float(value))
            except (TypeError, ValueError):
                iv = None
            if iv is not None and iv % 10 == 0:
                found = table.get(str(iv // 10))
    if found is None:
        return ResolvedEvent()
    text, level = found
    return ResolvedEvent(level=level, sta_str=text)


def resolve_doc_bits(mapping: Any, spec: Any, value: Any) -> Any:
    from util.codec.rcd_mapping import ResolvedEvent

    bits_key = (spec.item or {}).get("bits_key")
    table = DOC_BITS.get(str(bits_key or ""))
    if not table:
        return ResolvedEvent()
    try:
        iv = int(float(value))
    except (TypeError, ValueError):
        return ResolvedEvent()
    if iv < 0:
        return ResolvedEvent()
    names: list[str] = []
    level = "normal"
    for bit, text, bit_level in table.get("bits") or []:
        if iv & (1 << int(bit)):
            names.append(str(text))
            if _severity(bit_level) > _severity(level):
                level = bit_level
    required = table.get("required_mask")
    if required is not None:
        req = int(required)
        if (iv & req) != req:
            level = table.get("incomplete_level", "alarm")
            suffix = str(table.get("incomplete_suffix") or "")
            text = "、".join(names) if names else str(table.get("zero_text") or "")
            return ResolvedEvent(level=level, sta_str=f"{text}{suffix}" if text else suffix.strip())
    if not names:
        return ResolvedEvent(level=level, sta_str=str(table.get("zero_text") or "无"))
    return ResolvedEvent(level=level, sta_str="、".join(names))


# --------------------------------------------------------------------------- #
# 说明书字段定义（同时覆盖说明书原始字段名与二进制日志等价字段）
# --------------------------------------------------------------------------- #

_ITEMS: dict[str, list[dict[str, Any]]] = {}


def _add(
    module: str,
    title: str,
    tip: str,
    *,
    aliases: Iterable[str] = (),
    field_type: str = "tip_tr",
    enum_key: str | None = None,
    bits_key: str | None = None,
    unit: str | None = None,
    no_event: bool = False,
    special_values: dict[int, str] | None = None,
    state_map_path: str | None = None,
) -> None:
    item: dict[str, Any] = {
        "rcd_title": title,
        "tip": tip,
        "type": field_type,
        "source": "doc",
    }
    aliases = [str(a) for a in aliases if a]
    if aliases:
        item["aliases"] = aliases
    if enum_key is not None:
        item["enum_key"] = enum_key
    if bits_key is not None:
        item["bits_key"] = bits_key
    if unit:
        item["unit"] = unit
    if no_event:
        item["no_event"] = True
    if special_values:
        item["special_values"] = {str(k): v for k, v in special_values.items()}
    if state_map_path:
        item["state_map_path"] = state_map_path
    _ITEMS.setdefault(module, []).append(item)


# ---- 第 1 章 地码货码 ------------------------------------------------------ #
_GCODE_TIP = {
    "decodeFlag": "读码标志（1=读码成功，0=读码失败）",
    "locationFlag": "译码标志（1=译码成功，0=译码失败）",
    "rollFlag": "滚码标志",
    "code": "镜头扫到的码值",
    "radiuX": "码点外圆像素坐标 X",
    "radiuY": "码点外圆像素坐标 Y",
    "angle": "码点识别角度",
    "worldX": "地码 X 轴方向偏差（单位 1/1000 mm）",
    "worldY": "地码 Y 轴方向偏差（单位 1/1000 mm）",
    "worldAngle": "地码角度偏差（单位 1/1000°）",
    "worldA": "地码角度偏差（单位 1/1000°）",
}
_GCODE_FLAG_ENUM = {
    "decodeFlag": "gcode_decode_flag",
    "locationFlag": "gcode_location_flag",
    "rollFlag": "gcode_roll_flag",
}

for _i in range(4):
    _cam = f"cam{_i}_tdcl"
    for _label, _tip in _GCODE_TIP.items():
        if _label in _GCODE_FLAG_ENUM:
            _add(
                "地码货码",
                f"{_cam}_{_label}",
                _tip,
                field_type="doc_enum",
                enum_key=_GCODE_FLAG_ENUM[_label],
                no_event=True,
            )
        else:
            _add(
                "地码货码",
                f"{_cam}_{_label}",
                _tip,
                unit="1/1000 mm" if _label in ("worldX", "worldY") else (
                    "1/1000°" if _label in ("worldAngle", "worldA") else None
                ),
            )
    _add("地码货码", f"{_cam}_roiLocFlag", "ROI 定位标志（1=成功，0=失败）", field_type="doc_enum", enum_key="gcode_location_flag", no_event=True)
    _add("地码货码", f"{_cam}_dm_type", "码制类型")
    _add("地码货码", f"{_cam}_calib_sche", "标定方案")
    _add("地码货码", f"{_cam}_decTimeMs", "解码耗时（ms）", unit="ms")
    _add("地码货码", f"{_cam}_pack_id", "数据包编号")

for _label, _tip in _GCODE_TIP.items():
    _aliases = [f"gcode.{_label}"]
    if _label == "worldAngle":
        _aliases.append("gcode.worldA")
        _aliases.append("gcode_worldA")
    if _label in _GCODE_FLAG_ENUM:
        _add(
            "地码货码",
            f"gcode_{_label}",
            _tip,
            aliases=_aliases,
            field_type="doc_enum",
            enum_key=_GCODE_FLAG_ENUM[_label],
            no_event=True,
        )
    else:
        _add(
            "地码货码",
            f"gcode_{_label}",
            _tip,
            aliases=_aliases,
            unit="1/1000 mm" if _label in ("worldX", "worldY") else (
                "1/1000°" if _label in ("worldAngle", "worldA") else None
            ),
        )
_add("地码货码", "gcode_worldA", _GCODE_TIP["worldA"], aliases=["gcode.worldA"], unit="1/1000°")

# ---- 第 2 章 电机 --------------------------------------------------------- #
for _i in range(8):
    _p = f"motor[{_i}]"
    _add("电机", f"{_p}_mode", "电机状态（1=正常，3=电机 freerun 失控）", aliases=[f"{_p}.mode"], field_type="doc_enum", enum_key="motor_mode")
    _add("电机", f"{_p}_actual_current", "电机实际电流（单位 mA；大于 1000 表示电机异常，超过正常电流 2 倍表示堵转）", aliases=[f"{_p}.actual_current"], unit="mA")
    _add("电机", f"{_p}_actual_velocity", "电机实际速度（单位 mm/s，正负号表示电机正反转）", aliases=[f"{_p}.actual_velocity"], unit="mm/s")
    _add("电机", f"{_p}_target_velocity", "RCU 输出的电机目标速度（单位 mm/s，正负号表示电机正反转）", aliases=[f"{_p}.target_velocity"], unit="mm/s")
    _add("电机", f"{_p}_actual_position", "电机实际反馈位置", aliases=[f"{_p}.actual_position"])
    _add("电机", f"{_p}_target_current", "电机目标电流（单位 mA）", aliases=[f"{_p}.target_current"], unit="mA")

for _w in range(2):
    for _m in range(2):
        _p = f"wheel_{_w}_motor[{_m}]"
        _add("电机", f"{_p}.actual_velocity", "电机实际速度（单位 mm/s，正负号表示电机正反转）", unit="mm/s")
        _add("电机", f"{_p}.actual_current", "电机实际电流（单位 mA；大于 1000 表示电机异常，超过正常电流 2 倍表示堵转）", unit="mA")
        _add("电机", f"{_p}.target_current", "电机目标电流（单位 mA）", unit="mA")
        _add("电机", f"{_p}.target_velocity", "RCU 输出的电机目标速度（单位 mm/s，正负号表示电机正反转）", unit="mm/s")

# ---- 第 3 章 RCU ---------------------------------------------------------- #
# 3.2.1 碰撞条与急停（说明书字段名 + 常见 topic 前缀）
for _name, _tip in (
    ("b_collide[FRONT]", "前碰撞条（0=未触发，1=触发）"),
    ("b_collide[BACK]", "后碰撞条（0=未触发，1=触发）"),
    ("b_stop[FRONT]", "前急停按钮（0=未触发，1=触发）"),
    ("b_stop[BACK]", "后急停按钮（0=未触发，1=触发）"),
):
    _add(
        "RCU",
        _name,
        _tip,
        aliases=[f"rcu_{_name}", f"rcu_vehical_{_name}"],
        field_type="doc_enum",
        enum_key="rcu_switch",
    )

# 3.2.1 安全 PLC
_add(
    "RCU",
    "rcu_vehical_di_status",
    "安全 PLC DI 状态位掩码（bit0 急停按键、bit1 启停按键、bit2 手自动按键、bit3 复位按键、bit4 左侧激光、bit5 右侧激光；按下启停后正常为 2，急停触发为 3）",
    aliases=["di_status", "rcu_di_status", "safe_plc_di_status"],
    field_type="doc_bits",
    bits_key="safety_di_status",
    unit="位掩码",
)
_add("RCU", "di_status", "安全 PLC DI 状态位掩码（bit0 急停按键、bit1 启停按键、bit2 手自动按键、bit3 复位按键、bit4 左侧激光、bit5 右侧激光）", aliases=["safe_plc.di_status"], field_type="doc_bits", bits_key="safety_di_status", unit="位掩码")
_add("RCU", "rcu_vehical_b_master_board_online", "安全 PLC 主板在线状态", aliases=["board_online_state"])
_add("RCU", "rcu_vehical_b_slave_board_online_state", "安全 PLC 从板在线状态", aliases=["slave_sync_state", "slave_board_online_state"])
_add("RCU", "rcu_vehical_do_ctc_feedback", "安全 PLC DO 输出反馈", aliases=["do_status"])
_add("RCU", "rcu_vehical_wheel_motor_online_mask", "轮组电机在线掩码", unit="位掩码")
_add("RCU", "rcu_vehical_safe_loop_type", "安全回路类型")
_add("RCU", "ls_sche_state", "安全 PLC 激光回路状态")
_add("RCU", "sonic_enable_mask", "安全 PLC 超声使能掩码", unit="位掩码")
_add("RCU", "ctrl_state", "安全回路控制状态")

# 3.2.2 举升器
_add("RCU", "rcu_lifter_state", "举升机构状态（0~13）", aliases=["rcu.lifter_state", "lifter.rcu_state", "lift_state", "lift_elec_state"], field_type="doc_enum", enum_key="rcu_lifter_state")
_add("RCU", "lifter_sensor_value", "举升器传感器值")
_add("RCU", "lifter_actual_pos", "举升器实际位置")
_add("RCU", "lifter_zero_pos", "举升器零位位置")
_add("RCU", "lifter_is_zero_detect", "举升器零位检测标志", field_type="doc_enum", enum_key="rcu_bool")
_add("RCU", "lifter_rot_motor_stat", "举升器转盘电机状态")
_add("RCU", "lifter_rot_sensor_status", "举升器转盘传感器状态", field_type="doc_bits", bits_key="tt_rot_sensor_status")

# 3.2.2 转盘状态
_add("RCU", "tt_stat_sensor_status", "转盘物理零位与虚拟零位状态（bit0 物理零位、bit1 虚拟零位；3=全部检查到）", aliases=["tt_stat.sensor_status"], field_type="doc_bits", bits_key="tt_rot_sensor_status", unit="位掩码")
_add("RCU", "tt_stat_rot_state", "转盘状态机（6=在零位）", aliases=["tt_stat.rot_state"], field_type="key_map", state_map_path="$.rcu.rot.state")
_add("RCU", "tt_stat_rot_angle", "托盘角度（单位 0.1°，9 表示 0.9°）", aliases=["tt_stat.rot_angle"], unit="0.1°")

# 3.2.3 CTU 执行机构信息
_add("RCU", "di_extend_button_status", "CTU 扩展按钮状态（0=启停、1=复位、2=手自切换…14=托举负向，详见说明书）", aliases=["rcu_di_extend_button_status"], field_type="doc_enum", enum_key="ctu_extend_button_status", no_event=True)
_add("RCU", "di_sway_plate_obstacle", "伸缩避障障碍物检测传感器（bit0 伸缩正向1、bit1 伸缩正向2、bit2 伸缩负向1、bit3 伸缩负向2）", field_type="doc_bits", bits_key="ctu_sway_plate_obstacle", no_event=True, unit="位掩码")
_add("RCU", "di_sway_plate_cargo", "伸缩货物/限位光电（bit0~3 货物光电0~3，bit4~6 限位光电0~2）", field_type="doc_bits", bits_key="ctu_sway_plate_cargo", no_event=True, unit="位掩码")
_add("RCU", "di_bin_superhigh", "超高传感器 DI 输入状态（0=未检测到，1=检测到）", field_type="doc_enum", enum_key="ctu_bin_superhigh", no_event=True)
for _i in range(8):
    _add("RCU", f"workbin_detect_status[{_i}]", f"第 {_i} 层储位光电状态（0=未检测到，1=检测到）", aliases=[f"workbin_detect_status.{_i}"], field_type="doc_enum", enum_key="ctu_workbin_detect", no_event=True)
_add("RCU", "lifter_state", "CTU 举升状态（CB_FORK_LIFTER_STATE，0~10）", aliases=["ctu_lifter_state"], field_type="doc_enum", enum_key="ctu_lifter_state")
_add("RCU", "lift_cur_pos", "CTU 举升当前位置", unit="mm")
_add("RCU", "rot_cur_angle", "CTU 旋转角度（范围 -1800~1800，单位 0.1°，即 -180°~180°）", unit="0.1°")
_add("RCU", "lengthways_plate_state", "CTU 伸缩状态（CB_SWAY_PLATE_STATE，0~12）", field_type="doc_enum", enum_key="ctu_lengthways_state")
_add("RCU", "lengthways_plate_cur_pos", "CTU 伸缩位置", unit="mm")
for _i in range(8):
    _add("RCU", f"block_state[{_i}]", f"挡块 {_i} 状态（CB_BLOCK_STATE，0~12）", aliases=[f"block_state.{_i}"], field_type="doc_enum", enum_key="ctu_block_state")

# 二进制日志中等价的旧字段命名
for _i in range(4):
    _add("RCU", f"lift{_i}_elec_mode", "举升电机运行模式（1=正常，3=Freerun 失控）", field_type="doc_enum", enum_key="motor_mode")
    _add("RCU", f"lift{_i}_elec_act_cur", "举升电机实际电流（单位 mA）", unit="mA")
    _add("RCU", f"lift{_i}_elec_tgt_cur", "举升电机目标电流（单位 mA）", unit="mA")
    _add("RCU", f"lift{_i}_elec_act_vel", "举升电机实际速度（单位 mm/s）", unit="mm/s")
    _add("RCU", f"lift{_i}_elec_tgt_vel", "举升电机目标速度（单位 mm/s）", unit="mm/s")
    _add("RCU", f"lift{_i}_elec_demand_vel", "举升电机规划速度（单位 mm/s）", unit="mm/s")
    _add("RCU", f"lift{_i}_elec_act_pos", "举升实际位置")
    _add("RCU", f"lift{_i}_elec_tag_pos", "举升目标位置")
    _add("RCU", f"lift{_i}_elec_tgt_pos", "举升电机目标位置")
    _add("RCU", f"lift{_i}_elec_b_under_ctrl", "举升电机是否听从主控控制", field_type="doc_enum", enum_key="rcu_bool")
    _add("RCU", f"lift{_i}_elec_init_sm", "举升初始化状态机")
    _add("RCU", f"lift{_i}_elec_timestamp", "举升数据时间戳")
for _i in range(4):
    _add("RCU", f"rot_{_i}_sens_val", "转盘物理零位与虚拟零位状态（bit0 物理零位、bit1 虚拟零位；3=全部检查到）", field_type="doc_bits", bits_key="tt_rot_sensor_status", unit="位掩码")
    _add("RCU", f"rot_{_i}_cur_angle", "托盘角度（单位 0.1°，9 表示 0.9°）", unit="0.1°")
    _add("RCU", f"rot_{_i}_helm_lib_angle", "提供给舵轮库的转盘角度（单位 0.1°）", unit="0.1°")

# ---- 第 4 章 定位库 ------------------------------------------------------- #
_LOCATION_FIELDS = (
    ("car_x", "car.x", "小车即时 X 坐标（单位 1/1000000 m）", "1/1000000 m"),
    ("car_y", "car.y", "小车即时 Y 坐标（单位 1/1000000 m）", "1/1000000 m"),
    ("car_theta", "car.theta", "小车即时角度（单位 1/1000°；入码跳变超过 1° 说明地码贴歪）", "1/1000°"),
    ("car_vel", "car.vel", "小车即时线速度（单位 mm/s）", "mm/s"),
    ("car_rot", "car.rot", "里程计角速度（单位 1/1000°/s）", "1/1000°/s"),
    ("pod_x", "pod.x", "货架即时 X 坐标（单位 1/1000000 m）", "1/1000000 m"),
    ("pod_y", "pod.y", "货架即时 Y 坐标（单位 1/1000000 m）", "1/1000000 m"),
    ("pod_theta", "pod.theta", "货架即时角度（单位 1/1000°）", "1/1000°"),
)
for _title, _alias, _tip, _unit in _LOCATION_FIELDS:
    _add("定位库", _title, _tip, aliases=[_alias], unit=_unit)

# 二进制日志 car_odom / plc_out 等价字段
_add("定位库", "car_odom_rbt.x", "小车即时 X 坐标（mm）", unit="mm")
_add("定位库", "car_odom_rbt.y", "小车即时 Y 坐标（mm）", unit="mm")
_add("定位库", "car_odom_rbt.theta", "小车即时角度（单位 1/1000°；入码跳变超过 1° 说明地码贴歪）", unit="1/1000°")
_add("定位库", "car_odom_rbt.dx", "小车 X 方向位置变化量（mm）", unit="mm")
_add("定位库", "car_odom_rbt.dy", "小车 Y 方向位置变化量（mm）", unit="mm")
_add("定位库", "car_odom_rbt.dth", "小车角度变化量（单位 1/1000°）", unit="1/1000°")
_add("定位库", "car_odom_vel", "小车即时线速度（单位 mm/s）", unit="mm/s")
_add("定位库", "car_odom_vel_x", "小车 X 轴线速度（单位 mm/s）", unit="mm/s")
_add("定位库", "car_odom_vel_y", "小车 Y 轴线速度（单位 mm/s）", unit="mm/s")
_add("定位库", "car_odom_omg", "里程计角速度（单位 1/1000°/s）", unit="1/1000°/s")
_add("定位库", "car_odom_sync_theta", "同步角度（单位 1/1000°）", unit="1/1000°")
_add("定位库", "car_odom_au_the_R", "旋转半径/车体角度参数", unit="mm")
_add("定位库", "plc_out_pod_pos_world.x", "货架世界坐标 X（mm）", aliases=["pod_pos_world.x"], unit="mm")
_add("定位库", "plc_out_pod_pos_world.y", "货架世界坐标 Y（mm）", aliases=["pod_pos_world.y"], unit="mm")
_add("定位库", "plc_out_pod_pos_world.theta", "货架世界角度（单位 1/1000°）", aliases=["pod_pos_world.theta"], unit="1/1000°")
_add("定位库", "plc_out_pod_codeID", "货架码值")
_add("定位库", "plc_out_pod_state", "货架定位有效状态")
_add("定位库", "plc_out_pod2car_init_pos.x", "货架相对车体初始 X 坐标（mm）", unit="mm")
_add("定位库", "plc_out_pod2car_init_pos.y", "货架相对车体初始 Y 坐标（mm）", unit="mm")
_add("定位库", "plc_out_pod2car_init_pos.theta", "货架相对车体初始角度（rad）", unit="rad")
_add("定位库", "plc_in_lif_sta", "举升状态")

# ---- 第 5 章 运动库 ------------------------------------------------------- #
_MOTION_FIELDS = (
    ("mc_tar_cmd_type", "mc_tar.cmd_type", "运动库任务命令类型（数值/10 取整后等同于 AGV 日志 motion_cmd_type）", None, "doc_enum", "motion_cmd_type"),
    ("mc_tar_x_pos", "mc_tar.x_pos", "目标 X 坐标（mm）", "mm", "tip_tr", None),
    ("mc_tar_y_pos", "mc_tar.y_pos", "目标 Y 坐标（mm）", "mm", "tip_tr", None),
    ("mc_tar_castor_dir", "mc_tar.castor_dir", "目标小车角度（单位 1/1000°）", "1/1000°", "tip_tr", None),
    ("mc_tar_shelf_dir", "mc_tar.shelf_dir", "目标货架角度（单位 1/1000°）", "1/1000°", "tip_tr", None),
    ("mc_tar_acce", "mc_tar.acce", "线加速度（mm/s²）", "mm/s²", "tip_tr", None),
    ("mc_tar_dece", "mc_tar.dece", "线减速度（mm/s²）", "mm/s²", "tip_tr", None),
    ("mc_tar_maxvel", "mc_tar.maxvel", "最大线速度（mm/s）", "mm/s", "tip_tr", None),
    ("mc_tar_rotvel_acce", "mc_tar.rotvel_acce", "角加速度（单位 1/1000°/s²）", "1/1000°/s²", "tip_tr", None),
    ("mc_tar_rotvel_dece", "mc_tar.rotvel_dece", "角减速度（单位 1/1000°/s²）", "1/1000°/s²", "tip_tr", None),
    ("mc_tar_maxrotvel", "mc_tar.maxrotvel", "最大角速度（单位 1/1000°/s）", "1/1000°/s", "tip_tr", None),
    ("mc_tar_avoid_max_dece", "mc_tar.avoid_max_dece", "避障最大减速度（mm/s²）", "mm/s²", "tip_tr", None),
    ("mc_lib_mode_car", "mc_lib.mode_car", "运动库运动状态（mode_car）", None, "doc_enum", "mc_lib_mode_car"),
    ("mc_lib_mode_avoid", "mc_lib.mode_avoid", "运动库避障状态（mode_avoid）", None, "doc_enum", "mc_lib_mode_avoid"),
)
for _title, _alias, _tip, _unit, _ftype, _ekey in _MOTION_FIELDS:
    kwargs: dict[str, Any] = {"aliases": [_alias], "field_type": _ftype}
    if _unit:
        kwargs["unit"] = _unit
    if _ekey:
        kwargs["enum_key"] = _ekey
    _add("运动库", _title, _tip, **kwargs)

for _side, _cn in (("FRONT", "前"), ("BACK", "后"), ("LEFT", "左"), ("RIGHT", "右")):
    _add(
        "运动库",
        f"mc_tar_stop_dist[{_side}]",
        f"{_cn}激光避障方案（stop_dist[{_side}]）",
        aliases=[f"mc_tar.stop_dist[{_side}]"],
    )
_add("运动库", "decs_oup_cc_cmd_cmd_type", "运动控制命令类型（motion_cmd_type）", field_type="doc_enum", enum_key="motion_cmd_type")

# ---- 第 6 章 感知库 ------------------------------------------------------- #
_SENS_SPECIAL = {10000: "未检测到障碍物", 10009: "屏蔽"}
_add("感知库", "sens_obstacle_num", "障碍物数量", aliases=["sens.obstacle_num"])
for _label, _cn in (("top", "前"), ("bottom", "后"), ("left", "左"), ("right", "右")):
    _add(
        "感知库",
        f"sens_{_label}",
        f"{_cn}方障碍物距离（mm；10009=屏蔽，10000=未检测到障碍物）",
        aliases=[f"sens.{_label}"],
        unit="mm",
        special_values=_SENS_SPECIAL,
    )
_add("感知库", "sens_res0", "动态进货架状态（3 表示未开启成功）", aliases=["sens.res0"], field_type="doc_enum", enum_key="sens_res0")

for _i in range(8):
    _p = f"sens_dgb[{_i}]"
    _add("感知库", f"{_p}_x1", "障碍物包围盒 x1（x1<x2，车体坐标系 X 向前、Y 向左）", aliases=[f"{_p}.x1"], unit="mm")
    _add("感知库", f"{_p}_x2", "障碍物包围盒 x2（x1<x2，车体坐标系 X 向前、Y 向左）", aliases=[f"{_p}.x2"], unit="mm")
    _add("感知库", f"{_p}_y1", "障碍物包围盒 y1（y1<y2，车体坐标系 X 向前、Y 向左）", aliases=[f"{_p}.y1"], unit="mm")
    _add("感知库", f"{_p}_y2", "障碍物包围盒 y2（y1<y2，车体坐标系 X 向前、Y 向左）", aliases=[f"{_p}.y2"], unit="mm")
    _add("感知库", f"{_p}_src", "障碍物检测来源（位掩码：1 激光雷达、2 超声、4 单点 TOF、128 区域激光、256 光电、2048 双目）", aliases=[f"{_p}.src"], field_type="doc_bits", bits_key="sens_src", no_event=True, unit="位掩码")

# 二进制日志 decs_sens_inp 等价字段
_add("感知库", "decs_sens_inp_obs_num", "障碍物数量")
_add("感知库", "decs_sens_inp_target_num", "目标物数量")
_add("感知库", "decs_sens_inp_zone_num", "检测区域数量")
_add("感知库", "decs_sens_inp_sens_time", "感知时间戳")
for _label, _cn in (("top", "前"), ("bottom", "后"), ("left", "左"), ("right", "右")):
    _add(
        "感知库",
        f"decs_sens_inp_{_label}",
        f"{_cn}方障碍物距离（mm；10009=屏蔽，10000=未检测到障碍物）",
        unit="mm",
        special_values=_SENS_SPECIAL,
    )
_add("感知库", "decs_sens_inp_tgt.x", "感知目标 X 坐标（mm）", unit="mm")
_add("感知库", "decs_sens_inp_tgt.y", "感知目标 Y 坐标（mm）", unit="mm")
_add("感知库", "decs_sens_inp_tgt.theta", "感知目标角度（单位 1/1000°）", unit="1/1000°")

DOC_EXTRA_ITEMS: dict[str, list[dict[str, Any]]] = dict(_ITEMS)


# --------------------------------------------------------------------------- #
# 说明书判定规则自检
# --------------------------------------------------------------------------- #

_LEVELS = ("error", "alarm", "info")


def _finding(
    level: str,
    title: str,
    message: str,
    *,
    advice: str | None = None,
    topic: str | None = None,
    field: str | None = None,
    t: float | None = None,
    value: Any = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"level": level, "title": title, "message": message}
    if advice:
        out["advice"] = advice
    if topic:
        out["topic"] = topic
    if field:
        out["field"] = field
    if t is not None:
        out["t"] = round(float(t), 3)
    if value is not None:
        out["value"] = value
    return out


def _section(
    key: str,
    title: str,
    *,
    available: bool,
    summary: str = "",
    metrics: dict[str, Any] | None = None,
    findings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "title": title,
        "available": available,
        "summary": summary,
        "metrics": metrics or {},
        "findings": findings or [],
    }


def _iter_rows(log: Any, schema: Any):
    labels = schema.labels
    for gi, t, vals in log.iter_topic(schema.id):
        yield gi, t, dict(zip(labels, vals))


def _angle_delta(a: float, b: float, period: float) -> float:
    """a-b 的最小角度差，处理 0..period 环绕。"""
    d = (a - b) % period
    if d > period / 2:
        d -= period
    return d


def _check_gcode(log: Any) -> dict[str, Any]:
    schemas = [
        s
        for s in sorted(log.schemas.values(), key=lambda x: x.id)
        if s.name == "gcode"
        or re.fullmatch(r"cam\d+_tdcl", s.name)
        or {"decodeFlag", "locationFlag", "worldX", "worldY", "worldAngle"} & set(s.labels)
    ]
    if not schemas:
        return _section("gcode", "地码货码", available=False)

    findings: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {"topics": []}
    total_decode_ok = total_decode_fail = 0
    total_loc_ok = total_loc_fail = 0
    mismatch = 0
    codes: Counter = Counter()
    angle_min: float | None = None
    angle_max: float | None = None
    max_angle_step = 0.0
    max_x = max_y = 0.0
    for s in schemas:
        labels = s.labels
        if "decodeFlag" in labels or "locationFlag" in labels:
            has_code = "code" in labels
            last_loc: int | None = None
            for _gi, t, row in _iter_rows(log, s):
                df = row.get("decodeFlag")
                lf = row.get("locationFlag")
                if df is not None:
                    if int(df):
                        total_decode_ok += 1
                        if has_code:
                            code = str(row.get("code") or "").strip()
                            if code:
                                codes[code] += 1
                    else:
                        total_decode_fail += 1
                if lf is not None:
                    lv = int(lf)
                    if lv:
                        total_loc_ok += 1
                    else:
                        total_loc_fail += 1
                    if df is not None and int(df) == 1 and lv == 0:
                        mismatch += 1
                    last_loc = lv
            metrics["topics"].append(s.name)
        if "worldX" in labels or "worldY" in labels or "worldAngle" in labels or "worldA" in labels:
            prev_angle: float | None = None
            n = 0
            for _gi, t, row in _iter_rows(log, s):
                n += 1
                wx = row.get("worldX")
                wy = row.get("worldY")
                ang = row.get("worldAngle", row.get("worldA"))
                if wx is not None:
                    max_x = max(max_x, abs(float(wx)))
                if wy is not None:
                    max_y = max(max_y, abs(float(wy)))
                if ang is not None:
                    fa = float(ang)
                    angle_min = fa if angle_min is None else min(angle_min, fa)
                    angle_max = fa if angle_max is None else max(angle_max, fa)
                    if prev_angle is not None:
                        step = abs(_angle_delta(fa, prev_angle, 360000.0))
                        if step > max_angle_step:
                            max_angle_step = step
                    prev_angle = fa
            if n and s.name not in metrics["topics"]:
                metrics["topics"].append(s.name)

    metrics.update(
        {
            "decode_success": total_decode_ok,
            "decode_fail": total_decode_fail,
            "location_success": total_loc_ok,
            "location_fail": total_loc_fail,
            "decode_location_mismatch": mismatch,
            "codes": [code for code, _n in codes.most_common(10)],
            "world_x_max_abs": round(max_x, 3),
            "world_y_max_abs": round(max_y, 3),
            "world_angle_min": angle_min,
            "world_angle_max": angle_max,
            "world_angle_max_step": round(max_angle_step, 3),
        }
    )
    if total_decode_ok == 0 and total_decode_fail == 0 and not metrics["topics"]:
        return _section("gcode", "地码货码", available=False)

    if mismatch:
        findings.append(
            _finding(
                "alarm",
                "读码成功但译码失败",
                f"共 {mismatch} 次 decodeFlag=1 且 locationFlag=0",
                advice="检查读码头的码库/码值配置与二维码粘贴质量，必要时重新标定。",
                topic="cam*_tdcl / gcode",
            )
        )
    if total_decode_fail or total_loc_fail:
        findings.append(
            _finding(
                "info",
                "读码/译码失败统计",
                f"读码失败 {total_decode_fail} 次，译码失败 {total_loc_fail} 次",
                advice="若失败集中在某一点位，检查地码/货码是否污损或超出视野。",
                topic="cam*_tdcl / gcode",
            )
        )
    # 说明书没有为 worldAngle 单列判定阈值（角度跳变规则针对定位库 car.theta），
    # 这里只统计连续采样的角度变化量供参考。
    summary = (
        f"读码成功 {total_decode_ok} / 失败 {total_decode_fail}，"
        f"译码成功 {total_loc_ok} / 失败 {total_loc_fail}，"
        f"识别码值 {len(codes)} 个"
    )
    return _section("gcode", "地码货码", available=True, summary=summary, metrics=metrics, findings=findings)


def _motor_groups(schema: Any) -> list[dict[str, Any]]:
    """从 schema 中识别电机组（支持带前缀的 motor[0].* 与伺服短字段）。"""
    labels = schema.labels
    idx = {name: i for i, name in enumerate(labels)}
    groups: list[dict[str, Any]] = []

    # 1) 带前缀的 motor[0].actual_current 等
    prefixes: dict[str, dict[str, str]] = {}
    for label in labels:
        for suffix in ("actual_current", "actual_velocity", "target_velocity", "mode", "run_mode"):
            if label.endswith(suffix) and len(label) > len(suffix):
                prefix = label[: -len(suffix)]
                if prefix and (prefix.endswith(".") or prefix.endswith("_") or prefix.endswith("]")):
                    key = prefix.rstrip("._")
                    prefixes.setdefault(key, {})[suffix] = label
    for key, mapping in prefixes.items():
        if "actual_velocity" in mapping and "target_velocity" in mapping and (
            "actual_current" in mapping or "target_current" in mapping
        ):
            groups.append(
                {
                    "name": key,
                    "current": mapping.get("actual_current"),
                    "actual_velocity": mapping.get("actual_velocity"),
                    "target_velocity": mapping.get("target_velocity"),
                    "mode": mapping.get("mode") or mapping.get("run_mode"),
                }
            )
    if groups:
        return groups

    # 2) 无前缀的伺服短字段
    combos = (
        ("actual_current", "actual_velocity", "target_velocity", "run_mode"),
        ("mot_act_cur", "mot_act_vel", "mot_tar_vel", "mot_mode"),
        ("act_cur", "act_vel", "tgt_vel", "mode"),
    )
    for cur_k, vel_k, tgt_k, mode_k in combos:
        if cur_k in idx and vel_k in idx and tgt_k in idx:
            groups.append(
                {
                    "name": schema.name,
                    "current": cur_k,
                    "actual_velocity": vel_k,
                    "target_velocity": tgt_k,
                    "mode": mode_k if mode_k in idx else None,
                }
            )
            break
    return groups


def _check_motor(log: Any) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    motors: list[dict[str, Any]] = []
    total_samples = 0
    for s in sorted(log.schemas.values(), key=lambda x: x.id):
        groups = _motor_groups(s)
        if not groups:
            continue
        labels = s.labels
        for g in groups:
            ic = labels.index(g["current"]) if g.get("current") else None
            ia = labels.index(g["actual_velocity"]) if g.get("actual_velocity") else None
            it = labels.index(g["target_velocity"]) if g.get("target_velocity") else None
            im = labels.index(g["mode"]) if g.get("mode") else None
            currents: list[float] = []
            over_1000 = 0
            first_over_t: float | None = None
            follow_count = 0
            follow_total = 0
            worst_ratio = 0.0
            worst_sample: dict[str, Any] | None = None
            mode_counts: Counter = Counter()
            n = 0
            for _gi, t, vals in log.iter_topic(s.id):
                n += 1
                cur = float(vals[ic]) if ic is not None else None
                if cur is not None:
                    ac = abs(cur)
                    currents.append(ac)
                    if ac > 1000:
                        over_1000 += 1
                        if first_over_t is None:
                            first_over_t = t
                if im is not None:
                    mode_counts[int(vals[im])] += 1
                if ia is not None and it is not None:
                    a = float(vals[ia])
                    tgt = float(vals[it])
                    if abs(tgt) > 1e-6:
                        follow_total += 1
                        ratio = abs(a - tgt) / abs(tgt)
                        if ratio > 0.1:
                            follow_count += 1
                        if ratio > worst_ratio:
                            worst_ratio = ratio
                            worst_sample = {
                                "t": None if t is None else round(float(t), 3),
                                "actual_velocity": a,
                                "target_velocity": tgt,
                            }
            total_samples += n
            p95 = 0.0
            median = 0.0
            if currents:
                ordered = sorted(currents)
                p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
                median = ordered[len(ordered) // 2]
            # 说明书：电流 >1000 异常；超过正常电流（1000 以内）2 倍表示堵转
            baseline = p95 if p95 > 0 else median
            stall = sum(1 for c in currents if c <= 1000 and baseline > 0 and c > baseline * 2 and c > 200)
            info = {
                "topic": s.name,
                "topic_id_hex": f"0x{s.id:04x}",
                "motor": g.get("name"),
                "samples": n,
                "max_abs_current": round(max(currents), 3) if currents else None,
                "current_over_1000": over_1000,
                "current_p95": round(p95, 3),
                "stall_samples": stall,
                "velocity_follow_total": follow_total,
                "velocity_follow_over_10pct": follow_count,
                "velocity_follow_worst_ratio": round(worst_ratio, 3),
                "velocity_follow_worst": worst_sample,
                "modes": {str(k): v for k, v in mode_counts.items()},
            }
            motors.append(info)
            label_name = f"{s.name}/{g.get('name')}" if g.get("name") and g.get("name") != s.name else s.name
            if over_1000:
                findings.append(
                    _finding(
                        "error",
                        "电机电流超过 1000 mA",
                        f"{label_name} 共 {over_1000} 次采样 |actual_current|>1000 mA，最大值 {info['max_abs_current']} mA",
                        advice="说明书：电流大于 1000 表示电机异常；请检查该电机是否堵转、负载过大或驱动器故障。",
                        topic=s.name,
                        field=g.get("current"),
                        t=first_over_t,
                        value=info["max_abs_current"],
                    )
                )
            if stall:
                findings.append(
                    _finding(
                        "alarm",
                        "电机疑似堵转",
                        f"{label_name} 共 {stall} 次采样电流超过正常电流（P95={info['current_p95']} mA）的 2 倍且 <=1000 mA",
                        advice="说明书：电流超过正常电流 2 倍（1000 以内）表示电机堵转，检查机构是否卡阻。",
                        topic=s.name,
                        field=g.get("current"),
                        value=info["current_p95"],
                    )
                )
            if follow_count:
                findings.append(
                    _finding(
                        "alarm",
                        "电机速度跟随超过 10%",
                        f"{label_name} 目标速度非零的 {follow_total} 个采样中有 {follow_count} 个 |实际-目标|/|目标| > 10%，最大偏差 {worst_ratio:.1%}",
                        advice="说明书：目标速度与实际速度相差超过 10% 时主控会报电机速度跟随异常；检查电机负载、编码器与驱动参数。",
                        topic=s.name,
                        field=g.get("target_velocity"),
                        t=(worst_sample or {}).get("t"),
                        value=info["velocity_follow_worst"],
                    )
                )
            if 3 in mode_counts and g.get("mode") in ("mode",):
                findings.append(
                    _finding(
                        "info",
                        "电机处于 Freerun 模式",
                        f"{label_name} 有 {mode_counts[3]} 个采样 mode 为 3（Freerun 失控）",
                        advice="说明书：3 代表电机 freerun 失控；确认是否为主动释放使能。",
                        topic=s.name,
                        field=g.get("mode"),
                    )
                )
    if not motors:
        return _section("motor", "电机", available=False)
    summary = f"检查 {len(motors)} 个电机对象、{total_samples} 条采样"
    return _section("motor", "电机", available=True, summary=summary, metrics={"motors": motors}, findings=findings)


def _check_rcu(log: Any) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}
    available = False
    from util.codec.rcd_mapping import get_mapping

    mapping = get_mapping()
    # 碰撞条 / 急停
    switch_fields: list[tuple[Any, str]] = []
    for s in sorted(log.schemas.values(), key=lambda x: x.id):
        for label in s.labels:
            if label in ("emgc_stop", "collision_sta", "di_status", "b_collide[FRONT]", "b_collide[BACK]", "b_stop[FRONT]", "b_stop[BACK]"):
                switch_fields.append((s, label))
    if switch_fields:
        available = True
        triggered: dict[str, Any] = {}
        for s, label in switch_fields:
            if label == "di_status":
                continue
            ci = s.labels.index(label)
            times = 0
            first_t = None
            max_val = 0
            for _gi, t, vals in log.iter_topic(s.id):
                v = vals[ci]
                try:
                    iv = int(v)
                except (TypeError, ValueError):
                    iv = 0
                if iv:
                    times += 1
                    max_val = max(max_val, iv)
                    if first_t is None:
                        first_t = t
            if times:
                triggered[f"{s.name}.{label}"] = {"count": times, "max": max_val, "first_t": first_t}
                level = "error" if label in ("emgc_stop", "b_stop[FRONT]", "b_stop[BACK]") else "alarm"
                title = "急停按钮触发" if "stop" in label or label == "emgc_stop" else "碰撞条触发"
                findings.append(
                    _finding(
                        level,
                        title,
                        f"{s.name}.{label} 共 {times} 次非零采样（最大值 {max_val}）",
                        advice="检查急停按钮是否被按下/回路是否断开，或碰撞条是否被挤压变形。",
                        topic=s.name,
                        field=label,
                        t=first_t,
                        value=max_val,
                    )
                )
        metrics["switch_triggered"] = triggered

        # 安全 PLC di_status 位掩码
        for s, label in switch_fields:
            if label != "di_status":
                continue
            ci = s.labels.index(label)
            counts: Counter = Counter()
            bits: Counter = Counter()
            estop_count = 0
            first_estop_t = None
            for _gi, t, vals in log.iter_topic(s.id):
                iv = int(vals[ci])
                counts[iv] += 1
                for bit in range(6):
                    if iv & (1 << bit):
                        bits[bit] += 1
                if iv & 1:
                    estop_count += 1
                    if first_estop_t is None:
                        first_estop_t = t
            metrics["di_status"] = {
                "values": {str(k): v for k, v in counts.items()},
                "bit_counts": {str(k): v for k, v in bits.items()},
            }
            if estop_count:
                findings.append(
                    _finding(
                        "error",
                        "安全 PLC 急停按键触发",
                        f"{s.name}.di_status 有 {estop_count} 条采样 bit0 急停按键置位",
                        advice="说明书：正常按启停后 di_status 为 2，急停触发（bit0+bit1）为 3；检查急停按钮与安全回路。",
                        topic=s.name,
                        field=label,
                        t=first_estop_t,
                        value=3,
                    )
                )
            elif 2 not in counts and counts:
                findings.append(
                    _finding(
                        "info",
                        "安全 PLC DI 状态非常见值",
                        f"{s.name}.di_status 分布：{dict(counts)}",
                        advice="说明书：按下启停按钮后正常状态为 2。",
                        topic=s.name,
                        field=label,
                    )
                )

    # 举升 / 转盘 / CTU 状态机
    state_sources: dict[str, list[tuple[Any, str, str]]] = {
        "lifter": [],
        "turntable": [],
        "block": [],
        "lengthways": [],
    }
    for s in sorted(log.schemas.values(), key=lambda x: x.id):
        if re.fullmatch(r"lift\d*_elec", s.name) and "state" in s.labels:
            state_sources["lifter"].append((s, "state", ""))
        if re.fullmatch(r"rot_\d+", s.name) and "state" in s.labels and "sens_val" in s.labels:
            state_sources["turntable"].append((s, "state", ""))
        if re.fullmatch(r"block_ucan_\d+", s.name) and "state" in s.labels:
            state_sources["block"].append((s, "state", ""))
        if "lifter_state" in s.labels:
            state_sources["lifter"].append((s, "lifter_state", ""))
        if "lengthways_plate_state" in s.labels:
            state_sources["lengthways"].append((s, "lengthways_plate_state", ""))
        if "lengthways_plate_state" in s.labels and "lengthways_plate_cur_pos" in s.labels:
            pass
        for label in s.labels:
            if re.fullmatch(r"block_state\[\d+\]", label):
                state_sources["block"].append((s, label, ""))

    def _state_event_level(title: str, label: str, value: Any) -> tuple[str, str]:
        spec = mapping.fields.get(title)
        if spec is not None:
            ev = mapping.resolve_event(spec, value)
            if ev.sta_str:
                return ev.level or "normal", ev.sta_str
        # 说明书字段出现在非标准 topic 下时，按字段名直接查说明书枚举表
        enum_key = None
        if label == "lifter_state":
            enum_key = "ctu_lifter_state"
        elif label == "lengthways_plate_state":
            enum_key = "ctu_lengthways_state"
        elif re.fullmatch(r"block_state\[\d+\]", label):
            enum_key = "ctu_block_state"
        if enum_key:
            entry = DOC_ENUMS.get(enum_key, {}).get(_norm_key(value) or "")
            if entry:
                return entry[1], entry[0]
        return "normal", str(value)

    for kind, entries in state_sources.items():
        if not entries:
            continue
        available = True
        states: dict[str, Any] = {}
        for s, label, _suffix in entries:
            ci = s.labels.index(label)
            counts: Counter = Counter()
            abnormal: Counter = Counter()
            first_t: dict[Any, float | None] = {}
            for _gi, t, vals in log.iter_topic(s.id):
                v = vals[ci]
                counts[v] += 1
                title = f"{s.name}_{label}"
                # 对重复 schema 同名 topic 使用 mapping 可解析的标题
                lv, text = _state_event_level(title, label, v)
                if lv in ("alarm", "error"):
                    abnormal[(v, text)] += 1
                    first_t.setdefault(v, t)
            states[f"{s.name}.{label}"] = {
                "values": {str(k): v for k, v in counts.items()},
                "abnormal": [
                    {"value": k[0], "text": k[1], "count": n}
                    for k, n in abnormal.most_common(10)
                ],
            }
            for (v, text), n in abnormal.most_common(5):
                findings.append(
                    _finding(
                        "error" if "异常" in text or "错误" in text or "脱离" in text or "超时" in text else "alarm",
                        f"{s.name} 状态异常（{label}={v}）",
                        f"{text}，共 {n} 条采样",
                        advice="对照说明书状态枚举定位具体异常类型，检查传感器与执行机构。",
                        topic=s.name,
                        field=label,
                        t=first_t.get(v),
                        value=v,
                    )
                )
        metrics[kind] = states

    # 转盘传感器状态与角度
    for s in sorted(log.schemas.values(), key=lambda x: x.id):
        if "sens_val" in s.labels and re.fullmatch(r"rot_\d+", s.name):
            ci = s.labels.index("sens_val")
            counts: Counter = Counter()
            for _gi, _t, vals in log.iter_topic(s.id):
                counts[int(vals[ci])] += 1
            metrics.setdefault("turntable", {})["sensor_status"] = {str(k): v for k, v in counts.items()}
            bad = sum(n for v, n in counts.items() if (v & 3) != 3)
            if bad:
                findings.append(
                    _finding(
                        "alarm",
                        "转盘零位传感器未全部检测到",
                        f"{s.name}.sens_val 有 {bad} 条采样不等于 3（物理零位/虚拟零位未全部检查到）",
                        advice="说明书：tt_stat.sensor_status=3 代表物理零位与虚拟零位全部检测到；检查零位传感器。",
                        topic=s.name,
                        field="sens_val",
                    )
                )
            if "cur_angle" in s.labels:
                ai = s.labels.index("cur_angle")
                vals = []
                for _gi, _t, row in log.iter_topic(s.id):
                    vals.append(float(row[ai]))
                if vals:
                    metrics.setdefault("turntable", {})["cur_angle_deg_range"] = [
                        round(min(vals) / 10, 2),
                        round(max(vals) / 10, 2),
                    ]
        # 文档中的 tt_stat / di_* 字段（若日志以独立字段存在）
        for label in s.labels:
            if label in ("di_extend_button_status", "di_sway_plate_obstacle", "di_sway_plate_cargo", "di_bin_superhigh"):
                available = True
            if re.fullmatch(r"workbin_detect_status\[\d+\]", label):
                available = True

    if not available:
        return _section("rcu", "RCU", available=False)
    summary = "已按说明书检查碰撞条/急停、安全 PLC、举升、转盘与 CTU 执行机构状态"
    return _section("rcu", "RCU", available=True, summary=summary, metrics=metrics, findings=findings)


def _check_localization(log: Any) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}
    available = False
    # 1) 说明书字段 car.* / pod.*（raw 单位：坐标 1/1000000 m，角度 1/1000°）
    doc_topic_schemas = [
        s
        for s in sorted(log.schemas.values(), key=lambda x: x.id)
        if {"x", "y", "theta"} <= set(s.labels) and s.name in ("car", "pod")
    ]
    for s in doc_topic_schemas:
        available = True
        labels = s.labels
        xi, yi, ti = labels.index("x"), labels.index("y"), labels.index("theta")
        prev_t: float | None = None
        prev_x = prev_y = prev_theta = 0.0
        max_theta_jump = 0.0
        max_xy_jump = 0.0
        first_theta_t = first_xy_t = None
        vals_theta: list[float] = []
        for _gi, t, vals in log.iter_topic(s.id):
            fx, fy, fth = float(vals[xi]), float(vals[yi]), float(vals[ti])
            vals_theta.append(fth)
            if prev_t is not None:
                dth = abs(_angle_delta(fth, prev_theta, 360000.0))
                dxy = max(abs(fx - prev_x), abs(fy - prev_y))
                if dth > max_theta_jump:
                    max_theta_jump = dth
                    if dth > 1000:
                        first_theta_t = t
                if dxy > max_xy_jump:
                    max_xy_jump = dxy
                    if dxy > 10000:
                        first_xy_t = t
            prev_t = t
            prev_x, prev_y, prev_theta = fx, fy, fth
        metrics[s.name] = {
            "samples": len(vals_theta),
            "theta_max_jump_deg": round(max_theta_jump / 1000, 3),
            "xy_max_jump_mm": round(max_xy_jump / 1000, 3),
            "theta_min": min(vals_theta) if vals_theta else None,
            "theta_max": max(vals_theta) if vals_theta else None,
        }
        if max_theta_jump > 1000:
            findings.append(
                _finding(
                    "alarm",
                    f"{s.name} 角度跳变超过 1°",
                    f"{s.name}.theta 相邻采样最大跳变 {max_theta_jump / 1000:.3f}°",
                    advice="说明书：入码角度跳变超过 1° 说明该点地码贴歪，检查并重新贴码。",
                    topic=s.name,
                    field="theta",
                    t=first_theta_t,
                    value=round(max_theta_jump / 1000, 3),
                )
            )
        if max_xy_jump > 10000:
            findings.append(
                _finding(
                    "alarm",
                    f"{s.name} 位置跳变超过 10 mm",
                    f"{s.name}.x/.y 相邻采样最大偏差 {max_xy_jump / 1000:.2f} mm",
                    advice="说明书：入码前后侧向偏差超过 10 mm 说明相机外参标定有误，重新标定外参。",
                    topic=s.name,
                    field="x / y",
                    t=first_xy_t,
                    value=round(max_xy_jump / 1000, 3),
                )
            )

    # 2) 二进制 car_odom 等价字段
    for s in sorted(log.schemas.values(), key=lambda x: x.id):
        if s.name != "car_odom" or "rbt.x" not in s.labels or "rbt.theta" not in s.labels:
            continue
        available = True
        labels = s.labels
        xi = labels.index("rbt.x")
        yi = labels.index("rbt.y") if "rbt.y" in labels else None
        ti = labels.index("rbt.theta")
        vi = labels.index("vel") if "vel" in labels else None
        oi = labels.index("omg") if "omg" in labels else None
        prev_theta: float | None = None
        max_theta_jump = 0.0
        first_theta_t = None
        xs: list[float] = []
        ys: list[float] = []
        vs: list[float] = []
        for _gi, t, vals in log.iter_topic(s.id):
            th = float(vals[ti])
            xs.append(float(vals[xi]))
            if yi is not None:
                ys.append(float(vals[yi]))
            if vi is not None:
                vs.append(float(vals[vi]))
            if prev_theta is not None:
                d = abs(_angle_delta(th, prev_theta, 360000.0))
                if d > max_theta_jump:
                    max_theta_jump = d
                    if d > 1000:
                        first_theta_t = t
            prev_theta = th
        metrics["car_odom"] = {
            "samples": len(xs),
            "x_mm_range": [round(min(xs), 3), round(max(xs), 3)] if xs else None,
            "y_mm_range": [round(min(ys), 3), round(max(ys), 3)] if ys else None,
            "vel_mm_s_range": [round(min(vs), 3), round(max(vs), 3)] if vs else None,
            "theta_max_jump_deg": round(max_theta_jump / 1000, 3),
        }
        if max_theta_jump > 1000:
            findings.append(
                _finding(
                    "alarm",
                    "car_odom 角度跳变超过 1°",
                    f"rbt.theta 相邻采样最大跳变 {max_theta_jump / 1000:.3f}°",
                    advice="说明书：扫码头入码角度跳变超过 1° 说明地码可能贴歪，检查对应点位地码。",
                    topic=s.name,
                    field="rbt.theta",
                    t=first_theta_t,
                    value=round(max_theta_jump / 1000, 3),
                )
            )

    # 3) pod 与 car 偏差（若有）
    car_odom_schemas = [s for s in doc_topic_schemas if s.name == "car"]
    pod_schemas = [s for s in doc_topic_schemas if s.name == "pod"]
    if car_odom_schemas and pod_schemas:
        car = car_odom_schemas[0]
        pod = pod_schemas[0]
        cl, pl = car.labels, pod.labels
        cxi, cyi = cl.index("x"), cl.index("y")
        pxi, pyi = pl.index("x"), pl.index("y")
        car_pts = [(t, float(v[cxi]), float(v[cyi])) for _gi, t, v in log.iter_topic(car.id) if t is not None]
        pod_pts = [(t, float(v[pxi]), float(v[pyi])) for _gi, t, v in log.iter_topic(pod.id) if t is not None]
        offsets_x: list[float] = []
        offsets_y: list[float] = []
        j = 0
        for t, cx, cy in car_pts:
            while j + 1 < len(pod_pts) and abs(pod_pts[j + 1][0] - t) <= abs(pod_pts[j][0] - t):
                j += 1
            if pod_pts and abs(pod_pts[j][0] - t) <= 0.05:
                offsets_x.append((pod_pts[j][1] - cx) / 1000.0)
                offsets_y.append((pod_pts[j][2] - cy) / 1000.0)
        if offsets_x:
            metrics["pod_minus_car_mm"] = {
                "x_range": [round(min(offsets_x), 3), round(max(offsets_x), 3)],
                "y_range": [round(min(offsets_y), 3), round(max(offsets_y), 3)],
                "samples": len(offsets_x),
            }

    if not available:
        return _section("localization", "定位库", available=False)
    summary = "已检查小车/货架定位、角度跳变与位置跳变"
    return _section("localization", "定位库", available=True, summary=summary, metrics=metrics, findings=findings)


def _check_motion(log: Any) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}
    available = False
    from util.codec.rcd_mapping import get_mapping

    mapping = get_mapping()
    # 查找 mc_tar / mc_lib 字段（文档命名或二进制代用字段）
    for s in sorted(log.schemas.values(), key=lambda x: x.id):
        labels = s.labels
        for label, enum_key, desc in (
            ("mode_car", "mc_lib_mode_car", "运动库运动状态"),
            ("mode_avoid", "mc_lib_mode_avoid", "运动库避障状态"),
            ("cmd_type", "motion_cmd_type", "运动任务命令类型"),
        ):
            if label not in labels:
                continue
            # 避免把无关的 cmd_type 误当运动命令类型（仅 mc_tar / decs_oup_cc_cmd / 文档 topic）
            if label == "cmd_type" and not (
                s.name in ("mc_tar", "decs_oup_cc_cmd") or "mc_tar" in s.name
            ):
                continue
            available = True
            ci = labels.index(label)
            counts: Counter = Counter()
            for _gi, _t, vals in log.iter_topic(s.id):
                counts[int(vals[ci])] += 1
            key = f"{s.name}.{label}"
            decoded: dict[str, Any] = {}
            for v, n in counts.items():
                ev = mapping.translate_value(f"{s.name}_{label}", v)
                if ev is None:
                    table = DOC_ENUMS.get(enum_key) or {}
                    ev = table.get(str(v), (str(v), "normal"))[0]
                decoded[str(v)] = {"text": ev, "count": n}
            metrics[key] = decoded
            if enum_key == "mc_lib_mode_avoid":
                blocked = sum(n for v, n in counts.items() if v in (5, 7, 55, 56, 57, 58))
                if blocked:
                    parts = []
                    for v in (5, 7, 55, 56, 57, 58):
                        if v in counts:
                            parts.append(f"{DOC_ENUMS[enum_key][str(v)][0]}×{counts[v]}")
                    findings.append(
                        _finding(
                            "alarm",
                            "运动库遇障",
                            f"{s.name}.mode_avoid 遇障采样：{'，'.join(parts)}",
                            advice="检查路径上障碍物、激光/雷达遮挡以及避障方案配置。",
                            topic=s.name,
                            field=label,
                        )
                    )
    # 文档字段名 mc_tar.cmd_type / mc_lib.mode_* 若以独立 schema 存在
    for schema_name, labels in (("mc_tar", ("cmd_type", "x_pos", "y_pos", "castor_dir", "shelf_dir")), ("mc_lib", ("mode_car", "mode_avoid"))):
        for s in sorted(log.schemas.values(), key=lambda x: x.id):
            if s.name == schema_name:
                available = True
                if schema_name == "mc_tar" and "cmd_type" in s.labels:
                    ci = s.labels.index("cmd_type")
                    counts = Counter()
                    for _gi, _t, vals in log.iter_topic(s.id):
                        counts[int(vals[ci])] += 1
                    metrics.setdefault("mc_tar.cmd_type", {})
                    for v, n in counts.items():
                        ev = mapping.translate_value("mc_tar_cmd_type", v)
                        metrics["mc_tar.cmd_type"][str(v)] = {
                            "text": ev or str(v),
                            "count": n,
                        }
    if not available:
        return _section("motion", "运动库", available=False)
    summary = "已检查运动任务命令、运动状态与避障状态"
    return _section("motion", "运动库", available=True, summary=summary, metrics=metrics, findings=findings)


def _check_sensing(log: Any) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}
    available = False
    for s in sorted(log.schemas.values(), key=lambda x: x.id):
        labels = s.labels
        # 兼容 decs_sens_inp（obs_num/top/bottom/left/right）与说明书 sens.*（obstacle_num/...）
        obstacle_key = "obs_num" if "obs_num" in labels else ("obstacle_num" if "obstacle_num" in labels else None)
        dist_keys = [k for k in ("top", "bottom", "left", "right") if k in labels]
        if obstacle_key is None and not dist_keys:
            continue
        available = True
        obs_vals: list[float] = []
        stats: dict[str, Any] = {}
        for _gi, _t, vals in _iter_rows(log, s):
            if obstacle_key is not None:
                try:
                    obs_vals.append(float(vals[obstacle_key]))
                except (TypeError, ValueError):
                    pass
            for k in dist_keys:
                st = stats.setdefault(k, {"samples": 0, "shielded": 0, "none": 0, "min": None})
                try:
                    v = float(vals[k])
                except (TypeError, ValueError):
                    continue
                st["samples"] += 1
                if v == 10009:
                    st["shielded"] += 1
                elif v == 10000:
                    st["none"] += 1
                else:
                    st["min"] = v if st["min"] is None else min(st["min"], v)
        metrics[s.name] = {
            "obstacle_num_max": max(obs_vals) if obs_vals else None,
            "obstacle_num_avg": round(sum(obs_vals) / len(obs_vals), 3) if obs_vals else None,
            "distances": stats,
        }
        for k, st in stats.items():
            if st["shielded"]:
                findings.append(
                    _finding(
                        "info",
                        f"{k} 方向避障被屏蔽",
                        f"{s.name}.{k} 有 {st['shielded']} 条采样为 10009（屏蔽）",
                        advice="确认该方向避障传感器被屏蔽是否符合当前运行工况。",
                        topic=s.name,
                        field=k,
                        value=10009,
                    )
                )
            if st["min"] is not None and st["min"] < 0:
                findings.append(
                    _finding(
                        "info",
                        f"{k} 方向障碍物距离为负",
                        f"{s.name}.{k} 最小距离 {st['min']:.1f} mm（障碍物已进入车体范围）",
                        advice="说明书：障碍物坐标系原点为车体中心，负值表示已越过 X/Y 轴进入车体侧；确认是否误检或真实逼近。",
                        topic=s.name,
                        field=k,
                        value=round(st["min"], 3),
                    )
                )
    # 说明书 sens_dgb[].src / 障碍包围盒
    for s in sorted(log.schemas.values(), key=lambda x: x.id):
        labels = set(s.labels)
        if not ({"x1", "x2", "y1", "y2"} <= labels or "src" in labels):
            continue
        if not (s.name.startswith("sens") or "sens_dgb" in s.name):
            continue
        available = True
        if {"x1", "x2", "y1", "y2"} <= labels:
            bad_x = bad_y = n = 0
            li = s.labels
            for _gi, _t, vals in log.iter_topic(s.id):
                n += 1
                if float(vals[li.index("x1")]) > float(vals[li.index("x2")]):
                    bad_x += 1
                if float(vals[li.index("y1")]) > float(vals[li.index("y2")]):
                    bad_y += 1
            metrics[f"{s.name}.bbox"] = {"samples": n, "x_order_invalid": bad_x, "y_order_invalid": bad_y}
            if bad_x or bad_y:
                findings.append(
                    _finding(
                        "info",
                        "障碍物包围盒坐标顺序异常",
                        f"{s.name} x1>x2 {bad_x} 次，y1>y2 {bad_y} 次（说明书要求 x1<x2、y1<y2）",
                        advice="检查感知库范围输出；正常情况下包围盒左上/右下坐标应满足 x1<x2、y1<y2。",
                        topic=s.name,
                    )
                )
        if "src" in labels:
            ci = s.labels.index("src")
            counts = Counter()
            for _gi, _t, vals in log.iter_topic(s.id):
                counts[int(vals[ci])] += 1
            metrics[f"{s.name}.src"] = {str(k): v for k, v in counts.items()}
    # sens.res0：3 表示动态进货架未开启成功
    for s in sorted(log.schemas.values(), key=lambda x: x.id):
        if "res0" not in s.labels or not (s.name.startswith("sens") or "sens" in s.name):
            continue
        ci = s.labels.index("res0")
        counts = Counter()
        for _gi, _t, vals in log.iter_topic(s.id):
            counts[int(vals[ci])] += 1
        if 3 in counts:
            available = True
            findings.append(
                _finding(
                    "alarm",
                    "动态进货架未开启成功",
                    f"{s.name}.res0=3 共 {counts[3]} 条采样",
                    advice="说明书：sens.res0 为 3 表示动态进货架未开启成功，检查动态进货架配置与使能状态。",
                    topic=s.name,
                    field="res0",
                    value=3,
                )
            )
    if not available:
        return _section("sensing", "感知库", available=False)
    summary = "已检查障碍物数量、四向障碍物距离、特殊值（10000/10009）与障碍物包围盒"
    return _section("sensing", "感知库", available=True, summary=summary, metrics=metrics, findings=findings)


_CHECKS = (
    ("gcode", "地码货码", _check_gcode),
    ("motor", "电机", _check_motor),
    ("rcu", "RCU", _check_rcu),
    ("localization", "定位库", _check_localization),
    ("motion", "运动库", _check_motion),
    ("sensing", "感知库", _check_sensing),
)

def run_doc_checks(log: Any) -> dict[str, Any]:
    """按《RCD 日志解析说明书》对日志做自检，返回分模块结果与扁平 finding 列表。"""
    sections: list[dict[str, Any]] = []
    for key, title, fn in _CHECKS:
        try:
            sections.append(fn(log))
        except Exception as e:  # 单个模块检查失败不影响其它模块
            sec = _section(key, title, available=False)
            sec["error"] = f"{type(e).__name__}: {e}"
            sections.append(sec)
    findings: list[dict[str, Any]] = []
    for sec in sections:
        for f in sec.get("findings") or []:
            f.setdefault("section", sec["key"])
            findings.append(f)
    findings.sort(key=lambda f: (-_severity(f.get("level", "info")), f.get("t") if f.get("t") is not None else -1.0))
    summary = {lv: sum(1 for f in findings if f.get("level") == lv) for lv in ("error", "alarm", "info")}
    return {
        "source": SOURCE_TITLE,
        "sections": sections,
        "findings": findings,
        "summary": summary,
    }