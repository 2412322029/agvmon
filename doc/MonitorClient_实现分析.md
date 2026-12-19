# MonitorClient 监控客户端：协议与功能分析（Python 实现导向）

> 分析对象：`D:\24123\Desktop\hik\monew\RunMonitor\MonitorClient.exe`（实测 4.4.2.7547 Build 20260806103358）
> 配套资料：`D:\24123\Desktop\hik\cfg\mon\MC组件--监控客户端.md`（功能面，偏 4.4.5）、`调查结果.md`、`1.pcapng`、`log/{trace,debug,info}/mc.*.log`、`MapCache/`
> 目的：为用 Python（例如 agvmon）复刻「登录 → 订阅实时数据 → 维护状态 → 展示/查询 → 下发控制」全链路提供可落地的协议与模块设计依据。
> 标注约定：**【实测】**＝从本机日志/抓包/二进制验证；**【文档】**＝来自 MC 组件文档；**【待确认】**＝需现场抓一次包或对照 4.4.5 二进制确认。

---

## 0. 结论摘要（先看这几条）

1. **三条通道各司其职**：
   - **HTTP REST（HTTPS）**：统一认证 `/unify/basic/api/unify/*`；平台业务 `/rcs/rcms/web/clientService/*`（RCMS）与 `/rcs/rtas/web/clientService/*`（RTAS）；RCS 老控制通道 `/rcs/services/svrTransparent`（XML）；路径检查 `/rcs/agvPathCheck`。
   - **UDP（默认，`param_setup.xml` 的 `RcsPubType=udp`）**：RCS 实时推送 `RCS$` 二进制包（默认端口 8990），AMS 告警 XML 包。ZMQ 已停用，只余 UDP / MQTT 二选一。
   - **MQTT（EMQX）**：平台资源通知（`/rcms/monitor/resource`、`/rtas/status/info`）、告警（`AMS_PUBLISH_ALARM`）；当 `RcsPubType=mqtt` 时还承载 RCS 的 12 条 PB 主题 + 6 条 JSON 主题。
2. **登录三步**：`GET challengeCode?purpose=0&username=..&clientType=monitor` → `POST token`（或统一 `/login`，见 3.1）→ 拿到 `token` 后所有 REST 带 `Authorization: Bearer <token>`（旧架构 `monitor <token>`）；统一架构每 20 s `POST /unify/basic/api/unify/keepalive?renew=true`。Token 失效码 `0x00000010` / HTTP 401。
3. **RCS$ 协议**：80 字节包头 + protobuf 消息体（本机 4.4.2 抓包实测布局，与文档 4.4.5 的 72 字节表不同，见 §4.2）。消息体是 envelope：`field1 = map_code(string)`，其后按类型定义字段。
4. **关键纠正（对现有文档与 agvmon 实现都适用）**：报文中所谓“坐标是真实值的 2 倍 / 0.5mm 单位”**其实是 protobuf `sint32` 的 zigzag 编码**（正数 v→2v；负数 v→2|v|-1），不是统一乘 2。因此：
   - 正数：`raw/2` 与 zigzag 解码等价；
   - **负数会错**：例如 `theta = -90` 编码为 `179`，`/2` 得到 `+90`；`robot_id = -1` 编码为 `1`，`/2` 得到 `0`。必须用 `(v >> 1) ^ -(v & 1)` 解码。
   - 同类 zigzag 字段：`robot_id`、`pos_x/pos_y/height/direction/speed/status/battery_*`、`theta/theta_end`、`tgt_x/tgt_y`、`congestion_root_amr_id`（-1）、`union_bind_robot_status`（-1）、`block_type`、`form/length/width` 等。
5. **报文里的 `len`（偏移 18，u16 BE）= 整个 UDP 包长度（含包头）**，不是 body 长度【实测 375/375 包相等】。
6. **PID 与版本**：本机二进制是 4.4.2（20260806），文档描述 4.4.5（20261202）。二者接口/主题基本同构；4.4.5 的包头布局（§4.2）与部分字段需按新版二进制再核对。

---

## 1. 组件结构

| 文件 | 作用 |
| --- | --- |
| `MonitorClient.exe` | Qt5 主程序：界面、控制器、协议解析（`CRcsUdp2000`、`CAmsMgr`、`CMqttMgr`、`CUdpObj` 等） |
| `MonitorClientWebServer.dll` | RCMS/RTAS/统一认证 REST 封装与 JSON 解析（`CWebserverRcms::*`） |
| `MonitorClientRcsServer.dll` | RCS 控制 REST 封装（`CRcsServerRest::SvrTransparent` 等，旧 XML 透明通道） |
| `MqttSDK.dll` | MQTT 客户端封装（Paho 风格） |
| `EMapModuleWidget.dll` | 地图引擎（场景/图层/图元） |
| `RcdCore.dll` / `MonitorPlayer.exe` | `.rcd`（SQLite）录制与独立回放 |
| `GenerateImage.exe` | SLAM 原始数据转 PNG+XML 底图 |
| `Base.dll` | 日志、MD5/SHA256/SHA512、AES/Identify 加密、XML、压缩 |

**运行参数**（exe 同目录 `param_setup.xml`，启动读取；改文件即改默认）：
`RcsPubType`(udp/mqtt)、`CurMap`(上次地图)、`AlarmTip`(0/1/2)、`AlarmSound`(0/1/2)、`TTS`、`AlarmClearTime`(单位**分钟**，默认 5，≤0 当 30)、`AutoRecord`、`VedioSavePath`、`DiskCapacityLimit`、`RecordStayDay`、`MinuteCreateRcd`(30)、`Language`、`OpsPort`(8001) 等。

**配置落盘**：`login.dat`（加密 XML，账号/上次地图/系统模式）、`Config/param_config.ini`（`[rcs_socket] mode` 实际不生效；`[camera_params]` 生效）、`Config/*.xml|json`、`MapCache/<平台IP>/<mapCode>.json`。

---

## 2. 数据流与刷新节奏

```
统一认证/平台 REST ─┐
RCS UDP RCS$/MQTT PB ─┼→ 逻辑层解析(领域结构) → 控制层(快照+定时) → 界面/地图
AMS UDP XML/MQTT JSON ─┘                                   └→ RCD 录像(SQLite)
```

| 环节 | 周期【文档】 | 说明 |
| --- | --- | --- |
| 设备图元刷新 | 200 ms | 从设备哈希取快照 |
| 任务列表快照 | 500 ms | |
| 预调度 | 1 s | |
| 列表/告警图标 | 600 ms | |
| 看板统计 | 2 s（仅看板页激活时） | 订单/仓位另每 60 拍≈2 min 调一次平台 |
| 离线/任务超时清理 | 10 s | 10 s 无消息设备判离线(`iStatus=-1`)并移出地图；任务清超时 |
| 封锁区超时清理 | 1 s 扫描，>5 s 未刷新删除 | 所以 RCS 必须 ≤5 s 重发一次 |
| 充电桩清理 | 2 min | |
| 点位/货架基础信息 | 5 min | |
| 告警本地清理 | `AlarmClearTime` 分钟 | 到期置 End、停语音 |
| RCD 帧 | 500 ms/帧，每 10 帧全帧 | 帧时间 = 开始时间 + 帧号×500ms |

---

## 3. HTTP REST 层

### 3.1 登录与会话（【实测】日志 + HAR + 二进制字符串）

**公共请求头**：`Content-Type: application/json`、`Authorization: Bearer <token>`（无 token 为 `Bearer null`；旧架构 `monitor <token>`）、`x-lr-source: monitor`、`X-lr-lang`、`Accept-Language: zh-CN|zh-TW|en-US|ja-JP`。

**统一认证流程**（`/unify/basic/api/unify`）：

1. 取挑战码：
   ```
   GET /unify/basic/api/unify/challengeCode?purpose=0&username=<user>&clientType=monitor
   → {"code":"0","data":{"codeId":"MfEgR41INtpefTAw","salt":"o3yOMxlglkUuMdzPX1rukzFaRAAkkZn5","authId":"cf671bfd...","newSalt":null},"success":true}
   ```
   Har 中 Web 端为 `GET .../challengeCode?username=admin&clientType=web&purpose=0`。
2. 计算摘要并登录。Web 端（HAR 实测）：
   ```
   POST /unify/basic/api/unify/login
   {"username":"admin","password":"<64位HEX>","captchaCode":"","clientType":"web",
    "loginMethod":"0","longPwd":"<128位HEX>","authId":"<challenge.authId>"}
   ```
   - `longPwd` 是密码的 SHA512（128 hex）。
   - `password` 是加盐挑战摘要：文档描述为「先 SHA256(密码+盐值)，再与 codeId 组合做一次 SHA256」；本机 `Base.dll` 导出 `StrSHA256/StrSHA512`。**确切拼接/大小写格式【待确认】**（不建议暴力猜测线上密码；用测试账号或 4.4.5 反汇编确认）。
   - 客户端 `clientType=monitor`，二进制中登录字段名：`username/password/longPwd/authId/clientType/captchaCode/otpKey/qrCode/forceLogin/codeId`；路径字符串同时出现 `/token` 与 `/login`（`GetTokenUnify`）。**monitor 端调用的是 `/token` 还是 `/login` 需抓一次 HTTPS 确认**【待确认】。
   - 响应：`{"code":"0","data":{"username":"admin","token":"a9c65f...","expireMinutes":14400,"pwdValidDays":9956,"needModifyPwd":false,"needBindOtp":false,"needOtpCode":false,...},"success":true}`。失败如 `{"code":"0x00105100","message":"用户名或密码错误[剩余尝试8次]"}`。
3. 需要时：`GET /captchaCode?...&clientType=monitor`（图形码，返回 `qsCaptchaBase64`）、`/otpQRcode`、`/verifyOtp`、`/resetPwd`、`/logout`。
4. 会话续期（统一架构）：`POST /unify/basic/api/unify/keepalive?renew=true`，每 20 s；连续失败 >6 次或 `success=false`/空体 → 置失效。**统一架构下不要跑旧心跳**，否则旧心跳返回的短时 token 会覆盖统一 token 导致 ~1 分钟后全部 401。
5. 旧架构心跳：`GET {clientService}/heartbeat`，每 60 s，`token` 字段刷新本地 token。
6. 登录后初始化序列【实测 info 日志】：
   `findElcMapAuthCodeByName?userName=`（地图权限码，`ALL`＝全部）→ `findAllRcsList`（服务表，取 `serverType=="1"` 的 RCS）→ `findElcMapListByRcsCode?rcsCode=<code>` → `getSystemConfig` → `getMonitorAuthCodeByName`（控制权限码）→ `findAmrListByMapCode`、`findAmrTypeList`、`findAlarmTypeList`、`getAmrStatusInfos`、`getVehicleInfo`、`getDynamicConfigData`、`findAllWcsList`、`findAllIpRouteList`、`getLang`、`getMqttConfig` 等。

**响应包络**：`{"code":"0","errorCode":"0x0000-0000-0000-0000","message":"成功","data":...,"success":true}`；成功码 `"0"`；`0x00009901` 调用过频（客户端重试）；`0x00000010` token 失效；平台未实现接口返回如 `0x00000007 接口不存在`。REST 默认超时 5000 ms，RCS 控制 30000 ms【文档】。

### 3.2 主要 REST 接口清单

> 基址：RCMS = `/rcs/rcms/web/clientService`，RTAS = `/rcs/rtas/web/clientService`，统一认证 = `/unify/basic/api/unify`，运维 = `/unify/ops`。空 body 走 GET 也可 POST；下表“基址”列按文档与二进制路径字符串推断，个别【待确认】。

**系统 / 基础数据（RCMS 为主）**

| 路径 | 方法/入参 | 返回要点【实测】 |
| --- | --- | --- |
| `/getSystemConfig` | GET | `data.{rmqInfo, mqttInfo{mqttAddress,ip,wsport,username,password(eyJ..),topicInfo{rcmsMonitorTopic:"/rcms/monitor/resource",rtasTopic:"/rtas/status/info"}}, capInfo.msgPubType:"EMQX", version:"V4.4.2"}` |
| `/getLang` | | 语言包/字典 |
| `/getMonitorAuthCodeByName?userName=` | | `data:[{authCode:"9001"...}]` 权限码列表 |
| `/findElcMapAuthCodeByName?userName=` | | `data:[{"mapCode":"BB"}]` 地图权限 |
| `/findAllRcsList` | GET 空 body | `data:[{serverCode:"rcs1",serverName:"RCS1",serverType:"1",ip:"rcs1.default",port:"8994",restPort:"8994",mappingIp:"192.168.6.23",robotMessagePort:"8988",pubPort:"8990"}, {serverCode:"rams",serverType:"2",...}]`；**`pubPort` 即 RCS UDP 发布端口，`mappingIp` 是客户端可访问地址** |
| `/findElcMapListByRcsCode?rcsCode=rcs1` | GET | `data:[{mapCode,mapName,rowCount,width,height,version,createTime,refreshMap,slamMapIds,slamMapList,navType,carrierDirConf,...}]` |
| `/findMapContent` / `/findCompressMap` | `{mapCode,...}` | 地图内容 JSON（见 §8.1）；压缩接口返回 Base64+zlib；过频(`0x00009901`)随机 10–30 ms 重试 ≤10 次再回退普通接口 |
| `/findAmrListByMapCode` | | 设备台账：`amrCode,amrName,typeCode,amrTypeCode,amrCategory("10"),amrCategoryValue("LMR"),subCategory,orgCode,mapCode,currentMapCode,navType,status,...` |
| `/findAmrTypeList` | | 车型：`amrTypeCode,amrTypeName,amrCategory(10/20/30/40/60),amrCategoryValue(LMR/CMR/FMR/CTU/TRAC),length,width,height,loadCapacity,allDirFlag,extendFieldParam{...},defaultFlag,enableFlag`（客户端按车型选车图标） |
| `/findAlarmTypeList` | | 两级字典：`[{code:51,name:"可用性检查",typeCode:2,solution:"",children:[{code, name, typeCode, solution, children}]}]` |
| `/getAmrStatusInfos` | | 执行状态字典：`[{code:"1",name:"任务完成",type:"1",abnormal:"0"},...]`；`abnormal=="1"` 即异常状态区间 |
| `/getDynamicConfigData` | | 点位类型字典 `[{value:"11",name:"充电桩"},...]` |
| `/getVehicleInfo` / `/findCarrierTypeInfoList` | | 载具类型（POD/RACK/BOX/PALLET/MAT 等） |
| `/getAllThirdDeviceInfo` | | 第三方设备 |
| `/getMapQuality` | | 地图质量 |
| `/findAllWcsList` / `/findAllIpRouteList` | | WCS / 路由 |
| `/processDefinitionColorList` | | CTU 任务状态配色 |
| `/getCmsSystemTime` | | 用于告警时长校正的服务器时间差【文档】 |

**地图/场景要素（RCMS/RTAS 混用）**

| 路径 | 入参【实测】 | 返回 |
| --- | --- | --- |
| `/siteList` | `{"currentPage":1,"hasCarrier":"0","mapCode":"BB","pageSize":10000}` | `{"total":3357,"data":[{mapCode,cooX:"409275.0",cooY:"398835.0",uuid:"BB60787",siteCode:"0409275BB0398835",siteName,areaCode,indLock,lockSource,carrierList:[],holder,enableFlag}],"code":"0","message":"成功","totalPage":1}` |
| `/binList` | `{"binCategory":"P","currentPage":1,"mapCode":"BB","pageSize":10000}` | `{"total":6,"data":[{storageCode:"100001",storageType:"3",binCategory:"P",binList:[{binCode,binType,rowCount,colCount,layerCount,cooX,cooY,cooZ,binStatus,capacity,...}]}]}` |
| `/getPickStationList` | | 拣选站 |
| `/getDoorInfo` | | 自动门（本部署返回 `[]`） |
| `/getAllHighPodBase` | | 高位货架 |
| `/getVmbgFile` | | 虚拟背景文件（`[]`） |
| `/getShareMapInfoByMapCode` | `{mapCode,type}` | `data:{mapCode,type,content}`；`type="0"` 空、`type="1"` 为 XML `<MapRetCfg>…`（预设封锁区/背景） |
| `/updateShareMapInfos` | `{mapCode,type,content,...}` | 保存预设封锁区/背景/监控点；空 content 会清库 |
| `/listSlamMap` | `{"elcMapCode":"BB"}` | SLAM 地图列表 |
| `/downloadSlamMap` | | SLAM 原始文件（Base64）→ 本地 `GenerateImage.exe` 转 PNG+XML |
| `/getAllThirdDeviceInfo` | | 外设状态 |
| `/findChannelList?mapCode=` | GET | 维保区选区的通道 |
| `/getMqttConfig`（`/rcs/rtas/web/client/getMqttConfig`） | | `data:{mqttAddress:"emqx-listeners.middleware:1883",ip:"192.168.6.21",wsport:"32107",username:"robot_server",password:"<JWT>"}`（password 为 JWT，`bJwt` 真时不做 Base64 解码） |
| `/transmission` | `{thirdAppCode,thirdMethod,data}` | 透传（路径检查、地图质量分析等） |

**任务/控制/维保（RTAS 为主）**

| 路径 | 说明 |
| --- | --- |
| `/taskList` | 平台任务列表（500 ms 轮询快照）：见 §6.4 字段 |
| `/amrControl` | 统一控制入口（详见 §7）；Web 端同构路径为 `/amrControlBS` |
| `/excludeAmr` | 排除/取消排除/移除（见 §7.2） |
| `/replaceAgv` | 换车：子任务号、目标设备、地图、重发起点(坐标或仓位) |
| `/areaLock` | 区域封锁（见 §7.3） |
| `/areaHoming` | 归位：调度区域、车型、行为、超时、上电时间 |
| `/cancelSubTask` | 子任务级取消（`taskCode,subTaskCode,cancelType,rtasTopic,subTaskNodeDataList,subTaskType,subTaskTypeStr`） |
| `/analyzeTask` | 任务分析（根因/建议） |
| `/listMaintenanceArea`、`/addTempMaintenanceArea`、`/deleteTempMaintenanceArea`、`/enableMaintenanceArea`、`/stuExceptionHandle` | 维保区查询/增删/启停、STU 异常处理 |
| `/stationCompletePlan/page|add|delete|enable`（RCMS） | 工作台收工方案 |
| `/carrier/query` | 载具/仓位查询 |
| `/rcs/agvPathCheck` 或经 `/transmission` | 路径连通性：`{mapCode,amrCode/设备号, 点坐标数组}` → `{result:"-2028"|"1", error_point:[{x,y}]}`（V410 以下直连 RCS，以上经平台转发） |
| `/rcs/rcms/web/server/rcsAnalyse...`、`/rcs/analysis/task/...` | AMR 分析（按需） |
| `/rcms/services/rest/hikRpcService/{genAgvSchedulingTask,bindPodAndBerth,freePod,freeRobot,continueTask}` | RCSLite 调度接口（平台支持时） |
| `/wcs/api/services/rest/mc/taskState` | WCS 任务状态 |
| `/unify/ops/api/clientPackage/queryClientUpdateInfo?componentFlags=mc` | 升级检查 |

### 3.3 RCS 老控制通道（`MonitorClientRcsServer.dll`）

`POST {http(s)}://<rcs>:<ctrlPort>/rcs/services/svrTransparent`，`Content-Type: application/json`，body 为 XML 字符串（`<?xml version="1.0" encoding="UTF-8" ?><Message>...`），`ReqCode` 取值在二进制中可见：
`STOP_ROBOT_REQ`、`RESUME_ROBOT_REQ`、`STOP_ROBOT_REQ`、`TAKE_OFFLINE`、`ROBOT_EXCLUDE_REQ`、`ROBOT_EXCLUDE_REQ`、`CHARGE_EXCLUDE_REQ`、`EXECUTE_REQ`(子任务 MOVE_ROBOT)、`MOVE_ROBOT_DIRECT_REQ`、`DYNAMICK_BLOCK_PATH` 等；字段含 `Type/MapCode/Count/Robot/Exclude/ChargePos/Seq/Action/RobotId/Task/SubTask/SubTaskType/Direction` 等。
返回语义【文档】：网络层在 HTTP 成功时反而返回 `-1000`（名为“网络请求失败”的常量），业务成功返回 `-1`、网络失败 `-1000`。当前版本主路径已迁到 RTAS JSON `amrControl`，老通道仅作兼容。

### 3.4 运维升级（可暂不复刻）

`/unify/ops/api/clientPackage/queryClientUpdateInfo?componentFlags=mc` → 版本/补丁信息 → 下载 zip → 比对 `filelist.update` 的 MD5 → `Update.exe Version_x <0|1|2>` 自替换；全量升级删除白名单（`Update.exe/Backup/Temp/param_setup.xml/login.dat/log`）以外文件。

---

## 4. UDP RCS 实时推送（`RCS$`）

### 4.1 注册（【实测】pcap）

- 客户端以**源端口 = 接收端口**的 UDP socket 向 `RCS IP:8990` 发送 72 字节注册包，随后 RCS 把 `RCS$` 报文推回该源端口：
  ```
  00..03: 07 00 00 00                     # u32 LE = 7（命令/长度，按抓包原样）
  04..39: 36 字节 UUID 大写字符串（如 78B5DE4D-E91C-4FF9-9748-9DE73752AF37）
  40..71: 32 字节 0x00 填充
  ```
- 抓包中同一注册包还周期性发往平台 `192.168.6.21:32076`（18 次）；发往 RCS 8990 每约 11 s 一次（52942 端口 6 次），socket 重建后换源端口（63440）继续注册。**实现要点：复用同一个 UUID；每 ~10 s 重发注册；绑定固定源端口**。
- 注册目标取自 `findAllRcsList`：`serverType=="1"` 的 `mappingIp` + `pubPort`（RCMS≥V410 用 mappingIp，更早用内网 ip）。AMS 告警同样走 UDP，目标为 AMS 服务地址与端口（本机样本 `rams` 服务 `robotMessagePort 32075/pubPort 32076`【待确认具体用途】）。

### 4.2 包头（本机 4.4.2 实测 80 字节）

| 偏移 | 长度 | 含义 | 实测示例 |
| --- | --- | --- | --- |
| 0 | 4 | magic `"RCS$"` | `52 43 53 24` |
| 4 | 1 | 版本 `2` | `02`；5–7 保留 0（整体也像 u32 LE=2） |
| 8 | 8 | 地图编号，NUL 填充 | `42 42 00 …` = `"BB"` |
| 16 | 2 | 消息类型，u16 BE | `00 03` = 3 |
| 18 | 2 | **整包总长度（含头），u16 BE** | `00 6f` 与 `len(pkt)=111` 全量吻合 |
| 20 | 8 | 全 0（预留/序号占位） | |
| 28 | 4 | 流/会话标识，u32 BE | `00 01 1b f6`、`00 00 8d fc` |
| 32 | 8 | `01 00 00 00 00 00 00 00`（首字节为 body 格式=1 PROTOBUF；其余 0） | |
| 40 | 2 | 时间戳长度，u16 BE = 6 | `00 06` |
| 42 | 6 | 6 字节时间戳/序号（服务器侧递增计数，客户端不用于展示） | `61 52 05 b7 62 99` |
| 48 | 16 | 业务 ID/名称 NUL 填充（机器人号/区域名/`VALID_AMR`/`THROUGHPUT` 等） | `"5069"`、`"81DE-D5C44CF31A2A"` |
| 64 | 16 | 全 0（uuid/保留） | |
| 80 | … | protobuf 消息体 | |

> 【文档】3.1.3 给出的 72 字节布局（`ver(1)+res(3)+map(8)+type(2)+len(2)+seq(8)+body_format(1)+res1(3)+time_stamp(8)+uuid(32)`，无 48–79 的名称字段）对应 4.4.5 的另一版结构/描述。**实现时应以实际抓包为准，并做兼容探测**：若 `pkt[48:64]` 可打印或 body 从 80 开始解析成功，按 80 字节头；否则尝试 72 字节头。
> 过滤规则：`magic=="RCS$"`、版本=2、地图号==当前地图；否则丢弃。分发只处理 protobuf（body_format=1）与 XML（=2）。

### 4.3 消息体 envelope 与编码规则

- 所有 PB 消息的第一个字段均为 `1: map_code (string)`。
- 其余数值字段绝大多数是 **`sint32`（zigzag）**。解码函数：
  ```python
  def zz(v: int) -> int: return (v >> 1) ^ -(v & 1)
  ```
- 嵌套结构为 `length-delimited` 子消息；空字符串/0 值在抓包中同样被显式序列化（`10 00` 等）。
- 同一 `uuid`/`name` 的去重：客户端按 `robot_id % N` 分片保证同设备有序；以 `uuid`（即 48..63 名称 + 相关键）记录最新 `seq/time_stamp`，旧帧丢弃【文档】。

### 4.4 消息类型与 protobuf 结构（字段名取自 4.4.2 trace 文本日志，字段号取自 pcap 原始解码）

| type | 名称 | 解析函数 | 名称字段(48..63) |
| --- | --- | --- | --- |
| 0 | 机器人状态 | `ParseRobotStatus` | 机器人号 |
| 1 | 机器人路径 | `ParseRobotPath` | 机器人号 |
| 2 | 有效机器人数量 | (VALID_AMR) | `"VALID_AMR"` |
| 3 | 机器人离线信息 | `ParseRobotOffline` | 机器人号 |
| 4 | 激光数据 | — | |
| 5 | 锁格/TRP 封锁 | `ParseTrpBlockCell` | 机器人号 |
| 100 | RCS 任务信息 | `ParseRcsTask` | 机器人号/任务 |
| 200 | 充电桩状态 | `ParseChargingPileStatus` | `"1"` 等 |
| 300 | 封锁区 BlockCell | `ParseBlockCell` | area_name 前 16 字节 |
| 301 | 区域作业信息 | `ParseAreaInfo`（本抓包 body 为空） | `"AREA_WORK_INFO"` |
| 400 | 发布流量 | `ParsePublishFlow` | `"THROUGHPUT"` |

#### type=0 机器人状态（`RcsRobotStatus`）
```
f1  string map_code
f2  sint32 robot_id
f3  string robot_ip
f4  sint32 pos_x (mm)      f5  sint32 pos_y (mm)
f6  sint32 height          f7  sint32 direction (°)
f8  sint32 weight          f9  sint32 speed
f10 sint32 status（执行状态码，见 getAmrStatusInfos：4 空闲、7 充电、3 异常…）
f11 sint32 alarm_main      f12 sint32 alarm_sub
f13 sint32 stop            f14 sint32 stay
f15 sint32 dist_to_target
f16..f18 remove / change / version        （f16 为 0 时抓包省略）
f19..f21 【待确认】（抓包显式 0；4.4.5 trace 未打印，可能是电池扩展字段）
f22 sint32 battery_level   f23 sint32 battery_vol (mV)
f24 sint32 battery_in_curr f25 sint32 battery_out_curr
f26 sint32 battery_temp    f27 sint32 battery_min_single_vol
f28 sint32 battery_max_single_vol f29 sint32 battery_capacity
f30 sint32 shutdown_end    f31 sint32 shutdown_status
f32 string task_uuid
f33 sint32 actuator_index（1 滚筒 4 举升 5 CTU 7 叉车 14 STU）
f34 PodInfo pod_info { f1 string carrier_code(=pod_id); f2 pod_dir; f4 pod_bind_robot; f6 lift_pod_status; f7 lift_height }
f38 sint32 tgt_x           f39 sint32 tgt_y
f40 sint32 tgt_id          f41 sint32 tgt_offset_x   f42 sint32 tgt_offset_y
f43 sint32 congestion_root_amr_id（-1 无）  f44 sint32 congestion_leaf_amr_count
f46 string union_bind_robot_id ("-1")
f47 sint32 union_bind_robot_status（-1）
f48 sint32 tgt_height
```
> 对照 trace 文本字段表（§3.2.1 of 原件）：`robot_ip, pos_x, pos_y, height, direction, weight, speed, status, alarm_main, alarm_sub, stop, stay, dist_to_target, remove, change, version, battery_level, battery_vol, battery_in_curr, battery_out_curr, battery_temp, battery_min_single_vol, battery_max_single_vol, battery_capacity, shutdown_end, shutdown_status, task_uuid, actuator_index, pod_info{carrier_code,pod_dir,pod_bind_robot,lift_pod_status,lift_height}, tgt_x, tgt_y, tgt_id, tgt_offset_x, tgt_offset_y, congestion_root_amr_id, congestion_leaf_amr_count, union_bind_robot_id, union_bind_robot_status, tgt_height`。
> 注意：agvmon 现有 `_parse_robot_status_msg` 把 f32 当 `task_uuid` 文本、f34 当 pod_info——与 pcap 相符的是 f32=task_uuid（空串时 wire 2 长度 0）、f34=pod_info；实现时请保留并核对 4.4.5 是否有追加字段。

#### type=1 机器人路径（`RcsRobotPath`）
```
f1 string map_code
f2 sint32 robot_id
f3 sint32 path_num
f4 repeated PathSegment paths { f1 sint32 pos_x; f2 sint32 pos_y; f3 sint32 theta;
                                f4 repeated CtrlPoint ctrl_points { pos_x, pos_y } }
```
trace 文本：`map_code, robot_id, path_num, paths{pos_x,pos_y,theta, ctrl_points{pos_x,pos_y}}`；上限 500 段；相同内容 hash 不重绘；仅选中设备绘制。

#### type=2 有效机器人数量（`VALID_AMR`）
```
f1 string map_code
f2 sint32 valid_num   （pcap: raw 12 → 6）
```

#### type=3 机器人离线信息（`RcsRobotOffline`）
```
f1 string map_code
f2 sint32 robot_num
f3 repeated Robot robots {
     f1 sint32 robot_id; f2 sint32 status; f3 sint32 pos_x; f4 sint32 pos_y;
     f5 sint32 direction; f6 sint32 battery; f7 sint32 remove; f8 sint32 never_online }
```
pcap 解码：`f1=5069, f2=status 0, f3=376352, f4=383758, f5=-90, f6=101, f7=0, f8=0`（zigzag 还原后）。

#### type=5 锁格 / TRP 封锁（`ParseTrpBlockCell`，`RcsTrpBlockCellMsg`）
```
f1 string map_code
f2 sint32 robot_id（-2：道路封锁）
f3 sint32 block_num
f4 repeated Block blocks {
     f1 sint32 form        # 0 矩形 1 圆形 2 扇形
     f2 sint32 length      # 长/直径 mm
     f3 sint32 width
     f4 sint32 pos_x       f5 sint32 pos_y
     f6 sint32 theta       # 起始角；360=整圆
     f7 sint32 req_type    # 0 规划库申请 1 AGV 自主申请
     f8 sint32 theta_end   # 终止角（逆时针） }
```
曲线段由控制点换算成多段细长矩形；设备离线/切图时清除对应锁格。

#### type=100 RCS 任务（`ParseRcsTask`，`RcsTaskMsg`）
trace 文本字段（按 field 顺序）：
```
f1 string map_code
f2 string task_uuid
f3 sint32 group_id
f4 sint32 roller_id
f5 sint32 robot_id
f6 sint32 battery
f7 sint32 mile
f8 sint32 weight
f9 sint32 task_status      # 0 未完成 1 完成 2 取消 7/8 挂起 10 非法
f10 sint32 sub_task_id
f11 sint32 sub_action_type # 0 移动 1/2 充/停充电 4/6 搬/放货架 9 等待 32+ 执行机构类
f12 sint32 sub_target_pos_x
f13 sint32 sub_target_pos_y
f14 string pod_id          # "0"/"" 按空处理
f15 sint32 pod_dir
f16 sint32 status
（另文档提到 second_robot_id、station/hole/waybill 等分拣扩展字段，pcap 本部署未见）
```
> 字段号由文本顺序推定（pcap 抓包中该部署当时无进行中任务，未直接抓到 type=100 原始包）；实现前建议现场采集一条 type=100 用 `protoc --decode_raw` 校验。

#### type=200 充电桩状态（`ParseChargingPileStatus`）
```
f1 string map_code
f2 sint32 charger_num
f3 repeated Charger chargers {
    f1 sint32 charger_id     f2 string ip       f3 sint32 charger_type（0 充电桩 1 换电站）
    f4 sint32 pos_x          f5 sint32 pos_y
    f6 register  f7 online   f8 mode  f9 full_charge  f10 exclude
    f11 sint32 robot_id（-1 无） f12 voltage  f13 amphere  f14 rated_voltage
    f15 single_charge_time   f16 single_charge_battery  f17 temperature
    f18 battery  f19 capacity f20 status  f21 wifi_online
    f22 string task_uuid     f23 sint32 bat_count（-1）}
```
pcap 对照：`f1=1,f4=379355,f5=367610,f11=-1,f20=1,f23=-1`。

#### type=300 封锁区（`ParseBlockCell`，`RcsBlockCellMsg`）
```
f1 string map_code
f2 sint32 robot_id (-2)
f3 sint32 block_num
f4 repeated Block blocks {
    f1 string area_name   # 整串 18 字节，抓包在包头 48..63 截断为前 16 字节
    f2 sint32 left_up_pos_x   f3 sint32 left_up_pos_y
    f4 sint32 right_down_pos_x f5 sint32 right_down_pos_y
    f6 sint32 block_type  # 1 人工封锁区 2 驱逐区 3 CTU 对向安全防护区 4 工作站安全防护区
    f7 string remark }
```
pcap：`area_name="81DE-D5C44CF31A2A", x1=352631, y1=387897, x2=361265, y2=386439, block_type=1, remark="1"`（zigzag 还原后即 mm，不存在再除以 2）。客户端换算为中心点+宽高；1 s 扫描、5 s 过期。

#### type=301 区域信息（`AREA_WORK_INFO`）
本部署抓包 body 为空（80 字节总长）；trace 中 `ParseAreaInfo` 也打印空。文档：区域内设备数/出入任务统计。**【待确认】**结构，需在有区域作业信息时抓包。

#### type=400 发布流量（`ParsePublishFlow`）
```
f1 string map_code
f2 sint32 throughput    # pcap raw 508 → 254；trace 示例 803
```

### 4.5 链路行为
- UDP 无鉴权、无心跳、无自动重连；切图时停旧图 UDP 并重新注册；10 s 无状态更新判离线（`iStatus=-1`）并从地图移除；任务同样 10 s 超时清除。
- 本地线程模型（可复刻）：接收 3 / 处理 4 / 发送 2；11 个类型队列（每类一个消费线程）；解析再分片（状态 10、路径 5、锁格 5、任务 5，其余 1，`robot_id % N`）。

---

## 5. MQTT 与 AMS 告警

### 5.1 MQTT 连接
- 地址取用顺序：`Config/middleware_config.json`（按本机 IP）→ 平台接口返回的默认 MQTT 信息 → `getSystemConfig.mqttInfo` → `getMqttConfig`（`/rcs/rtas/web/client/getMqttConfig`，返回 `mqttAddress/ip/wsport/username/password(JWT)`）。
- 先 MQTTS（TLS 双向，证书固定读 `certs/mqtt/ca.crt`、`client.crt`、`client.key`），失败回退 WSS；clientId 形如 `MONITOR_MQTT_<本机IP>_<UUID16>`；`bJwt` 为真时 password 不做 Base64 解码。
- QoS 0，每主题 2 个处理线程；断线后每 5 s 重连并重订阅；UI 5 s 查一次连接状态。

### 5.2 主题

| 主题模式 | 载荷 | 说明 |
| --- | --- | --- |
| `pubmsg_pb/robot/<rcsCode>/<mapCode>/#` | 同 UDP `RCS$`（含 `RCS$` 头、ver=2、map） | 12 条 PB：`robot, offline, path, task, valid_robot_num, block, charge, laser, trp_block, statistics, cache, area_work_info` |
| `pubmsg/amr/<mapCode>/#` | JSON | 设备状态 |
| `pubmsg/task/<mapCode>` | JSON | 任务 |
| `pubmsg/charger/<mapCode>` | JSON | 充电桩 |
| `pubmsg/area/<mapCode>` | JSON | 区域/封锁 |
| `pubmsg/amrPath/<mapCode>/#` | JSON | 路径 |
| `pubmsg/amrLockCell/<mapCode>/#` | JSON | 锁格（字段 `lockCell, type, form, ZoneCodes, areaCode`） |
| `AMS_PUBLISH_ALARM` | JSON `{"alarmMessage":[{alarmModule,mainType,subType,alarmSource,alarmGuid,alarmTime,alarmX,alarmY,mapCode,alarmDetail,alarmStatus,alarmLevel,alarmParam1,alarmParam2,alarmClassification,...}]}` | 告警；`alarmClassification=="1"` 跳过；level 固定置 1 |
| `/rcms/monitor/resource` | JSON `{dataType,data,dataBatch}` | 平台资源通知；**仅 `dataType=="0"` 触发地图更新重载**；1 RCS 更新（只亮提示按钮）、3 站点/库位绑定变化（agvmon 已用）等（0..8，见原件 3.2.9） |
| `/rtas/status/info` | JSON `{dataType:"3",data:{bindType,mapCode,siteCode,carrierCode,carrierCategory,carrierDir,strCarrierType},dataBatch:[]}` | 绑定变化；TextToSpeech 自定义事件 → TTS 播报 |

### 5.3 AMS 告警 UDP（XML，【实测】trace debug 日志）

```xml
<?xml version="1.0" encoding="UTF-8" ?>
<AlarmMessage>
  <Version>3</Version>
  <AlarmModule>2</AlarmModule>          <!-- 1 设备 2 服务 4 电梯 11 充电桩 -->
  <MainType>22</MainType><SubType>4</SubType>
  <AlarmSource>RTAS</AlarmSource>
  <AlarmStatus>1</AlarmStatus>          <!-- 1 开始/持续，0 结束 -->
  <AlarmGuid>c31e0c8901d347e7b2338cb953f50001</AlarmGuid>  <!-- 幂等键 -->
  <AlarmLevel>1</AlarmLevel>
  <RobotProcess>0</RobotProcess>
  <AlarmTime>2026-11-18 14:24:00</AlarmTime><EndTime></EndTime>
  <AlarmParam1>RFRL017A06221</AlarmParam1><AlarmParam2>BB</AlarmParam2>
  <AlarmX>0</AlarmX><AlarmY>0</AlarmY><AlarmMap>BB</AlarmMap>
  <MainTypeText></MainTypeText><SubTypeText></SubTypeText><AlarmDetail></AlarmDetail>
</AlarmMessage>
```
（注：观测到的 XML 根为 `AlarmMessage`，文档写 `AlarmMessage`/`AlarmMsg` 两种提法，以实际为准。）

**聚合/处理规则**：
- GUID 幂等：开始/结束按同一 `alarmGuid` 原地更新；列表最多 1000 行，新行插头部，超限删最早。
- 设备告警三来源优先级：① AMS 设备告警（模块 1，状态非 0） ② RCS 状态帧 `alarm_main/alarm_sub` ③ AMS 服务告警（模块 2）。`iRobotEleStatus` 位：0x01 背货架、0x02 充电、0x04 排除、0x08 停止、0x10 Stay。
- 等级归一：原始 3（严重）→1，其余→2；行色 严重 (234,31,31)。
- 清理：`AlarmClearTime` 分钟定时把超时告警置 End（时间写 `AutoClear`）；界面“清除”仅清本地，不回写服务端。
- 断线会丢：无补拉接口。
- 告警字典：`findAlarmTypeList`，键为 `mainType` 与 `mainType+subType`，`solution` 即 Tips。

---

## 6. 关键数据模型与本地规则

### 6.1 设备实时状态（客户端 `AMR_INFO` 关键字段）
`iRobotId, strMapCode, iXpos/iYpos(mm), iDir, iHeight, iCurrentSpeed, iBatter(%), iVoltage(mV), iStatus(1 在线/0 离线/-1 离线移除/-2 切图离线), iRobotEleStatus(位图), iRobotType(在线/离线/异常/排除/禁用/维修，本地派生), iExecuteStatus, strTaskUUid, iTargetX/iTargetY, iCongstRootId/iCongstNum, iActuatorIndex, strAlarmType, iDisableStatus`。
- 统计分类派生：`iDisableStatus!=0` → 禁用；执行状态属异常区间（`getAmrStatusInfos` 中 `abnormal=="1"`）或有告警 → 异常（仅在线/排除会被改）；否则在线/离线/排除/维修。
- 设备图标：按 `amrCategoryValue`（LMR 10 / CMR 20 / FMR 30 / CTU 40 / TRAC 60）与三态选图，配置在 `Config/robot_config.xml`。

### 6.2 锁格/封锁区/区域
- 锁格为动态路权（`ParseTrpBlockCell`），随路径段换算多矩形；封锁区为地图对象（`ParseBlockCell`，5 s 过期，多块合并同 area_code）。
- 区域类型：1 普通、2 巷道、5 空车待命、6 车辆管控、11 CTU 执行机构限制、12 潜伏车举升限高、3 调度管控、9 归巢、101 通道、102 维修区。
- 坐标：整数 mm，原点左下、Y 向上；屏幕绘制时 Y 取负。

### 6.3 充电桩
`charger_id, ip, charger_type(0 桩/1 换电站), pos_x/y, register, online, mode, full_charge, exclude, robot_id, voltage, amphere, rated_voltage, single_charge_time, single_charge_battery, temperature, battery, capacity, status, wifi_online, task_uuid, bat_count`；本地 2 min 清理；列表筛选 全部/充电中/空闲/异常；换电站状态 1 空闲 2 工作中 3 异常。

### 6.4 平台任务（`taskList`）
字段：`taskChainCode, subTaskCode, nodeName, amrCode, carrierCode, taskChainType(Str), subTaskType(Str), taskStatus(0 异常 1 已创建 2 执行中 4 取消中 8 待重发 9 已结束 11 人工完成), startSlotCategory/startSlotCode, endSlotCategory/endSlotCode, startX/startY, endX/endY, mapCode, endMapCode, updateTime`。
- 列表筛选 全部/执行中/等待执行/等待重发；最多渲染 100 行；10 s 未更新清理。
- 优先级：高/中/低；换车 `/replaceAgv`；任务分析 `/analyzeTask`。

### 6.5 权限码（`getMonitorAuthCodeByName` 下发，二进制 Map 查询，无即置灰）
| 码 | 操作 | 码 | 操作 |
| --- | --- | --- | --- |
| 9000401/402/403 | 排除/取消排除/移除离线车 | 9000404/405 | 取消任务/换车 |
| 9000406/407 | 举升/放下 | 9000408/409 | 暂停/继续 |
| 9000410/411 | 标识手动充电/清除 | 9000412/413/414 | 休眠/移动/强制移动 |
| 9000415 | 告警屏蔽 | 9000416/417 | 开激光/停激光 |
| 9000418 | 急停/碰撞条恢复 | 9000419/420/421 | 指定货码/算法提示/收工 |
| 9000422–426 | AMR 分析/激光轮廓/相机/远程控制/一键关机 | 9005 | 充电桩启用/禁用 |
| 9000701–705 | 道路封锁/背景/监控点/收工方案/预设封锁区 | 9009 | 换电站 |
老平台兼容：只下发模块码（如 `9004`）=全子权限；`9001,0` 排除、`9002,0` 取消任务、`9002,2` 换车、`9004,9` 移动、`9008,0` 远程控制。

### 6.6 系统模式
0 未指定、1 iWMS-1000、2 RCS-2000、3 RCS-3000、5 RCS-5000；影响任务列表是否创建、看板卡片、地图选项等（原件 §1.5 有差异矩阵）。默认交付 RCS-2000。

---

## 7. 控制指令（核心）

### 7.1 统一入口 `POST /rcs/rtas/web/clientService/amrControl`（Web 端 `/amrControlBS`）

**外层请求**（Form 化 JSON，3 个字段）：
```json
{"content": "<界面提示，仅记录>", "mapCode": "BB", "requestMsg": "<内层 JSON 的字符串>"}
```
**外层响应**：`{"code":"0","data":"<内层 RSP 的字符串 JSON>","success":true}`；`data` 需二次 `json.loads`；**业务成败看内层 `code == "0"`**，不是外层 `success`。

**内层统一形状**：`{msgType, mapCode, ...}`，常见字段 `data:[{amrCode}|{taskUid}|{cooX,cooY}], operation:"0"|"1", ...`。

二进制中确认的 msgType：

| msgType | 用途 | 内层示例（实测/文档） |
| --- | --- | --- |
| `TASK_REQ` | 下发任务（移动/收工/一键关机子动作等），`task.taskType` | 实测：`{"amr":{"amrCategory":"LMR","amrCode":"16772"},"end":{"cooX":"383190","cooY":"381054"},"mapCode":"BB","msgType":"TASK_REQ","task":{"taskType":"MOVE_AMR","taskUid":"2F8A0DA7-...-_CLS"}}`；HAR 另有 `"report":{"reportType":""}` |
| `PAUSE_AMR_REQ` | 暂停/继续 | `{"data":[{"amrCode":"16771"}],"mapCode":"BB","msgType":"PAUSE_AMR_REQ","operation":"1"}`（1 暂停 0 继续；**全部暂停时 `data` 缺省**） |
| `CANCEL_TASK_REQ` | 取消 RCS 任务 | `{"data":[{"taskUid":"8F4D48DF-...-_CLS"}],"mapCode":"BB","msgType":"CANCEL_TASK_REQ"}`（完整 taskUid，含 `_CLS`） |
| `DELETE_OFFLINE_AMR_REQ` | 移除离线车 | `{"data":[{"amrCode":"16771"}],"mapCode":"BB","msgType":"DELETE_OFFLINE_AMR_REQ"}` |
| `PUBLISH_AMR_LASER_REQ` | 激光开/关 | `{"data":[{"amrCode":"16772"}],"mapCode":"BB","msgType":"PUBLISH_AMR_LASER_REQ","operation":"1"}` |
| `AMR_CHARGE_REQ` | 去充电/取消充电 | `operation` 真/假 + `data[].amrCode` |
| `AMR_LOW_POWER_MODE_REQ` | 休眠 | 设备列表 + 低功耗标志 |
| `DIRECT_CONTROL_AMR_REQ` | 举升/放下等直接控制 | 举升/下放序号 + 设备列表 |
| `SET_ZONE_BLOCK_REQ` | 区域封锁/解除 | 见 §7.3 |
| `FREE_ZONE_REQ` | 解除封锁（按区域号/点集） | 见 §7.3 |
| `DISABLE_CHARGER_REQ` | 充电桩启停 | `operation` 1/0 + 桩坐标列表 |
| `DISABLE_BAT_WAREHOUSE_REQ` | 换电站电池仓禁用 | 坐标、电池仓列表 |
| `DISABLE_WORKSTATION_REQ` | 工作站禁用 | |
| `ONE_KEY_SHUTDOWN_REQ` | 一键关机（参数先 `QUERY_ONE_KEY_SHUTDOWN_INFO_REQ` 取） | 关机模式、控制范围、设备列表、唤醒时间、功耗限制、超时 |
| `QUERY_ONE_KEY_SHUTDOWN_INFO_REQ` | 一键关机参数查询 | |
| `GET_ROBOT_WARN_TIPS_REQ` | 算法提示/告警提示查询 | 设备列表 → 弹窗文本 |
| `SET_AMR_TOTAL_NUMBER_REQ` | 同步有效设备数 | 本地统计的有效设备数 |
| `REMOVE_AMR_REQ` | 移除设备（旧） | |

响应 msgType 对应为 `TASK_RSP/PAUSE_AMR_RSP/CANCEL_TASK_RSP/DELETE_OFFLINE_AMR_RSP/DIRECT_CONTROL_AMR_RSP/AMR_CHARGE_RSP/DISABLE_CHARGER_RSP/PUBLISH_AMR_LASER_RSP/GET_ROBOT_WARN_TIPS_RSP/ONE_KEY_SHUTDOWN_RSP/...`：
```json
{"msgType":"TASK_RSP","mapCode":"BB","task":{"taskType":"MOVE_AMR","taskUid":"...-CLS"},"code":"0","message":"成功"}
```
`data` 为字符串；内层 `code != "0"` 时 `message` 常带 `[TAS]` 前缀原因。

### 7.2 排除/取消排除/移除：`POST /rcs/rtas/web/clientService/excludeAmr`（实测 body）
```json
{"content":"AMR排除:16768","data":[{"amrCode":"16768"}],"mapCode":"BB","operation":"1","remark":"admin:1"}
```
`operation` 1 排除 / 0 取消排除；`remark` = `用户名:原因`；移除离线车也有用本接口（文档两种说法，4.4.2 实测走 `amrControl` 的 `DELETE_OFFLINE_AMR_REQ`）。

### 7.3 区域封锁：`POST /rcs/rtas/web/clientService/areaLock`（实测 body；文档也称走 amrControl）
```json
{"appType":"CLIENT","code":"82BC-B0C31A7918DE","dataType":"0","mapCode":"BB",
 "operateType":"ADD","operateContent":"设置道路封锁",
 "content":"{\n \"data\":[{\"areaCode\":\"82BC-B0C31A7918DE\",\"posDownRight\":{\"cooX\":\"370457\",\"cooY\":\"383766\"},\"posUpLeft\":{\"cooX\":\"352843\",\"cooY\":\"387976\"},\"remark\":\"1\"}],\n \"mapCode\":\"BB\",\"msgType\":\"SET_ZONE_BLOCK_REQ\",\"operation\":\"1\",\"pause\":\"1\"}\n"}
```
- `content` 为字符串化内层 JSON；`operateType`：ADD/DELETE 等；解除用 `FREE_ZONE_REQ`/`msgType` 或点集（空点集 `(-1,-1)` 表示清除）。
- 框选任一边 <400 地图单位拒绝；栅格地图逐格点集下发；`pause:"1"` 表示封锁同时暂停区内车。
- 预设封锁区/背景/监控点保存走 RCMS `updateShareMapInfos`。

### 7.4 其他控制/限制
- 换车 `/replaceAgv`；任务分析 `/analyzeTask`；一键关机、全部暂停/继续、充电桩全禁/全启均需二次确认；RCS-3000 才显示一键关机入口。
- 急停/碰撞条恢复、告警屏蔽、指定货码、多车移动等为设备直连 SDK（无 REST）；急停需先登录设备 IP；当前版本界面未开放下发入口。
- 回报语义：`amrControl` HTTP 成功且内层 `code=="0"` 才算受理；老透明通道返回值倒置。受理 ≠ 生效，最终以推送状态/告警为准。

---

## 8. 地图与静态数据

### 8.1 地图内容（`findMapContent`，缓存 `MapCache/<IP>/<mapCode>.json`，文件尾部常以 NUL 填充到固定大小）
顶层：`mapInfo, pointList, edgeList, areaList`。
- `mapInfo`: `{version, mapCode, row:"500", column:"500", stepLenX:"1000", stepLenY:"1000", dir, updateCarrier, carrierControl}`
- `pointList`（BB 图 3425 点）每项：
  `{amr:{attribute:{allowPark,allowPass,allowRot,amrDir,autoCharging,checkQrCode,cutHead,evadeType,laserDisable[],rotBarrierArea[],rotObs,safeDistCtrlSwt,sensorSwitch[],transitRadius}, fmr:{attribute:{...}}, lmr:{attribute:{...}}}, attribute:{areaCode,cooX,cooY,element,nickName,outlook,pointCode,uuid,virtualPoint,heightLimit,...}, carrier:{attribute:{...}}}`
  点位类型码见 `getDynamicConfigData`（11 充电桩、32 换电站、35 无线充电桩、10 工作点、15 自动门、30 待命点、45 CTU 工作站…）。
- `edgeList`（6923 边）每项：
  `{amr:{attribute:{allowPass,allowPassWithoutCarrier,autoBackToMap,inAngle,laserPlan,noStopping,patrolWalking,revert,sensorSwitch[],speed,...},fmr/lmr/tmr:{attribute}}, attribute:{CurveType,ctrlPoint[],edgeCode,endNodeUuid,endPointCode,length,startNodeUuid,startPointCode,uuid,virtualLine}, carrier:{attribute}}`
- `areaList`（10 区域）每项：`{areaType:{attribute:{lift[],syncSys[]}}, attribute:{areaCode,areaName,areaShape:{areaRect:[{startX,startY,endX,endY}]},areaType,backColor}}`
- 缓存键：`平台IP + mapCode + version + updateTime`，一致则不重下；切图=清场重建；地图更新推送 `dataType=0` 才重载。

### 8.2 其它
- SLAM：`listSlamMap {elcMapCode}` → `downloadSlamMap`（Base64）→ 本地 `GenerateImage.exe` 生成 PNG+XML（中心坐标/宽高/反光板点）→ 背景图层。
- 监控点/相机：`getShareMapInfoByMapCode`/`updateShareMapInfos` 的监控点类型；相机字段 `name(1–16 字母数字下划线), x, y, username, password, ip(IPv4), port(默认 8000), channel(1–32), style(camera_base/camera_1..11)`；凭据本地 `Config/camera_config.json`（平台IP→mapCode→监控点ID，密码 Base64）；视频走海康 HCNetSDK，固定 640×394 单窗。
- 全局搜索 7 类：设备号 / 货架号 / 站点码或名 / 仓位或物料 / 坐标 `X,Y` / 料箱码 / UUID；精确匹配；跨图需切图。
- 告警声音：`AlarmSound` 0 静音 1 alarm.wav 2 TTS；`AlarmTip` 0 关 1 全部 2 仅严重；`TTS` 0/1。
- 锁屏：本地明文对比登录密码，不动会话。

### 8.3 RCD 录像（`.rcd` = SQLite 数据库，11 组表）
| 表 | 字段 |
| --- | --- |
| 地图基础信息 | 地图索引、地图载荷、设备载荷、保留 |
| 地图关联信息 | 关联ID、关联类型、关联地图载荷 |
| 录制基础信息 | 地图索引、录制载荷（总帧数、帧间隔 500ms、全帧间隔 10、起止时间、语言、系统模式、平台 IP） |
| 设备状态表 / 设备路径表 / 锁格路径表 | 设备ID、帧号、载荷 |
| 设备附属信息表 | 设备ID、帧号、附属类型、载荷 |
| 任务表 / 任务附属信息表 | 任务ID/附属ID、帧号、载荷 |
| 告警数据表 | 帧号、告警载荷 |
| 帧索引表 | 起始帧、结束帧、键类型、键ID |
静态/触发载荷 = 4 字节长度前缀(原始长度) + 压缩 JSON；动态载荷 = 原始报文 + 内容哈希 + 设备号键值。回放：按帧号取区间（预读 300 帧），跳转退回最近全帧重放。

---

## 9. Python 复刻方案

### 9.1 分层与模块（可落在 agvmon `util/net/` 与 `backend/`）
```
monitorclient/
  auth.py        # 统一认证 challenge/login/keepalive；旧心跳；token 失效回调
  http_rcms.py   # RCMS/RTAS REST 客户端（httpx/requests；统一头、包络解析、0x00009901 重试）
  rcs_udp.py     # RCS$ 收包：注册线程、接收 socket、头解析、分发、zigzag 解码
  rcs_mqtt.py    # EMQX 连接（TLS 三件套 / WSS 回退）、主题订阅、PB 头复检、JSON 主题
  proto/rcs.py   # 手写 protobuf 轻量解码（复用 agvmon `_pb_fields`，修正 zigzag）
  ams_alarm.py   # XML(ElementTree) + MQTT JSON 告警解析、GUID 聚合、超时清理
  state.py       # StateStore：robots / paths / lock_cells / block_cells / tasks / chargers / alarms / areas
  control.py     # amrControl/excludeAmr/areaLock/replaceAgv 构造器 + 内层 RSP 校验
  maps.py        # 地图列表/内容缓存、点位/边/区域解析、站点/仓位/货架查询
  timers.py      # 每类周期任务（200/500/600ms 等不是都必须；按用途节流）
  recorder.py    # 可选：RCD SQLite 录制/回放
```
依赖建议：`httpx`（或 requests）、`paho-mqtt`（agvmon 已有）、标准库 `asyncio.DatagramProtocol` 或线程 + `socket`（agvmon 现为线程）、`protobuf` 可选（手写解码更轻，字段少）；XML 用 `xml.etree.ElementTree`。

### 9.2 状态更新主流程（推荐事件驱动 + 快照读）
1. `AuthClient.login()` → token/权限码/地图列表/RCS 服务表（`findAllRcsList`）。
2. 选当前图 → `MapService.load(mapCode)`（缓存+zlib 解压）→ 加载台账/站点/仓位/SLAM。
3. `RcsUdpReceiver.start(host, pubPort, mapCode)`：绑定 socket → 发 72B 注册包，后台每 10 s 重发；收包线程解析头 → 按 type 分发给 `proto` 解码 → 更新 `StateStore`（带 `received_at=monotonic()`）。
4. 定时器（可 1 s 粒度统一扫描）：设备 `now-received_at>10s` 置离线；封锁区 >5 s 删除；任务 >10 s 清理；告警按 `AlarmClearTime` 清理；充电桩 2 min。
5. MQTT（若平台为 EMQX）订阅 `/rcms/monitor/resource`、`/rtas/status/info`、`AMS_PUBLISH_ALARM`；`RcsPubType=mqtt` 时再按 `pubmsg_pb/<类别>/<rcsCode>/<mapCode>/#` 订阅并复用同一套 `proto` 解码。
6. 控制：`ControlClient` 负责外层/内层双重 JSON 编解码，内层 `code=="0"` 才算成功，并等待推送状态回显。

### 9.3 实施里程碑
| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| M1 登录+只读快照 | auth、RCMS/RTAS 查询接口、权限码、地图列表/内容缓存 | 与 MonitorClient 同参数对比设备台账、地图元素数（BB：3425 点/6923 边/10 区域） |
| M2 UDP 实时 | 注册、头/体解码、状态/路径/离线/锁格/封锁区/充电桩 | 对照 trace 日志字段一致；负角度/负 id 正确 |
| M3 任务与告警 | type=100 校验、`taskList` 轮询、AMS XML/MQTT 告警聚合 | 告警 GUID 去重与开始/结束配对 |
| M4 控制 | amrControl 各 msgType、excludeAmr、areaLock、replaceAgv | 测试任务上逐项验证内层 RSP + 推送回显 |
| M5 MQTT 实时族 | PB 主题与 JSON 主题、`RcsPubType=mqtt` | 与 UDP 路径输出同构 |
| M6 录像/回放（可选） | RCD SQLite 读写 | MonitorPlayer 可打开或用同一解析器回放 |

### 9.4 对 agvmon 现有实现的修正建议（基于本次分析）
文件 `D:\24123\code\py\agvmon\util\net\rcs_udp_monitor.py`：
1. **zigzag 修正**：`_half()` 目前 `_signed(v)/2`，对负值错误。改为 `value = (v >> 1) ^ -(v & 1)`；坐标 mm、角度、robot_id、status、battery 等所有 sint 字段统一走它。影响：路径 `theta=-90`、离线方向 `-90`、`robot_id=-1`、`congestion_root_amr_id=-1`、`union_bind_robot_status=-1`、`theta_end` 等。
2. `blockType` 现在用 `_half(raw)`，zigzag 后应直接取 `zz(v)`（数值上对正数巧合一致，语义应改）。
3. 文档/注释中“0.5 mm 单位、真实值 2 倍”改为“protobuf sint32 zigzag 编码，解码后即 mm”。
4. `_parse_robot_status_msg` 字段号与 pcap 对照：f32 是 task_uuid（空时是 0 字节 wire2），f34 是 pod_info；f22 battery_level、f23 battery_vol 等与实现一致；f20/f21/f19 目前未使用可忽略。注意 `union_bind_robot_id` f46 是字符串、f43/f47 为负值时需 zigzag。
5. 注册包 `07 00 00 00 + UUID(36) + 0填充` 正确；确保保留同一 UUID、固定接收端口、约 10 s 重发（与抓包一致）。
6. 报文 `len` 为整包长度；校验时用 `len(pkt)` 而不是 `80+len`。

---

## 10. 待确认清单（按优先级）

1. **monitor 端登录路径**是 `/unify/basic/api/unify/token` 还是 `/login`；`password` 摘要的精确拼接公式与大小写（用测试账号抓一次 HTTPS 或反汇编 `GetTokenUnify`）。
2. **4.4.5 包头**是否仍为 80 字节/是否有 `body_format/uuid/seq` 字段（文档 72 字节表来自 4.4.5 分析；本地 4.4.2 抓包为 80 字节）。建议实现做双布局探测。
3. **type=100（RCS 任务）与 type=301（区域作业信息）**原始包样本（本次抓包当时无任务/区域为空），用于核对字段号与扩展字段（second_robot_id、waybill、hole 等）。
4. type=0 的 f19–f21 字段含义（抓包恒 0）。
5. 4.4.5 相较 4.4.2 新增的字段/接口（文档提到 `MapDetails`、`findChannelList` 等）。
6. AMS UDP 的目标地址/端口选择（`findAllRcsList` 中 rams 的 `pubPort=32076` 还是其他）。
7. `updateShareMapInfos` 各 `type` 的枚举与请求体结构（预设封锁区/背景/监控点）。
8. 地图压缩接口 `/findCompressMap` 的 Base64+zlib 载荷格式。

---

## 11. 证据文件索引

| 内容 | 位置 |
| --- | --- |
| 功能面全量文档（4.4.5） | `D:\24123\Desktop\hik\cfg\mon\MC组件--监控客户端.md` |
| 前期调查（封锁区 UDP、取消任务） | `D:\24123\Desktop\hik\cfg\mon\调查结果.md` |
| 抓包（375 条 RCS$，含注册包） | `D:\24123\Desktop\hik\cfg\mon\1.pcapng` |
| 抓包解析脚本/结果 | `D:\24123\Desktop\hik\cfg\mon\_work\rcsparse.py`、`rcs_out.txt` |
| HAR（Web 登录/amrControlBS） | `D:\24123\Desktop\hik\cfg\192.168.6.21-11.23*.har` |
| MonitorClient 程序与配置 | `D:\24123\Desktop\hik\monew\RunMonitor\`（`Param_setup.xml`、`Config/`、`MapCache/192.168.6.21/BB.json`） |
| 实时 trace（protobuf 文本、AMS XML） | `...\RunMonitor\log\trace\mc.trace.log` |
| debug（请求 body、字典响应） | `...\RunMonitor\log\debug\mc.debug.log` |
| info（响应、权限码、初始化序列） | `...\RunMonitor\log\info\mc.info.log` |
| 现有 Python 实现（UDP/MQTT） | `D:\24123\code\py\agvmon\util\net\rcs_udp_monitor.py`、`rcs_monitor_mqtt.py`、`rcs4_api.py` |