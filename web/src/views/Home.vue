<script setup>
import TaskDisplayComponent from '@/components/TaskDisplayComponent.vue'
import PathShow from '@/components/pathshow.vue'
import RobotInfoModal from '@/components/RobotInfoModal.vue'
import SSHComponent from '@/components/ssh.vue'
import AlarmInfoBar from '@/components/AlarmInfoBar.vue'
import AlarmCenterModal from '@/components/AlarmCenterModal.vue'
import { alarmDeviceId, alarmMatchesMap } from '@/composables/alarms.js'
import {
  NButton, NCard, NDataTable,
  NDivider, NDrawer,
  NEmpty, NFlex,
  NForm,
  NFormItem, NInput, NInputNumber, NModal, NProgress, NRadioButton, NRadioGroup, NScrollbar, NSelect,
  NSpace, NSwitch, NTabPane, NTabs, NTag, NText, useDialog, useLoadingBar, useMessage
} from 'naive-ui'
import { UAParser } from 'ua-parser-js'
import { computed, h, inject, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { robotCargoInfo, robotCargoText } from '@/composables/cargo'
import { isLmrRobot, robotCategoryLabel } from '@/composables/robotType'
import { homeRobotRegistry, openAgvControlModal } from '@/composables/agvControlModal'
import { useTimeOffset } from '@/composables/timeOffset'
const robotImgUrl = computed(() => location.origin + '/api/robot_img/online.png')
const robotoffImgUrl = computed(() => location.origin + '/api/robot_img/offline.png')
const robot_fullImgUrl = computed(() => location.origin + '/api/robot_img/full.png')
const clicktimes = ref(Number(localStorage.getItem('clicktimes')) || 3);
const showpath = ref(Boolean(localStorage.getItem('showpath')) || true);
function saveShowPath() {
  localStorage.setItem('showpath', showpath.value);
}
function saveClickTimes() {
  localStorage.setItem('clicktimes', clicktimes.value);
}
// 解析滚筒状态码，返回4个位置的状态数组
// 后4位从左到右：左下(1)、左上(2)、右下(3)、右上(4)
const rollerPositions = computed(() => {
  if (!selectedRobot.value) return [false, false, false, false]

  // 获取滚筒状态码，默认0
  const rollerStatus = selectedRobot.value.roller_status_code || 0

  // 取后4位数字，转换为字符串并确保4位（不足补0）
  const last4Digits = String(rollerStatus).slice(-4).padStart(4, '0')
  // 分割为数组，转换为布尔值（0为false，1为true）
  return last4Digits.split('').map(digit => digit === '1')
})
// 响应式抽屉宽度
const drawerWidth = computed(() => {
  // 根据屏幕尺寸动态调整抽屉宽度
  if (window.innerWidth <= 480) {
    return '80%' // 小屏手机使用95%宽度
  } else if (window.innerWidth <= 768) {
    return '80%' // 平板使用90%宽度
  } else {
    return '500px' // 桌面使用固定宽度
  }
})
const canvasWidth = ref((drawerWidth.value === '500px') ? 450 : 350) 
// 初始化loading bar
const loadingBar = useLoadingBar()
const message = useMessage()
const dialog = useDialog()
const router = useRouter()
const { timeOffsetSeconds } = useTimeOffset()
const isConnected = ref(false)
const ws = ref(null)
// 状态管理
const robotData = ref([])
// 平均电量跟随当前地图筛选结果，切换地图后不会继续显示其他地图的电量
const avgbattery = computed(() => {
  const list = mapFilteredData.value || []
  if (!list.length) return 0
  return Math.round(
    list.reduce((sum, item) => sum + Number(item.battery || 0), 0) / list.length,
  )
})
const loading = ref(true)
const timestamp = ref('')
// 告警（后端聚合：AMS 推送 + 平台告警 + 机器人实时告警）
const activeAlarms = ref([])
const alarmConfig = ref({ alarm_tip: 1, alarm_clear_time: 30 })
const alarmSummary = ref({ active_count: 0, by_map: {} })
const alarmServerTime = ref(0)
const throughputByMap = ref({})
const showAlarmCenter = ref(false)
const selectedAlarm = ref(null)
const allowedAlarms = computed(() => activeAlarms.value.filter((item) => Number(item.status) === 1))
const currentMapAlarmCount = computed(() => {
  const tip = Number(alarmConfig.value?.alarm_tip ?? 1)
  if (tip === 0) return 0
  return allowedAlarms.value.filter((item) => {
    if (!alarmMatchesMap(item, mapCode.value)) return false
    if (tip === 2 && Number(item.level) !== 1) return false
    return true
  }).length
})
const activeAlarmDeviceIds = computed(() => {
  const ids = new Set()
  for (const alarm of allowedAlarms.value) {
    if (Number(alarm.module) !== 1) continue
    const id = alarmDeviceId(alarm)
    if (id) ids.add(id)
  }
  return ids
})
const currentMapThroughput = computed(() => {
  const code = String(mapCode.value || '').trim().toUpperCase()
  const entry = code ? throughputByMap.value?.[code] : null
  return entry?.throughput ?? null
})
function applyAlarmPayload(payload) {
  if (!payload || typeof payload !== 'object') return
  if (Array.isArray(payload.alarms)) activeAlarms.value = payload.alarms
  if (payload.alarmSummary && typeof payload.alarmSummary === 'object') {
    alarmSummary.value = payload.alarmSummary
  }
  if (payload.alarmConfig && typeof payload.alarmConfig === 'object') {
    alarmConfig.value = payload.alarmConfig
  }
  if (payload.serverTime) alarmServerTime.value = Number(payload.serverTime) || 0
  if (payload.throughputByMap && typeof payload.throughputByMap === 'object') {
    throughputByMap.value = payload.throughputByMap
  }
}
async function loadActiveAlarms() {
  try {
    const resp = await fetch('/api/alarms/list?status=1&limit=1000')
    if (!resp.ok) return
    const data = await resp.json()
    if (Array.isArray(data?.alarms)) activeAlarms.value = data.alarms
    if (data?.config && typeof data.config === 'object') alarmConfig.value = data.config
    if (data?.server_time) alarmServerTime.value = Number(data.server_time) || 0
  } catch {
    /* 告警接口不可用时保留实时推送的数据 */
  }
}
function handleAlarmSelect(alarm) {
  selectedAlarm.value = alarm || null
}
function locateAlarm(alarm) {
  if (!alarm) return
  selectedAlarm.value = alarm
  const targetMap = String(alarm.map_code || '').trim().toUpperCase()
  if (targetMap && targetMap !== String(mapCode.value || '').trim().toUpperCase()) {
    const found = mapinfo.value.find(
      (item) => String(item?.code || '').trim().toUpperCase() === targetMap,
    )
    if (found) {
      mapCode.value = String(found.code || '').trim()
      saveHomeMapCode(mapCode.value)
    }
  }
  const deviceId = alarmDeviceId(alarm)
  if (!deviceId) {
    message.info(alarm.map_code ? `告警来自地图 ${alarm.map_code}` : '该告警没有关联设备')
    return
  }
  const robot = (robotData.value || []).find(
    (item) => String(item.RobotId ?? item.id ?? '') === deviceId,
  )
  if (robot) {
    showRobotDetail(robot)
  } else {
    message.warning(`未找到设备 ${deviceId}（可能不在当前实时数据中）`)
  }
}
function homeAlarmRowProps(row) {
  const id = String(row?.RobotId ?? row?.id ?? '')
  if (id && activeAlarmDeviceIds.value.has(id)) {
    return { style: 'background: rgba(234, 31, 31, 0.06)' }
  }
  return {}
}
const active_connections = ref('')
const active_connections_detail = ref([])
const messageText = ref('正在获取机器人状态数据...')
// Tab状态
const activeTab = ref('all') // all, abnormal, removed
// tabs类型
const tabsType = ref(localStorage.getItem('tabs_type') || 'segment')
// 是否显示平均电量
const showAvgBattery = ref(localStorage.getItem('show_avg_battery') !== 'false')
const abnormal_e_offline = ref(localStorage.getItem('abnormal_e_offline') !== 'false')
const darkMode = inject('darkMode', ref(localStorage.getItem('dark_mode') === 'true'))
const selectedRobot = ref(null)
const showDetailDrawer = ref(false)
// AMR 信息弹窗（类型 / AMR / 货架 / 暂停继续）
const showRobotModal = ref(false)
const modalRobotId = ref('')
const modalRobot = computed(
  () => robotData.value.find((item) => String(item.RobotId) === String(modalRobotId.value)) || null,
)
const openRobotModal = (robot) => {
  if (!robot) return
  modalRobotId.value = String(robot.RobotId ?? robot.id ?? '')
  showRobotModal.value = true
}
// 详情抽屉标签页状态
const detailActiveTab = ref('info')
// SSH面板状态
const showSSHPanel = ref(false)
// 设置抽屉状态
const showSettingsDrawer = ref(false)
// RCS 4.x 机器人类型（名称 / 长宽），用于详情页显示机型和地图按机型绘制
const amrTypes = ref({})
const selectedRobotTypeName = computed(() => {
  const code = String(selectedRobot.value?.amr_type ?? '')
  if (!code) return '未知'
  return amrTypes.value[code]?.name || code
})
const selectedRobotCategory = computed(
  () => robotCategoryLabel(selectedRobot.value, amrTypes.value) || '未知',
)
const selectedRobotCargo = computed(() =>
  robotCargoText(selectedRobot.value, isRobotOffline(selectedRobot.value)),
)
const selectedRobotOnline = computed(() => {
  const robot = selectedRobot.value
  if (!robot) return false
  const value = robot.online
  const hasOnline = value !== undefined && value !== null && value !== ''
  if (hasOnline) return !(value === 0 || value === '0' || value === false)
  return !isRobotOffline(robot)
})
const selectedRobotPaused = computed(() => {
  const robot = selectedRobot.value
  if (!robot) return false
  if (Number(robot.status_code ?? robot.statusCode) === 5) return true
  if (robot.stop !== undefined && robot.stop !== null) return Boolean(robot.stop)
  return String(robot.status || '').includes('暂停')
})
function applyPauseLocal(amrCode, stop) {
  const id = String(amrCode ?? '')
  const target = robotData.value.find((item) => String(item.RobotId ?? item.id) === id)
  if (!target) return
  const code = Number(target.status_code ?? target.statusCode)
  if (stop) {
    if (code !== 5) {
      target.prevPauseStatusCode = target.status_code
      target.prevPauseStatus = target.status
      target.status_code = 5
      target.status = '机器人暂停'
    }
  } else if (code === 5) {
    target.status_code = target.prevPauseStatusCode ?? 0
    if (String(target.status || '').includes('暂停')) {
      target.status = target.prevPauseStatus ?? ''
    }
  }
  target.stop = Boolean(stop)
  target.display_status = stop ? '暂停' : target.display_status === '暂停' ? '正常' : target.display_status
  target.status_color = stop ? 'warning' : target.status_color === 'warning' ? 'success' : target.status_color
  if (selectedRobot.value && String(selectedRobot.value.RobotId ?? selectedRobot.value.id) === id) {
    selectedRobot.value = target
  }
}
function onRobotControlChanged({ amrCode, stop } = {}) {
  applyPauseLocal(amrCode, stop)
}
// 只有 LMR 潜伏机器人支持举升/下降
const selectedRobotIsLmr = computed(() => isLmrRobot(selectedRobot.value, amrTypes.value))
const selectedPathCount = computed(() => {
  const paths = selectedRobot.value?.paths
  const count =
    paths?.Paths?.['@Count'] ??
    paths?.Path?.length ??
    paths?.paths?.Paths?.['@Count'] ??
    paths?.paths?.Path?.length ??
    0
  return Number(count) || 0
})
const selectedBlockCellCount = computed(() => {
  const blocks = selectedRobot.value?.block_cell?.Blocks
  return Number(blocks?.['@Count'] ?? blocks?.Block?.length ?? 0) || 0
})
const loadAmrTypes = async () => {
  try {
    const resp = await fetch('/api/json_topology/amr_types')
    if (!resp.ok) return
    const data = await resp.json()
    if (data?.types && typeof data.types === 'object') {
      amrTypes.value = data.types
    }
  } catch {
    /* 机型名称只是展示信息，接口不可用时保留类型代码 */
  }
}

// SSH连接配置
const sshConfig = reactive({
  username: '',  // 默认用户名
  password: ''  // 默认密码
})

// 处理标签切换
const handleTabChange = (tabName) => {
  if (tabName === 'files') {
    showSSHPanel.value = true
  } else {
    showSSHPanel.value = false
  }
}

// 监听标签变化，在抽屉打开时如果切换到files标签，也要显示SSH面板
watch(detailActiveTab, (newVal) => {
  if (newVal === 'files' && showDetailDrawer.value) {
    showSSHPanel.value = true
  } else if (newVal !== 'files') {
    showSSHPanel.value = false
  }
})

// 显示机器人详细信息
const showRobotDetail = (robot) => {
  selectedRobot.value = robot
  showDetailDrawer.value = true
  // Move focus to drawer when it opens to prevent focus retention in main content
  setTimeout(() => {
    const drawerContent = document.querySelector('.detail-drawer-content')
    if (drawerContent) {
      drawerContent.setAttribute('tabindex', '-1')
      // drawerContent.focus()
    }
  }, 100)
  // SSH 账号密码由后端读取 config.toml [agv] 依次尝试，前端不再按版本猜密码
  sshConfig.username = ''
  sshConfig.password = ''
}

// 关闭机器人详细信息
const closeDetailModal = () => {
  selectedRobot.value = null
  showDetailDrawer.value = false
  showSSHPanel.value = false  // 关闭SSH面板，这将导致断开连接

}

// 打开 AGV 控制弹窗：使用小车 IP + 车号作为连接名称；离线/无 IP 时仍可打开并手动填写 IP
const openAgvControlForRobot = (robot) => {
  if (!robot) return
  const host = String(robot.ip || '').trim()
  const name = String(robot.RobotId ?? robot.id ?? robot.agv_id ?? '').trim()
  if (showDetailDrawer.value) closeDetailModal()
  if (!host) {
    message.info(`小车 ${name || ''} 当前无 IP 信息，已打开控制面板，请手动填写 IP`)
  }
  openAgvControlModal({
    host,
    name,
    title: name ? `AGV 控制 · ${name}` : 'AGV 控制',
    autoConnect: Boolean(host),
  })
}

// 打开激光轮廓实时页面：带入小车 IP 并自动连接
const openLaserOutlineForRobot = (robot) => {
  if (!robot) return
  const host = String(robot.ip || '').trim()
  const name = String(robot.RobotId ?? robot.id ?? robot.agv_id ?? '').trim()
  if (showDetailDrawer.value) closeDetailModal()
  if (!host) {
    message.info(`小车 ${name || ''} 当前无 IP 信息，已打开激光轮廓页面，请手动填写 IP`)
  }
  router.push({
    path: '/laser-outline',
    query: { host, name, auto: host ? '1' : '0' },
  })
}

// 异常记录模态框相关
const showAddExceptionModal = ref(false)
const showConnectionDetailModal = ref(false)
const exceptionForm = ref({
  agv_id: '',
  problem_description: '',
  agv_status: '',
  remarks: ''
})

// 解析 User-Agent
const parseUA = (uaString) => {
  if (!uaString) return '未知客户端'
  // APK 客户端 UA：应用名/版本 + Chrome/内核版本
  const app = /^(\S+)\/(\S+)\s+Chrome\/(\d+)/i.exec(uaString)
  if (app) {
    return `安卓客户端 · ${app[1]} v${app[2]} · Chrome ${app[3]}`
  }
  const parser = new UAParser(uaString)
  const browser = parser.getBrowser()
  const os = parser.getOS()
  const device = parser.getDevice()
  const parts = []
  const deviceName = [device.vendor, device.model].filter(Boolean).join(' ')
  if (deviceName) parts.push(deviceName)
  if (os.name) parts.push(`${os.name}${os.version ? ' ' + os.version : ''}`)
  if (browser.name) parts.push(`${browser.name}${browser.version ? ' ' + browser.version : ''}`)
  return parts.join(' · ') || '未知客户端'
}

// 本机连接标识：随 WebSocket 地址带给后端，用于在连接详情里认出自己
const wsClientId = (() => {
  try {
    let id = sessionStorage.getItem('agvmon.ws.client')
    if (!id) {
      id = (crypto.randomUUID?.() || `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`)
      sessionStorage.setItem('agvmon.ws.client', id)
    }
    return id
  } catch {
    return ''
  }
})()

const isSelfConnection = (conn) => !!wsClientId && conn?.client_id === wsClientId

// 本机连接排在前面，打开详情先看到自己
const sortedConnections = computed(() =>
  [...active_connections_detail.value].sort(
    (a, b) => Number(isSelfConnection(b)) - Number(isSelfConnection(a)),
  ),
)

const moredetail = (agv_status, main_name, sub_name) => {
  if (agv_status.includes("机器人异常") || agv_status.includes("任务异常")) {
    return main_name || sub_name
  } else {
    return agv_status
  }
}
// 打开添加异常记录模态框
const openAddExceptionModal = () => {
  if (selectedRobot.value) {
    // 自动填充相关信息
    exceptionForm.value.agv_id = selectedRobot.value.RobotId

    // 构造问题描述：坐标(X,Y) + 状态文字
    const x = selectedRobot.value.position?.x || 0
    const y = selectedRobot.value.position?.y || 0
    const coordinates = `${x},${y}`

    exceptionForm.value.problem_description = coordinates

    // 使用状态码对应的文字作为小车状态
    // const statusCode = selectedRobot.value.status_code || 0
    const statusText = selectedRobot.value.status || '未知状态'
    exceptionForm.value.agv_status = moredetail(statusText)

    exceptionForm.value.remarks = ''
  }
  showAddExceptionModal.value = true
}

// 关闭添加异常记录模态框
const closeAddExceptionModal = () => {
  showAddExceptionModal.value = false
  // 重置表单
  exceptionForm.value = {
    agv_id: '',
    problem_description: '',
    agv_status: '',
    remarks: ''
  }
}

// 打开设置抽屉
const openSettingsDrawer = () => {
  showSettingsDrawer.value = true
}

// 关闭设置抽屉
const closeSettingsDrawer = () => {
  showSettingsDrawer.value = false
}

// 保存Tab类型设置
const saveTabsType = (value) => {
  localStorage.setItem('tabs_type', value)
}
const saveShowAvgBattery = (value) => {
  localStorage.setItem('show_avg_battery', value)
}
const saveabnormal_e_offline = (value) => {
  localStorage.setItem('abnormal_e_offline', value)
}
const savedarkMode = (value) => {
  localStorage.setItem('dark_mode', value)
}

watch(darkMode, (newVal) => {
  document.documentElement.dataset.theme = newVal ? 'dark' : 'light'
})


// 提交异常记录
const submitExceptionRecord = async () => {
  try {
    const response = await fetch('/api/rcms/add_exception_logs', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        agv_id: exceptionForm.value.agv_id,
        problem_description: exceptionForm.value.problem_description,
        agv_status: exceptionForm.value.agv_status,
        remarks: exceptionForm.value.remarks
      })
    })

    const data = await response.json()

    if (data.message === 'success') {
      message.success('异常记录添加成功')
      closeAddExceptionModal()
    } else {
      message.error(`添加失败: ${data.errors?.[0] || JSON.stringify(data.detail) || '未知错误'}`)
    }
  } catch (error) {
    message.error(`提交异常记录时发生错误: ${error.message}`)
  }
}
const timeage = (time) => {
  // 用“服务器时间 - 本地时间”的偏移修正浏览器与服务器时钟差，避免误判断线
  const now = Date.now() + Number(timeOffsetSeconds.value || 0) * 1000
  const then = typeof time === 'number' ? time : new Date(time).getTime()
  const diff = now - then
  if (!Number.isFinite(diff)) {
    return ''
  }

  // 转换为秒
  const diffSeconds = Math.floor(diff / 1000)

  // 超过10秒才显示时间
  if (diffSeconds <= 10) {
    return ''
  }

  // 定义时间单位
  if (diffSeconds < 60) {
    return `↓${diffSeconds}s`
  } else if (diffSeconds < 3600) {
    const minutes = Math.floor(diffSeconds / 60)
    return `↓${minutes}m`
  } else if (diffSeconds < 86400) {
    const hours = Math.floor(diffSeconds / 3600)
    return `↓${hours}h`
  } else {
    const days = Math.floor(diffSeconds / 86400)
    return `↓${days}d`
  }
}

/**
 * EXMQ 数据带 online 字段，应以它为准；ZeroMQ 旧数据没有 online，才回退到时间判断。
 * 之前统一用 timeage 会把“在线但时间戳稍旧”的车误判为离线。
 */
const isRobotOffline = (item) => {
  if (!item) return true
  const hasOnline = item.online !== undefined && item.online !== null && item.online !== ''
  if (hasOnline) {
    return item.online === 0 || item.online === '0' || item.online === false
  }
  const statusText = String(item.status_text || item.status || '')
  if (statusText === '离线' || item.display_status === '离线') return true
  return timeage(item.time * 1000) !== ''
}

const colored = (row) => {
  let s = "var(--n-text-color)"
  if (row.abnormal || row.status_code == 67 || (row.status && row.status.includes('异常'))) {
    s = "red"
  }
  if (row.status_text.includes('遇障') || row.status_text.includes('对接微调中')) {
    s = "#FF9900"
  }

  return s
}
const sortstate = ref(null)
watch(sortstate, (newVal) => {
  localStorage.setItem("table_sort", JSON.stringify(newVal))
}, { deep: true })
// 表格列配置
const columns = [
  {
    title: '机器人ID',
    key: 'RobotId',
    sorter: (A, B) => Number(A.RobotId) - Number(B.RobotId),
    render(row) {
      const offline = isRobotOffline(row)
      // 在线机器人即使上报时间稍旧也不显示“离线时长”，避免误读
      const timeInfo = offline ? timeage(row.time * 1000) : ''
      return h('div', {
        class: 'robot-id-container',
        style: {
          color: offline ? "red" : "var(--n-text-color)"
        },
      }, { default: () => timeInfo ? `${row.RobotId}\n${timeInfo}` : row.RobotId })
    }
  },
  {
    title: '状态',
    key: 'display_status',
    sorter: (A, B) => A.display_status.localeCompare(B.display_status, "zh-CN"),
    render(row) {
      return h('div', {
        class: 'status-tag-container',
      }, [
        h(NTag, {
          type: row.status_color,
          round: true,
          style: {
            cursor: 'pointer'
          },
          onClick: () => showRobotDetail(row)
        }, { default: () => row.display_status })
      ])
    }
  },
  {
    title: '设备任务',
    key: 'device_task',
    sorter: (A, B) => Number(A.status_code) - Number(B.status_code),
    render(row) {
      return h('div', {
        class: 'device-task-container',
        style: {
          color: colored(row)
        },
      }, { default: () => row.device_task || '-' })
    }
  },
  {
    title: '载货',
    key: 'cargo_text',
    sorter: (A, B) => String(A.cargo_text).localeCompare(String(B.cargo_text), 'zh-CN'),
    render(row) {
      if (!row.cargo_text || row.cargo_text === '-') {
        return h('span', { style: { color: 'var(--n-text-color-3)' } }, '-')
      }
      return h(NTag, {
        size: 'small',
        round: true,
        bordered: false,
        type: row.cargo_loaded ? 'info' : 'default',
        style: { cursor: 'pointer' },
        onClick: () => showRobotDetail(row),
      }, { default: () => row.cargo_text })
    },
  },
  {
    title: '电量',
    key: 'battery_text',
    sorter: (A, B) => Number(A.battery) - Number(B.battery),
    render(row) {
      // 获取电池百分比数值
      const batteryValue = parseInt(row.battery_text) || 0
      const batteryPercent = Math.max(0, Math.min(100, batteryValue))
      let color = `black`
      if (batteryPercent <= 30) {
        color = "red"
      } else if (batteryPercent <= 80) {
        color = `var(--n-text-color)`
      } else {
        color = `green`
      }
      return h('div', {
        class: 'battery-container',
        style: {
          color: color
        },
      }, { default: () => row.battery_text + (row.status_code == 7 ? '⚡' : '') })
    }
  },
  {
    title: '速度',
    key: 'speed_text',
    sorter: (A, B) => Number(A.speed) - Number(B.speed),

  },
  {
    title: '报警信息',
    sorter: (A, B) => String(A.alarm_text || '').localeCompare(String(B.alarm_text || ''), "zh-CN"),
    key: 'alarm_text',
    render(row) {
      const id = String(row?.RobotId ?? row?.id ?? '')
      const hasAlarm = id && activeAlarmDeviceIds.value.has(id)
      const text = row.alarm_text || '无'
      return h('span', {
        style: {
          color: (hasAlarm || row.abnormal) && text !== '无' ? '#dc2626' : undefined,
          fontWeight: hasAlarm ? 600 : undefined,
        },
      }, text)
    }
  },
  {
    title: '操作',
    key: 'actions',
    render(row) {
      return h('div', { style: 'display: flex; gap: 6px; align-items: center;' }, [
        h(NButton, {
          size: 'tiny',
          secondary: true,
          onClick: () => openRobotModal(row),
        }, { default: () => 'AMR 信息' }),
        h(NButton, {
          size: 'tiny',
          secondary: true,
          type: 'primary',
          onClick: () => openAgvControlForRobot(row),
        }, { default: () => 'AGV 控制' }),
      ])
    },
  },
  // {
  //   title: '操作',
  //   key: 'actions',
  //   render(row) {
  //     return h(NButton, {
  //       size: 'small',
  //       type: 'primary',
  //       onClick: () => showRobotDetail(row)
  //     }, { default: () => '查看详情' })
  //   }
  // }
]

// 连接WebSocket
const connectWebSocket = () => {
  loading.value = true
  messageText.value = '正在连接服务器...'

  try {
    // 创建WebSocket连接（使用相对路径）
    const wsUrl = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const wsPath = `${wsUrl}//${window.location.host}/ws/robot-status${wsClientId ? `?client=${encodeURIComponent(wsClientId)}` : ''}`
    console.log('正在连接WebSocket:', wsPath)
    ws.value = new WebSocket(wsPath)

    // 连接打开
    ws.value.onopen = () => {
      console.log('WebSocket连接已打开')
      isConnected.value = true
      loading.value = false
      messageText.value = 'WebSocket连接已打开'
      console.log('连接状态:', isConnected.value)
      // 断线重连后立即补齐告警，避免等待下一轮全量推送
      loadActiveAlarms()
    }

    // 接收消息
    ws.value.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data)
        if (data.type == 'heartbeat') {
          ws.value.send("heartbeat")
          return
        }
        // 高频位置差异消息只服务地图渲染，表格仍按低频全量消息刷新
        if (data.type === 'ROBOT_POSE') return
        applyAlarmPayload(data)
        // 转换数据格式，添加友好的文本显示
        timestamp.value = data.timestamp || ''
        active_connections.value = data.active_connections || 0
        active_connections_detail.value = data.active_connections_detail || []
        const formattedData = Object.values(data.data || {}).map(item => {
          // 确定显示状态和颜色，基于showrobot.py的逻辑
          let displayStatus = '正常'
          let statusColor = 'success'

          // 离线状态优先：EXMQ 的 online 字段比时间戳可靠
          if (isRobotOffline(item)) {
            displayStatus = '离线'
            statusColor = 'default'
          }
          // 异常状态判断
          else if (item.abnormal || [67, 61].includes(Number(item.status_code)) || (item.status && item.status.includes('异常'))) {
            displayStatus = '异常'
            statusColor = 'error'
          }
          // 暂停状态判断
          else if (item.stop || Number(item.status_code) === 5) {
            displayStatus = '暂停'
            statusColor = 'warning'
          }
          // 排除状态判断
          else if (item.remove) {
            displayStatus = '排除'
            statusColor = 'info'
          }

          // 获取设备任务信息
          const device_task = item.status ? `${item.status}(${item.status_code || ''})` : '未知'
          const offline = isRobotOffline(item)
          const cargo = robotCargoInfo(item)

          return {
            ...item,
            // 转换状态为文本
            status_text: item.status || '未知',
            // 设备任务文本显示
            device_task: device_task,
            // 载货信息（货架/载具号 / 载货 / 空载），离线车统一显示 -
            cargo_text: offline ? '-' : cargo.text,
            cargo_loaded: !offline && cargo.loaded,
            // 转换电量为百分比文本
            battery_text: (item.battery || 0) + '%',
            alarm_text: item.alarm ? `${item.alarm.main_name || ''};${item.alarm.sub_name || ''}` : '无',
            // 显示状态信息
            display_status: displayStatus,
            status_color: statusColor,
            // 转换速度为文本
            speed_text: item.speed ? `${item.speed}` : '0'
          }
        })
        robotData.value = formattedData
        // 如果当前有选中的机器人，更新选中的机器人数据
        if (selectedRobot.value) {
          const updatedRobot = formattedData.find(robot => robot.RobotId === selectedRobot.value.RobotId)
          if (updatedRobot) {
            selectedRobot.value = updatedRobot
          }
        }
      } catch (error) {
        console.error('解析WebSocket消息错误:', error)
      }
    }

    // 连接关闭
    ws.value.onclose = () => {
      console.log('WebSocket连接已关闭')
      isConnected.value = false
      loading.value = false
      messageText.value = 'WebSocket连接已关闭'
      loadingBar.error()

      // 尝试重新连接
      // setTimeout(connectWebSocket, 3000)
    }

    // 连接错误
    ws.value.onerror = (error) => {
      console.error('WebSocket连接错误:', error)
      isConnected.value = false
      loading.value = false
      messageText.value = 'WebSocket连接错误'
      loadingBar.error()
    }

  } catch (error) {
    console.error('创建WebSocket连接失败:', error)
    isConnected.value = false
    loading.value = false
    messageText.value = '创建WebSocket连接失败'
    loadingBar.error()

    // 尝试重新连接
  }
}

// 断开WebSocket连接
const disconnectWebSocket = () => {
  if (ws.value) {
    ws.value.close()
    ws.value = null
  }
}

// 刷新数据
const refreshData = () => {
  if (isConnected.value) {
    loadingBar.start()
    // WebSocket会自动更新数据
    setTimeout(() => {
      loadingBar.finish()
    }, 1000)
  } else {
    connectWebSocket()
  }
}

const tableRef = ref(null)
// 生命周期钩子
onMounted(() => {
  connectWebSocket()
  getmaplist()
  loadAmrTypes()
  loadActiveAlarms()
})

onBeforeUnmount(() => {
  disconnectWebSocket()
  homeRobotRegistry.robots = []
  homeRobotRegistry.selected = null
})
const robotcount = reactive({
  all: 0,
  abnormal: 0,
  removed: 0,
  offline: 0
})

const tabsConfig = computed(() => [
  { name: 'all', label: `全部(${robotcount.all})`, count: robotcount.all },
  { name: 'abnormal', label: `异常(${robotcount.abnormal})`, count: robotcount.abnormal },
  { name: 'removed', label: `排除(${robotcount.removed})`, count: robotcount.removed },
  { name: 'offline', label: `离线(${robotcount.offline})`, count: robotcount.offline }
])

const getFilteredData = () => {
  let data = mapFilteredData.value || []
  let abnormalrbt, removedrbt = []
  if (abnormal_e_offline.value) {
    abnormalrbt = data.filter(item => (item.abnormal === true || item.status_code == 67 || item.display_status == "异常") && !isRobotOffline(item))
    removedrbt = data.filter(item => (item.remove === true) && !isRobotOffline(item))
  } else {
    abnormalrbt = data.filter(item => item.abnormal === true || item.status_code == 67 || item.display_status == "异常")
    removedrbt = data.filter(item => item.remove === true)
  }

  let offlinerbt = data.filter(isRobotOffline)

  robotcount.abnormal = abnormalrbt.length
  robotcount.removed = removedrbt.length
  robotcount.offline = offlinerbt.length
  robotcount.all = data.length
  switch (activeTab.value) {
    case 'abnormal':
      return abnormalrbt
    case 'removed':
      return removedrbt
    case 'offline':
      return offlinerbt
    default:
      return data
  }
}
const stopagv = async (agvcode = "", stop = false, mapcode = "") => {
  // 调用后端API，使用POST方法和JSON body
  const response = await fetch('/api/rcs_web/stopagv', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      "agvcode": agvcode,
      "stop": stop,
      "map_code": mapcode
    })
  })
  const data = await response.json()

  if (data.code == 0) {
    applyPauseLocal(agvcode, stop)
    message.success(data.message || (stop ? '已暂停' : '已继续'))
  } else {
    message.error(data.message || '操作失败')
  }
}
const liftagv = async (agvcode = "", action = "lift", mapcode = "") => {
  if (!selectedRobotIsLmr.value) {
    message.warning('仅 LMR 潜伏机器人支持举起/放下')
    return
  }
  const label = action === "lift" ? "举起" : "放下"
  const response = await fetch('/api/rcs_web/lift_amr', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      "amr_code": agvcode,
      "action": action,
      "map_code": mapcode
    })
  })
  const data = await response.json()

  if (data.code == 0 || data.success) {
    message.success(data.message || `已下发${label}指令`)
  } else {
    message.error(data.message || `${label}失败`)
  }
}
const confirmStopagv = (stop) => {
  const robot = selectedRobot.value
  if (!robot) return
  dialog.warning({
    title: stop ? '暂停机器人' : '继续机器人',
    content: stop
      ? `确认暂停机器人 ${robot.RobotId}？暂停后当前任务会停止执行。`
      : `确认让机器人 ${robot.RobotId} 继续执行任务？`,
    positiveText: stop ? '确认暂停' : '确认继续',
    negativeText: '取消',
    onPositiveClick: () => stopagv(robot.RobotId, stop, robot.map_code),
  })
}
const confirmLiftagv = (action) => {
  const robot = selectedRobot.value
  if (!robot) return
  if (!selectedRobotIsLmr.value) {
    message.warning('仅 LMR 潜伏机器人支持举起/放下')
    return
  }
  const label = action === "lift" ? "举起" : "放下"
  dialog.warning({
    title: `${label} AMR`,
    content: action === "lift"
      ? `确认对机器人 ${robot.RobotId} 执行「举起」？该指令会直接控制现场设备，请确认机器人周围安全。`
      : `确认对机器人 ${robot.RobotId} 执行「放下」？请确认货架/载具已放稳，周围无人。`,
    positiveText: `确认${label}`,
    negativeText: '取消',
    onPositiveClick: () => liftagv(robot.RobotId, action, robot.map_code),
  })
}
const removeagv = async (agvcode = "") => {
  const response = await fetch('/api/rcms/remove_agv_status?robot_id=' + agvcode, {
    method: 'DELETE',
  })
  const data = await response.json()
  message.error(data.message || JSON.stringify(data))
}
const mapinfo = ref([])
const mapCode = ref('')
// 实时数据源一次只覆盖一张地图，因此不提供“全部地图”
const mapOptions = computed(() =>
  (Array.isArray(mapinfo.value) ? mapinfo.value : [])
    .map((item) => {
      const code = String(item?.code || '').trim()
      const name = String(item?.name || '').trim()
      return {
        label: code && name ? `${code} · ${name}` : (name || code || '未命名地图'),
        value: code,
      }
    })
    .filter((item) => item.value),
)
const currentMap = computed(() => {
  const list = Array.isArray(mapinfo.value) ? mapinfo.value : []
  const code = mapCode.value.trim().toUpperCase()
  if (!list.length || !code) return null
  return list.find((item) => String(item?.code || '').trim().toUpperCase() === code) || null
})
const currentMapLabel = computed(() => {
  const list = Array.isArray(mapinfo.value) ? mapinfo.value : []
  if (!list.length) return 'AGV监控'
  const item = currentMap.value
  if (!item) return mapCode.value || 'AGV监控'
  const code = String(item.code || '').trim()
  const name = String(item.name || '').trim()
  return code && name ? `${code} · ${name}` : (name || code || 'AGV监控')
})
// 首页地图切换后只统计/展示对应地图的机器人；没有地图代码的机器人保留，避免误藏
const mapFilteredData = computed(() => {
  const list = robotData.value || []
  const code = mapCode.value.trim().toUpperCase()
  if (!code) return list
  return list.filter((item) => {
    const itemMap = String(item?.map_code ?? item?.mapCode ?? '').trim().toUpperCase()
    return !itemMap || itemMap === code
  })
})

// 供移动端侧边栏选择车辆使用
watch(
  mapFilteredData,
  (list) => {
    homeRobotRegistry.robots = (list || []).map((robot) => ({
      id: String(robot.RobotId ?? robot.id ?? '').trim(),
      ip: String(robot.ip || '').trim(),
      status: robot.display_status || robot.status || '',
      online: robot.online,
      map_code: robot.map_code || '',
    }))
  },
  { immediate: true }
)
watch(
  selectedRobot,
  (robot) => {
    homeRobotRegistry.selected = robot
      ? {
          id: String(robot.RobotId ?? robot.id ?? '').trim(),
          ip: String(robot.ip || '').trim(),
          online: robot.online,
        }
      : null
  },
  { immediate: true }
)
const saveHomeMapCode = (value) => {
  localStorage.setItem('home_map_code', value ?? '')
}
const showMapSwitchModal = ref(false)
// 切换地图弹窗只列出具体地图，不提供“全部地图”
const detailMapList = computed(() =>
  (Array.isArray(mapinfo.value) ? mapinfo.value : [])
    .map((item) => ({
      code: String(item?.code || '').trim(),
      name: String(item?.name || '').trim(),
    }))
    .filter((item) => item.code),
)
const switchDetailMap = (map) => {
  const robot = selectedRobot.value
  if (!robot) return
  if (String(robot.map_code || '').toUpperCase() === map.code.toUpperCase()) {
    message.info(`机器人已在地图 ${map.code} 上`)
    return
  }
  dialog.warning({
    title: '切换地图',
    content: `确认将机器人 ${robot.RobotId} 从地图 ${robot.map_code || '-'} 切换到 ${map.code} · ${map.name || '未命名地图'}？切换后机器人会使用新地图，请确认现场安全。`,
    positiveText: '确认切换',
    negativeText: '取消',
    onPositiveClick: async () => {
      try {
        const resp = await fetch('/api/rcs_web/switch_map', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            amr_code: robot.RobotId,
            map_code: robot.map_code || '',
            new_map_code: map.code,
          }),
        })
        const data = await resp.json()
        if (data.success) {
          mapCode.value = map.code
          saveHomeMapCode(map.code)
          showMapSwitchModal.value = false
          message.success(data.message || `已切换到地图 ${map.code}`)
          return
        }
        message.error(data.message || '切换地图失败')
        return false
      } catch (error) {
        message.error(`切换地图失败：${error.message}`)
        return false
      }
    },
  })
}
const pickMapCode = (value) => {
  const wanted = String(value ?? '').trim().toUpperCase()
  if (!wanted) return ''
  const found = mapinfo.value.find(
    (item) => String(item?.code || '').trim().toUpperCase() === wanted,
  )
  return found ? String(found.code || '').trim() : ''
}
const getmaplist = async () => {
  try {
    const response = await fetch('/api/rcms/maplist', {
      method: 'GET',
    })
    const data = await response.json()
    mapinfo.value = Array.isArray(data) ? data : []
    if (!mapinfo.value.length) {
      message.error("获取地图列表失败")
    }
  } catch (e) {
    mapinfo.value = []
    message.error("获取地图列表失败")
  }
  // 默认地图：上次选择 > 配置 rcms.map_code > 第一张地图
  let configured = ''
  try {
    const cfgResp = await fetch('/api/rcms/get_config?keys=rcms.map_code')
    const cfgData = await cfgResp.json()
    configured = String(cfgData?.data?.['rcms.map_code'] ?? '').trim()
  } catch {
    configured = ''
  }
  const stored = localStorage.getItem('home_map_code')
  mapCode.value =
    pickMapCode(stored) ||
    pickMapCode(configured) ||
    (mapinfo.value.length ? String(mapinfo.value[0]?.code || '').trim() : '')
  if (mapCode.value) {
    saveHomeMapCode(mapCode.value)
  }
}
const freeagv = async (agvcode = "", mapcode = "") => {
  // 调用后端API，使用POST方法和JSON body
  const response = await fetch('/api/rcs_web/freeagv', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      "agvcode": agvcode,
      "map_code": mapcode || selectedRobot.value?.map_code || ''
    })
  })
  const data = await response.json()

  if (data.code == 0 || data.success) {
    message.success(data.message || `已下发释放 AMR ${agvcode}`)
  } else {
    message.error(data.message || '释放失败')
  }
}
const confirmFreeagv = () => {
  const robot = selectedRobot.value
  if (!robot) return
  dialog.warning({
    title: '释放 AMR',
    content: `确认释放机器人 ${robot.RobotId}？释放会清除 RCS 对该 AMR 的任务与资源占用，请确认现场安全。`,
    positiveText: '确认释放',
    negativeText: '取消',
    onPositiveClick: () => freeagv(robot.RobotId, robot.map_code),
  })
}
</script>

<template>
  <div class="main-container">
    <!-- 主内容区域 -->
    <div class="main-content" :inert="showDetailDrawer">
      <NCard :title="currentMapLabel" :bordered="false" style="max-width: 1200px; margin: 0 auto;">
        <template #header-extra>
          <NSpace>
            <NButton @click="openSettingsDrawer" :bordered="false">

              <template #icon>
                <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none"
                  stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <circle cx="12" cy="12" r="3"></circle>
                  <path
                    d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z">
                  </path>
                </svg>
              </template>
            </NButton>
            <NTag :type="isConnected ? 'success' : 'error'" round
              style="margin-top: 4px; cursor: pointer;user-select: none;"
              @click="isConnected ? showConnectionDetailModal = true : message.error('请重新连接WebSocket服务器')">
              {{ isConnected ? active_connections + ' 已连接' : '未连接' }}
            </NTag>
            <NButton type="primary" @click="refreshData" :loading="loading">
              重新连接
            </NButton>
          </NSpace>
        </template>
        <!-- 地图切换：只展示所选地图的机器人 -->
        <div class="map-switch-row">
          <NText depth="3" style="font-size: 12px; white-space: nowrap;">地图</NText>
          <NSelect
            v-model:value="mapCode"
            :options="mapOptions"
            size="small"
            class="home-map-select"
            :consistent-menu-width="false"
            @update:value="saveHomeMapCode"
          />
          <NTag size="small" :bordered="false" type="info">
            {{ mapFilteredData.length }} 台机器人
          </NTag>
          <NTag
            size="small"
            :bordered="false"
            :type="currentMapAlarmCount > 0 ? 'error' : 'default'"
            style="cursor: pointer"
            @click="showAlarmCenter = true"
          >
            告警 {{ currentMapAlarmCount }}
          </NTag>
        </div>
        <AlarmInfoBar
          :alarms="activeAlarms"
          :map-code="mapCode"
          :selected-alarm="selectedAlarm"
          :throughput="currentMapThroughput"
          :alarm-tip="Number(alarmConfig?.alarm_tip ?? 1)"
          style="margin: 8px 0"
          @open-center="showAlarmCenter = true"
          @select="handleAlarmSelect"
        />
        <!-- 标签页过滤器 -->
        <NTabs v-model:value="activeTab" :type="tabsType" style="margin-bottom: 0px;">
          <NTabPane v-for="tab in tabsConfig" :key="tab.name" :name="tab.name" :tab="tab.label"
            :tab-props="{ style: { color: (tab.name === 'abnormal' && tab.count > 0) ? 'red' : '' } }" />
        </NTabs>

        <n-progress v-if="showAvgBattery" type="line" :percentage="avgbattery" :color="{ stops: ['orange', 'green'] }"
          :height="6"> {{
            avgbattery }}%
          <span style="font-size: 14px; color: #36ad6a; margin-left: 14px"> {{ timestamp ? new Date(Number(timestamp) *
            1000).toLocaleTimeString('zh-CN') : '' }} </span>
        </n-progress>
        <NText v-if="loading" type="secondary" style="text-align: center; display: block; margin: 40px 0;">
          {{ messageText }}
        </NText>

        <NDataTable v-else ref="tableRef" :columns="columns" :data="getFilteredData()" :pagination="false" bordered
          stripe size="medium" empty-text="暂无机器人数据" v-model:sorter="sortstate" :row-props="homeAlarmRowProps" />
        <NDivider />

        <NText type="secondary" style="font-size: 12px;">
          实时数据更新频率：位置/速度 5 次/秒，状态详情 1 次/2 秒
        </NText>
      </NCard>
    </div>

    <!-- 设置抽屉 -->
    <NDrawer v-model:show="showSettingsDrawer" placement="bottom" @close="closeSettingsDrawer" resizable
      default-height="50%">
      <n-scrollbar>
        <div class="settings-drawer-content">
          <NTabs type="bar" style="margin-bottom: 20px;">
            <NTabPane name="basic" tab="页面设置">
              <NForm>
                <NFormItem label="Tab类型" style="display: flex; align-items: center; margin: 10px;">
                  <template #label>
                    <span style="margin-right: 10px;">Tab类型 </span>
                  </template>
                  <NRadioGroup v-model:value="tabsType" @update:value="saveTabsType">
                    <NRadioButton value="bar" type="primary">柱状</NRadioButton>
                    <NRadioButton value="line">线条</NRadioButton>
                    <NRadioButton value="card">卡片</NRadioButton>
                    <NRadioButton value="segment">分段</NRadioButton>
                  </NRadioGroup>
                </NFormItem>
                <!-- 显示平均电量 -->
                <div style="display: flex; align-items: center; margin: 10px;">
                  <span style="margin-right: 10px;">平均电量</span>
                  <NSwitch v-model:value="showAvgBattery" @update:value="saveShowAvgBattery" />
                  <span style="font-size: 12px; color: #999; margin-left: 8px;">显示所有机器人平均电量进度条</span>
                </div>
                <!-- 离线机器人不显示在异常和排除里面 -->
                <div style="display: flex; align-items: center; margin: 10px;">
                  <span style="margin-right: 10px;">排除离线</span>
                  <NSwitch v-model:value="abnormal_e_offline" @update:value="saveabnormal_e_offline" />
                  <span style="font-size: 12px; color: #999; margin-left: 8px;">离线机器人不显示在异常和排除标签页</span>
                </div>
                <div style="display: flex; align-items: center; margin: 10px;">
                  <span style="margin-right: 10px;">暗色模式</span>
                  <NSwitch v-model:value="darkMode" @update:value="savedarkMode" />
                  <span style="font-size: 12px; color: #999; margin-left: 8px;">切换深色/浅色主题</span>
                </div>
                <!-- 点击多少次切换背景（<0表示关闭背景） -->
                <div style="display: flex; align-items: center; margin: 10px;">
                  <span style="margin-right: 10px;">点击次数</span>
                  <NInputNumber v-model:value="clicktimes" style="width: 120px;" @update:value="saveClickTimes"
                    button-placement="both" />
                  <span style="font-size: 12px; color: #999; margin-left: 8px;">点击切换背景次数< 1关闭</span>
                </div>
                <!-- 显示路径 -->
                <div style="display: flex; align-items: center; margin: 10px;">
                  <span style="margin-right: 10px;">显示路径</span>
                  <NSwitch v-model:value="showpath" @update:value="saveShowPath" />
                  <span style="font-size: 12px; color: #999; margin-left: 8px;">显示机器人路径</span>
                </div>
              </NForm>
            </NTabPane>
            <NTabPane name="map" tab="地图信息">
              <div v-for="map in mapinfo" :key="map.name">
                <NFormItem :label="map.name">
                  <view-json>{{ JSON.stringify(map) }}</view-json>
                </NFormItem>
              </div>
            </NTabPane>
          </NTabs>
        </div>

      </n-scrollbar>
    </NDrawer>

    <!-- 机器人详情抽屉 -->
    <NDrawer resizable v-model:show="showDetailDrawer" placement="right" :default-width="drawerWidth"
      @close="closeDetailModal" @after-leave=" detailActiveTab = 'info'" :min-width="300" :max-width="900">
      <div v-if="selectedRobot" class="detail-drawer-content">
        <h1 style="font-size: 24px; font-weight: bold; display: flex;align-items: center">{{ selectedRobot.RobotId }}
          <span style="margin-left: 10px; position: relative; width: 40px; height: 40px; display: inline-block;">
            <img :src="isRobotOffline(selectedRobot) ? robotoffImgUrl : robotImgUrl"
              style="width: 40px; height: 40px; transform: rotate(0deg);" alt="">
            <!-- 左下 (第1位) -->
            <img v-if="rollerPositions[0]" :src="robot_fullImgUrl"
              style="position: absolute; bottom: 8px; left:11px; width: 8px; height: 8px;" alt="">
            <!-- 左上 (第2位) -->
            <img v-if="rollerPositions[1]" :src="robot_fullImgUrl"
              style="position: absolute; top: 11px; left: 11px; width: 8px; height: 8px;" alt="">
            <!-- 右下 (第3位) -->
            <img v-if="rollerPositions[2]" :src="robot_fullImgUrl"
              style="position: absolute; bottom: 8px; right: 8px; width: 8px; height: 8px;" alt="">
            <!-- 右上 (第4位) -->
            <img v-if="rollerPositions[3]" :src="robot_fullImgUrl"
              style="position: absolute; top: 11px; right: 8px; width: 8px; height: 8px;" alt="">
          </span>
          <span style="font-size: 14px; margin: 8px"> {{ isRobotOffline(selectedRobot) ? timeage(selectedRobot.time * 1000) : '' }} </span>
          <NButton v-if="isRobotOffline(selectedRobot)" @click="removeagv(selectedRobot.RobotId)"
            type="error" dashed size="medium">移除
          </NButton>
        </h1>

        <!-- 标签页 -->
        <NTabs v-model:value="detailActiveTab" type="card" style="margin: 20px 0;" @update:value="handleTabChange">

          <NTabPane name="info" tab="基本信息">
              <NScrollbar style="max-height: 78vh" trigger="none">
              <div style="padding: 10px;" v-if="showpath && selectedPathCount > 0">
                <PathShow
                  :pathData="selectedRobot.paths"
                  :currentPosition="selectedRobot.position"
                  :width="canvasWidth"
                  :height="300"
                />
              </div>
              <div class="detail-section">
                <h4>基本信息</h4>
                <div class="detail-item">
                  <span class="label">机器人名称:</span>
                  <span class="value" style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                    <span>{{ selectedRobot.amr_name || selectedRobot.RobotId || '未知' }}</span>
                    <NButton type="primary" secondary size="tiny" @click="openAgvControlForRobot(selectedRobot)">
                      AGV 控制
                    </NButton>
                    <NButton type="success" secondary size="tiny" @click="openLaserOutlineForRobot(selectedRobot)">
                      激光轮廓
                    </NButton>
                  </span>
                </div>
                <div class="detail-item">
                  <span class="label">机型:</span>
                  <span class="value">{{ selectedRobotTypeName }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">类别:</span>
                  <span class="value">{{ selectedRobotCategory }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">在线状态:</span>
                  <span class="value">{{ selectedRobotOnline ? '在线' : '离线' }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">IP地址:</span>
                  <span class="value">{{ selectedRobot.ip || '未知' }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">状态:</span>
                  <span class="value">{{ selectedRobot.status || '未知' }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">状态码:</span>
                  <span class="value">{{ selectedRobot.status_code || 0 }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">载货:</span>
                  <span class="value">{{ selectedRobotCargo }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">电量:</span>
                  <span class="value">{{ selectedRobot.battery || 0 }}%</span>
                </div>
                <div class="detail-item">
                  <span class="label">速度:</span>
                  <span class="value">{{ selectedRobot.speed || 0 }}mm/s</span>
                </div>
                <div class="detail-item">
                  <span class="label">地图代码:</span>
                  <div class="value map-code-value">
                    <span>{{ selectedRobot.map_code || '未知' }}</span>
                    <NButton type="primary" secondary size="tiny" @click="showMapSwitchModal = true">
                      切换地图
                    </NButton>
                  </div>
                </div>
              </div>
              <div class="detail-section">
                <h4>任务-路径-锁格</h4>
                <div class="detail-item">
                  <span class="label">任务编号:</span>
                  <span class="value">{{ selectedRobot.taskinfo?.TaskId || '-' }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">动作类型:</span>
                  <span class="value">{{ selectedRobot.taskinfo?.ActionTypeText || '-' }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">路径数:</span>
                  <span class="value">{{ selectedPathCount }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">锁格数:</span>
                  <span class="value">{{ selectedBlockCellCount }}</span>
                </div>
              </div>
              <div class="detail-section">
                <h4>异常与报警</h4>
                <div class="detail-item">
                  <span class="label">状态信息:</span>
                  <div class="value">
                    <NSpace>
                      <NTag :type="selectedRobot.abnormal ? 'error' : 'success'" size="small">
                        异常: {{ selectedRobot.abnormal ? '是' : '否' }}
                      </NTag>
                      <NTag :type="selectedRobot.stop ? 'warning' : 'success'" size="small">
                        停止: {{ selectedRobot.stop ? '是' : '否' }}
                      </NTag>
                      <NTag :type="selectedRobot.stay ? 'info' : 'success'" size="small">
                        停留: {{ selectedRobot.stay ? '是' : '否' }}
                      </NTag>
                      <NTag :type="selectedRobot.remove ? 'info' : 'success'" size="small">
                        排除: {{ selectedRobot.remove ? '是' : '否' }}
                      </NTag>
                    </NSpace>
                  </div>
                </div>
                <div class="detail-item">
                  <span class="label">主报警名称:</span>
                  <span class="value">{{ selectedRobot.alarm?.main_name || '无' }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">子报警名称:</span>
                  <span class="value">{{ selectedRobot.alarm?.sub_name || '无' }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">解决方案:</span>
                  <span class="value">{{ selectedRobot.alarm?.solution || '无' }}</span>
                </div>
                <NSpace>
                  <NButton
                    type="warning"
                    :disabled="!selectedRobotOnline || selectedRobotPaused"
                    @click="confirmStopagv(true)"
                  >
                    暂停
                  </NButton>
                  <NButton
                    type="primary"
                    :disabled="!selectedRobotOnline || !selectedRobotPaused"
                    @click="confirmStopagv(false)"
                  >
                    继续
                  </NButton>
                  <NButton v-if="selectedRobotIsLmr" type="warning" secondary
                    :disabled="!selectedRobotOnline" @click="confirmLiftagv('lift')">
                    举起
                  </NButton>
                  <NButton v-if="selectedRobotIsLmr" type="warning" secondary
                    :disabled="!selectedRobotOnline" @click="confirmLiftagv('lower')">
                    放下
                  </NButton>
                  <NButton type="info" secondary @click="openRobotModal(selectedRobot)">AMR 信息</NButton>
                  <NButton @click="openAddExceptionModal" type="warning" secondary>添加异常记录</NButton>
                </NSpace>
              </div>
              <div class="detail-section">
                <h4>位置与方向</h4>
                <div class="detail-item">
                  <span class="label">位置:</span>
                  <span class="value">{{ selectedRobot.position?.x || 0 }}，{{ selectedRobot.position?.y || 0 }}，{{
                    selectedRobot.position?.h || 0 }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">方向:</span>
                  <span class="value">{{ selectedRobot.direction || 0 }}°</span>
                </div>
                <div class="detail-item">
                  <span class="label">目标距离:</span>
                  <span class="value">{{ selectedRobot.tgt_distance || 0 }}mm</span>
                </div>
              </div>

              <div class="detail-section">
                <h4>系统信息</h4>
                <div class="detail-item">
                  <span class="label">版本:</span>
                  <span class="value">{{ selectedRobot.version || '未知' }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">滚筒状态码:</span>
                  <span class="value">{{ selectedRobot.roller_status_code || 0 }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">POD ID:</span>
                  <span class="value">{{ selectedRobot.pod?.id || '无' }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">POD绑定:</span>
                  <span class="value">{{ selectedRobot.pod?.bind || 0 }}</span>
                </div>
                <div class="detail-item">
                  <span class="label">时间:</span>
                  <span class="value">{{ new Date(selectedRobot.time * 1000).toLocaleString() }}</span>
                </div>
              </div>

              <div class="detail-section">
                <h4>其他状态</h4>
                <div class="detail-item">
                  <span class="label">是否变化:</span>
                  <span class="value">{{ selectedRobot.change ? '是' : '否' }}</span>
                </div>
                <NSpace>
                  <NButton @click="confirmFreeagv" type="error">释放</NButton>
                </NSpace>
              </div>

              <div class="detail-section">
                <h4>完整数据</h4>

                <details style="cursor: pointer;">

                  <view-json>{{ JSON.stringify(selectedRobot, null, 2) }}</view-json>

                </details>

                <!-- <pre class="pre" style="max-height: 200px; overflow-y: auto;"> -->
                <!-- </pre> -->
              </div>
            </NScrollbar>
          </NTabPane>
          <NTabPane name="tasks" tab="任务查询">
            <NScrollbar style="max-height: 78vh" trigger="none">
              <TaskDisplayComponent :robot-code="selectedRobot.RobotId" :taskStatus="2" :show-query-params="false"
                :show-details="false" />
            </NScrollbar>
          </NTabPane>
          <NTabPane name="files" tab="文件列表">
            <div class="ssh-panel">
              <SSHComponent v-if="showSSHPanel" :defaultHost="selectedRobot.ip" :defaultUsername="sshConfig.username"
                :defaultPassword="sshConfig.password" :agversion="selectedRobot.version" :showInput="false"
                :autoConnect="true" />
            </div>
          </NTabPane>

        </NTabs>
      </div>
    </NDrawer>

    <!-- 添加异常记录模态框 -->
    <n-modal v-model:show="showAddExceptionModal" preset="dialog" title="添加异常记录" :show-icon="false" :closable="true"
      :mask-closable="true" style="width: 500px; max-width: 90vw;">
      <n-form :model="exceptionForm" label-placement="left" label-width="auto">
        <n-form-item label="小车ID">
          <n-input v-model:value="exceptionForm.agv_id" readonly />
        </n-form-item>
        <n-form-item label="问题描述">
          <n-input v-model:value="exceptionForm.problem_description" placeholder="请输入问题描述" />
        </n-form-item>
        <n-form-item label="小车状态">
          <n-input v-model:value="exceptionForm.agv_status" placeholder="请输入小车状态" />
        </n-form-item>
        <n-form-item label="备注">
          <n-input v-model:value="exceptionForm.remarks" type="textarea" placeholder="请输入备注信息" />
        </n-form-item>
      </n-form>
      <template #action>
        <n-space>
          <n-button @click="closeAddExceptionModal">取消</n-button>
          <n-button type="primary" @click="submitExceptionRecord">提交</n-button>
        </n-space>
      </template>
    </n-modal>

    <!-- 连接详情模态框 -->
    <n-modal v-model:show="showConnectionDetailModal" preset="card" title="WebSocket 连接详情" :mask-closable="true"
      class="conn-modal" style="width: 560px; max-width: 92vw;max-height: 80vh;">

      <n-scrollbar style="max-height: 70vh" trigger="none">
        <n-space vertical :size="12">
          <n-flex align="center" :size="[8, 0]" class="conn-summary">
            <n-tag size="small" type="success" :bordered="false" round>当前连接 {{ active_connections }}</n-tag>
            <n-text depth="3" style="font-size: 12px;">标有「本机」的是当前设备</n-text>
          </n-flex>
          <div v-if="sortedConnections.length > 0">
            <n-space vertical :size="10">
              <n-card v-for="conn in sortedConnections" :key="conn.conn_id" size="small" class="conn-card"
                :class="{ 'is-self': isSelfConnection(conn) }">
                <div class="conn-row">
                  <span class="conn-host">{{ conn['host:port'] }}</span>
                  <n-tag :type="conn.client_state === 'CONNECTED' ? 'success' : 'warning'" size="small">
                    {{ conn.client_state === 'CONNECTED' ? '已连接' : conn.client_state }}
                  </n-tag>
                  <n-tag v-if="isSelfConnection(conn)" size="small" type="info" :bordered="false">本机</n-tag>
                  <span class="conn-time">{{ conn.connect_time }}</span>
                </div>
                <div class="conn-desc" :title="conn.ua">{{ parseUA(conn.ua) }}</div>
              </n-card>
            </n-space>
          </div>
          <n-empty v-else description="暂无连接详情" />
        </n-space>
      </n-scrollbar>
    </n-modal>

    <!-- AMR 信息 / 暂停继续 -->
    <RobotInfoModal v-model:show="showRobotModal" :robot="modalRobot" @changed="onRobotControlChanged" />

    <!-- 告警中心 -->
    <AlarmCenterModal
      v-model:show="showAlarmCenter"
      :map-code="mapCode"
      :map-options="mapOptions"
      :selected-guid="selectedAlarm?.guid || ''"
      @select="handleAlarmSelect"
      @locate="locateAlarm"
      @cleared="selectedAlarm = null; loadActiveAlarms()"
    />

    <!-- 切换地图 -->
    <NModal v-model:show="showMapSwitchModal" preset="card" title="切换地图"
      style="width: 460px; max-width: 92vw;">
      <div class="map-switch-list">
        <button v-for="map in detailMapList" :key="map.code" type="button" class="map-switch-item"
          :class="{ 'is-current': map.code === mapCode }" @click="switchDetailMap(map)">
          <span class="map-switch-code">{{ map.code }}</span>
          <span class="map-switch-name">{{ map.name || '未命名地图' }}</span>
        </button>
      </div>
    </NModal>
  </div>

</template>

<style scoped>
footer a {
  color: #1890ff;
  text-decoration: none;
}

/* 详情区块 */
.detail-section {
  margin-bottom: 24px;
  padding-bottom: 20px;
  border-bottom: 1px solid #e5e5e5;
}

.detail-section:last-child {
  border-bottom: none;
  margin-bottom: 0;
  padding-bottom: 0;
}

.detail-section h4 {
  margin: 0 0 12px 0;
  font-size: 14px;
  font-weight: 600;
  color: #333;
}

/* 详情项 */
.detail-item {
  display: flex;
  flex-wrap: wrap;
  margin-bottom: 8px;
  font-size: 13px;
}

.detail-item .label {
  width: 80px;
  font-weight: 500;
  color: #666;
  margin-right: 12px;
  flex-shrink: 0;
}

.detail-item .value {
  flex: 1;
  min-width: 0;
  color: #333;
  word-break: break-word;
}

/* ackground-color: #f5f5f7;
  padding: 10px;
  border-radius: 4px;
  font-family: monospace;
  font-size: 12px;
  margin: 0;
  white-space: pre-wrap;
  word-wrap: break-word;
}

@media (max-width: 768px) {
  /* 移动端详情页样式优化 */
.detail-item {
  font-size: 12px;
  margin-bottom: 6px;
}

.detail-item .label {
  width: 70px;
  margin-right: 8px;
}

.detail-section h4 {
  font-size: 13px;
  margin-bottom: 10px;
}

.pre {
  font-size: 11px;
  padding: 8px;
  max-height: 150px;
}

/* 调整详情抽屉内边距 */
.detail-drawer-content {
  padding: 12px;
}

/* 调整机器人ID标题大小 */
.detail-drawer-content h1 {
  font-size: 20px;
  margin-bottom: 16px;
}


/* 卡片样式 */
:deep(.n-card) {
  border-radius: 8px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
}

/* 表格样式 */
:deep(.n-table-tr) {
  transition: background-color 0.2s;
}

:deep(.n-table-tr:hover) {
  background-color: rgba(0, 0, 0, 0.02);
}

/* 表格容器，确保移动端可以水平滚动 */
:deep(.n-data-table) {
  overflow-x: auto;
  width: 100%;
  white-space: nowrap;
}

/* 机器人ID容器样式 */
.robot-id-container {
  white-space: pre-line;
  line-height: 1.4;
  font-size: 12px;
}

/* 防止表格文字竖排显示 */
:deep(.n-table-th__content) {
  white-space: nowrap;
  transform: none !important;
  writing-mode: initial !important;
  text-orientation: initial !important;
}

/* 设置表格列最小宽度，防止过度压缩 */
:deep(.n-table-th),
:deep(.n-table-td) {
  min-width: 80px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 主内容区域 */
.main-container {
  min-height: 100vh;
  padding: 3px;
  background-color: transparent !important;
}

@media (max-width: 768px) {
  .main-container {
    padding: 5px;
  }

  /* 移动端表格样式优化 */
  :deep(.n-table) {
    font-size: 12px;
  }

  /* 表格单元格内边距调整 */
  :deep(.n-table-th),
  :deep(.n-table-td) {
    padding: 8px 4px;
  }

  /* 调整操作按钮大小 */
  :deep(.n-button) {
    font-size: 12px;
    padding: 4px 8px;
  }

  /* 标签页样式优化 */
  :deep(.n-tabs) {
    font-size: 12px;
  }

  /* 标题样式优化 */
  :deep(.n-card__header) {
    font-size: 14px;
  }
}

/* 针对小屏手机的额外优化 */
@media (max-width: 480px) {

  /* 进一步减小表格字体大小 */
  :deep(.n-table) {
    font-size: 11px;
  }

  /* 进一步调整表格单元格内边距 */
  :deep(.n-table-th),
  :deep(.n-table-td) {
    padding: 6px 3px;
  }

  /* 调整卡片标题大小 */
  :deep(.n-card__header) {
    font-size: 13px;
  }

  /* 调整标签页大小 */
  :deep(.n-tabs) {
    font-size: 11px;
  }

  /* 调整标签大小 */
  :deep(.n-tag) {
    font-size: 11px;
    padding: 2px 6px;
  }

  /* 调整按钮大小 */
  :deep(.n-button) {
    font-size: 11px;
    padding: 3px 6px;
  }

  /* 调整详情页样式 */
  .detail-item {
    font-size: 11px;
  }

  .detail-item .label {
    width: 65px;
  }

  /* 调整加载状态和提示文本大小 */
  :deep(.n-text) {
    font-size: 12px;
  }

  /* 调整卡片边距 */
  :deep(.n-card) {
    margin: 0;
  }

  /* 调整标签页头部边距 */
  :deep(.n-tabs__header) {
    margin-bottom: 10px;
  }

  /* 调整卡片内容区域边距 */
  :deep(.n-card__content) {
    padding: 12px;
  }

  /* 调整抽屉头部样式 */
  :deep(.n-drawer__header) {
    padding: 12px 16px;
  }

  /* 调整抽屉标题大小 */
  :deep(.n-drawer__title) {
    font-size: 14px;
  }

  /* SSH面板样式 */
  .ssh-panel {
    height: calc(100vh - 150px);
    /* 调整高度以适应抽屉 */
    overflow-y: auto;
  }
}

/* 针对超大屏幕的优化 */
@media (min-width: 1200px) {

  /* 限制卡片最大宽度，确保在大屏幕上有良好的阅读体验 */
  :deep(.n-card) {
    max-width: 1400px;
    margin: 0 auto;
  }
}

input[aria-hidden="true"] {
  display: none !important;
}

.settings-drawer-content {
  padding: 12px;
}

/* 首页地图切换 */
.map-switch-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: 2px 0 10px;
}

.home-map-select {
  width: 210px;
  max-width: 100%;
}

/* 机器人详情内地图切换 */
.map-code-value {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.map-switch-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 10px;
}

.map-switch-item {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  padding: 10px 12px;
  border: 1px solid #d9d9d9;
  border-radius: 8px;
  background: #fff;
  cursor: pointer;
  text-align: left;
  transition: border-color 0.2s, box-shadow 0.2s;
}

.map-switch-item:hover {
  border-color: #36ad6a;
  box-shadow: 0 2px 8px rgba(54, 173, 106, 0.15);
}

.map-switch-item.is-current {
  border-color: #36ad6a;
  background: rgba(54, 173, 106, 0.08);
}

.map-switch-code {
  font-weight: 600;
  font-size: 14px;
  color: #333;
}

.map-switch-name {
  font-size: 12px;
  color: #888;
  word-break: break-all;
}

[data-theme='dark'] .map-switch-item {
  background: #2a2a2a;
  border-color: #444;
}

[data-theme='dark'] .map-switch-code {
  color: #eee;
}

@media (max-width: 480px) {
  .map-switch-row {
    gap: 6px;
    margin-bottom: 8px;
  }

  .home-map-select {
    flex: 1 1 150px;
    width: auto;
    min-width: 0;
  }
}

/* 连接详情 */
.conn-summary {
  padding-bottom: 2px;
}

.conn-card {
  border-radius: 10px;
  transition: border-color 0.2s ease;
}

.conn-card.is-self {
  box-shadow: inset 3px 0 0 #18a058;
}

.conn-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.conn-host {
  font-weight: 600;
  font-size: 13px;
  word-break: break-all;
}

.conn-time {
  margin-left: auto;
  font-size: 12px;
  color: var(--n-text-color-3, #999);
}

.conn-desc {
  margin-top: 6px;
  font-size: 12px;
  color: var(--n-text-color-3, #999);
  word-break: break-all;
}

@media (max-width: 480px) {
  .conn-time {
    margin-left: 0;
    flex-basis: 100%;
  }
}

/* 暗色模式样式 */
[data-theme='dark'] .main-container {
  background-color: #1f1f1f;
}

[data-theme='dark'] :deep(.n-card) {
  background-color: #1f1f1f;
  border: 1px solid #333;
}

[data-theme='dark'] :deep(.n-tabs__header) {
  border-color: #333;
}

[data-theme='dark'] :deep(.n-tabs__tab) {
  color: rgba(255, 255, 255, 0.8);
}

[data-theme='dark'] :deep(.n-tabs__tab--active) {
  color: #1890ff;
  background-color: rgba(0, 0, 0, 0.2);
}

[data-theme='dark'] :deep(.n-data-table) {
  background-color: #1f1f1f;
}

[data-theme='dark'] :deep(.n-table-th) {
  background-color: #2a2a2a;
  color: rgba(255, 255, 255, 0.8);
  border-bottom: 1px solid #333;
}

[data-theme='dark'] :deep(.n-table-td) {
  border-bottom: 1px solid #333;
}

[data-theme='dark'] :deep(.n-table-tr:hover) {
  background-color: rgba(255, 255, 255, 0.05);
}

[data-theme='dark'] .detail-section {
  border-bottom: 1px solid #333;
}

[data-theme='dark'] .detail-section h4 {
  color: rgba(255, 255, 255, 0.8);
}

[data-theme='dark'] .detail-item .label {
  color: rgba(255, 255, 255, 0.6);
}

[data-theme='dark'] .detail-item .value {
  color: rgba(255, 255, 255, 0.8);
}

[data-theme='dark'] :deep(.n-drawer) {
  background-color: #1f1f1f;
}

[data-theme='dark'] :deep(.n-drawer__header) {
  border-bottom: 1px solid #333;
}

[data-theme='dark'] :deep(.n-drawer__title) {
  color: rgba(255, 255, 255, 0.8);
}

[data-theme='dark'] :deep(.n-form-item-label) {
  color: rgba(255, 255, 255, 0.8);
}

[data-theme='dark'] :deep(.n-drawer-content) {
  color: rgba(255, 255, 255, 0.8);
}
</style>