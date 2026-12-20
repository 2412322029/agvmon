"""AI 接口说明书：每个端点对 agvmon 现场运维到底意味着什么。

为什么需要这份表
================
FastAPI 自动生成的 summary 是从函数名派生的（``Find Tasks Detail Api``、``Stopagv``、
``Port``、``Fcanceltask``），对语言模型等于没有信息 —— 模型看不到"这个接口回答什么
问题、要什么参数、跟哪个接口搭配"，就只能到处试探着调，于是一句简单问题能烧十几轮。

这里的说明是**面向模型**写的：一句用途 + 什么时候该用 + 什么时候别用 + 搭配谁 +
需要什么前置状态。键可以是路径最后一段（``robot_detail``），也可以是完整路径
（多 router 有同名尾巴时用完整路径消歧）。

没写进来的接口仍然可调用（沿用 OpenAPI 的 summary/description），但不会进
``core`` 优先名单；纯前端管线接口标 ``hidden`` 后不出现在检索结果里。
"""

from __future__ import annotations

from typing import Any

# use    用途，一句话，直接进索引行
# when   什么问题该调它（给模型的判断依据）
# avoid  不要用它的场景 / 应该改用哪个接口
# needs  前置状态（需要先登录、先建 SSH 会话等）
# pair   常搭配的其他接口尾巴名
# core   现场问答高频接口，检索时优先、并进系统提示的对口表
# hidden 纯前端管线接口，不给模型检索
# risk   调用风险，写清楚会动到什么
DOCS: dict[str, dict[str, Any]] = {
    # ── 车辆实时状态（最常用的第一入口）──
    "robot_detail": {
        "use": "单台车的静态信息+实时状态：位置坐标、朝向、在线/离线、当前状态、机型、电量、装载",
        "when": "问'X 号车现在怎么样/在哪/为什么不在线'，先调这个",
        "avoid": "要看全部车辆概况用 get_agv_status；要看它在跑哪个任务用 find_tasks_detail",
        "pair": ["get_agv_status", "find_tasks_detail", "get_agv_path"],
        "core": True,
    },
    "get_agv_status": {
        "use": "全部（或指定）车辆的实时状态汇总，数据来自实时缓存",
        "when": "问'有几台车在线/都在干什么/整体情况'，一次就能拿到全量，别再逐台查",
        "avoid": "只关心一台车时直接用 robot_detail，更省；返回是数组，务必用 fields 收窄",
        "needs": "依赖实时数据进程在跑；数据可疑时先查 realtime_program_info",
        "pair": ["realtime_program_info", "get_valid_robot_num"],
        "core": True,
    },
    "get_valid_robot_num": {
        "use": "有效车辆数量（在线可调度台数）",
        "when": "只想知道'一共多少台车在跑'",
        "pair": ["get_agv_status"],
        "core": True,
    },
    "find_remove_agv": {
        "use": "被排除调度的车辆清单及排除原因",
        "when": "问'为什么某台车不参与调度/被剔除了'",
        "core": True,
    },
    "get_agv_path": {
        "use": "指定车辆当前规划的行驶路径点序列",
        "when": "问'车往哪走/路径是什么/是不是绕路'；排查车不动时和 robot_detail、find_tasks_detail 一起看",
        "needs": "需要 robot_id（车号）",
        "pair": ["robot_detail", "find_tasks_detail"],
        "core": True,
    },

    # ── 任务 ──
    "find_tasks_detail": {
        "use": "查 RCS 运输任务列表：任务号、类型、状态、起终点、车载具/货架、时间",
        "when": "问'某台车在跑什么任务/有没有排队任务/任务卡在哪'，按 robotCode 过滤；问'有没有异常任务'按 taskStatus 过滤",
        "avoid": "要看任务的子动作明细改用 find_sub_tasks_detail；这是 POST，参数放 body，全部可选，别一次不带任何过滤条件捞全量",
        "pair": ["find_sub_tasks_detail", "robot_detail", "move_task"],
        "core": True,
    },
    "find_sub_tasks_detail": {
        "use": "运输任务下的子任务（动作）明细与各自状态",
        "when": "已经知道任务号（trans_task_num），要看它具体卡在哪一步动作",
        "needs": "先有 trans_task_num（来自 find_tasks_detail 或 move_task）",
        "pair": ["find_tasks_detail"],
        "core": True,
    },
    "move_task": {
        "use": "本系统（地图页点击移动）最近给某台车下发的移动任务，只读",
        "when": "只关心'我们有没有让它移动过、那个移动任务还在不在'",
        "avoid": "RCS 业务运输任务用 find_tasks_detail，别把这个当任务列表",
        "pair": ["cancel_move_robot"],
        "core": True,
    },

    # ── RCS 4.x 任务派发（对应 Portal taskDispatch / amrControl）──
    "task_processes": {
        "use": "RCS「项目关注」流程列表：value=英文任务类型 key，name=中文名；生成任务的任务类型来源",
        "when": "要派发 RCS 业务任务、先确认有哪些任务类型时；结果缓存 1 天，可带 refresh=true 刷新",
        "pair": ["generate_task"],
    },
    "generate_task": {
        "use": "向 RCS 生成运输任务（schedule/submit）：任务类型 + 目标路线，站点编号用 6 位毫米地码",
        "when": "用户明确要求派单/生成 RCS 任务，且已确认任务类型、目标站点和车辆",
        "avoid": "只是让某台车去某个坐标用 move_robot；查已有任务用 find_tasks_detail",
        "needs": "先 task_processes 选任务类型；target_routes 的 SITE 编号为地码（{x_mm}{地图代码}{y_mm}）；指定 AMR 时 robot_code 传编号数组（最多 4 个），robot_type 自动取 ROBOTS",
        "risk": "直接创建现场运输任务，会占用车辆和站点资源",
        "pair": ["task_processes", "find_tasks_detail"],
    },
    "bind_storage_carrier": {
        "use": "存储对象（站点/仓位）与搬运对象（货架/托盘/料箱/物料）绑定或解绑，直接改 RCS 绑定关系",
        "when": "用户明确要求绑定/解绑，且已确认存储对象编号、搬运对象编号和绑定类型后",
        "needs": "invoke 取 BIND/UNBIND/UNION_BIND/UNION_UNBIND；SITE 的 slot_code 是地码；解绑时 carrier_code 可留空",
        "risk": "改动 RCS 现场绑定关系，可能与正在执行的任务冲突",
    },
    "getPort": {
        "use": "查询端口资源（bufferPort / machinePort）占用与分配情况",
        "when": "排查工作站/端口排队、任务分配到不了端口",
        "pair": ["wcs_task_state"],
    },
    "get_device_type_options": {
        "use": "设备类型字典（CMS 索引映射缓存），把 deviceType 代码翻译成名称",
        "when": "看不懂别的接口返回的 deviceType 数字时",
    },

    # ── 地图 / 调度环境 ──
    "/api/json_topology/list": {
        "use": "列出 RCS 4.x 地图（编码、名称），RCS 不可用时回退本地缓存",
        "when": "问'有哪些地图/当前地图是哪个'",
        "core": True,
    },
    "map_elements": {
        "use": "地图元素代码 → 名称字典（工作站、充电桩、路口等）",
        "when": "解读地图数据或返回里的元素代码时",
        "pair": ["/api/json_topology/list"],
    },
    "amr_types": {
        "use": "机型 → 名称/类别/长宽(mm)",
        "when": "把返回里的机型代码翻译成可读名称、或需要车体尺寸判断空间",
    },
    "get_block_cell_info": {
        "use": "当前封锁区域（禁行格）信息",
        "when": "问'有没有封锁区/为什么绕路/这块区域不能走'",
        "note": "封锁区按地图分别缓存，只返回 blockType=1 的区域。由前端手动刷新时通过 RCS 监控 UDP 采样并缓存，EXMQ MQTT 本身不含封锁区",
        "core": True,
    },
    "get_charge_info": {
        "use": "充电桩与充电状态信息",
        "when": "问'充电桩忙不忙/有没有在充电'",
        "core": True,
    },
    "maplist": {
        "use": "RCMS 侧地图列表",
        "avoid": "RCS 4.x 拓扑地图优先用 /api/json_topology/list",
    },
    "/api/map_topology/list": {
        "use": "旧 3.x XML 拓扑地图文件列表",
        "avoid": "现场是 RCS 4.x 时基本用不上",
    },

    # ── 日志分析 ──
    "/api/log_parser/agv_logs": {
        "use": "列出本地已下载/已解析的 AGV 日志文件名",
        "when": "要分析车端日志，先看本地有没有；后续 parse/search 都要用这里的文件名",
        "pair": ["/api/log_parser/agv_logs/parse", "/api/log_parser/agv_logs/search"],
        "core": True,
    },
    "/api/log_parser/agv_logs/parse": {
        "use": "解析单个 AGV 日志（下载记录里的 .log → 文本），返回 txt 路径与车号",
        "needs": "先有文件名（来自 agv_logs 列表）；body 直接传文件名字符串，不要包对象",
        "pair": ["/api/log_parser/agv_logs/search"],
        "core": True,
    },
    "/api/log_parser/agv_logs/batch_parse": {
        "use": "批量解析多个 AGV 日志（最多 5 个）",
        "needs": "body 直接传文件名数组",
    },
    "/api/log_parser/agv_logs/search": {
        "use": "在已解析的日志文本里按正则/关键词检索匹配行",
        "when": "定位报错、找某个时间点发生了什么 —— 这是查日志细节的主力接口",
        "needs": "先 parse，filenames 用解析出的 txt 路径",
        "pair": ["/api/log_parser/agv_logs/parse"],
        "core": True,
    },
    "/api/log_parser/agv_logs/ls": {
        "use": "列出某台车远程目录 /mnt/agv_log 下的日志文件",
        "needs": "ip_or_carid（车号或 IP）",
        "core": True,
    },
    "/api/log_parser/agv_logs/remote_files": {
        "use": "列出远程 AGV 上以 AGV_ 开头的日志文件，供选择下载",
        "needs": "body 直接传 ip 或 carid 字符串",
    },
    "/api/log_parser/agv_logs/pio": {
        "use": "下载并分析 AGV 的 PIO（进出站光电）结果",
        "when": "排查到不了站点、进出站判定异常",
        "needs": "ip_or_carid；结果通过 SSE 分步返回，模型侧拿到的是最终摘要",
    },
    "/api/log_parser/agv_logs/pio_local": {
        "use": "对本地已下载的日志做 PIO 分析",
        "needs": "body 传文件名数组",
    },
    "/api/log_parser/agv_logs/analyze_remote": {
        "use": "下载并执行 AGV 通用日志解析（潜伏/料箱机器人，包含任务、告警、状态、PIO、CTU 等）",
        "when": "排查 AGV 任务执行、告警、状态、PIO 信号、CTU 执行机构/识别举升问题",
        "needs": "ip_or_carid；结果通过 SSE 返回最终解析报告",
        "core": True,
    },
    "/api/log_parser/agv_logs/analyze_local": {
        "use": "对本地已下载的 AGV 日志执行通用日志解析（包含 PIO 信号）",
        "needs": "body 传 AGV_ 开头的日志文件名数组",
        "core": True,
    },
    "/api/log_parser/wcs_logs/files": {
        "use": "列出本地 wcslog 目录下的文件名",
        "pair": ["/api/log_parser/wcs_logs/parse"],
    },
    "/api/log_parser/wcs_logs/parse": {
        "use": "解析 WCS 日志，可按 shortcode/trayid/taskid/device_type 过滤",
        "when": "排查 WCS 侧任务/设备交互问题",
        "core": True,
    },
    "/api/log_parser/wcs_logs/batch_parse": {
        "use": "批量解析多个 WCS 日志文件",
    },
    "/api/log_parser/wcs_logs/remote": {
        "use": "分页列出远程 WCS 服务器上的 default.log 文件",
    },
    "/api/log_parser/clean/usage": {
        "use": "agvlog / wcslog 目录磁盘占用概览",
        "when": "问'日志占多少空间/要不要清理'",
    },
    "/api/log_parser/clean/{target}": {
        "use": "列出待清理目录里的文件（target 只能是 agvlog 或 wcslog），GET 只列不删",
        "avoid": "真正删除是同路径的 DELETE，属于危险操作，必须用户确认",
    },
    "agv_protocol": {
        "use": "解析一段 AGV-EQ 协议报文（传 data 与 type）",
        "when": "用户贴了一段报文让你解读",
    },

    # ── WCS ──
    "searchDeviceStatusInfo": {
        "use": "WCS 设备状态列表（提升机、门、输送线等外部设备）",
        "when": "问'WCS 设备有没有离线/故障'",
        "pair": ["wcs_task_state", "wcs_get_other_devices"],
        "core": True,
    },
    "wcs_task_state": {
        "use": "WCS 任务状态分页查询",
        "pair": ["searchDeviceStatusInfo"],
        "core": True,
    },
    "wcs_get_other_devices": {
        "use": "WCS 其他设备信息",
        "pair": ["searchDeviceStatusInfo"],
    },

    # ── 服务自身 ──
    "realtime_program_info": {
        "use": "实时数据进程（EXMQ/ZeroMQ/UDP）运行状态与信息",
        "when": "怀疑'数据是不是没刷新/实时监控没数据'，先查它再解释车辆状态",
        "core": True,
    },
    "/api/util/system": {
        "use": "服务器运行信息：平台、运行时长、进程与系统内存占用",
        "when": "问'服务本身状态/机器资源够不够'",
    },
    "/api/util/version": {
        "use": "后端版本号与构建信息",
        "when": "问'现在跑的什么版本'",
    },
    "/api/util/list": {
        "use": "列出上传目录下的文件",
        "when": "问'上传过什么文件'",
    },

    # ── 局域网 / 漫游 ──
    "/api/gossip/peers": {
        "use": "局域网内其他 agvmon 节点列表（主机名、IP、信号、版本）",
        "when": "问'有几台 agvmon/漫游节点在线'",
        "core": True,
    },
    "/api/gossip/local": {
        "use": "本节点信息（含已连接的 WebSocket 客户端）",
    },
    "bssid-map": {
        "use": "BSSID → 位置映射表，用于漫游定位",
        "avoid": "GET 读映射可以；POST/DELETE 改删属于写操作",
    },

    # ── SSH / 文件（需要已有连接）──
    "list_ssh": {
        "use": "列出当前已建立的 AGV SSH 连接（拿连接 id）",
        "when": "想用远程文件接口之前，必须先在这里确认有连接",
        "needs": "无连接时这些接口都调不动 —— 建连接是写操作，需要用户确认",
        "pair": ["list_dir", "remote_file_view"],
        "core": True,
    },
    "list_dir": {
        "use": "列出已连接 AGV 上的目录内容",
        "needs": "必须有已存在的 SSH 连接 id；没有就先 list_ssh 看有没有",
    },
    "remote_file_view": {
        "use": "读取 AGV 远程文件内容（可转文本）",
        "needs": "必须有 SSH 连接 id 和完整远程路径",
        "avoid": "不要用它在车上一通乱翻；用户指名要看哪个文件才调",
    },
    "download_info": {
        "use": "查看后台下载任务的进度信息",
    },

    # ── TCP 调试 ──
    "/api/tcp/sessions": {
        "use": "TCP 调试会话列表；GET 只读，POST 会新建并立即连接（写操作）",
        "when": "用户明确在做 TCP 报文调试时才涉及",
    },
    "/api/tcp/sessions/{session_id}": {
        "use": "单个 TCP 会话详情",
        "needs": "session_id 来自 GET /api/tcp/sessions",
    },
    "/api/tcp/sessions/{session_id}/log": {
        "use": "增量拉取会话收发记录（WebSocket 断开时的兜底）",
    },

    # ── Web Shell ──
    "/api/shell/sessions": {
        "use": "Web Shell 终端会话列表（GET 只读；创建/执行命令是写操作）",
        "avoid": "不要为了'看看'去创建 shell 会话；命令实际通过 WebSocket 执行，AI 也执行不了",
    },

    # ── 用户脚本 ──
    "/api/user-script": {
        "use": "用户自定义 Lua 脚本列表",
        "avoid": "执行脚本等于执行任意代码，属于危险操作，必须用户点名并确认",
    },
    "/api/user-script/runtime": {
        "use": "Lua 运行时信息与自检",
    },

    # ── 写操作：明确标注，但默认不该主动调 ──
    "move_robot": {
        "use": "向 RCS 4.x 下发移动任务（真的会让车动）",
        "avoid": "除非用户明确要求派车并确认，否则不要调用；先查清目标坐标和车辆现状",
        "risk": "直接影响现场设备",
        "needs": "amr_code + 目标坐标",
    },
    "cancel_move_robot": {
        "use": "取消本系统下发的移动任务",
        "risk": "会中断车辆当前动作",
    },
    "cancel_robot_task": {
        "use": "取消机器人当前任务(_cls结尾)（MonitorClient 同款 CANCEL_TASK_REQ，按实时任务号取消）",
        "avoid": "平台任务（任务号不以 _CLS 结尾）不能在监控客户端取消，改用 cancel_task_chain 走平台任务列表",
        "risk": "会中断车辆当前动作",
        "needs": "amr_code；可选 task_uid（不传取实时状态里的 task_uuid）",
        "pair": ["move_robot", "robot_detail"],
    },
    "stopagv": {
        "use": "停止指定车辆",
        "risk": "直接停车，影响现场运行",
        "avoid": "只在用户明确要求停车时调用",
    },
    "freeagv": {
        "use": "释放 AMR（RCS 4.x amrMeddle/freeAmr），结束车辆当前 action",
        "risk": "改变车辆调度状态",
        "needs": "amrcode（车号）；可选 map_code，不传则用配置里的地图代码",
    },
    "lift_amr": {
        "use": "顶升/放下货柜",
        "risk": "物理动作",
    },
    "cancel_task_chain": {
        "use": "取消 RCS 4.x 任务链：cancel_type=CANCEL 软取消(回区域)，DROP 强制取消",
        "risk": "影响业务任务",
        "needs": "task_chain_code；软取消需 area_code/return_task_type，强制取消需 reason",
    },
    "transport": {
        "use": "由缓存端口生成 cmsindexmap（配置重建动作）",
        "risk": "影响调度配置",
    },
    "saveport": {
        "use": "保存 bufferPort / machinePort 到缓存",
        "risk": "改配置",
    },
    "rm_tdcl": {
        "use": "删除 AGV 上的 yuv/tdcl 文件",
        "risk": "删数据，不可恢复",
    },
    "/api/agv/connect": {
        "use": "建立到某台 AGV 的 SSH 连接",
        "risk": "开远程通道",
    },
    "/api/agv/disconnect": {
        "use": "断开 AGV SSH 连接",
        "risk": "会影响正在使用同一连接的人",
    },
    "/api/rcms/start_realtime_map_update": {
        "use": "启动实时数据进程",
        "risk": "启停后台服务",
    },
    "/api/rcms/stop_realtime_map_update": {
        "use": "停止实时数据进程",
        "risk": "停了之后车辆状态就不再刷新",
    },
    "/api/rcms/add_exception_logs": {
        "use": "新增一条异常记录",
        "risk": "写业务数据",
    },
    "/api/gossip/notify": {
        "use": "向局域网所有 agvmon 节点广播通知",
        "risk": "会打扰别人",
    },
    "/api/update/apply": {
        "use": "应用更新包并重启服务",
        "risk": "中断服务",
    },
    "/api/util/delete": {
        "use": "删除上传目录里的文件",
        "risk": "删数据",
    },
}

# 纯前端管线接口：不给模型检索（仍然可调用，但没必要出现在候选里）
HIDDEN_PATHS = (
    "*/background/settings", "*/shell/status", "*/update/status", "*/update/check",
    "*/agv/decode_*", "*/decode_remote_dmdtx_file", "*/castor_cam_get_yuv",
    "*/rcms/genmap", "*/log_parser/wcs_logs/logbak/*", "*/expire/*",
    "*/user-script", "*/user-script/", "*/user-script/*", "*/runtime",
)

# RCS 3.x 遗留接口：现场是 4.x 时这些不该出现在候选里（用户实测反馈模型会去调
# /api/map_topology/list 这种 3.x XML 地图接口来回答"有哪些地图"）。
# [ai] legacy_apis = true 时才放出来。
LEGACY_PATHS = (
    "*/map_topology/*", "*/rcms/genmap", "*/rcms/build_from_raw", "*/rcms/build_from_cache",
    "*/rcms/zeromq_program_info", "*/rcms/start_zeromq_map_update", "*/rcms/stop_zeromq_map_update",
    "*/rcs_web/login2",
)

# 系统提示里的"问题 → 对口接口"表，从 DOCS 的 core 项里挑最常问的写成定式
PLAYBOOK = (
    "- 某台车现在什么样 / 在不在线 / 在哪 → GET /api/rcs_web/robot_detail?amr_code=车号\n"
    "- 全部车辆概况、有几台在线 → POST /api/rcs_web/get_agv_status（带 fields 收窄）\n"
    "- 车为什么不动 → robot_detail + POST find_tasks_detail(robotCode) + GET get_agv_path(robot_id)"
    " + POST exception_logs/query(agv_id)，必要时再查 realtime_program_info 确认数据在刷新\n"
    "- 任务跑到哪一步了 → find_tasks_detail 拿任务号 → find_sub_tasks_detail(trans_task_num)\n"
    "- 派发 RCS 业务任务 → 先 task_processes 选任务类型 → generate_task（站点编号用 6 位毫米地码）；"
    "绑定/解绑存储对象用 bind_storage_carrier；这些都是危险写接口，先复述参数并让用户确认\n"
    "- 最近有什么异常 / 故障统计 → POST /api/rcms/exception_logs/query\n"
    "- 有没有封锁区、为什么绕路 → GET /api/rcms/get_block_cell_info\n"
    "- 充电桩情况 → GET /api/rcms/get_charge_info\n"
    "- 地图有哪些、元素代码什么意思 → /api/json_topology/list + /api/json_topology/map_elements\n"
    "- WCS 设备离线故障 → GET /api/wcs/searchDeviceStatusInfo；WCS 任务 → POST wcs_task_state\n"
    "- 车端日志报错 → /api/log_parser/agv_logs 看有没有 → parse → search 找关键词\n"
    "- 实时数据没刷新/监控没数字 → GET /api/rcms/realtime_program_info\n"
    "- 远程看车上文件 → 先 GET /api/agv/list_ssh 确认有连接，再用 list_dir / remote_file_view\n"
)


def docs_for(path: str, method: str = "") -> dict[str, Any]:
    """按完整路径（含 "/api/" 前缀）或路径最后一段查说明。"""
    exact = DOCS.get(path) or DOCS.get(path.rstrip("/"))
    if exact:
        return exact
    tail = path.rstrip("/").rsplit("/", 1)[-1]
    return DOCS.get(tail) or {}
