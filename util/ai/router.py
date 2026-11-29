"""提问分流：这句话到底要不要查本系统。

为什么不在系统提示里再叮嘱一句：实测叮嘱治不了这个。模型手里有 ``call_api``、
又被要求"结论必须来自接口返回"，于是任何问题它都会找个 why 去调一个接口——
问"今天天气"也能拐到 ``/api/rcms/realtime_program_info``，白跑两三轮还把
真正的问题挡在后面。所以把约束做成结构性的：**闲聊态不暴露 ``call_api``**。

判据是词表，故意宁滥勿漏：
- 漏判成闲聊（该查的没查）→ 模型只能说"这个得查系统"，用户重问一句就好；
- 误判成平台（不该查的查了）→ 就是现在这个毛病。
所以只要沾上平台词就走平台态，代价只是维持现状。

漏判还有一层兜底：闲聊态仍留 ``search_apis``。模型一调它，就说明它认为这是
本系统的问题，``loop`` 会当场切成平台态，把完整工具还给它。

新增接口/新业务词之后，往 ``PLATFORM_WORDS`` 里补词即可，不用动分流逻辑。
"""

from __future__ import annotations

# 平台词：车/任务/异常/地图/充电/设备/日志/接口 这些现场一定会出现的名词，
# 加上"查一下/看一下"这类只有在问系统时才会出现的动词短语。
PLATFORM_WORDS: tuple[str, ...] = (
    # 车与任务
    "车", "车辆", "车号", "车端", "任务", "订单", "搬运", "调度", "派车", "避障",
    # 状态与告警
    "异常", "故障", "告警", "报警", "离线", "在线", "电量", "充电", "桩", "巡检",
    # 地图与位置
    "地图", "拓扑", "元素", "区域", "封锁", "封区", "绕路", "路径", "坐标", "库位",
    "货架", "工位", "站点",
    # 数据链路
    "接口", "上游", "联调", "实时", "刷新", "日志", "报错", "程序版本",
    # 动词短语（只在问系统时出现）
    "查一下", "查下", "查查", "看一下", "看下", "调一下", "调下",
    # 英文/协议名
    "agv", "amr", "rcs", "rcms", "wcs", "ssh", "tcp", "gossip", "robot", "task",
    "websocket",
)

# 追问：上一句已经在平台态时，"那 3 号呢""它还不动"这种指代句不该被踢回闲聊。
# 只用句首指代/疑问词，**不看长度**——"今天天气怎么样"也很短，但它确实是闲聊。
_FOLLOW_UP_LEADS: tuple[str, ...] = (
    "那", "还", "它", "他", "这", "再", "然后", "呢", "继续", "为什么", "怎么",
)


def looks_platform(text: str) -> bool:
    """句子里有没有平台词（大小写不敏感，中文直接子串）。"""
    low = (text or "").lower()
    return any(w in low for w in PLATFORM_WORDS)


def _is_follow_up(text: str) -> bool:
    t = (text or "").strip()
    return bool(t) and t.startswith(_FOLLOW_UP_LEADS)


def route(text: str, *, prev_mode: str = "") -> str:
    """返回 ``"platform"`` 或 ``"chat"``。

    ``prev_mode`` 只用来接住追问，不做会话级粘性——否则一旦问过平台问题，
    后面所有闲聊又都要背着全套工具，等于没改。
    """
    if looks_platform(text):
        return "platform"
    if prev_mode == "platform" and _is_follow_up(text):
        return "platform"
    return "chat"
