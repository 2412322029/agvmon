# AGVMON：把 AGV 现场的监控和排障收进一个网页

AGVMON 是一个部署在内网的 AGV 监控平台。后端 FastAPI，前端 Vue 3，打包出来是一个 exe，旁边配一个 Redis 就能跑。它不替代 RCS / RCMS，而是把平时要开好几个页面、敲好几条命令才能看到的东西——车的位置和状态、任务走到哪、地图、日志、SSH——放到同一个地址里。

这套东西最初是给自己用的。现场排查问题时，看车要去 RCMS，查任务要去 RCS Web，抓日志要 SSH，改配置又是另一套流程，来回切换很容易漏信息。后来索性把这些入口拼到一起，慢慢长成了现在这个样子。

适合现场运维、实施和调试的人用。界面信息密度偏高，没有做花哨的大屏，重点是把状态和操作放在第一屏。

## 数据是怎么流动的

![AGVMON 数据流](./README.assets/agvmon-architecture.svg)

- 实时状态从 ZeroMQ、MQTT（EXMQ）或 RCS 监控 UDP（RCS$）进来，三选一，订阅后写入 Redis；
- 页面通过 FastAPI 的接口和 WebSocket 拿数据，机器人位置和状态随车刷新；
- 地图和原始数据可以缓存到本地，RCMS 短暂连不上时，部分页面还能打开旧数据；
- 异常记录、用户脚本索引用 SQLite，不用额外装数据库。

Web 服务本身是单进程，前端构建产物由后端直接托管，所以部署时只需要一个程序目录加一个 Redis。浏览器访问，不用装客户端。

## 功能

![AGVMON 首页：机器人列表与单机详情](./README.assets/blog-home.png)

*首页：机器人列表和单机详情抽屉，异常、位置、系统信息都在这一屏*

### 实时监控

首页把所有机器人铺成一张表，分「全部 / 异常 / 排除」三个页签，状态、当前设备任务、电量、速度直接列出来。点某台车，右侧抽屉展开基本信息、任务查询和文件列表；异常与报警、位置和方向、系统版本都在这一屏里，停止、恢复、记一条异常记录也在这里。

地图监控针对 RCS 4.x，会把实时位置和规划路径叠在拓扑地图上，选中车之后点目标点就能下发移动。TOP 地图属性页可以单独看共享地图的 PNG / SVG 渲染和点线属性，接口不可用时会退回缓存。

![AGVMON 地图监控](./README.assets/blog-map.png)

*地图监控：拓扑地图上叠加机器人位置、封锁区和区域标记，右侧可以直接选车下发移动*

### 任务与设备

任务查询走 RCS 4.x，展示任务的原始字段和子任务详情，支持软取消（回区域）和强制取消。WCS 设备状态按 Buffer / Machine / CMS 看仓储位置和状态；RCS Web 登录页是 RCS2000 后台的入口，凭据可以手填，也可以从配置读。

### 日志与协议

日志分析是平时用得最多的一块。AGV 日志支持远程下载，页面有实时进度，下载完可以做 PIO 信号位对比；WCS 日志能按探测器短码或 TrayID 过滤，鼠标悬停直接解析报文。协议工具里，AGV-EQ 解析把十六进制报文逐字段翻译，电梯报文工具针对 AB66 做解析、组包和模拟调试。异常记录用 SQLite 存着，事后可以按时间往回翻。

![AGV-EQ 协议解析](./README.assets/blog-protocol.png)

*AGV-EQ 协议解析：十六进制报文按字段拆开，长度和校验结果直接标出来*

![电梯报文工具](./README.assets/blog-lift.png)

*电梯报文工具：一次贴多条 AB66 报文，按帧解析并给出字段说明*

### 远程运维

SSH 文件管理可以直接浏览机器人上的文件、上传下载、预览文本，YUV 摄像头图能转成 PNG。Web Shell 是浏览器里的多终端，开启后任意页面按 <kbd>Ctrl</kbd> + <kbd>`</kbd> 呼出，访问受 IP 白名单限制。TCP 客户端用来连任意 `host:port` 收发文本 / HEX，收发记录留在后端，支持断线重连和定时发送。

![TCP 客户端](./README.assets/blog-tcp.png)

*TCP 客户端：连接任意 host:port，文本 / HEX 收发记录保存在后端，刷新页面也能回看*

### 脚本和 AI

用户脚本是一个 Lua 沙箱：每次执行起独立 worker 进程，超时直接杀；`os.execute`、`io`、`package`、`require` 这些在脚本里都不存在。脚本可以经由宿主桥接调外部 HTTP，把上游数据加工后再转给下游，适合那种「不想为一个小需求改主程序」的场景。写之前建议先翻一下 [LUA_SCRIPT_GUIDE.md](./LUA_SCRIPT_GUIDE.md)。

![用户脚本](./README.assets/blog-user-script.png)

*用户脚本：Monaco 编辑器加 Lua 沙箱，保存后脚本本身就是一个 HTTP 接口*

AI 助手让模型通过本系统的 API 查状态、查任务、做操作，需要配一个兼容 OpenAI `/chat/completions` 的模型地址和 key，火山方舟、DeepSeek、通义、本地 Ollama 都能接。写入类操作默认要确认。

![AI 助手](./README.assets/blog-assistant.png)

*AI 助手：可以直接问现场情况，也可以让它调用本系统的接口*

### 系统工具

服务管理页可以重建缓存、启动和停止实时数据进程，也能保存和转换端口数据。另外还有文件上传（Redis + TTL）、聊天室、局域网节点发现、DataMatrix 编解码，以及离线可用的 Swagger / ReDoc 文档。界面支持暗色模式。

![服务仪表盘](./README.assets/blog-service.png)

*服务仪表盘：重建缓存、管理实时数据进程，配置数据源和运行状态一眼能看到*

## 安装（Windows）

### 1. 装 Redis

AGVMON 的实时状态和缓存都在 Redis 里，先把 Redis 跑起来。Windows 版可以从 Gitee 的这个仓库拿安装包：

<https://gitee.com/dincat/redis-for-windows>

仓库里有 5.0.14.1 和 6.2.6 的 msi / zip，用 5.0.14.1 就够了。装完默认监听 `127.0.0.1:6379`；安装向导里如果有注册为服务的选项，勾上，开机就能自动启动。装完验证一下：

```powershell
redis-cli ping
# 返回 PONG 就正常
```

想用更新的版本也可以看 tporadowski/redis 的 Gitee 镜像：<https://gitee.com/mirrors_tporadowski/redis>。

### 2. 下载 AGVMON

下载地址在更新服务器上：

<https://unrun.top/agvmon/>

页面会列出当前各平台的版本和所有历史 zip，选 `agvmon_v..._win64.zip`；Linux 机器就选 `_linux64`。下载后解压到一个固定目录，比如 `D:\agvmon`，解压完应该能直接看到 `agvmon.exe`。

不建议解压到桌面或临时目录。后面升级、开机自启、日志、用户脚本都跟着这个位置走，挪一次就要重新配。

### 3. 启动

双击 `agvmon.exe`，或者在解压目录打开 PowerShell：

```powershell
.\agvmon.exe run web
```

浏览器打开 <http://localhost:8000>。默认端口是 8000，要改就编辑程序目录下的 `config.toml`：

```toml
[web]
host = "0.0.0.0"
port = 8000
```

`config.toml` 第一次运行会自动生成，页面「设置」里也能改；直接改文件的话，重启服务生效。

### 4. 填配置，先构建一次缓存

打开「设置」，至少把这几项填对：

- `[rcms]`：RCMS 地址、账号、地图代码
- `[redis]`：主机、端口、db
- `[realtime] source`：`zeromq` / `exmq` / `udp` 三选一。udp 直接收 RCS 监控服务的 RCS$ 报文，不需要 MQTT 账号，现场没有 MQTT 时用它最省事

然后到「服务管理」点一次「从原始数据构建」；要单独刷新地图图片，用命令行：

```powershell
.\agvmon.exe build raw
.\agvmon.exe build genmap
```

这一步不做，首页和地图基本是空的。

### 5. 跑实时数据

Web 服务和实时数据是两个进程，可以分开跑。页面「服务管理」里点「启动进程」，或者命令行：

```powershell
.\agvmon.exe run udp
```

用 ZeroMQ 或 MQTT 就换成 `run zeromq` / `run exmq`。

### 6. 开机自启（可选）

```powershell
.\agvmon.exe env add
.\agvmon.exe autostart add
```

第一条把程序目录加进当前用户的 PATH，第二条把启动脚本写进 `shell:startup`。取消用 `autostart remove` 和 `env remove`，不需要管理员权限。

## Linux

有 `linux64` 的包，用法一样：解压后 `./agvmon run web`。

也可以源码部署，需要 Python ≥ 3.12 和 Redis：

```bash
pip install -e .
cd web && npm install && npm run build && cd ..
python main.py run web
```

仓库里带了 `agvmon.service`，按实际路径改一下 `WorkingDirectory` 和 `ExecStart`，然后：

```bash
sudo cp agvmon.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now agvmon
```

`WorkingDirectory` 必须是应用根目录。`config.toml`、`log/`、`lua_script/` 都是按当前目录找的，工作目录不对就会出现「配置改了不生效」或者「用户脚本丢了」。

## 升级

设置有「检查更新」，配置里也能开自动检查。页面里更新会下载新包、退出进程、覆盖并自动拉起新版本。

手动升级就是从更新服务器下载新的 zip，覆盖解压到原目录。覆盖不会丢东西：`config.toml`、`lua_script/`、日志和缓存都在程序目录，更新包只覆盖包里的文件，不做清理。稳妥起见，升级前把 `config.toml` 备份一份，然后重启服务。

## 几个容易踩的坑

- **页面能打开但没数据**：先看 Redis 起没起，再看 RCMS 地址，最后确认缓存构建过、实时进程在跑。这些都正常，才轮到网络和防火墙。
- **换机器访问**：`[web] host` 保持 `0.0.0.0`，Windows 防火墙放行端口。「设置」页只有本机能写，远程打开是只读的。
- **地图监控和任务查询是空的**：这两块依赖 RCS 4.x 的接口；WCS 设备状态、电梯报文要有对应系统接入。没接入时页面显示空状态，不是坏了。
- **用户脚本 / Web Shell / 局域网发现打不开**：这些默认不一定开着，用之前在设置或配置里启用。

## 最后

![关于页](./README.assets/blog-about.png)

*关于页：版本、运行时长、技术栈和最近的提交记录都在这*

仓库：<https://github.com/2412322029/agvmon>

配置项、Lua 脚本写法、打包流程这些细节在 [README.md](./README.md) 和 [LUA_SCRIPT_GUIDE.md](./LUA_SCRIPT_GUIDE.md) 里。项目目前是内部使用，RCS / WCS 的接口版本和车型差异比较大，功能能不能用，以现场实际环境为准。