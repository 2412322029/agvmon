import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/',
      name: 'home',
      meta: {
        disc: '首页',
      },
      component: () => import('../views/Home.vue'),
    },
    // Service Interface Pages
    {
      path: '/service',
      name: 'service',
      meta: {
        disc: '服务管理',
      },
      component: () => import('../views/ServiceDashboard.vue'),
    },
    {
      path: '/service/build_from_cache',
      name: 'build_from_cache',
      meta: {
        disc: '从缓存构建',
      },
      component: () => import('../views/BuildFromCache.vue'),
    },
    {
      path: '/service/build_from_raw',
      name: 'build_from_raw',
      meta: {
        disc: '从原始数据构建',
      },
      component: () => import('../views/BuildFromRaw.vue'),
    },
    // Map Interface Pages
    {
      path: '/map',
      name: 'map',
      meta: {
        disc: '拓扑地图',
      },
      component: () => import('../views/MapView.vue'),
    },
    // RCS2000 地图监控（JSON 拓扑地图 + 实时机器人 + 点击移动）
    {
      path: '/topology',
      name: 'topology',
      meta: {
        disc: '地图监控',
      },
      component: () => import('../views/MapMonitorView.vue'),
    },
    // 旧地址兼容
    {
      path: '/topology-json',
      redirect: '/topology',
    },
    // 3D 地图（拓扑 + 库位/货架 + 实时机器人）
    {
      path: '/topology-3d',
      name: 'topology-3d',
      meta: {
        disc: '3D 地图',
      },
      component: () => import('../views/Map3DView.vue'),
    },
    // 旧地址兼容：HK 地图 / 激光回放已并入 日志分析
    {
      path: '/hk-map',
      redirect: (to) => ({ path: '/log-parser', hash: '#hk', query: to.query }),
    },
    // 旧地址兼容：RCD 日志已并入 日志分析 → AGV 日志
    {
      path: '/rcd-log',
      redirect: () => ({ path: '/log-parser', hash: '#agv-rcd' }),
    },
    // 任务派发（绑定解绑 / 生成任务）
    {
      path: '/task-dispatch',
      name: 'task-dispatch',
      meta: {
        disc: '任务派发',
      },
      component: () => import('../views/TaskDispatchView.vue'),
    },
    // Task Query Page
    {
      path: '/task-query',
      name: 'task-query',
      meta: {
        disc: '任务查询',
      },
      component: () => import('../views/TaskQueryView.vue'),
    },
    // RCS Web Login Page
    {
      path: '/rcs-web-login',
      name: 'rcs-web-login',
      meta: {
        disc: 'RCS Web 登录',
      },
      component: () => import('../views/RCSWebLogin.vue'),
    },
    // AI 助手（对话式运维：让模型调用本系统 /api 接口）
    {
      path: '/assistant',
      name: 'assistant',
      meta: {
        disc: 'AI 助手',
      },
      component: () => import('../views/AssistantView.vue'),
    },
    // Exception Records Page
    {
      path: '/exception-records',
      name: 'exception-records',
      meta: {
        disc: '异常记录',
      },
      component: () => import('../views/ExceptionRecordsView.vue'),
    },
    // Log Parser Page
    {
      path: '/log-parser',
      name: 'log-parser',
      meta: {
        disc: '日志分析',
      },
      component: () => import('../views/LogParser.vue'),
    },
    // AMR 实时激光轮廓（HKMV 抓包 / 数据流回放）
    {
      path: '/laser-outline',
      name: 'laser-outline',
      meta: {
        disc: '激光轮廓',
      },
      component: () => import('../views/LaserOutlineView.vue'),
    },
    // AGV Protocol Parser Page
    {
      path: '/agv-eq-protocol-parser',
      name: 'agv-eq-protocol-parser',
      meta: {
        disc: 'AGV-EQ协议解析',
      },
      component: () => import('../views/AGVProtocolParser.vue'),
    },
    // Lift (电梯 AB66) Protocol Tool Page
    {
      path: '/lift-protocol',
      name: 'lift-protocol',
      meta: {
        disc: '电梯报文工具',
      },
      component: () => import('../views/LiftProtocolView.vue'),
    },
    // SSH View Page
    {
      path: '/ssh',
      name: 'ssh',
      meta: {
        disc: 'SSH 文件管理',
      },
      component: () => import('../views/SSHView.vue'),
    },
    // SSH Connections View Page
    {
      path: '/ssh-mgr',
      name: 'ssh-mgr',
      meta: {
        disc: 'SSH 管理',
      },
      component: () => import('../views/SSHConnectionManagementView.vue'),
    },
    // TCP Client (debug tool) Page
    {
      path: '/tcp-client',
      name: 'tcp-client',
      meta: {
        disc: 'TCP 客户端',
      },
      component: () => import('../views/TCPClientView.vue'),
    },
    // 用户自定义脚本（Lua 沙箱）管理页
    {
      path: '/user-script',
      name: 'user-script',
      meta: {
        disc: '用户脚本',
      },
      component: () => import('../views/UserScriptView.vue'),
    },
    // AGV 直连控制（RoboLink 协议：新 TLS 9002 / 旧 8060）
    {
      path: '/agv-control',
      name: 'agv-control',
      meta: {
        disc: 'AGV 控制',
      },
      component: () => import('../views/AgvControlView.vue'),
    },
    // Lua 脚本编写指南（LUA_SCRIPT_GUIDE.md 随 Vite 打包进前端）
    {
      path: '/lua-help',
      name: 'lua-help',
      meta: {
        disc: 'Lua 帮助',
      },
      component: () => import('../views/LuaHelp.vue'),
    },
    // File Upload View Page
    {
      path: '/file-upload',
      name: 'file-upload',
      meta: {
        disc: '文件上传管理',
      },
      component: () => import('../views/FileUploadView.vue'),
    },
    // Image Decode View Page
    {
      path: '/dmdtx-decode',
      name: 'dmdtx-decode',
      meta: {
        disc: 'DM编解码',
      },
      component: () => import('../views/ImageDecodeView.vue'),
    },
    // Chat View Page
    {
      path: '/chat',
      name: 'chat',
      meta: {
        disc: '聊天室',
      },
      component: () => import('../views/ChatView.vue'),
    },
    // Web Shell Page
    {
      path: '/shell',
      name: 'shell',
      meta: { disc: 'Web Shell' },
      component: () => import('../views/WebShellView.vue'),
    },
    // Projects View Page — 一个项目一份 config.toml，切换项目替换活动配置
    {
      path: '/projects',
      name: 'projects',
      meta: {
        disc: '项目配置',
      },
      component: () => import('../views/ProjectsView.vue'),
    },
    // Setting View Page
    {
      path: '/setting',
      name: 'setting',
      meta: {
        disc: '设置',
      },
      component: () => import('../views/setting.vue'),
    },
    // WCS Device Status Page
    {
      path: '/wcs-status',
      name: 'wcs-status',
      meta: {
        disc: 'WCS设备状态',
      },
      component: () => import('../views/WCSDeviceStatus.vue'),
    },
    // Gossip Network Page
    {
      path: '/gossip',
      name: 'gossip',
      meta: {
        disc: '局域网',
      },
      component: () => import('../views/GossipView.vue'),
    },
    // 服务器选择（安卓客户端未连接时的首页；也可从这里切换服务器）
    {
      path: '/servers',
      name: 'servers',
      meta: {
        disc: '服务器',
      },
      component: () => import('../views/ServerConnect.vue'),
    },
    // About Page
    {
      path: '/about',
      name: 'about',
      meta: {
        disc: '关于',
      },
      component: () => import('../views/About.vue'),
    },
    {
      path: '/test',
      name: 'test',
      meta: {
        disc: 'test',
      },
      component: () => import('../components/pathshow.vue'),
    },
    // 404 Not Found Page
    {
      path: '/:pathMatch(.*)*',
      name: '404',
      meta: {
        disc: '404 未找到',
      },
      component: () => import('../views/404.vue'),
    }
  ],
})

// 安卓壳内：还没选服务器时，只允许停留在 /servers，避免其它页面请求打进空代理。
router.beforeEach((to) => {
  const shell = typeof window !== 'undefined' ? window.AndroidShell : null
  if (!shell || typeof shell.getServer !== 'function') return true
  let connected = true
  try {
    connected = !!shell.getServer()
  } catch {
    return true
  }
  if (connected || to.path === '/servers') return true
  return { path: '/servers', replace: true }
})

export default router
