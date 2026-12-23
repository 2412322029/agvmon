<script setup>
/**
 * RCS 4.x 地图监控
 *
 * - 地图：优先使用客户端缓存（IndexedDB）立即渲染，后台只用 /api/json_topology/version 对比版本，版本变化才重新下载
 * - 机器人：/ws/robot-status 实时位置 + 规划路径（paths）
 * - 操作：先在右侧选择机器人，再点击地图目标点 -> 确认后通过 /api/rcs_web/move_robot 下发 MOVE_AMR
 *
 * 地码 = {x_mm}{mapCode}{y_mm}（各 6 位补零）；地图代码取 mapInfo.mapCode。
 */
import {
  NAlert, NButton, NCard, NModal, NSelect, NSpace, NSpin, NSwitch, NTag, NText, useDialog, useMessage,
} from 'naive-ui'
import { computed, inject, markRaw, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import RobotInfoModal from '../components/RobotInfoModal.vue'
import AlarmInfoBar from '../components/AlarmInfoBar.vue'
import AlarmCenterModal from '../components/AlarmCenterModal.vue'
import {
  alarmDeviceId,
  alarmMatchesMap,
  alarmText,
  filterAlarmsByTip,
  isSeriousAlarm,
} from '../composables/alarms.js'
import {
  distanceToPolyline, formatMeters, makeGroundCode, RCS4_GROUND_PAD,
} from '../composables/agvTopology.js'
import { robotCargoInfo, robotCargoText } from '../composables/cargo.js'
import { clearCachedMaps, mapVersion, readCachedMap, removeCachedMap, saveCachedMap } from '../composables/mapCache.js'
import { formatBatteryTemp, isLmrRobot, robotCategoryLabel } from '../composables/robotType.js'
import { parseTopologyJson } from '../composables/topologyJson.js'

const message = useMessage()
const dialog = useDialog()
const darkMode = inject('darkMode', ref(false))

/* ─────────────────────────── 状态 ─────────────────────────── */

const pageRef = ref(null)
const wrapRef = ref(null)
const canvasRef = ref(null)

const topo = shallowRef(null)
const loading = ref(false)
const mapFiles = ref([])
const currentMapId = ref(null)
const serverOk = ref(true)
// 地图列表来源：rcs4（实时接口）/ cache（离线本地缓存）
const mapSource = ref('')
const mapSourceError = ref('')
const mapLabel = ref('')
// RCS 4.x 地图元素代码 → 名称（/api/json_topology/map_elements）
const elementNames = ref({})
// RCS 4.x 机器人类型 → 名称 / 类别 / 长宽（/api/json_topology/amr_types）
const amrTypes = ref({})

const size = reactive({ w: 960, h: 620, dpr: 1 })
const view = reactive({ cx: 0, cy: 0, scale: 4 })
const MIN_SCALE = 0.02
const MAX_SCALE = 800

// 移动端布局判断缓存成 ref：避免在每帧绘制、每次点选时反复创建 MediaQueryList
const mobileQuery = typeof window !== 'undefined'
  ? window.matchMedia('(max-width: 768px)')
  : null
const isMobileLayout = ref(mobileQuery?.matches ?? false)
function syncMobileLayout() {
  const next = mobileQuery?.matches ?? false
  if (next === isMobileLayout.value) return
  isMobileLayout.value = next
  scheduleDraw()
}

const opt = reactive({
  showPaths: true,
})
const settingsShow = ref(false)
const refreshingMap = ref(false)
const clearingCache = ref(false)

const robots = ref([])
// 后端高频 ROBOT_POSE 只带 id/x/y/h/speed，用索引合并到已有对象，避免整表替换
const robotById = new Map()
const wsConnected = ref(false)
const selectedRobotId = ref(null)
const hover = ref(null)
const cursorWorld = ref(null)
const target = ref(null) // { x, y, node, link, label, code }
const moveLoading = ref(false)
// 封锁区快照来自后端手动刷新（EXMQ 模式）或常驻 UDP 源，坐标为米
const blockCells = ref([])
const refreshingBlockCells = ref(false)
// 本系统最近下发的移动任务（后端 Redis 记录，刷新页面后仍可取消）
const moveTask = ref(null)
const cancelTaskLoading = ref(false)
// RCS 4.x 监控 UDP 额外数据（按地图代码存储）
const chargersByMap = ref({})
const throughputByMap = ref({})
const validRobotNumByMap = ref({})
const roadLockCellsByMap = ref({})
const robotFilter = ref('all')

// 告警（后端聚合：AMS 推送 + 平台告警 + 机器人实时告警）
const activeAlarms = ref([])
const alarmConfig = ref({ alarm_tip: 1, alarm_clear_time: 30 })
const alarmSummary = ref({ active_count: 0, by_map: {} })
const alarmServerTime = ref(0)
const showAlarmCenter = ref(false)
const selectedAlarm = ref(null)
const alarmFlashOn = ref(true)
let alarmFlashTimer = 0

let robotWs = null
let reconnectTimer = 0
let heartbeatTimer = 0
let pageAlive = true
// 移动端首次加载时自动定位到机器人，避免宽地图把机器人挤成一小团
let autoFitRobotsDone = false

const meta = computed(() => topo.value?.meta ?? null)
const mapCode = computed(() => String(meta.value?.mapCode ?? '').trim())
const mapCodeUpper = computed(() => mapCode.value.toUpperCase())
const visibleBlockCells = computed(() => {
  const map = mapCodeUpper.value
  if (!map) return blockCells.value
  return blockCells.value.filter(
    (zone) => !zone.mapCode || zone.mapCode.toUpperCase() === map,
  )
})

const mapAlarmOptions = computed(() =>
  (mapFiles.value || []).map((item) => {
    const code = String(item?.mapCode || '').trim().toUpperCase()
    return {
      label: code || item?.name || String(item?.id || ''),
      value: code || String(item?.id || '').toUpperCase(),
    }
  }).filter((item) => item.value),
)
const mapActiveAlarms = computed(() => {
  const tip = Number(alarmConfig.value?.alarm_tip ?? 1)
  return filterAlarmsByTip(activeAlarms.value, tip).filter(
    (alarm) => Number(alarm.status) === 1 && alarmMatchesMap(alarm, mapCode.value),
  )
})
const alarmDeviceIds = computed(() => {
  const ids = new Set()
  for (const alarm of mapActiveAlarms.value) {
    if (Number(alarm.module) !== 1) continue
    const id = alarmDeviceId(alarm)
    if (id) ids.add(id)
  }
  return ids
})
const currentMapThroughput = computed(() => {
  const code = mapCodeUpper.value
  const entry = code ? throughputByMap.value?.[code] : null
  return entry?.throughput ?? null
})

function startAlarmFlashTimer() {
  if (alarmFlashTimer) return
  alarmFlashTimer = setInterval(() => {
    if (!mapActiveAlarms.value.length) {
      if (!alarmFlashOn.value) {
        alarmFlashOn.value = true
        scheduleDraw()
      }
      return
    }
    alarmFlashOn.value = !alarmFlashOn.value
    scheduleDraw()
  }, 600)
}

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
  if (!alarm) return
  if (Number(alarm.module) === 1 && alarmMatchesMap(alarm, mapCode.value)) {
    const id = alarmDeviceId(alarm)
    if (id && robotById.has(id)) {
      selectRobotById(id)
      const robot = robotById.get(id)
      if (robot) centerOn(robot.x, robot.y, view.scale)
    }
  }
}
async function locateAlarm(alarm) {
  if (!alarm) return
  selectedAlarm.value = alarm
  const targetMap = String(alarm.map_code || '').trim().toUpperCase()
  if (targetMap && targetMap !== mapCodeUpper.value) {
    const targetFile = (mapFiles.value || []).find(
      (item) => String(item?.mapCode || '').trim().toUpperCase() === targetMap,
    )
    if (targetFile) {
      dialog.warning({
        title: '切换地图定位告警',
        content: `该告警属于地图 ${targetMap}，当前地图为 ${mapCode.value || '-'}，是否切换到 ${targetMap} 并定位？`,
        positiveText: '切换并定位',
        negativeText: '取消',
        onPositiveClick: async () => {
          await loadServerMap(targetFile.id, { silent: true })
          if (alarmMatchesMap(alarm, mapCode.value)) handleAlarmSelect(alarm)
        },
      })
    } else {
      message.warning(`告警所属地图 ${targetMap} 未在可用地图列表中`)
    }
    return
  }
  if (Number(alarm.module) === 1) {
    const id = alarmDeviceId(alarm)
    if (id && robotById.has(id)) {
      selectRobotById(id)
      const robot = robotById.get(id)
      if (robot) centerOn(robot.x, robot.y, view.scale)
      return
    }
    if (!id && Number(alarm.x_m || 0) !== 0 && Number(alarm.y_m || 0) !== 0) {
      centerOn(Number(alarm.x_m), Number(alarm.y_m), view.scale)
      return
    }
    message.warning('未在当前地图的实时机器人中找到该告警设备')
    return
  }
  if (Number(alarm.x_m || 0) !== 0 || Number(alarm.y_m || 0) !== 0) {
    centerOn(Number(alarm.x_m), Number(alarm.y_m), view.scale)
  } else {
    message.info('该告警没有坐标信息')
  }
}

const ROBOT_FILTERS = [
  { value: 'all', label: '全部' },
  { value: 'online', label: '在线' },
  { value: 'offline', label: '离线' },
  { value: 'abnormal', label: '异常' },
  { value: 'exclude', label: '排除' },
]

function robotCategory(robot) {
  if (robot.remove) return 'exclude'
  if (robot.abnormal) return 'abnormal'
  if (robot.online === false) return 'offline'
  return 'online'
}

const robotCounts = computed(() => {
  const counts = { all: 0, online: 0, offline: 0, abnormal: 0, exclude: 0 }
  for (const robot of visibleRobots.value) {
    counts.all += 1
    counts[robotCategory(robot)] += 1
  }
  return counts
})

const filteredRobots = computed(() => {
  if (robotFilter.value === 'all') return visibleRobots.value
  return visibleRobots.value.filter((robot) => robotCategory(robot) === robotFilter.value)
})

const currentMapChargers = computed(() => {
  const map = mapCodeUpper.value
  const snapshot = map ? chargersByMap.value?.[map] : null
  const list = snapshot?.chargers
  return Array.isArray(list) ? list : []
})
const currentThroughput = computed(() => {
  const map = mapCodeUpper.value
  const entry = map ? throughputByMap.value?.[map] : null
  const value = entry?.throughput
  return Number.isFinite(Number(value)) ? Number(value) : null
})
const currentValidRobotNum = computed(() => {
  const map = mapCodeUpper.value
  const entry = map ? validRobotNumByMap.value?.[map] : null
  const value = entry?.ValidRobots?.['@Count'] ?? entry?.['@Count']
  return value === undefined || value === null || value === '' ? null : String(value)
})
const currentRoadLockCells = computed(() => {
  const map = mapCodeUpper.value
  return map ? roadLockCellsByMap.value?.[map] || null : null
})

const selectedRobot = computed(
  () => robots.value.find((robot) => robot.id === selectedRobotId.value) ?? null,
)
// 只有 LMR 潜伏机器人支持举升/下降
const selectedIsLmr = computed(() => isLmrRobot(selectedRobot.value, amrTypes.value))

/** 当前可取消的任务：优先实时推送的任务号，其次本系统记录的移动任务。 */
const currentTask = computed(() => {
  const robot = selectedRobot.value
  if (!robot) return null
  const info = robot.taskinfo && typeof robot.taskinfo === 'object' ? robot.taskinfo : {}
  const liveUid = robotTaskUid(robot)
  const local = moveTask.value || {}
  const localUid = String(local.taskUid || '').trim()
  const uid = liveUid || localUid
  if (!uid) return null
  const cancellable =
    uid.toUpperCase().endsWith('_CLS') || (Boolean(localUid) && uid === localUid)
  const tx = Number(info.SubTargetX ?? robot.raw?.tgt_x)
  const ty = Number(info.SubTargetY ?? robot.raw?.tgt_y)
  const hasGoal = Number.isFinite(tx) && Number.isFinite(ty) && (tx || ty)
  return {
    taskUid: uid,
    cancellable,
    fromLive: Boolean(liveUid),
    action: String(info.ActionTypeText || '').trim(),
    statusText: String(info.TaskStatusText || info.TaskStatus || '').trim(),
    podId: String(info.PodId || robot.pod?.id || '').trim(),
    xMm: hasGoal ? tx : local.xMm,
    yMm: hasGoal ? ty : local.yMm,
    sentAtText: local.sentAtText || '',
    mapCode: robot.mapCode || local.mapCode || mapCode.value,
  }
})
const hasCancellableTask = computed(
  () => Boolean(currentTask.value?.taskUid && currentTask.value?.cancellable),
)

// AMR 信息弹窗
const showRobotModal = ref(false)
const modalRobotId = ref('')
const modalRobot = computed(
  () => robots.value.find((robot) => robot.id === modalRobotId.value) ?? null,
)
function openRobotModal(robot = selectedRobot.value) {
  if (!robot) return
  modalRobotId.value = robot.id
  showRobotModal.value = true
}
// 暂停 / 继续
const controlLoading = ref('')
const actionBusy = computed(
  () => Boolean(controlLoading.value) || moveLoading.value || cancelTaskLoading.value,
)
function isRobotPaused(robot) {
  if (!robot) return false
  if (Number(robot.statusCode ?? robot.status_code) === 5) return true
  if (robot.stop !== undefined && robot.stop !== null) return Boolean(robot.stop)
  return String(robot.status || '').includes('暂停')
}
const selectedPaused = computed(() => isRobotPaused(selectedRobot.value))
// 控制接口返回后先本地生效，避免等下一次状态推送；实时状态确认后自动清除
const pauseOverrides = new Map()
const PAUSE_OVERRIDE_MS = 8000
function applyPauseFields(robot, stop) {
  if (!robot) return
  const code = Number(robot.statusCode ?? robot.status_code)
  if (typeof robot.statusCode !== 'undefined') {
    if (stop) {
      if (code !== 5) {
        robot.prevPauseStatusCode = robot.statusCode
        robot.prevPauseStatus = robot.status
        robot.statusCode = 5
        robot.status = '机器人暂停'
      }
    } else if (code === 5) {
      robot.statusCode = robot.prevPauseStatusCode ?? 0
      if (String(robot.status || '').includes('暂停')) {
        robot.status = robot.prevPauseStatus ?? ''
      }
    }
  }
  robot.stop = Boolean(stop)
  scheduleDraw()
}
function setPauseOverride(robot, stop) {
  if (!robot) return
  pauseOverrides.set(robot.id, { stop: Boolean(stop), at: Date.now() })
  applyPauseFields(robot, stop)
}
function reconcilePauseOverride(robot) {
  const override = pauseOverrides.get(robot.id)
  if (!override) return
  const actualPaused = isRobotPaused(robot)
  if (actualPaused === override.stop || Date.now() - override.at > PAUSE_OVERRIDE_MS) {
    pauseOverrides.delete(robot.id)
    return
  }
  applyPauseFields(robot, override.stop)
}
function onRobotControlChanged({ amrCode, stop } = {}) {
  const robot = robotById.get(String(amrCode ?? ''))
  if (robot) setPauseOverride(robot, stop)
}
async function pauseSelected(stop) {
  const robot = selectedRobot.value
  if (!robot || controlLoading.value) return
  controlLoading.value = stop ? 'pause' : 'resume'
  try {
    const resp = await fetch('/api/rcs_web/stopagv', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        agvcode: robot.id,
        stop,
        map_code: robot.mapCode || mapCode.value,
      }),
    })
    const data = await resp.json()
    if (data?.code === 0 || data?.success) {
      setPauseOverride(robot, stop)
      message.success(data.message || (stop ? '已暂停' : '已继续'))
    } else {
      message.error(data?.message || '操作失败')
    }
  } catch (error) {
    message.error(`操作失败：${error.message}`)
  } finally {
    controlLoading.value = ''
  }
}

async function liftSelected(action) {
  const robot = selectedRobot.value
  if (!robot || controlLoading.value) return
  if (!selectedIsLmr.value) {
    message.warning('仅 LMR 潜伏机器人支持举起/放下')
    return
  }
  const label = action === 'lift' ? '举起' : '放下'
  controlLoading.value = action
  try {
    const resp = await fetch('/api/rcs_web/lift_amr', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        amr_code: robot.id,
        action,
        map_code: robot.mapCode || mapCode.value,
      }),
    })
    const data = await resp.json()
    if (data?.code === 0 || data?.success) {
      message.success(data.message || `已下发${label}指令`)
    } else {
      message.error(data?.message || `${label}失败`)
    }
  } catch (error) {
    message.error(`${label}失败：${error.message}`)
  } finally {
    controlLoading.value = ''
  }
}

async function freeSelected() {
  const robot = selectedRobot.value
  if (!robot || controlLoading.value) return
  controlLoading.value = 'free'
  try {
    const resp = await fetch('/api/rcs_web/freeagv', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        agvcode: robot.id,
        map_code: robot.mapCode || mapCode.value,
      }),
    })
    const data = await resp.json()
    if (data?.success || data?.code === 0) {
      message.success(data.message || `已下发释放 AMR ${robot.id}`)
    } else {
      message.error(data?.message || '释放失败')
    }
  } catch (error) {
    message.error(`释放失败：${error.message}`)
  } finally {
    controlLoading.value = ''
  }
}

function confirmFree() {
  const robot = selectedRobot.value
  if (!robot || controlLoading.value) return
  dialog.warning({
    title: '释放 AMR',
    content: `确认释放机器人 ${robot.id}？释放会清除 RCS 对该 AMR 的任务与资源占用，请确认现场安全。`,
    positiveText: '确认释放',
    negativeText: '取消',
    onPositiveClick: () => freeSelected(),
  })
}

function confirmPause(stop) {
  const robot = selectedRobot.value
  if (!robot || controlLoading.value) return
  dialog.warning({
    title: stop ? '暂停机器人' : '继续机器人',
    content: stop
      ? `确认暂停机器人 ${robot.id}？暂停后当前任务会停止执行。`
      : `确认让机器人 ${robot.id} 继续执行任务？`,
    positiveText: stop ? '确认暂停' : '确认继续',
    negativeText: '取消',
    onPositiveClick: () => pauseSelected(stop),
  })
}

function confirmLift(action) {
  const robot = selectedRobot.value
  if (!robot || controlLoading.value) return
  if (!selectedIsLmr.value) {
    message.warning('仅 LMR 潜伏机器人支持举起/放下')
    return
  }
  const label = action === 'lift' ? '举起' : '放下'
  dialog.warning({
    title: `${label} AMR`,
    content: action === 'lift'
      ? `确认对机器人 ${robot.id} 执行「举起」？该指令会直接控制现场设备，请确认机器人周围安全。`
      : `确认对机器人 ${robot.id} 执行「放下」？请确认货架/载具已放稳，周围无人。`,
    positiveText: `确认${label}`,
    negativeText: '取消',
    onPositiveClick: () => liftSelected(action),
  })
}

function confirmMove() {
  const robot = selectedRobot.value
  const dest = target.value
  if (!robot || !dest) return
  dialog.warning({
    title: '下发移动任务',
    content: `确认让机器人 ${robot.id} 前往 ${targetTitle.value}（${dest.code}）？`,
    positiveText: '确认下发',
    negativeText: '取消',
    onPositiveClick: () => sendMove(),
  })
}

function isRobotOnMap(robot) {
  if (!robot.mapCode || !mapCodeUpper.value) return null
  return robot.mapCode.trim().toUpperCase() === mapCodeUpper.value
}

const visibleRobots = computed(() =>
  robots.value.filter((robot) => {
    if (!mapCodeUpper.value) return true
    const onMap = isRobotOnMap(robot)
    return onMap === null || onMap
  }),
)

/**
 * 地图元素图标：优先使用 MapStudioPro/MapBK/MapEle 里与 element 编码同名的
 * element_<code>.png；少数没有同名文件的元素用语义图片补全。
 */
const ELEMENT_IMAGE_BY_CODE = {
  '10': 'work.png',
  '11': 'battery.png',
  '12': 'queue.png',
  '13': 'spin.png',
  '19': 'rest.png',
  '26': 'conveyor.png',
  '28': 'self.png',
  '32': 'battery.png',
  '60': 'shelf.png',
  '61': 'barrier.png',
  '70': 'hole.png',
  '-1': 'barrier.png',
  '2012': 'element_2012.png',
}
// MapEle 目录中确实存在 element_<code>.png 的编码
const ELEMENT_IMAGE_CODES = new Set([
  '1', '9', '15', '16', '18', '20', '21', '22', '30', '33', '34', '35',
  '36', '37', '45', '46', '52', '53', '54', '55', '56', '80', '81', '82',
  '83', '84',
])
const DEFAULT_ELEMENT = { icon: 'element_16.png', label: '普通点', color: '#64748b' }
const ELEMENT_COLORS = {
  '16': '#1d4ed8',
  '10': '#ef4444',
  '11': '#10b981',
  '19': '#2563eb',
  '20': '#059669',
  '22': '#7c3aed',
  '46': '#0ea5e9',
}
// 元素名称接口不可用时的常用兜底名称
const ELEMENT_FALLBACK_LABELS = {
  '10': '工作点',
  '11': '充电桩',
  '16': '高速点',
  '19': '暂驻点',
  '20': '缓存点',
  '22': '电梯停靠点',
}
const iconCache = new Map()

function elementIconFile(node) {
  const code = String(node?.element ?? '')
  if (ELEMENT_IMAGE_BY_CODE[code]) return ELEMENT_IMAGE_BY_CODE[code]
  if (ELEMENT_IMAGE_CODES.has(code)) return `element_${code}.png`
  return DEFAULT_ELEMENT.icon
}

function elementMeta(node) {
  const code = String(node?.element ?? '')
  return {
    icon: elementIconFile(node),
    label: elementNames.value[code] || ELEMENT_FALLBACK_LABELS[code] || `元素 ${code || '-'}`,
    color: ELEMENT_COLORS[code] || DEFAULT_ELEMENT.color,
  }
}

function loadElementIcon(file) {
  if (iconCache.has(file)) return iconCache.get(file)
  iconCache.set(file, null)
  const img = new Image()
  img.onload = () => {
    iconCache.set(file, img)
    scheduleDraw()
  }
  img.onerror = () => {
    iconCache.set(file, null)
    scheduleDraw()
  }
  img.src = `/api/map_img/${file}`
  return null
}

function preloadElementIcons() {
  const files = new Set([DEFAULT_ELEMENT.icon, ...Object.values(ELEMENT_IMAGE_BY_CODE)])
  for (const code of ELEMENT_IMAGE_CODES) files.add(`element_${code}.png`)
  for (const file of files) loadElementIcon(file)
}

function elementIconSize(node) {
  const element = String(node.element)
  const meters = Math.max(0.3, Number(node.width) || 0.5)
  const min = element === '16' ? 5 : element === '20' ? 4 : element === '10' ? 7 : 10
  const max = element === '16' ? 22 : element === '20' ? 34 : 30
  return Math.min(max, Math.max(min, meters * view.scale))
}

/**
 * 缩小到一定程度时隐藏大批量普通点/储位点，避免地图糊成一片；放大后自动恢复。
 * 手机屏幕小，普通点更密集，阈值提高，只保留充电点/暂驻点等关键元素。
 */
function shouldDrawElement(node) {
  const element = String(node.element)
  const mobile = isMobileLayout.value
  // 按元素类型整组显隐：同类型（同尺寸）图标一起出现/消失，避免逐个闪动
  if (element === '16') return view.scale >= (mobile ? 3 : 4)
  if (element === '20') return view.scale >= (mobile ? 2 : 3)
  if (element === '10') return view.scale >= (mobile ? 1.5 : 2.5)
  if (element === '11' || element === '19') return true
  return view.scale >= (mobile ? 1.5 : 3)
}

function robotColor(robot) {
  if (alarmDeviceIds.value.has(String(robot?.id ?? ''))) return '#ea1f1f'
  if (robot.abnormal) return '#ef4444'
  if (isRobotPaused(robot)) return '#f59e0b'
  if (robot.remove) return '#a855f7'
  if (robot.online === false) return '#94a3b8'
  return '#22c55e'
}

function robotStatusText(robot) {
  const text = String(robot.status ?? '').trim()
  if (text && !text.includes('�')) return text
  if (robot.statusCode !== undefined && robot.statusCode !== null && robot.statusCode !== '') {
    return `状态码 ${robot.statusCode}`
  }
  return robot.online === false ? '离线' : '-'
}

function normalizeRobotAlarm(raw) {
  if (!raw || typeof raw !== 'object') {
    return { main_code: '', main_name: '', sub_code: '', sub_name: '', solution: '' }
  }
  return {
    main_code: String(raw.main_code ?? raw.mainCode ?? ''),
    main_name: String(raw.main_name ?? raw.mainName ?? ''),
    sub_code: String(raw.sub_code ?? raw.subCode ?? ''),
    sub_name: String(raw.sub_name ?? raw.subName ?? ''),
    solution: String(raw.solution ?? ''),
  }
}

function robotAlarmText(robot) {
  const alarm = robot?.alarm || {}
  const main = String(alarm.main_name || '').trim()
  const sub = String(alarm.sub_name || '').trim()
  if (!main && !sub) return ''
  return sub ? `${main} / ${sub}` : main
}

function robotTaskUid(robot) {
  if (!robot) return ''
  const info = robot.taskinfo && typeof robot.taskinfo === 'object' ? robot.taskinfo : {}
  return String(
    info.TaskId ?? info.TaskUuid ?? robot.taskUuid ?? robot.raw?.task_uuid ?? '',
  ).trim()
}

function robotTaskText(robot) {
  if (!robot) return ''
  const info = robot.taskinfo && typeof robot.taskinfo === 'object' ? robot.taskinfo : {}
  const uid = robotTaskUid(robot)
  const action = String(info.ActionTypeText || '').trim()
  if (action && uid) return `${action} · ${uid}`
  return action || uid
}

function robotTaskStatusText(robot) {
  const info = robot?.taskinfo && typeof robot.taskinfo === 'object' ? robot.taskinfo : {}
  return String(info.TaskStatusText || info.TaskStatus || '').trim()
}

function chargerStatusText(charger) {
  if (!charger) return '-'
  if (!charger.online) return '离线'
  if (charger.exclude) return '禁用'
  if (Number(charger.robotId) > 0) return '充电中'
  return '空闲'
}

function chargerStatusType(charger) {
  if (!charger) return 'default'
  if (!charger.online || charger.exclude) return 'error'
  if (Number(charger.robotId) > 0) return 'info'
  return 'success'
}

function robotTypeName(robot) {
  const info = amrTypes.value[String(robot?.amrType ?? '')]
  return info?.name || robot?.amrTypeName || robot?.amrType || '-'
}

// 载货信息：离线车不展示旧数据
function cargoTextOf(robot) {
  return robotCargoText(robot, robot?.online === false)
}

/* ───────────────────── 机器人图标（MapBK/Robot） ───────────────────── */

const ROBOT_ICON_BASE = '/api/robot_img/mapbk'
// 按机型类别选择整套图标；CTU 与其他车型共用一套图，尺寸由 amrTypes 的长宽决定
const ROBOT_ICON_SETS = {
  LMR: { online: 'online.png', offline: 'offline.png', alarm: 'alarm.png' },
  CTU: { online: 'online.png', offline: 'offline.png', alarm: 'alarm.png' },
  FORK: { online: 'fork_online.png', offline: 'fork_offline.png', alarm: 'fork_alarm.png' },
  TRACTOR: { online: 'tractor_online.png', offline: 'tractor_offline.png', alarm: 'tractor_alarm.png' },
  AMR: { online: 'AMR_normal.png', offline: 'AMR_offline.png', alarm: 'AMR_alarm.png' },
}
const ROBOT_BADGES = {
  stop: 'stop.png',
  exclude: 'exclude.png',
  charging: 'charging.png',
}
// 接口不可用时按机型类别给出的兜底车长（米）
const ROBOT_FALLBACK_LENGTH = {
  LMR: 0.8,
  CTU: 1.7,
  FORK: 1.25,
  TRACTOR: 1.4,
  AMR: 0.95,
}
const robotIconCache = new Map()

function robotIconSet(robot) {
  const category = String(robot.amrCategory || '').toUpperCase()
  if (category === 'CTU') return 'CTU'
  if (category === 'FORK') return 'FORK'
  if (category === 'TRACTOR') return 'TRACTOR'
  if (category === 'AMR') return 'AMR'
  const type = amrTypes.value[String(robot.amrType ?? '')]
  const typeCategory = String(type?.category ?? '')
  if (typeCategory === '40') return 'CTU'
  if (typeCategory === '30') return 'FORK'
  if (typeCategory === '20') return 'TRACTOR'
  if (typeCategory === '60') return 'AMR'
  return 'LMR'
}

function robotImageFile(robot) {
  const set = ROBOT_ICON_SETS[robotIconSet(robot)] || ROBOT_ICON_SETS.LMR
  if (robot.online === false) return set.offline
  // 后端持续告警按 600ms 周期在告警底图与正常图标之间翻转
  if (alarmDeviceIds.value.has(String(robot?.id ?? ''))) {
    return alarmFlashOn.value ? set.alarm : set.online
  }
  if (robot.abnormal) return set.alarm
  return set.online
}

function robotBadgeFile(robot) {
  if (robot.remove) return ROBOT_BADGES.exclude
  if (isRobotPaused(robot)) return ROBOT_BADGES.stop
  if (Number(robot.statusCode) === 7) return ROBOT_BADGES.charging
  return ''
}

function loadRobotIcon(file) {
  if (!file) return null
  if (robotIconCache.has(file)) return robotIconCache.get(file)
  robotIconCache.set(file, null)
  const img = new Image()
  img.onload = () => {
    robotIconCache.set(file, img)
    scheduleDraw()
  }
  img.onerror = () => {
    robotIconCache.set(file, null)
    scheduleDraw()
  }
  img.src = `${ROBOT_ICON_BASE}/${file}`
  return null
}

function preloadRobotIcons() {
  const files = new Set()
  for (const set of Object.values(ROBOT_ICON_SETS)) {
    for (const file of Object.values(set)) files.add(file)
  }
  for (const file of Object.values(ROBOT_BADGES)) files.add(file)
  for (const file of files) loadRobotIcon(file)
}

function robotLengthMeters(robot) {
  const info = amrTypes.value[String(robot.amrType ?? '')]
  const length = Number(info?.length) / 1000
  if (Number.isFinite(length) && length > 0) return length
  return ROBOT_FALLBACK_LENGTH[robotIconSet(robot)] || ROBOT_FALLBACK_LENGTH.LMR
}

/**
 * 图标像素尺寸：放大后按地图比例显示，缩小时保证不同机型仍有大小差异。
 * 例如 CTU（长 1.7m）始终比 FRSQ1P（0.65m）大。
 */
function robotIconScale(robot) {
  const lengthM = robotLengthMeters(robot)
  const min = Math.max(16, 18 * Math.max(1, lengthM / 0.65))
  return Math.min(140, Math.max(min, lengthM * view.scale))
}

function robotDrawSize(robot, img) {
  const width = robotIconScale(robot)
  const ratio = img && img.naturalWidth > 0 ? img.naturalHeight / img.naturalWidth : 0.85
  return { w: width, h: width * ratio }
}

function robotHitRadius(robot) {
  const size = robotDrawSize(robot, loadRobotIcon(robotImageFile(robot)))
  const base = Math.max(14, Math.max(size.w, size.h) / 2 + 2)
  // 手指点选比鼠标粗，移动端扩大机器人热区，避免点不中
  return isMobileLayout.value ? Math.max(22, base) : base
}

function formatTime(seconds) {
  const n = Number(seconds)
  if (!Number.isFinite(n) || n <= 0) return '-'
  return new Date(n * 1000).toLocaleTimeString('zh-CN', { hour12: false })
}

/* ─────────────────────────── 坐标 ─────────────────────────── */

function toScreen(x, y) {
  return {
    x: (x - view.cx) * view.scale + size.w / 2,
    y: size.h / 2 - (y - view.cy) * view.scale,
  }
}

function toWorld(sx, sy) {
  return {
    x: (sx - size.w / 2) / view.scale + view.cx,
    y: (size.h / 2 - sy) / view.scale + view.cy,
  }
}

function viewBounds() {
  const tl = toWorld(0, 0)
  const br = toWorld(size.w, size.h)
  return { minX: tl.x, maxX: br.x, minY: br.y, maxY: tl.y }
}

function clampScale(value) {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, value))
}

function fitView() {
  const t = topo.value
  if (!t || !size.w) return
  const { minX, maxX, minY, maxY } = t.bounds
  const pad = 36
  const sx = (size.w - pad * 2) / Math.max(1e-6, maxX - minX)
  const sy = (size.h - pad * 2) / Math.max(1e-6, maxY - minY)
  view.scale = clampScale(Math.min(sx, sy))
  view.cx = (minX + maxX) / 2
  view.cy = (minY + maxY) / 2
  scheduleDraw()
}

function fitRobots() {
  const list = visibleRobots.value
  if (!list.length) {
    fitView()
    return
  }
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  for (const robot of list) {
    minX = Math.min(minX, robot.x)
    maxX = Math.max(maxX, robot.x)
    minY = Math.min(minY, robot.y)
    maxY = Math.max(maxY, robot.y)
  }
  const pad = 36
  const rangeX = Math.max(4, maxX - minX)
  const rangeY = Math.max(4, maxY - minY)
  const sx = (size.w - pad * 2) / rangeX
  const sy = (size.h - pad * 2) / rangeY
  view.scale = clampScale(Math.min(sx, sy, 30))
  view.cx = (minX + maxX) / 2
  view.cy = (minY + maxY) / 2
  scheduleDraw()
}

function maybeAutoFitRobots() {
  if (autoFitRobotsDone) return
  if (!isMobileLayout.value) {
    autoFitRobotsDone = true
    return
  }
  if (!topo.value || !visibleRobots.value.length) return
  autoFitRobotsDone = true
  fitRobots()
}

// 移动端浮动按钮：有选中机器人时居中到该机器人，否则显示全部机器人
function locateRobot() {
  const robot = selectedRobot.value
  if (robot) {
    centerOn(robot.x, robot.y, Math.max(view.scale, 8))
  } else {
    fitRobots()
  }
}

function zoomBy(factor, anchor) {
  const ax = anchor?.x ?? size.w / 2
  const ay = anchor?.y ?? size.h / 2
  const before = toWorld(ax, ay)
  const next = clampScale(view.scale * factor)
  if (next === view.scale) return
  view.scale = next
  view.cx = before.x - (ax - size.w / 2) / view.scale
  view.cy = before.y + (ay - size.h / 2) / view.scale
  scheduleDraw()
}

function centerOn(x, y, scale) {
  view.cx = x
  view.cy = y
  if (scale) view.scale = clampScale(scale)
  scheduleDraw()
}

function panByKey(key, step) {
  const sx = key === 'arrowright' ? 1 : key === 'arrowleft' ? -1 : 0
  const sy = key === 'arrowup' ? 1 : key === 'arrowdown' ? -1 : 0
  if (!sx && !sy) return
  view.cx += (sx * step) / view.scale
  view.cy += (sy * step) / view.scale
  scheduleDraw()
}

/* ─────────────────────────── 配色 / 绘制 ─────────────────────────── */

const palette = computed(() =>
  darkMode.value
    ? {
        bg: '#0f141a', grid: 'rgba(255,255,255,0.045)', axis: 'rgba(255,255,255,0.25)',
        area: 'rgba(96,165,250,0.07)', link: 'rgba(148,163,184,0.28)', node: '#64748b',
        nodeHover: '#38bdf8', label: '#e2e8f0', labelBg: 'rgba(2,6,23,0.82)', hint: '#94a3b8',
        target: '#f59e0b', targetBg: 'rgba(245,158,11,0.16)', robotBg: 'rgba(2,6,23,0.8)',
        pathSelected: '#22d3ee', pathOther: 'rgba(96,165,250,0.45)', iconBg: 'rgba(15,20,26,0.78)',
        blockFill: 'rgba(244,63,94,0.20)', blockStroke: 'rgba(248,113,113,0.95)',
        blockHatch: 'rgba(248,113,113,0.38)', blockLabel: '#fff1f2', blockLabelBg: 'rgba(190,18,60,0.92)',
        lockFill: 'rgba(56,189,248,0.16)', lockStroke: 'rgba(56,189,248,0.85)',
        roadLockFill: 'rgba(245,158,11,0.16)', roadLockStroke: 'rgba(245,158,11,0.9)',
      }
    : {
        bg: '#ffffff', grid: 'rgba(15,23,42,0.05)', axis: 'rgba(15,23,42,0.28)',
        area: 'rgba(37,99,235,0.06)', link: 'rgba(100,116,139,0.45)', node: '#94a3b8',
        nodeHover: '#0284c7', label: '#0f172a', labelBg: 'rgba(255,255,255,0.88)', hint: '#64748b',
        target: '#d97706', targetBg: 'rgba(217,119,6,0.12)', robotBg: 'rgba(255,255,255,0.9)',
        pathSelected: '#0891b2', pathOther: 'rgba(37,99,235,0.38)', iconBg: 'rgba(255,255,255,0.82)',
        blockFill: 'rgba(244,63,94,0.14)', blockStroke: 'rgba(225,29,72,0.85)',
        blockHatch: 'rgba(244,63,94,0.28)', blockLabel: '#fff1f2', blockLabelBg: 'rgba(190,18,60,0.9)',
        lockFill: 'rgba(8,145,178,0.12)', lockStroke: 'rgba(8,145,178,0.75)',
        roadLockFill: 'rgba(217,119,6,0.12)', roadLockStroke: 'rgba(217,119,6,0.8)',
      },
)

let rafId = 0
function scheduleDraw() {
  if (rafId) return
  rafId = requestAnimationFrame(() => {
    rafId = 0
    draw()
  })
}

function gridStep() {
  const steps = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200]
  for (const step of steps) {
    if (step * view.scale >= 70) return step
  }
  return 500
}

function draw() {
  const canvas = canvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  const { w, h, dpr } = size
  const c = palette.value
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.fillStyle = c.bg
  ctx.fillRect(0, 0, w, h)

  const t = topo.value
  if (!t) {
    ctx.fillStyle = c.hint
    ctx.font = '14px system-ui, -apple-system, Segoe UI, sans-serif'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.fillText('正在加载地图…', w / 2, h / 2)
    return
  }

  drawGrid(ctx, w, h)
  drawAreas(ctx, t)
  drawBlockCells(ctx, w, h)
  drawLinks(ctx, t)
  drawNodes(ctx, t)
  drawPaths(ctx)
  drawLockCells(ctx)
  drawBlockLabels(ctx)
  drawAreaLabels(ctx, t)
  drawRobotGoal(ctx)
  drawAlarmMarkers(ctx)
  drawTarget(ctx)
  drawRobots(ctx)
}

/** 锁格/TRP 封锁（RCS$ type=5）：按 form 画矩形、圆形或扇形。 */
function drawLockCells(ctx) {
  const c = palette.value
  const groups = []
  for (const robot of visibleRobots.value) {
    const blocks = robot.blockCell?.Blocks
    if (Array.isArray(blocks) && blocks.length) {
      groups.push({ road: false, blocks })
    }
  }
  const roadBlocks = currentRoadLockCells.value?.Blocks
  if (Array.isArray(roadBlocks) && roadBlocks.length) {
    groups.push({ road: true, blocks: roadBlocks })
  }
  if (!groups.length) return
  ctx.save()
  for (const group of groups) {
    ctx.fillStyle = group.road ? c.roadLockFill : c.lockFill
    ctx.strokeStyle = group.road ? c.roadLockStroke : c.lockStroke
    ctx.lineWidth = 1.1
    for (const block of group.blocks) {
      const form = Number(block['@form'] ?? 0)
      const len = Number(block['@length'] ?? 0) / 1000
      const wid = Number(block['@width'] ?? 0) / 1000
      const cx = Number(block['@x'] ?? 0) / 1000
      const cy = Number(block['@y'] ?? 0) / 1000
      const theta = Number(block['@theta'] ?? 0)
      const thetaEnd = Number(block['@thetaEnd'] ?? 0)
      if (!Number.isFinite(cx) || !Number.isFinite(cy)) continue
      if (!len && !wid) continue
      if (form === 1) {
        const radius = (len || wid) / 2
        if (radius <= 0) continue
        const p = toScreen(cx, cy)
        const r = radius * view.scale
        if (r < 0.5) continue
        ctx.beginPath()
        ctx.arc(p.x, p.y, r, 0, Math.PI * 2)
        ctx.fill()
        ctx.stroke()
        continue
      }
      if (form === 2) {
        const radius = (len || wid) / 2
        if (radius <= 0) continue
        let start = theta
        let end = thetaEnd
        if (!Number.isFinite(end) || end === 0 || end === start) {
          if (theta === 360) {
            start = 0
            end = 360
          } else {
            end = start + 360
          }
        } else if (end < start) {
          end += 360
        }
        const steps = Math.max(8, Math.min(48, Math.ceil(Math.abs(end - start) / 10)))
        ctx.beginPath()
        for (let i = 0; i <= steps; i += 1) {
          const angle = ((start + ((end - start) * i) / steps) * Math.PI) / 180
          const p = toScreen(cx + Math.cos(angle) * radius, cy + Math.sin(angle) * radius)
          if (i === 0) ctx.moveTo(p.x, p.y)
          else ctx.lineTo(p.x, p.y)
        }
        ctx.closePath()
        ctx.fill()
        ctx.stroke()
        continue
      }
      // form=0 矩形：中心在 (cx, cy)，长边沿 theta 方向
      const halfL = len / 2
      const halfW = wid / 2
      if (halfL <= 0 || halfW <= 0) continue
      const rad = (theta * Math.PI) / 180
      const cos = Math.cos(rad)
      const sin = Math.sin(rad)
      const corners = [
        [halfL, halfW],
        [-halfL, halfW],
        [-halfL, -halfW],
        [halfL, -halfW],
      ]
      ctx.beginPath()
      corners.forEach(([dx, dy], index) => {
        const wx = cx + dx * cos - dy * sin
        const wy = cy + dx * sin + dy * cos
        const p = toScreen(wx, wy)
        if (index === 0) ctx.moveTo(p.x, p.y)
        else ctx.lineTo(p.x, p.y)
      })
      ctx.closePath()
      ctx.fill()
      ctx.stroke()
    }
  }
  ctx.restore()
}

/** 选中机器人的目标点（RCS$ 状态里的 tgt_x/tgt_y）。 */
function drawRobotGoal(ctx) {
  const robot = selectedRobot.value
  if (!robot) return
  const raw = robot.raw || {}
  const tx = Number(raw.tgt_x ?? raw.tgtX)
  const ty = Number(raw.tgt_y ?? raw.tgtY)
  if (!Number.isFinite(tx) || !Number.isFinite(ty) || (!tx && !ty)) return
  const p = toScreen(tx / 1000, ty / 1000)
  const c = palette.value
  ctx.save()
  ctx.strokeStyle = c.target
  ctx.lineWidth = 1.4
  ctx.beginPath()
  ctx.arc(p.x, p.y, 6, 0, Math.PI * 2)
  ctx.stroke()
  ctx.beginPath()
  ctx.moveTo(p.x - 3, p.y)
  ctx.lineTo(p.x + 3, p.y)
  ctx.moveTo(p.x, p.y - 3)
  ctx.lineTo(p.x, p.y + 3)
  ctx.stroke()
  ctx.restore()
}

/** 封锁区底色 / 斜线 / 虚线边框，绘制在地图节点下方。 */
function drawBlockCells(ctx, w, h) {
  const zones = visibleBlockCells.value
  if (!zones.length) return
  const c = palette.value
  ctx.save()
  for (const zone of zones) {
    const p1 = toScreen(zone.minX, zone.maxY)
    const p2 = toScreen(zone.maxX, zone.minY)
    const x = Math.min(p1.x, p2.x)
    const y = Math.min(p1.y, p2.y)
    const width = Math.abs(p2.x - p1.x)
    const height = Math.abs(p2.y - p1.y)
    if (width < 1 || height < 1) continue
    if (x > w || y > h || x + width < 0 || y + height < 0) continue

    ctx.fillStyle = c.blockFill
    ctx.fillRect(x, y, width, height)

    // 斜线纹理，密集区域也能和普通区域区分开；只画视口内的部分
    const vx0 = Math.max(0, x)
    const vy0 = Math.max(0, y)
    const vx1 = Math.min(w, x + width)
    const vy1 = Math.min(h, y + height)
    if (vx1 > vx0 && vy1 > vy0) {
      const vw = vx1 - vx0
      const vh = vy1 - vy0
      ctx.save()
      ctx.beginPath()
      ctx.rect(vx0, vy0, vw, vh)
      ctx.clip()
      ctx.strokeStyle = c.blockHatch
      ctx.lineWidth = 1
      ctx.beginPath()
      const step = 12
      for (let offset = -vh; offset < vw; offset += step) {
        ctx.moveTo(vx0 + offset, vy1)
        ctx.lineTo(vx0 + offset + vh, vy0)
      }
      ctx.stroke()
      ctx.restore()
    }

    ctx.strokeStyle = c.blockStroke
    ctx.lineWidth = 1.5
    ctx.setLineDash([6, 4])
    ctx.strokeRect(
      Math.round(x) + 0.5,
      Math.round(y) + 0.5,
      Math.max(1, Math.round(width) - 1),
      Math.max(1, Math.round(height) - 1),
    )
    ctx.setLineDash([])
  }
  ctx.restore()
}

/** 封锁区标签：固定屏幕字号，贴在区域左上角。 */
function drawBlockLabels(ctx) {
  const zones = visibleBlockCells.value
  if (!zones.length) return
  const c = palette.value
  ctx.save()
  ctx.font = '600 11px system-ui, -apple-system, Segoe UI, sans-serif'
  ctx.textAlign = 'left'
  ctx.textBaseline = 'top'
  const placed = []
  for (const zone of zones) {
    const p1 = toScreen(zone.minX, zone.maxY)
    const p2 = toScreen(zone.maxX, zone.minY)
    const x = Math.min(p1.x, p2.x)
    const y = Math.min(p1.y, p2.y)
    const width = Math.abs(p2.x - p1.x)
    const height = Math.abs(p2.y - p1.y)
    if (width < 1 || height < 1) continue
    if (x < -4 || x > size.w + 4 || y < -4 || y > size.h + 4) continue
    const label = zone.remark ? `封锁区 ${zone.remark}` : '封锁区'
    const textW = ctx.measureText(label).width
    const padX = 5
    const boxH = 18
    const bx = Math.max(4, Math.min(size.w - textW - padX * 2 - 4, x + 4))
    const by = Math.max(4, Math.min(size.h - boxH - 4, y + 4))
    const box = { x: bx, y: by, w: textW + padX * 2, h: boxH }
    // 封锁区可能密集相邻：标签互相重叠时只保留第一个，放大后再显示其余标签
    if (
      placed.some(
        (other) =>
          box.x < other.x + other.w &&
          box.x + box.w > other.x &&
          box.y < other.y + other.h &&
          box.y + box.h > other.y,
      )
    ) {
      continue
    }
    placed.push(box)
    ctx.globalAlpha = 0.94
    ctx.fillStyle = c.blockLabelBg
    ctx.fillRect(bx, by, box.w, boxH)
    ctx.fillStyle = c.blockLabel
    ctx.fillText(label, bx + padX, by + 3)
    ctx.globalAlpha = 1
  }
  ctx.restore()
}

function drawGrid(ctx, w, h) {
  const c = palette.value
  const step = gridStep()
  const vb = viewBounds()
  ctx.strokeStyle = c.grid
  ctx.lineWidth = 1
  ctx.beginPath()
  for (let x = Math.ceil(vb.minX / step) * step; x <= vb.maxX; x += step) {
    const p = toScreen(x, 0)
    ctx.moveTo(Math.round(p.x) + 0.5, 0)
    ctx.lineTo(Math.round(p.x) + 0.5, h)
  }
  for (let y = Math.ceil(vb.minY / step) * step; y <= vb.maxY; y += step) {
    const p = toScreen(0, y)
    ctx.moveTo(0, Math.round(p.y) + 0.5)
    ctx.lineTo(w, Math.round(p.y) + 0.5)
  }
  ctx.stroke()

  ctx.fillStyle = c.axis
  ctx.font = '10px ui-monospace, SFMono-Regular, Menlo, monospace'
  ctx.textAlign = 'left'
  ctx.textBaseline = 'top'
  for (let x = Math.ceil(vb.minX / step) * step; x <= vb.maxX; x += step) {
    const p = toScreen(x, 0)
    ctx.fillText(`${x.toFixed(step < 1 ? 1 : 0)}`, p.x + 3, 3)
  }
  ctx.textAlign = 'left'
  ctx.textBaseline = 'bottom'
  for (let y = Math.ceil(vb.minY / step) * step; y <= vb.maxY; y += step) {
    const p = toScreen(0, y)
    ctx.fillText(`${y.toFixed(step < 1 ? 1 : 0)}`, 3, p.y - 3)
  }
}

function drawAreas(ctx, t) {
  if (!t.areas.length) return
  const c = palette.value
  ctx.fillStyle = c.area
  for (const area of t.areas) {
    for (const rect of area.rects) {
      const p1 = toScreen(rect.minX, rect.maxY)
      const p2 = toScreen(rect.maxX, rect.minY)
      const x = Math.min(p1.x, p2.x)
      const y = Math.min(p1.y, p2.y)
      const width = Math.abs(p2.x - p1.x)
      const height = Math.abs(p2.y - p1.y)
      if (width < 1 || height < 1) continue
      ctx.fillRect(x, y, width, height)
    }
  }
}

/**
 * 区域名称：固定在区域左上角，使用屏幕像素字号，不随地图缩放变大变小。
 */
function drawAreaLabels(ctx, t) {
  if (!t.areas.length) return
  const c = palette.value
  ctx.save()
  ctx.font = '600 12px system-ui, -apple-system, Segoe UI, sans-serif'
  ctx.textAlign = 'left'
  ctx.textBaseline = 'top'
  for (const area of t.areas) {
    if (!area.rects.length) continue
    let minX = Infinity
    let maxY = -Infinity
    for (const rect of area.rects) {
      minX = Math.min(minX, rect.minX)
      maxY = Math.max(maxY, rect.maxY)
    }
    const raw = String(area.name || area.code || '').trim()
    if (!raw) continue
    const label = raw === String(area.code || '').trim() ? `区域 ${raw}` : raw
    const p = toScreen(minX, maxY)
    // 只显示区域左上角在视口内（或刚贴边）的名称，避免被压到地图边缘
    if (p.x < -4 || p.x > size.w + 4 || p.y < -4 || p.y > size.h + 4) continue
    const textW = ctx.measureText(label).width
    const padX = 6
    const boxH = 20
    const x = Math.max(4, Math.min(size.w - textW - padX * 2 - 4, p.x + 6))
    const y = Math.max(4, Math.min(size.h - boxH - 4, p.y + 6))
    ctx.globalAlpha = 0.92
    ctx.fillStyle = c.labelBg
    ctx.fillRect(x, y, textW + padX * 2, boxH)
    ctx.fillStyle = c.label
    ctx.fillText(label, x + padX, y + 4)
    ctx.globalAlpha = 1
  }
  ctx.restore()
}

function linkVisible(link, vb) {
  const b = link.bounds
  if (b) {
    if (b.maxX < vb.minX - 2 || b.minX > vb.maxX + 2) return false
    if (b.maxY < vb.minY - 2 || b.minY > vb.maxY + 2) return false
    return true
  }
  if (Math.max(link.ax, link.bx) < vb.minX - 2) return false
  if (Math.min(link.ax, link.bx) > vb.maxX + 2) return false
  if (Math.max(link.ay, link.by) < vb.minY - 2) return false
  if (Math.min(link.ay, link.by) > vb.maxY + 2) return false
  return true
}

function drawLinks(ctx, t) {
  const c = palette.value
  const vb = viewBounds()
  ctx.strokeStyle = c.link
  ctx.lineWidth = 1
  ctx.lineJoin = 'round'
  ctx.lineCap = 'round'
  for (const link of t.links) {
    if (!linkVisible(link, vb)) continue
    ctx.beginPath()
    const p0 = toScreen(link.ax, link.ay)
    ctx.moveTo(p0.x, p0.y)
    for (const poly of link.polylines) {
      for (let i = 1; i < poly.points.length; i += 1) {
        const p = toScreen(poly.points[i].x, poly.points[i].y)
        ctx.lineTo(p.x, p.y)
      }
    }
    ctx.stroke()
  }
}

function drawNodes(ctx, t) {
  const c = palette.value
  const hoverNode = hover.value?.type === 'node' ? hover.value.node : null
  for (const node of t.nodes) {
    if (!shouldDrawElement(node)) continue
    const iconSize = elementIconSize(node)
    const p = toScreen(node.x, node.y)
    if (
      p.x < -iconSize || p.x > size.w + iconSize ||
      p.y < -iconSize || p.y > size.h + iconSize
    ) continue
    const meta = elementMeta(node)
    const element = String(node.element)
    const img = iconCache.get(meta.icon)
    // 普通点/储位点数量大，缩得太小时用彩色圆点代替图标，放大后再显示图片
    const drawAsImage = Boolean(img) && (element === '20' ? iconSize >= 3 : true)
    if (drawAsImage && element !== '16') {
      // 特殊元素（充电/停车/储位/工作）加浅色底，深色主题下也看得清
      ctx.beginPath()
      ctx.arc(p.x, p.y, iconSize * 0.62, 0, Math.PI * 2)
      ctx.fillStyle = c.iconBg
      ctx.fill()
    }
    if (drawAsImage) {
      ctx.drawImage(img, p.x - iconSize / 2, p.y - iconSize / 2, iconSize, iconSize)
    } else {
      ctx.beginPath()
      ctx.arc(p.x, p.y, Math.max(1.8, iconSize / 2), 0, Math.PI * 2)
      ctx.fillStyle = meta.color
      ctx.fill()
    }
    if (node === hoverNode) {
      ctx.beginPath()
      ctx.arc(p.x, p.y, iconSize / 2 + 4, 0, Math.PI * 2)
      ctx.strokeStyle = c.nodeHover
      ctx.lineWidth = 1.6
      ctx.stroke()
    }
  }
}

/** 从 WebSocket 的 paths 结构里取路径点（毫米 → 米） */
function extractPath(source) {
  if (!source) return []
  let list = []
  if (Array.isArray(source)) list = source
  else if (Array.isArray(source.Paths?.Path)) list = source.Paths.Path
  else if (Array.isArray(source.Path)) list = source.Path
  else if (Array.isArray(source.paths?.Paths?.Path)) list = source.paths.Paths.Path
  else if (Array.isArray(source.paths?.Path)) list = source.paths.Path
  else if (Array.isArray(source.paths)) list = source.paths
  const points = []
  for (const item of list) {
    if (!item) continue
    const rawX = Number(item['@x'] ?? item.x ?? item.cooX)
    const rawY = Number(item['@y'] ?? item.y ?? item.cooY)
    if (!Number.isFinite(rawX) || !Number.isFinite(rawY)) continue
    if (rawX === 0 && rawY === 0) continue
    points.push({ x: rawX / 1000, y: rawY / 1000 })
  }
  return points
}

/** 高频位置/速度消息：只更新已有机器人对象，保持引用稳定。 */
function applyPoseUpdate(entries) {
  if (!Array.isArray(entries) || !entries.length) return
  const now = Date.now() / 1000
  let changed = false
  for (const entry of entries) {
    if (!entry || typeof entry !== 'object') continue
    const id = String(entry.id ?? entry.RobotId ?? '')
    const robot = robotById.get(id)
    if (!robot) continue
    const x = Number(entry.x)
    const y = Number(entry.y)
    const h = Number(entry.h ?? entry.direction)
    const speed = Number(entry.speed)
    if (Number.isFinite(x)) robot.x = x / 1000
    if (Number.isFinite(y)) robot.y = y / 1000
    if (Number.isFinite(h)) robot.h = h
    if (Number.isFinite(speed)) robot.speed = speed
    robot.receivedAt = now
    changed = true
  }
  if (changed) scheduleDraw()
}

/** 低频全量消息：合并到已有对象，只新增/删除机器人。 */
function applyFullRobots(list) {
  const next = []
  for (const robot of list) {
    const existing = robotById.get(robot.id)
    if (existing) {
      Object.assign(existing, robot)
      reconcilePauseOverride(existing)
      next.push(existing)
    } else {
      next.push(robot)
    }
  }
  robots.value = next
  // 机器人对象必须通过响应式代理读写，否则按钮/状态栏不会随推送刷新
  robotById.clear()
  for (const robot of robots.value) robotById.set(robot.id, robot)
  scheduleDraw()
  maybeAutoFitRobots()
}

// 详情面板/弹窗只需要这些来自原始推送的标量字段，避免整份 payload
// （含 paths / taskinfo / block_cell 等大对象）被长期持有
const RAW_ROBOT_FIELDS = [
  'task_uuid', 'amr_name', 'ip', 'battery_voltage', 'battery_temp', 'battery_capacity',
  'tgt_x', 'tgt_y', 'tgtX', 'tgtY', 'tgt_height', 'tgt_distance', 'height', 'weight',
  'actuator_index', 'congestion_root_amr_id', 'congestion_leaf_amr_count',
  'union_bind_robot_id', 'union_bind_robot_status', 'stay', 'shutdown_status', 'lmr_info',
]

function slimRawPayload(payload) {
  const raw = {}
  for (const key of RAW_ROBOT_FIELDS) {
    if (payload[key] !== undefined) raw[key] = payload[key]
  }
  return markRaw(raw)
}

function normalizeRobot(key, payload) {
  if (!payload || typeof payload !== 'object') return null
  const pos = payload.position && typeof payload.position === 'object' ? payload.position : {}
  const rawX = Number(pos.x ?? payload.x)
  const rawY = Number(pos.y ?? payload.y)
  if (!Number.isFinite(rawX) || !Number.isFinite(rawY)) return null
  const rawH = Number(pos.h ?? payload.direction ?? payload.h)
  const onlineRaw = payload.online
  const online =
    onlineRaw === undefined || onlineRaw === null
      ? true
      : onlineRaw === true || String(onlineRaw) === '1'
  return {
    id: String(payload.RobotId ?? payload.robotId ?? key ?? ''),
    x: rawX / 1000,
    y: rawY / 1000,
    h: Number.isFinite(rawH) ? rawH : 0,
    mapCode: String(payload.map_code ?? payload.mapCode ?? ''),
    battery: payload.battery,
    speed: payload.speed,
    amrCategory: String(payload.amr_category ?? payload.amrCategory ?? ''),
    amrType: String(payload.amr_type ?? payload.amrType ?? ''),
    amrTypeName: String(payload.amr_type_name ?? payload.amrTypeName ?? ''),
    pod: markRaw(payload.pod && typeof payload.pod === 'object' ? payload.pod : {}),
    loadStatus: Number(payload.load_status ?? payload.loadStatus) || 0,
    rollerStatusCode: Number(payload.roller_status_code ?? payload.rollerStatusCode) || 0,
    status: payload.status ?? '',
    statusCode: payload.status_code,
    abnormal: Boolean(payload.abnormal),
    alarm: markRaw(normalizeRobotAlarm(payload.alarm)),
    stop: Boolean(payload.stop),
    stay: Boolean(payload.stay),
    remove: Boolean(payload.remove),
    online,
    taskUuid: String(payload.task_uuid ?? payload.taskUuid ?? '').trim(),
    taskinfo:
      payload.taskinfo && typeof payload.taskinfo === 'object' ? markRaw(payload.taskinfo) : null,
    blockCell:
      payload.block_cell && typeof payload.block_cell === 'object' ? markRaw(payload.block_cell) : null,
    time: Number(payload.time) || 0,
    receivedAt: Number(payload.received_at) || 0,
    path: markRaw(extractPath(payload.paths ?? payload.Paths ?? payload.path ?? payload.Path)),
    raw: slimRawPayload(payload),
  }
}

/** 后端手动刷新或常驻 UDP 源推送的封锁区快照（坐标为米）。
 * 支持单张地图的快照，也支持 { 地图代码: 快照 } 的多地图集合。 */
function applyBlockCells(payload) {
  const zones = []
  const addSnapshot = (snapshot, fallbackMap = '') => {
    const list = Array.isArray(snapshot?.blocks) ? snapshot.blocks : []
    const map = String(snapshot?.mapCode || fallbackMap || '').trim()
    for (const item of list) {
      if (!item || typeof item !== 'object') continue
      const minX = Number(item.minX)
      const minY = Number(item.minY)
      const maxX = Number(item.maxX)
      const maxY = Number(item.maxY)
      if (![minX, minY, maxX, maxY].every(Number.isFinite)) continue
      if (maxX <= minX || maxY <= minY) continue
      zones.push({
        areaName: String(item.areaName || ''),
        minX,
        minY,
        maxX,
        maxY,
        blockType: item.blockType,
        remark: String(item.remark || ''),
        mapCode: map || String(item.mapCode || ''),
      })
    }
  }
  if (
    payload &&
    typeof payload === 'object' &&
    !Array.isArray(payload) &&
    !Array.isArray(payload.blocks)
  ) {
    for (const [mapCode, snapshot] of Object.entries(payload)) {
      addSnapshot(snapshot, mapCode)
    }
  } else {
    addSnapshot(payload)
  }
  blockCells.value = zones
  scheduleDraw()
}

/** 手动刷新封锁区：后端立即采样一次 RCS 监控 UDP 并写入缓存。 */
async function refreshBlockCells() {
  if (refreshingBlockCells.value) return
  refreshingBlockCells.value = true
  try {
    const resp = await fetch('/api/rcms/refresh_block_cell', { method: 'POST' })
    const data = await resp.json()
    if (!data.success) {
      message.warning(data.message || '刷新封锁区失败')
      return
    }
    applyBlockCells(data.data || {})
    const count = visibleBlockCells.value.length
    message.success(count ? `封锁区已刷新：${count} 个` : '已刷新，当前没有封锁区')
  } catch (e) {
    message.error('刷新封锁区失败：' + e.message)
  } finally {
    refreshingBlockCells.value = false
  }
}

function tracePath(ctx, points) {
  ctx.beginPath()
  const p0 = toScreen(points[0].x, points[0].y)
  ctx.moveTo(p0.x, p0.y)
  for (let i = 1; i < points.length; i += 1) {
    const p = toScreen(points[i].x, points[i].y)
    ctx.lineTo(p.x, p.y)
  }
}

function drawPaths(ctx) {
  if (!opt.showPaths) return
  const c = palette.value
  ctx.save()
  ctx.lineJoin = 'round'
  ctx.lineCap = 'round'

  // 非当前机器人的路径用淡蓝色，避免和灰色地图底图混在一起
  for (const robot of visibleRobots.value) {
    if (robot.id === selectedRobotId.value) continue
    if (!robot.path || robot.path.length < 2) continue
    ctx.globalAlpha = 0.75
    ctx.strokeStyle = c.pathOther
    ctx.lineWidth = 1.2
    tracePath(ctx, robot.path)
    ctx.stroke()
  }

  // 当前机器人的路径：青色 + 外发光，保证在地图密集区域也能看清
  const selected = selectedRobot.value
  if (selected?.path?.length >= 2) {
    ctx.strokeStyle = c.pathSelected
    ctx.globalAlpha = 0.18
    ctx.lineWidth = 8
    tracePath(ctx, selected.path)
    ctx.stroke()
    ctx.globalAlpha = 0.98
    ctx.lineWidth = 2.8
    tracePath(ctx, selected.path)
    ctx.stroke()
    drawPathArrows(ctx, selected.path, c.pathSelected)
  }
  ctx.restore()
}

let pathArrowBudget = 0
function drawPathArrows(ctx, points, color) {
  pathArrowBudget = 80
  ctx.fillStyle = color
  for (let i = 1; i < points.length && pathArrowBudget > 0; i += 1) {
    const p1 = toScreen(points[i - 1].x, points[i - 1].y)
    const p2 = toScreen(points[i].x, points[i].y)
    const dx = p2.x - p1.x
    const dy = p2.y - p1.y
    const len = Math.hypot(dx, dy)
    if (len < 55) continue
    const ux = dx / len
    const uy = dy / len
    const mx = (p1.x + p2.x) / 2
    const my = (p1.y + p2.y) / 2
    const size = 4
    ctx.beginPath()
    ctx.moveTo(mx + ux * size, my + uy * size)
    ctx.lineTo(mx - ux * size - uy * size * 0.65, my - uy * size + ux * size * 0.65)
    ctx.lineTo(mx - ux * size + uy * size * 0.65, my - uy * size - ux * size * 0.65)
    ctx.closePath()
    ctx.fill()
    pathArrowBudget -= 1
  }
}

function robotTriangle(p, heading, radius) {
  const rad = (heading * Math.PI) / 180
  const dx = Math.cos(rad)
  const dy = -Math.sin(rad)
  const px = -dy
  const py = dx
  return {
    tip: { x: p.x + dx * radius * 1.35, y: p.y + dy * radius * 1.35 },
    left: { x: p.x - dx * radius * 0.75 + px * radius * 0.7, y: p.y - dy * radius * 0.75 + py * radius * 0.7 },
    right: { x: p.x - dx * radius * 0.75 - px * radius * 0.7, y: p.y - dy * radius * 0.75 - py * radius * 0.7 },
  }
}

function drawRobotFallback(ctx, p, robot, radius, c) {
  const tri = robotTriangle(p, robot.h, radius)
  ctx.beginPath()
  ctx.arc(p.x, p.y, radius, 0, Math.PI * 2)
  ctx.fillStyle = robotColor(robot)
  ctx.fill()
  ctx.strokeStyle = c.bg
  ctx.lineWidth = 1.5
  ctx.stroke()
  ctx.beginPath()
  ctx.moveTo(tri.tip.x, tri.tip.y)
  ctx.lineTo(tri.left.x, tri.left.y)
  ctx.lineTo(tri.right.x, tri.right.y)
  ctx.closePath()
  ctx.fillStyle = c.bg
  ctx.fill()
}

function drawAlarmMarkers(ctx) {
  const alarms = mapActiveAlarms.value
  if (!alarms.length) return
  for (const alarm of alarms) {
    const x = Number(alarm.x_m || 0)
    const y = Number(alarm.y_m || 0)
    if (!x && !y) continue
    // 设备告警由车辆图标闪烁表示，坐标点告警（服务/其他模块）在此绘制
    if (Number(alarm.module) === 1 && alarmDeviceIds.value.has(alarmDeviceId(alarm))) continue
    const p = toScreen(x, y)
    if (p.x < -60 || p.x > size.w + 60 || p.y < -60 || p.y > size.h + 60) continue
    const serious = isSeriousAlarm(alarm)
    const color = serious ? '#ea1f1f' : '#f97316'
    const alpha = alarmFlashOn.value ? 1 : 0.4
    ctx.save()
    ctx.globalAlpha = alpha
    ctx.beginPath()
    ctx.arc(p.x, p.y, serious ? 13 : 10, 0, Math.PI * 2)
    ctx.strokeStyle = color
    ctx.lineWidth = serious ? 2.5 : 2
    ctx.stroke()
    ctx.beginPath()
    ctx.arc(p.x, p.y, 4, 0, Math.PI * 2)
    ctx.fillStyle = color
    ctx.fill()
    const label = alarmText(alarm)
    ctx.font = '11px ui-monospace, SFMono-Regular, Menlo, monospace'
    const textWidth = ctx.measureText(label).width
    const bx = p.x + 16
    const by = p.y - 8
    ctx.fillStyle = 'rgba(15, 23, 42, 0.78)'
    ctx.fillRect(bx, by, textWidth + 8, 16)
    ctx.fillStyle = '#fff'
    ctx.textAlign = 'left'
    ctx.textBaseline = 'middle'
    ctx.fillText(label, bx + 4, by + 8)
    ctx.restore()
  }
}

function drawRobots(ctx) {
  const c = palette.value
  const hoverId = hover.value?.type === 'robot' ? hover.value.robot.id : null
  const occupied = []
  const overlaps = (box) =>
    occupied.some(
      (item) =>
        box.x < item.x + item.w && box.x + box.w > item.x && box.y < item.y + item.h && box.y + box.h > item.y,
    )

  for (const robot of visibleRobots.value) {
    const p = toScreen(robot.x, robot.y)
    if (p.x < -80 || p.x > size.w + 80 || p.y < -80 || p.y > size.h + 80) continue
    const color = robotColor(robot)
    const selected = robot.id === selectedRobotId.value
    const isHover = hoverId === robot.id
    const img = loadRobotIcon(robotImageFile(robot))
    const drawSize = robotDrawSize(robot, img)
    const radius = Math.max(drawSize.w, drawSize.h) / 2
    const heading = (-robot.h * Math.PI) / 180
    ctx.save()
    ctx.globalAlpha = robot.online === false ? 0.62 : 1
    if (img) {
      // 图片默认车头朝右；地图 0° 为 +X，逆时针为正，canvas 旋转取负角度
      ctx.translate(p.x, p.y)
      ctx.rotate(heading)
      ctx.drawImage(img, -drawSize.w / 2, -drawSize.h / 2, drawSize.w, drawSize.h)
    } else {
      const fallbackRadius = selected || isHover ? 11 : 8
      drawRobotFallback(ctx, p, robot, fallbackRadius, c)
    }
    ctx.restore()

    const ringW = img ? drawSize.w / 2 + 4 : (selected || isHover ? 11 : 8) + 4
    const ringH = img ? drawSize.h / 2 + 4 : (selected || isHover ? 11 : 8) + 4
    const hasAlarm = Boolean(robot.abnormal) || alarmDeviceIds.value.has(String(robot.id))
    if (hasAlarm) {
      ctx.save()
      ctx.globalAlpha = robot.online === false ? 0.5 : (alarmFlashOn.value ? 1 : 0.3)
      ctx.beginPath()
      ctx.ellipse(p.x, p.y, ringW + 2, ringH + 2, heading, 0, Math.PI * 2)
      ctx.strokeStyle = '#ea1f1f'
      ctx.lineWidth = alarmFlashOn.value ? 3 : 1.5
      ctx.stroke()
      ctx.restore()
    }
    if (selected || isHover) {
      ctx.save()
      ctx.globalAlpha = robot.online === false ? 0.8 : 1
      ctx.beginPath()
      ctx.ellipse(p.x, p.y, ringW, ringH, heading, 0, Math.PI * 2)
      ctx.strokeStyle = selected ? c.pathSelected : color
      ctx.lineWidth = 2
      ctx.stroke()
      ctx.restore()
    }

    // 暂停 / 排除 / 充电：状态小图标叠加在车体图标中间
    const badgeFile = robotBadgeFile(robot)
    if (badgeFile) {
      const badge = loadRobotIcon(badgeFile)
      if (badge) {
        const badgeSize = Math.max(10, Math.min(17, Math.min(drawSize.w, drawSize.h) * 0.65))
        ctx.save()
        ctx.globalAlpha = robot.online === false ? 0.7 : 1
        ctx.drawImage(
          badge,
          p.x - badgeSize / 2,
          p.y - badgeSize / 2,
          badgeSize,
          badgeSize,
        )
        ctx.restore()
      }
    }

    // 选中的车在地图上直接标出载货信息，避免每次都要看侧栏
    const cargo = robotCargoInfo(robot)
    const text = selected && cargo.loaded ? `${robot.id} · ${cargo.text}` : robot.id
    ctx.font = '11px ui-monospace, SFMono-Regular, Menlo, monospace'
    ctx.textAlign = 'left'
    ctx.textBaseline = 'middle'
    const tw = ctx.measureText(text).width
    const w = tw + 8
    const h = 15
    const labelRadius = Math.max(radius, 8)
    const candidates = [
      { x: p.x + labelRadius + 3, y: p.y - labelRadius - 14 },
      { x: p.x + labelRadius + 3, y: p.y + labelRadius + 1 },
      { x: p.x - labelRadius - 3 - w, y: p.y - labelRadius - 14 },
      { x: p.x - labelRadius - 3 - w, y: p.y + labelRadius + 1 },
    ]
    const box = candidates.find((item) => !overlaps({ x: item.x, y: item.y, w, h }))
    if (box || selected || isHover) {
      const at = box || candidates[0]
      occupied.push({ x: at.x, y: at.y, w, h })
      ctx.fillStyle = c.robotBg
      ctx.fillRect(at.x, at.y, w, h)
      ctx.fillStyle = color
      ctx.fillText(text, at.x + 4, at.y + 8)
    }
  }
}

function drawTarget(ctx) {
  if (!target.value) return
  const c = palette.value
  const robot = selectedRobot.value
  const p = toScreen(target.value.x, target.value.y)
  if (robot) {
    const rp = toScreen(robot.x, robot.y)
    ctx.save()
    ctx.strokeStyle = c.target
    ctx.globalAlpha = 0.75
    ctx.setLineDash([6, 5])
    ctx.lineWidth = 1.4
    ctx.beginPath()
    ctx.moveTo(rp.x, rp.y)
    ctx.lineTo(p.x, p.y)
    ctx.stroke()
    ctx.restore()
  }
  ctx.strokeStyle = c.target
  ctx.fillStyle = c.target
  ctx.lineWidth = 1.6
  ctx.beginPath()
  ctx.moveTo(p.x - 10, p.y)
  ctx.lineTo(p.x + 10, p.y)
  ctx.moveTo(p.x, p.y - 10)
  ctx.lineTo(p.x, p.y + 10)
  ctx.stroke()
  ctx.beginPath()
  ctx.arc(p.x, p.y, 5, 0, Math.PI * 2)
  ctx.stroke()

  const text = target.value.code
  ctx.font = '10.5px ui-monospace, SFMono-Regular, Menlo, monospace'
  ctx.textAlign = 'left'
  ctx.textBaseline = 'bottom'
  const tw = ctx.measureText(text).width
  ctx.fillStyle = c.targetBg
  ctx.fillRect(p.x + 12, p.y - 20, tw + 7, 15)
  ctx.fillStyle = c.target
  ctx.fillText(text, p.x + 15, p.y - 7)
}

/* ─────────────────────────── 拾取 / 交互 ─────────────────────────── */

const drag = { mode: null, startX: 0, startY: 0, lastX: 0, lastY: 0, moved: false, touch: false }
const pointers = new Map()
let pinch = null

function canvasPos(event) {
  const canvas = canvasRef.value
  const rect = canvas.getBoundingClientRect()
  return { x: event.clientX - rect.left, y: event.clientY - rect.top }
}

function hitTest(sx, sy) {
  const t = topo.value
  if (!t) return null

  let bestRobot = null
  let bestDist = Infinity
  for (const robot of visibleRobots.value) {
    const p = toScreen(robot.x, robot.y)
    const d = Math.hypot(p.x - sx, p.y - sy)
    const radius = robotHitRadius(robot)
    if (d <= radius && d < bestDist) {
      bestDist = d
      bestRobot = robot
    }
  }
  if (bestRobot) return { type: 'robot', robot: bestRobot }

  const nodeTol = isMobileLayout.value ? 16 : 8
  let bestNode = null
  let bestNodeDist = Infinity
  for (const node of t.nodes) {
    const p = toScreen(node.x, node.y)
    if (Math.abs(p.x - sx) > nodeTol || Math.abs(p.y - sy) > nodeTol) continue
    const d = Math.hypot(p.x - sx, p.y - sy)
    if (d <= nodeTol && d < bestNodeDist) {
      bestNodeDist = d
      bestNode = node
    }
  }
  if (bestNode) return { type: 'node', node: bestNode }

  const world = toWorld(sx, sy)
  const worldTol = (isMobileLayout.value ? 12 : 6) / view.scale
  let bestLink = null
  let bestWorld = Infinity
  for (const link of t.links) {
    for (const poly of link.polylines) {
      const d = distanceToPolyline(world.x, world.y, poly.points)
      if (d < bestWorld) {
        bestWorld = d
        bestLink = link
      }
    }
  }
  if (bestLink && bestWorld <= worldTol) return { type: 'link', link: bestLink }
  return null
}

/**
 * 移动目标拾取：只允许落在点位上。
 * RCS 4.x 的 MOVE_AMR 目标必须是点位，不能下发到线路中间。
 */
function hitTopologyNode(sx, sy) {
  const t = topo.value
  if (!t) return null

  const nodeTol = isMobileLayout.value ? 18 : 16
  let bestNode = null
  let bestNodeDist = nodeTol
  for (const node of t.nodes) {
    const p = toScreen(node.x, node.y)
    const d = Math.hypot(p.x - sx, p.y - sy)
    if (d < bestNodeDist) {
      bestNodeDist = d
      bestNode = node
    }
  }
  return bestNode
}

function groundCodeOf(x, y) {
  return makeGroundCode(x, y, mapCode.value, { pad: RCS4_GROUND_PAD })
}

let moveTaskRequestId = 0
async function loadMoveTask(robotId) {
  const requestId = ++moveTaskRequestId
  if (!robotId) {
    moveTask.value = null
    return
  }
  try {
    const resp = await fetch(
      `/api/rcs_web/move_task?amr_code=${encodeURIComponent(robotId)}`,
    )
    const data = await resp.json()
    if (requestId !== moveTaskRequestId || selectedRobotId.value !== robotId) return
    moveTask.value = data?.success && data?.data?.taskUid ? data.data : null
  } catch {
    if (requestId === moveTaskRequestId) moveTask.value = null
  }
}

function selectRobotById(id, force = false) {
  if (!force && selectedRobotId.value === id) return
  selectedRobotId.value = id
  target.value = null
  loadMoveTask(id)
  const robot = robots.value.find((item) => item.id === id)
  if (robot && size.w) {
    // 机器人不在当前视口内时，选中后自动把它带到视野中心
    const p = toScreen(robot.x, robot.y)
    if (p.x < 24 || p.x > size.w - 24 || p.y < 24 || p.y > size.h - 24) {
      centerOn(robot.x, robot.y, Math.max(view.scale, 6))
    }
    // 移动端选中后顶部操作条会出现，地图高度随之变小；等布局稳定后再检查一次
    nextTick(() => {
      syncSize()
      const next = toScreen(robot.x, robot.y)
      if (next.x < 24 || next.x > size.w - 24 || next.y < 24 || next.y > size.h - 24) {
        centerOn(robot.x, robot.y, Math.max(view.scale, 8))
      }
    })
  }
  scheduleDraw()
}

function onRobotSelect(id) {
  if (id) selectRobotById(id, true)
  else selectRobotById('')
}

const robotOptions = computed(() =>
  visibleRobots.value.map((robot) => ({
    label: `${robot.id} · ${robotStatusText(robot)}`,
    value: robot.id,
  })),
)

function clearTarget() {
  target.value = null
  scheduleDraw()
}

function setTargetAt(sx, sy) {
  if (!selectedRobot.value) {
    message.info('请先选择机器人')
    return
  }
  const node = hitTopologyNode(sx, sy)
  if (!node) {
    message.warning('请点击地图上的点位，移动任务不能下发到线路上')
    return
  }
  const meta = elementMeta(node)
  target.value = {
    x: node.x,
    y: node.y,
    node,
    label: `${meta.label} ${node.pointCode || node.id}`,
    code: makeGroundCode(node.x, node.y, mapCode.value, { pad: RCS4_GROUND_PAD }),
  }
  scheduleDraw()
}

function handleMapClick(sx, sy) {
  const hit = hitTest(sx, sy)
  // 还没有选择机器人时，点击机器人 = 选中；选中之后，地图点击一律用来设目标点，
  // 避免机器人扎堆时点不到目标（要切换机器人请用右侧列表）。
  if (!selectedRobot.value) {
    if (hit?.type === 'robot') {
      selectRobotById(hit.robot.id)
    } else {
      message.info('请先选择机器人')
    }
    return
  }
  setTargetAt(sx, sy)
}

function onPointerDown(event) {
  const canvas = canvasRef.value
  if (!canvas || !topo.value) return
  const p = canvasPos(event)
  pointers.set(event.pointerId, { x: p.x, y: p.y })
  if (pointers.size >= 2) {
    if (!pinch) {
      const [a, b] = [...pointers.values()]
      const center = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
      pinch = {
        dist: Math.hypot(a.x - b.x, a.y - b.y),
        // 锚点只在手势开始时算一次；之后每个 pointermove 用当前视图重算会漂移
        world: toWorld(center.x, center.y),
        scale: view.scale,
      }
    }
    drag.mode = 'pinch'
    return
  }
  try {
    canvas.setPointerCapture?.(event.pointerId)
  } catch {
    /* 合成事件忽略 */
  }
  drag.mode = 'pan'
  drag.moved = false
  drag.touch = event.pointerType === 'touch'
  drag.startX = p.x
  drag.startY = p.y
  drag.lastX = p.x
  drag.lastY = p.y
  canvas.style.cursor = 'grabbing'
}

function onPointerMove(event) {
  const canvas = canvasRef.value
  if (!canvas || !topo.value) return
  const p = canvasPos(event)
  if (pointers.has(event.pointerId)) pointers.set(event.pointerId, { x: p.x, y: p.y })

  if (drag.mode === 'pinch' && pinch && pointers.size >= 2) {
    const [a, b] = [...pointers.values()]
    const dist = Math.hypot(a.x - b.x, a.y - b.y)
    const center = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
    if (pinch.dist > 0) {
      // 手势开始时的地图锚点始终跟随当前双指中点，避免交替指针事件造成漂移
      view.scale = clampScale((pinch.scale * dist) / pinch.dist)
      view.cx = pinch.world.x - (center.x - size.w / 2) / view.scale
      view.cy = pinch.world.y + (center.y - size.h / 2) / view.scale
      scheduleDraw()
    }
    return
  }

  cursorWorld.value = toWorld(p.x, p.y)

  if (drag.mode === 'pan') {
    const dx = p.x - drag.lastX
    const dy = p.y - drag.lastY
    // 手指按下后难免轻微滑动，阈值放宽到 12px，减少“想点选却被当成拖动”
    const threshold = drag.touch ? 12 : 3
    if (Math.abs(p.x - drag.startX) + Math.abs(p.y - drag.startY) > threshold) drag.moved = true
    drag.lastX = p.x
    drag.lastY = p.y
    view.cx -= dx / view.scale
    view.cy += dy / view.scale
    hover.value = null
    scheduleDraw()
    return
  }

  hover.value = hitTest(p.x, p.y)
  canvas.style.cursor = hover.value?.type === 'robot'
    ? 'pointer'
    : selectedRobot.value
      ? 'crosshair'
      : 'default'
  scheduleDraw()
}

function onPointerUp(event) {
  const canvas = canvasRef.value
  pointers.delete(event.pointerId)
  const mode = drag.mode
  drag.mode = null
  if (pointers.size < 2) pinch = null

  // 双指缩放后若还剩一根手指，直接接管为平移，不必全部松手再重新触摸
  if (mode === 'pinch' && pointers.size === 1) {
    const [p] = [...pointers.values()]
    drag.mode = 'pan'
    drag.moved = true
    drag.touch = true
    drag.startX = drag.lastX = p.x
    drag.startY = drag.lastY = p.y
    return
  }

  if (canvas) {
    canvas.style.cursor = hover.value?.type === 'robot'
      ? 'pointer'
      : selectedRobot.value
        ? 'crosshair'
        : 'default'
  }
  if (!topo.value) return
  if (mode === 'pan' && !drag.moved && event.button === 0) {
    const p = canvasPos(event)
    handleMapClick(p.x, p.y)
  }
}

function onPointerLeave() {
  hover.value = null
  cursorWorld.value = null
  scheduleDraw()
}

function onWheel(event) {
  event.preventDefault()
  const p = canvasPos(event)
  const factor = Math.exp(-event.deltaY * (event.deltaMode === 1 ? 0.05 : 0.0015))
  zoomBy(factor, p)
}

function onCanvasDblClick(event) {
  const p = canvasPos(event)
  if (hitTest(p.x, p.y)?.type === 'robot') return
  zoomBy(1.6, p)
}

function onKeyDown(event) {
  const el = event.target
  if (el instanceof HTMLElement) {
    if (['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) || el.isContentEditable) return
  }
  const key = event.key.toLowerCase()
  if (key === 'escape') {
    if (target.value) {
      clearTarget()
      return
    }
    selectedRobotId.value = null
    scheduleDraw()
  } else if (key === 'f') {
    fitView()
  } else if (key === '+' || key === '=') {
    event.preventDefault()
    zoomBy(1.25)
  } else if (key === '-' || key === '_') {
    event.preventDefault()
    zoomBy(1 / 1.25)
  } else if (key.startsWith('arrow')) {
    event.preventDefault()
    panByKey(key, event.ctrlKey || event.shiftKey ? 240 : 60)
  } else if (key === 'home') {
    event.preventDefault()
    fitView()
  }
}

/* ─────────────────────────── 机器人数据 ─────────────────────────── */

function connectRobotWs() {
  if (!pageAlive) return
  if (robotWs && (robotWs.readyState === 0 || robotWs.readyState === 1)) return
  try {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    robotWs = new WebSocket(`${proto}//${window.location.host}/ws/robot-status`)
    robotWs.onopen = () => {
      wsConnected.value = true
      stopHeartbeat()
      heartbeatTimer = setInterval(() => {
        if (robotWs?.readyState === 1) robotWs.send('heartbeat')
      }, 15000)
      loadActiveAlarms()
    }
    robotWs.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data)
        if (!payload || payload.type === 'heartbeat') return
        applyAlarmPayload(payload)
        // 高频位置/速度差异消息：只合并坐标，不重建整个列表
        if (payload.type === 'ROBOT_POSE') {
          applyPoseUpdate(payload.data)
          return
        }
        // 即使暂时没有机器人数据，也要更新封锁区
        if (
          payload.blockCellsByMap &&
          typeof payload.blockCellsByMap === 'object' &&
          Object.keys(payload.blockCellsByMap).length
        ) {
          applyBlockCells(payload.blockCellsByMap)
        } else if (Object.prototype.hasOwnProperty.call(payload, 'blockCells')) {
          applyBlockCells(payload.blockCells)
        }
        if (payload.chargersByMap && typeof payload.chargersByMap === 'object') {
          chargersByMap.value = payload.chargersByMap
        }
        if (payload.throughputByMap && typeof payload.throughputByMap === 'object') {
          throughputByMap.value = payload.throughputByMap
        }
        if (payload.validRobotNumByMap && typeof payload.validRobotNumByMap === 'object') {
          validRobotNumByMap.value = payload.validRobotNumByMap
        }
        if (payload.roadLockCellsByMap && typeof payload.roadLockCellsByMap === 'object') {
          roadLockCellsByMap.value = payload.roadLockCellsByMap
          scheduleDraw()
        }
        const raw = payload.data
        if (!raw || typeof raw !== 'object') return
        const list = []
        if (Array.isArray(raw)) {
          raw.forEach((item, index) => {
            const robot = normalizeRobot(item?.RobotId ?? index, item)
            if (robot) list.push(robot)
          })
        } else {
          for (const [key, item] of Object.entries(raw)) {
            const robot = normalizeRobot(key, item)
            if (robot) list.push(robot)
          }
        }
        list.sort((a, b) => String(a.id).localeCompare(String(b.id), 'zh-CN', { numeric: true }))
        applyFullRobots(list)
      } catch (error) {
        console.error('解析机器人状态失败', error)
      }
    }
    robotWs.onerror = () => {
      wsConnected.value = false
    }
    robotWs.onclose = () => {
      wsConnected.value = false
      stopHeartbeat()
      robotWs = null
      if (pageAlive && !reconnectTimer) {
        reconnectTimer = setTimeout(() => {
          reconnectTimer = 0
          connectRobotWs()
        }, 3000)
      }
    }
  } catch (error) {
    console.error('创建机器人 WebSocket 失败', error)
    wsConnected.value = false
  }
}

function stopHeartbeat() {
  if (heartbeatTimer) {
    clearInterval(heartbeatTimer)
    heartbeatTimer = 0
  }
}

function disconnectRobotWs() {
  pageAlive = false
  stopHeartbeat()
  if (reconnectTimer) {
    clearTimeout(reconnectTimer)
    reconnectTimer = 0
  }
  if (robotWs) {
    try {
      robotWs.close()
    } catch {
      /* ignore */
    }
    robotWs = null
  }
}

/* ─────────────────────────── 移动下发 ─────────────────────────── */
// RCS 4.x：POST /api/rcs_web/move_robot -> clientService/amrControlBS（MOVE_AMR）
async function sendMove() {
  const robot = selectedRobot.value
  const t = target.value
  if (!robot || !t) return
  if (!robot.online) {
    message.warning('机器人离线，无法下发移动')
    return
  }
  if (selectedPaused.value) {
    message.warning('机器人已暂停，请先点击「继续」再下发移动')
    return
  }
  moveLoading.value = true
  try {
    const resp = await fetch('/api/rcs_web/move_robot', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        amr_code: robot.id,
        map_code: robot.mapCode || mapCode.value,
        x: t.x,
        y: t.y,
        amr_category: robot.amrCategory || 'LMR',
      }),
    })
    if (!resp.ok) {
      message.error(
        resp.status === 404
          ? '移动接口未启用（后端未更新），请重启后端服务'
          : `移动任务下发失败：HTTP ${resp.status}`,
      )
      return
    }
    const data = await resp.json()
    if (data.success) {
      if (data.taskUid) {
        moveTask.value = {
          amrCode: robot.id,
          taskUid: data.taskUid,
          mapCode: data.mapCode || robot.mapCode || mapCode.value,
          xMm: data.x_mm,
          yMm: data.y_mm,
          sentAtText: new Date().toLocaleString('zh-CN', { hour12: false }),
        }
      } else {
        loadMoveTask(robot.id)
      }
      message.success(data.message || '移动任务已下发')
    } else {
      message.error(data.message || '移动任务下发失败')
    }
  } catch (e) {
    message.error(`移动任务下发失败：${e.message}`)
  } finally {
    moveLoading.value = false
  }
}

function confirmCancelMove() {
  const robot = selectedRobot.value
  const task = currentTask.value
  if (!robot || cancelTaskLoading.value) return
  if (!task?.taskUid) {
    message.info('当前没有可取消的任务')
    return
  }
  if (!task.cancellable) {
    message.warning('该任务是平台任务，不能在监控客户端取消，请在平台任务列表中处理')
    return
  }
  dialog.warning({
    title: '取消当前任务',
    content: `确认取消机器人 ${robot.id} 的当前 RCS 任务？任务号 ${task.taskUid}${
      task.action ? `（${task.action}）` : ''
    }，取消后机器人会停止当前动作。`,
    positiveText: '确认取消',
    negativeText: '返回',
    onPositiveClick: () => cancelMoveTask(),
  })
}

async function cancelMoveTask() {
  const robot = selectedRobot.value
  const task = currentTask.value
  if (!robot || !task?.taskUid || cancelTaskLoading.value) return
  cancelTaskLoading.value = true
  try {
    const resp = await fetch('/api/rcs_web/cancel_robot_task', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        amr_code: robot.id,
        task_uid: task.taskUid,
        map_code: task.mapCode || robot.mapCode || mapCode.value,
      }),
    })
    const data = await resp.json()
    if (data?.success || data?.taskGone) {
      // 任务已结束时后端会返回 taskGone：同样移除当前任务卡片
      moveTask.value = null
      if (robot.taskUuid === task.taskUid) robot.taskUuid = ''
      const info = robot.taskinfo
      if (
        info &&
        String(info.TaskId ?? info.TaskUuid ?? '') === task.taskUid
      ) {
        robot.taskinfo = null
      }
      if (data.taskGone) message.info(data.message || '任务已不存在，已移除当前任务')
      else message.success(data.message || '当前任务已取消')
    } else {
      message.error(data?.message || '取消任务失败')
    }
  } catch (e) {
    message.error(`取消任务失败：${e.message}`)
  } finally {
    cancelTaskLoading.value = false
  }
}

/* ─────────────────────────── 地图加载 ─────────────────────────── */

function applyMap(input, label) {
  const parsed = parseTopologyJson(input, label)
  topo.value = parsed
  mapLabel.value = label
  selectedRobotId.value = null
  target.value = null
  hover.value = null
  autoFitRobotsDone = false
  nextTick(() => {
    syncSize()
    fitView()
    maybeAutoFitRobots()
  })
  return parsed
}

let mapLoadSeq = 0

async function fetchMapData(id) {
  const resp = await fetch(`/api/json_topology/raw?map_id=${encodeURIComponent(id)}`)
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
  return resp.json()
}

/** 轻量版本查询：只拿 mapInfo.version，不下载整份地图。 */
async function fetchMapVersion(id) {
  const resp = await fetch(`/api/json_topology/version?map_id=${encodeURIComponent(id)}`)
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
  const data = await resp.json()
  if (data?.success === false) throw new Error(data?.error || '版本查询失败')
  return String(data?.version ?? '').trim()
}

/** 记住上次打开的地图代码（如 AA / BB），刷新或重新进入时优先加载。 */
const MAP_PREF_KEY = 'monitor_map_code'

function savedMapCode() {
  try {
    return String(localStorage.getItem(MAP_PREF_KEY) || '').trim().toUpperCase()
  } catch {
    return ''
  }
}

function rememberMapCode(id) {
  const code = mapCacheKey(id)
  if (!code) return
  try {
    localStorage.setItem(MAP_PREF_KEY, code)
  } catch {
    /* 隐私模式下写入失败时忽略 */
  }
}

/** 缓存键只用地图代码（如 AA / BB）。 */
function mapCacheKey(id) {
  const file = mapFiles.value.find((item) => item.id === id)
  const code = String(file?.mapCode || '').trim()
  if (code) return code.toUpperCase()
  const text = String(id || '')
  if (text.startsWith('rcs4:')) return text.slice(5).trim().toUpperCase() || text
  return text
}

async function loadServerMap(id, options) {
  if (!id) return null
  const silent = Boolean(options?.silent)
  const fresh = Boolean(options?.fresh)
  const seq = ++mapLoadSeq
  const file = mapFiles.value.find((item) => item.id === id)
  const label = file?.mapCode || file?.name || id
  const cacheKey = mapCacheKey(id)

  // 先尝试客户端缓存：命中后立即渲染，版本有变化时再后台替换
  let cached = null
  if (!fresh) {
    cached = await readCachedMap(cacheKey).catch(() => null)
    if (seq !== mapLoadSeq) return null
  }
  if (cached?.data) {
    try {
      const parsed = applyMap(cached.data, label)
      currentMapId.value = id
      rememberMapCode(id)
      loading.value = false
      if (!silent) message.success(`已加载 ${parsed.meta.mapCode || parsed.meta.name}（客户端缓存）`)
      checkMapVersion(id, cacheKey, label, seq, cached.version || mapVersion(cached.data))
      return parsed
    } catch {
      removeCachedMap(cacheKey).catch(() => {})
    }
  }

  loading.value = true
  try {
    const data = await fetchMapData(id)
    if (seq !== mapLoadSeq) return null
    const parsed = applyMap(data, label)
    currentMapId.value = id
    rememberMapCode(id)
    saveCachedMap(cacheKey, data).catch(() => {})
    if (!silent) message.success(`已加载 ${parsed.meta.mapCode || parsed.meta.name}`)
    return parsed
  } catch (error) {
    message.error(`加载地图失败：${error.message}`)
    return null
  } finally {
    if (seq === mapLoadSeq) loading.value = false
  }
}

/** 缓存命中后的后台检查：只对比版本号，版本不同才下载地图并重绘。 */
async function checkMapVersion(id, cacheKey, label, seq, cachedVersion) {
  try {
    const version = await fetchMapVersion(id)
    if (seq !== mapLoadSeq || currentMapId.value !== id) return
    if (version && version === cachedVersion) return
    const data = await fetchMapData(id)
    if (seq !== mapLoadSeq || currentMapId.value !== id) return
    const parsed = applyMap(data, label)
    saveCachedMap(cacheKey, data).catch(() => {})
    const versionText = parsed.meta.version ? `（版本 ${parsed.meta.version}）` : ''
    message.success(`地图 ${parsed.meta.mapCode || parsed.meta.name} 已更新${versionText}`)
  } catch {
    /* 版本查询失败时继续使用客户端缓存 */
  }
}

async function loadElementNames() {
  try {
    const resp = await fetch('/api/json_topology/map_elements')
    if (!resp.ok) return
    const data = await resp.json()
    if (data?.success && data.elements && typeof data.elements === 'object') {
      elementNames.value = data.elements
      scheduleDraw()
    }
  } catch {
    /* 元素名称只是展示优化，失败时保留内置映射 */
  }
}

async function loadAmrTypes() {
  try {
    const resp = await fetch('/api/json_topology/amr_types')
    if (!resp.ok) return
    const data = await resp.json()
    if (data?.types && typeof data.types === 'object') {
      amrTypes.value = data.types
      scheduleDraw()
    }
  } catch {
    /* 接口不可用时按类别兜底计算车长 */
  }
}

async function refreshMapFiles() {
  try {
    const resp = await fetch('/api/json_topology/list')
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    const data = await resp.json()
    mapFiles.value = data.files ?? []
    mapSource.value = String(data.source ?? '')
    mapSourceError.value = String(data.error ?? '')
    serverOk.value = true
    return mapFiles.value
  } catch {
    serverOk.value = false
    mapSource.value = ''
    mapSourceError.value = ''
    mapFiles.value = []
    return []
  }
}

/** 从 RCS 重新导出当前地图，并顺带刷新车号→车型缓存。 */
async function refetchCurrentMap() {
  if (refreshingMap.value) return
  const code = String(mapCode.value || '').trim()
  if (!code) {
    message.warning('当前没有加载地图，无法重新获取')
    return
  }
  refreshingMap.value = true
  try {
    const resp = await fetch(`/api/json_topology/refresh?map_code=${encodeURIComponent(code)}`, {
      method: 'POST',
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok || data?.success === false) {
      throw new Error(data?.detail || data?.error || `HTTP ${resp.status}`)
    }
    const files = await refreshMapFiles()
    await loadElementNames()
    await loadAmrTypes()
    const target = files.find(
      (item) => String(item.mapCode || '').toUpperCase() === code.toUpperCase(),
    )
    const loaded = await loadServerMap(target?.id || `rcs4:${code}`, { silent: true, fresh: true })
    if (!loaded) throw new Error('地图已刷新，但重新加载失败，请重试')
    if (data.robotError) {
      message.warning(`地图 ${code} 已更新，车型缓存刷新失败：${data.robotError}`)
    } else {
      message.success(`已重新获取地图 ${code}，车型缓存 ${data.robots ?? 0} 台`)
    }
  } catch (error) {
    message.error(`重新获取地图失败：${error.message}`)
  } finally {
    refreshingMap.value = false
  }
}

/** 清除浏览器 IndexedDB 中的拓扑地图缓存。 */
function clearMapCache() {
  if (clearingCache.value) return
  dialog.warning({
    title: '清除本地缓存',
    content: '将删除本客户端保存的所有拓扑地图，下次打开或切换地图时重新从服务器下载。当前已显示的地图不受影响。',
    positiveText: '清除',
    negativeText: '取消',
    onPositiveClick: async () => {
      clearingCache.value = true
      try {
        await clearCachedMaps()
        message.success('已清除客户端地图缓存')
      } catch {
        message.error('清除缓存失败')
      } finally {
        clearingCache.value = false
      }
    },
  })
}

async function loadConfiguredMapHint() {
  try {
    const resp = await fetch('/api/rcms/get_config?keys=rcms.map_code,rcms.host')
    const data = await resp.json()
    return {
      mapCode: String(data?.data?.['rcms.map_code'] ?? '').trim(),
      host: String(data?.data?.['rcms.host'] ?? '').trim(),
    }
  } catch {
    return { mapCode: '', host: '' }
  }
}

function hostOnly(value) {
  if (!value) return ''
  try {
    return new URL(value).hostname
  } catch {
    return String(value).replace(/^https?:\/\//i, '').split(':')[0]
  }
}

async function initMaps() {
  const files = await refreshMapFiles()
  if (!files.length) {
    message.warning('未获取到 RCS 4.x 地图（接口不可用时会回退本地缓存）')
    return
  }
  const hint = await loadConfiguredMapHint()
  const configuredCode = hint.mapCode.toUpperCase()
  const configuredHost = hostOnly(hint.host)
  const sameHost = configuredHost
    ? files.filter((file) => !file.host || file.host.toLowerCase() === configuredHost.toLowerCase())
    : files
  const candidates = sameHost.length ? sameHost : files
  // 上次打开的地图优先，其次才是配置里的默认地图
  const rememberedCode = savedMapCode()
  const findCode = (list) => list.find(
    (file) => String(file.mapCode || '').trim().toUpperCase() === rememberedCode,
  )
  const remembered = rememberedCode ? findCode(candidates) || findCode(files) : null
  const preferred =
    remembered ||
    (configuredCode &&
      candidates.find((file) => String(file.mapCode).trim().toUpperCase() === configuredCode)) ||
    candidates[0] ||
    files[0]
  await loadServerMap(preferred.id)
}

/* ─────────────────────────── 尺寸 / 生命周期 ─────────────────────────── */

let observer = null
function syncSize() {
  const el = wrapRef.value
  const canvas = canvasRef.value
  if (!el || !canvas) return
  const dpr = window.devicePixelRatio || 1
  // 用容器内容区尺寸：窄屏不能再强制 360px，否则画布会超出容器被右侧裁掉
  const w = Math.max(1, Math.round(el.clientWidth))
  const h = Math.max(1, Math.round(el.clientHeight))
  const bw = Math.round(w * dpr)
  const bh = Math.round(h * dpr)
  const changed = w !== size.w || h !== size.h || dpr !== size.dpr
  const resized = canvas.width !== bw || canvas.height !== bh
  size.w = w
  size.h = h
  size.dpr = dpr
  // 重复赋值 canvas.width/height 会清空画布，值没变时不要写
  if (canvas.width !== bw) canvas.width = bw
  if (canvas.height !== bh) canvas.height = bh
  canvas.style.width = `${w}px`
  canvas.style.height = `${h}px`
  if (changed || resized) scheduleDraw()
}

const hoverText = computed(() => {
  const h = hover.value
  if (!h) return ''
  if (h.type === 'node') {
    const node = h.node
    const meta = elementMeta(node)
    return `${meta.label} ${node.pointCode || node.id} · X ${formatMeters(node.x)} / Y ${formatMeters(node.y)} m · 地码 ${groundCodeOf(node.x, node.y)}`
  }
  if (h.type === 'link') {
    const link = h.link
    return `线 ${link.a} → ${link.b} · ${formatMeters(link.distance)} m`
  }
  if (h.type === 'robot') {
    const robot = h.robot
    return `机器人 ${robot.id} · ${robotStatusText(robot)} · 载货 ${cargoTextOf(robot)} · X ${formatMeters(robot.x)} / Y ${formatMeters(robot.y)} m · 电池 ${robot.battery ?? '-'}%`
  }
  return ''
})

const targetTitle = computed(() => {
  if (!target.value) return ''
  if (target.value.node) {
    const meta = elementMeta(target.value.node)
    return `${meta.label} ${target.value.node.pointCode || target.value.node.id}`
  }
  return '目标点'
})

watch(opt, scheduleDraw)
watch(robots, scheduleDraw)
watch(hover, scheduleDraw)
watch(selectedRobotId, scheduleDraw)
watch(target, scheduleDraw)
watch(cursorWorld, scheduleDraw)
watch([alarmFlashOn, mapActiveAlarms], scheduleDraw)

watch(robots, (list) => {
  if (selectedRobotId.value && !list.some((robot) => robot.id === selectedRobotId.value)) {
    selectedRobotId.value = null
    target.value = null
    moveTaskRequestId += 1
    moveTask.value = null
  }
})

onMounted(async () => {
  syncSize()
  observer = new ResizeObserver(() => syncSize())
  if (wrapRef.value) observer.observe(wrapRef.value)
  window.addEventListener('keydown', onKeyDown)
  mobileQuery?.addEventListener?.('change', syncMobileLayout)
  preloadElementIcons()
  preloadRobotIcons()
  connectRobotWs()
  loadElementNames()
  loadAmrTypes()
  loadActiveAlarms()
  startAlarmFlashTimer()
  await initMaps()
})

onBeforeUnmount(() => {
  if (rafId) cancelAnimationFrame(rafId)
  if (alarmFlashTimer) {
    clearInterval(alarmFlashTimer)
    alarmFlashTimer = 0
  }
  observer?.disconnect()
  window.removeEventListener('keydown', onKeyDown)
  mobileQuery?.removeEventListener?.('change', syncMobileLayout)
  disconnectRobotWs()
})
</script>

<template>
  <div ref="pageRef" class="monitor-page">
    <NCard :bordered="false" size="small">
      <template #header>
        <div class="header-row">
          <!-- <span class="title">地图监控</span> -->
          <NTag v-if="meta" size="small" :bordered="false" type="info" class="map-meta-tag">
             {{ meta.mapCode || '-' }} · Ver  {{ meta.version || '-' }}
          </NTag>
          <NTag v-if="mapSource === 'cache'" size="small" :bordered="false" type="warning">
            离线缓存地图
          </NTag>
          <NTag size="small" :bordered="false" :type="wsConnected ? 'success' : 'error'">
            {{ wsConnected ? '已连接' : '未连接' }}
          </NTag>
          <NTag size="small" :bordered="false">
            R {{ visibleRobots.length }}<template v-if="robots.length !== visibleRobots.length"> / {{ robots.length }}</template>
          </NTag>
          <NTag v-if="visibleBlockCells.length" size="small" :bordered="false" type="error">
            封锁区 {{ visibleBlockCells.length }}
          </NTag>
          <NTag v-if="currentValidRobotNum !== null" size="small" :bordered="false" class="header-optional">
            有效车 {{ currentValidRobotNum }}
          </NTag>
          <NTag v-if="currentThroughput !== null" size="small" :bordered="false" type="info" class="header-optional">
            流量 {{ currentThroughput }}
          </NTag>
          <NTag
            v-if="mapActiveAlarms.length"
            size="small"
            :bordered="false"
            type="error"
            style="cursor: pointer"
            @click="showAlarmCenter = true"
          >
            告警 {{ mapActiveAlarms.length }}
          </NTag>
        </div>
      </template>

      <div class="monitor-toolbar">
        <div class="tool-group map-group">
          <span class="tool-label">地图</span>
          <NSelect
            v-model:value="currentMapId"
            class="map-select"
            size="small"
            placeholder="选择地图"
            :options="mapFiles.map((f) => ({ label: f.mapCode || f.name, value: f.id }))"
            @update:value="loadServerMap"
          />
        </div>
        <div class="tool-group view-group">
          <NButton size="small" @click="fitView">适应视图</NButton>
          <NButton class="mobile-inline" size="small" @click="fitRobots">定位机器人</NButton>
          <NButton size="small" @click="settingsShow = true">设置</NButton>
        </div>
        <div class="tool-group robot-group mobile-only">
          <span class="tool-label">机器人</span>
          <NSelect
            class="robot-select"
            size="small"
            clearable
            placeholder="选择机器人"
            :value="selectedRobotId"
            :options="robotOptions"
            @update:value="onRobotSelect"
          />
        </div>
      </div>

      <NAlert v-if="!serverOk" type="warning" :bordered="false" style="margin-bottom: 10px">
        地图接口不可用（/api/json_topology/list），请检查 RCS 4.x 登录配置或本地缓存。
      </NAlert>
      <NAlert
        v-else-if="mapSource === 'cache'"
        type="info"
        :bordered="false"
        style="margin-bottom: 10px"
      >
        当前无法连接 RCS，已显示本地缓存的地图（{{ mapFiles.length }} 张）。
        实时机器人、路径和移动操作需要 RCS 恢复后才有数据；地图属性仍可查看。
      </NAlert>

      <!-- 移动端：选中机器人后，操作放在地图上方，避免滚到页面底部 -->
      <div v-if="selectedRobot" class="mobile-move-bar">
        <div class="mmb-row mmb-info-row">
          <span class="mmb-robot">
            {{ selectedRobot.id }}
            <NTag
              size="tiny"
              :bordered="false"
              :type="selectedRobot.online ? 'success' : 'error'"
              style="margin-left: 4px"
            >
              {{ selectedRobot.online ? robotStatusText(selectedRobot) : '离线' }}
            </NTag>
            <span
              class="mmb-cargo"
              :class="{ loaded: robotCargoInfo(selectedRobot).loaded && selectedRobot.online }"
            >{{ cargoTextOf(selectedRobot) }}</span>
            <span class="mmb-battery">{{ selectedRobot.battery ?? '-' }}%</span>
          </span>
          <span v-if="target" class="mmb-target">
            <span class="mmb-target-title">{{ targetTitle }}</span>
            <b class="mmb-target-code mono">{{ target.code }}</b>
          </span>
          <span v-else class="mmb-hint">点击地图点位选择目标（不能选线路）</span>
          <button
            type="button"
            class="mmb-close"
            aria-label="取消选择机器人"
            @click="selectRobotById('')"
          >
            ×
          </button>
        </div>
        <div class="mmb-row mmb-actions">
          <NButton
            size="tiny"
            class="mmb-action"
            :type="selectedPaused ? 'primary' : 'warning'"
            secondary
            :disabled="!selectedRobot.online || actionBusy"
            :loading="controlLoading === (selectedPaused ? 'resume' : 'pause')"
            @click="confirmPause(!selectedPaused)"
          >
            {{ selectedPaused ? '继续' : '暂停' }}
          </NButton>
          <NButton
            v-if="hasCancellableTask"
            size="tiny"
            class="mmb-action mmb-cancel-task"
            type="error"
            secondary
            :disabled="actionBusy"
            :loading="cancelTaskLoading"
            @click="confirmCancelMove"
          >
            取消任务
          </NButton>
          <NButton
            v-if="selectedIsLmr"
            size="tiny"
            class="mmb-action"
            type="warning"
            secondary
            :disabled="!selectedRobot.online || actionBusy"
            :loading="controlLoading === 'lift'"
            @click="confirmLift('lift')"
          >
            举起
          </NButton>
          <NButton
            v-if="selectedIsLmr"
            size="tiny"
            class="mmb-action"
            type="warning"
            secondary
            :disabled="!selectedRobot.online || actionBusy"
            :loading="controlLoading === 'lower'"
            @click="confirmLift('lower')"
          >
            放下
          </NButton>
          <NButton
            size="tiny"
            class="mmb-action"
            type="info"
            secondary
            @click="openRobotModal()"
          >
            信息
          </NButton>
          <NButton
            v-if="target"
            type="primary"
            size="tiny"
            class="mmb-action mmb-move"
            :loading="moveLoading"
            :disabled="!selectedRobot.online || selectedPaused || actionBusy"
            @click="confirmMove"
          >
            下发移动
          </NButton>
          <NButton
            v-if="target"
            size="tiny"
            class="mmb-action"
            :disabled="actionBusy"
            @click="clearTarget"
          >
            取消
          </NButton>
        </div>
      </div>

      <div class="body">
        <div class="canvas-area">
          <div ref="wrapRef" class="canvas-wrap">
            <canvas
              ref="canvasRef"
              class="monitor-canvas"
              @pointerdown="onPointerDown"
              @pointermove="onPointerMove"
              @pointerup="onPointerUp"
              @pointercancel="onPointerUp"
              @pointerleave="onPointerLeave"
              @dblclick="onCanvasDblClick"
              @wheel="onWheel"
              @contextmenu.prevent
            />
            <NSpin v-if="loading" :show="true" class="canvas-spin" />
            <div v-if="!topo && !loading" class="canvas-empty">
              <NText depth="3">暂无可显示的地图</NText>
            </div>
            <div v-if="target" class="target-hud" @pointerdown.stop @dblclick.stop>
              <span class="target-hud-title">{{ targetTitle }}</span>
              <span class="mono">{{ target.code }}</span>
              <NButton size="tiny" @click="clearTarget">取消</NButton>
            </div>
            <!-- 移动端地图悬浮操作：缩放 / 定位，避免只能依赖双指手势 -->
            <div class="canvas-tools" @pointerdown.stop @click.stop>
              <button
                type="button"
                class="canvas-tool"
                aria-label="放大地图"
                title="放大"
                @click="zoomBy(1.35)"
              >
                ＋
              </button>
              <button
                type="button"
                class="canvas-tool"
                aria-label="缩小地图"
                title="缩小"
                @click="zoomBy(1 / 1.35)"
              >
                －
              </button>
              <button
                type="button"
                class="canvas-tool canvas-tool-locate"
                aria-label="定位选中机器人"
                title="定位机器人"
                @click="locateRobot"
              >
                定位
              </button>
            </div>
          </div>
          <AlarmInfoBar
            :alarms="activeAlarms"
            :map-code="mapCode"
            :selected-alarm="selectedAlarm"
            :throughput="currentMapThroughput"
            :alarm-tip="Number(alarmConfig?.alarm_tip ?? 1)"
            style="margin-top: 4px"
            @open-center="showAlarmCenter = true"
            @select="handleAlarmSelect"
          />
          <div class="statusbar">
            <span>
              <template v-if="cursorWorld">
                X <b>{{ formatMeters(cursorWorld.x) }}</b>，Y <b>{{ formatMeters(cursorWorld.y) }}</b> m ·
                地码 <b class="mono">{{ groundCodeOf(cursorWorld.x, cursorWorld.y) }}</b>
              </template>
              <template v-else>点击/触摸地图查看坐标</template>
            </span>
            <span v-if="hoverText" class="hover-text">{{ hoverText }}</span>
            <span class="view-stat">
              缩放 {{ view.scale.toFixed(2) }} px/m · 当前地图 {{ mapLabel || '-' }}
              <template v-if="view.scale < 6"> · 放大显示普通点</template>
            </span>
            <span class="hint desktop-hint">
              左键拖动平移 · 滚轮缩放 · 点击机器人选中 · 选中后点击点位设置目标（不能选线路） · 红色虚线框为封锁区 · Esc 取消目标 · F 适应 · 方向键平移 · ＋/－ 缩放
            </span>
            <span class="hint mobile-hint">
              单指平移 · 双指缩放 · 红框=封锁区 · 点点位设目标（线路无效）
            </span>
          </div>
        </div>

        <div class="side">
          <div class="side-head">
            <span>机器人 <b>{{ visibleRobots.length }}</b></span>
            <NTag size="small" :bordered="false" type="success">RCS 4.x 监控</NTag>
          </div>
          <div class="robot-filters">
            <button
              v-for="item in ROBOT_FILTERS"
              :key="item.value"
              type="button"
              class="robot-filter"
              :class="{ active: robotFilter === item.value }"
              @click="robotFilter = item.value"
            >
              {{ item.label }} {{ robotCounts[item.value] ?? 0 }}
            </button>
          </div>
          <div class="robot-list">
            <button
              v-for="robot in filteredRobots"
              :key="robot.id"
              type="button"
              class="robot-row"
              :class="{ active: robot.id === selectedRobotId }"
              @click="selectRobotById(robot.id)"
            >
              <span class="dot" :style="{ background: robotColor(robot) }" />
              <span class="robot-main">
                <span class="robot-id">{{ robot.id }}</span>
                <span class="robot-status">
                  {{ robot.online === false ? '离线' : robotStatusText(robot) }}
                  <template v-if="robotAlarmText(robot)"> · {{ robotAlarmText(robot) }}</template>
                </span>
                <span
                  class="robot-cargo"
                  :class="{ loaded: robotCargoInfo(robot).loaded && robot.online !== false }"
                >{{ cargoTextOf(robot) }}</span>
                <span v-if="robotTaskText(robot)" class="robot-task" :title="robotTaskText(robot)">
                  {{ robotTaskText(robot) }}
                </span>
              </span>
              <span class="robot-meta">
                <span>{{ robot.battery === undefined || robot.battery === null ? '-' : `${robot.battery}%` }}</span>
                <span class="mono">X {{ formatMeters(robot.x) }} / Y {{ formatMeters(robot.y) }}</span>
              </span>
            </button>
            <NText v-if="!filteredRobots.length" depth="3" class="empty-text">
              {{ visibleRobots.length ? '当前筛选下没有机器人' : '暂无实时机器人数据' }}
            </NText>
          </div>

          <div v-if="selectedRobot" class="panel selected-panel">
            <div class="panel-title">
              <span>机器人 {{ selectedRobot.id }}</span>
              <NButton size="tiny" text @click="selectRobotById('')">取消选择</NButton>
            </div>
            <div class="kv">
              <span>状态</span><b>{{ robotStatusText(selectedRobot) }}</b>
              <span>告警</span><b :class="{ 'alarm-text': Boolean(robotAlarmText(selectedRobot)) }">{{ robotAlarmText(selectedRobot) || '-' }}</b>
              <span>当前任务</span><b class="mono">{{ robotTaskText(selectedRobot) || '-' }}</b>
              <template v-if="robotTaskStatusText(selectedRobot)">
                <span>任务状态</span><b>{{ robotTaskStatusText(selectedRobot) }}</b>
              </template>
              <span>机型</span><b>{{ robotTypeName(selectedRobot) }}</b>
              <span>类别</span><b>{{ robotCategoryLabel(selectedRobot, amrTypes) || '-' }}</b>
              <span>载货</span><b>{{ cargoTextOf(selectedRobot) }}</b>
              <span>地图代码</span><b class="mono">{{ selectedRobot.mapCode || '-' }}</b>
              <span>位置</span><b class="mono">X {{ formatMeters(selectedRobot.x) }} / Y {{ formatMeters(selectedRobot.y) }}</b>
              <span>方向</span><b>{{ Math.round(selectedRobot.h) }}°</b>
              <span>电量</span><b>{{ selectedRobot.battery ?? '-' }}%</b>
              <template v-if="selectedRobot.raw?.battery_voltage !== undefined">
                <span>电压</span><b>{{ selectedRobot.raw.battery_voltage }} mV</b>
              </template>
              <template v-if="selectedRobot.raw?.battery_temp !== undefined">
                <span>电池温度</span><b>{{ formatBatteryTemp(selectedRobot.raw.battery_temp) }} ℃</b>
              </template>
              <span>速度</span><b>{{ selectedRobot.speed ?? '-' }}</b>
              <template v-if="selectedRobot.raw?.tgt_distance !== undefined">
                <span>距目标</span><b>{{ formatMeters(Number(selectedRobot.raw.tgt_distance) / 1000) }} m</b>
              </template>
              <template v-if="selectedRobot.raw?.tgt_x || selectedRobot.raw?.tgt_y">
                <span>目标坐标</span>
                <b class="mono">X {{ formatMeters(Number(selectedRobot.raw.tgt_x) / 1000) }} / Y {{ formatMeters(Number(selectedRobot.raw.tgt_y) / 1000) }}</b>
              </template>
              <template v-if="selectedRobot.pod?.liftHeight">
                <span>举升高度</span><b>{{ selectedRobot.pod.liftHeight }} mm</b>
              </template>
              <template v-if="Number(selectedRobot.raw?.congestion_leaf_amr_count) > 0">
                <span>拥堵</span>
                <b>根车 {{ selectedRobot.raw?.congestion_root_amr_id ?? '-' }} · 被堵 {{ selectedRobot.raw?.congestion_leaf_amr_count }}</b>
              </template>
              <span>规划路径</span><b>{{ selectedRobot.path.length }} 点</b>
              <span>更新时间</span><b>{{ formatTime(selectedRobot.receivedAt || selectedRobot.time) }}</b>
            </div>
            <NSpace size="small" style="margin-top: 8px" wrap>
              <NButton size="tiny" secondary type="info" @click="openRobotModal()">
                AMR 信息
              </NButton>
              <NButton
                v-if="hasCancellableTask"
                size="tiny"
                type="error"
                secondary
                :disabled="actionBusy"
                :loading="cancelTaskLoading"
                @click="confirmCancelMove"
              >
                取消任务
              </NButton>
              <NButton
                size="tiny"
                type="warning"
                secondary
                :disabled="!selectedRobot.online || selectedPaused"
                :loading="controlLoading === 'pause'"
                @click="confirmPause(true)"
              >
                暂停
              </NButton>
              <NButton
                size="tiny"
                type="primary"
                secondary
                :disabled="!selectedRobot.online || !selectedPaused"
                :loading="controlLoading === 'resume'"
                @click="confirmPause(false)"
              >
                继续
              </NButton>
              <NButton
                v-if="selectedIsLmr"
                size="tiny"
                type="warning"
                secondary
                :disabled="!selectedRobot.online"
                :loading="controlLoading === 'lift'"
                @click="confirmLift('lift')"
              >
                举起
              </NButton>
              <NButton
                v-if="selectedIsLmr"
                size="tiny"
                type="warning"
                secondary
                :disabled="!selectedRobot.online"
                :loading="controlLoading === 'lower'"
                @click="confirmLift('lower')"
              >
                放下
              </NButton>
              <NButton
                size="tiny"
                type="error"
                secondary
                :disabled="Boolean(controlLoading) || moveLoading || cancelTaskLoading"
                :loading="controlLoading === 'free'"
                @click="confirmFree"
              >
                释放
              </NButton>
            </NSpace>
          </div>

          <div v-if="mapActiveAlarms.length" class="panel alarm-panel">
            <div class="panel-title">
              <span>告警 <b>{{ mapActiveAlarms.length }}</b></span>
              <NButton size="tiny" text type="error" @click="showAlarmCenter = true">
                告警中心
              </NButton>
            </div>
            <div class="alarm-list">
              <button
                v-for="alarm in mapActiveAlarms.slice(0, 20)"
                :key="alarm.guid"
                type="button"
                class="alarm-row"
                :class="{
                  serious: isSeriousAlarm(alarm),
                  active: alarm.guid === selectedAlarm?.guid,
                }"
                :title="alarmText(alarm)"
                @click="handleAlarmSelect(alarm)"
                @dblclick="locateAlarm(alarm)"
              >
                <span class="alarm-row-source mono">{{ alarm.source || alarm.device_id || '-' }}</span>
                <span class="alarm-row-text">{{ alarmText(alarm) }}</span>
                <span class="alarm-row-level">{{ alarm.level_text || (isSeriousAlarm(alarm) ? '严重' : '一般') }}</span>
              </button>
            </div>
          </div>

          <div v-if="currentMapChargers.length" class="panel charger-panel">
            <div class="panel-title">
              <span>充电桩 <b>{{ currentMapChargers.length }}</b></span>
              <NTag size="tiny" :bordered="false">RCS 4.x</NTag>
            </div>
            <div class="charger-list">
              <div v-for="charger in currentMapChargers" :key="charger.id || charger.ip" class="charger-row">
                <span class="mono charger-id">{{ charger.id || '-' }}</span>
                <NTag size="tiny" :bordered="false" :type="chargerStatusType(charger)">
                  {{ chargerStatusText(charger) }}
                </NTag>
                <span class="charger-meta">
                  <template v-if="Number(charger.robotId) > 0">车 {{ charger.robotId }} · </template>
                  电量 {{ charger.battery ?? '-' }}%
                  <template v-if="charger.voltage"> · {{ charger.voltage }}V</template>
                  <template v-if="charger.amphere"> / {{ charger.amphere }}A</template>
                </span>
              </div>
            </div>
          </div>

          <div class="panel move-panel">
            <div class="panel-title">
              <span>移动控制</span>
              <NTag size="tiny" :bordered="false" type="success">RCS 4.x</NTag>
            </div>
            <NText depth="3" style="font-size: 12px">
              选择机器人并设置目标点后，可下发 MOVE_AMR 移动任务。
            </NText>
            <NText
              v-if="selectedRobot && !selectedRobot.online"
              type="warning"
              style="font-size: 12px; display: block; margin-top: 4px"
            >
              该机器人当前上报为离线，不能下发移动。
            </NText>
            <div v-if="currentTask" class="move-task-card">
              <div class="move-task-head">
                <span>当前任务</span>
                <NTag size="tiny" :bordered="false" :type="currentTask.cancellable ? 'error' : 'warning'">
                  {{ currentTask.cancellable ? '可取消' : '平台任务' }}
                </NTag>
              </div>
              <div class="move-task-uid mono" :title="currentTask.taskUid">{{ currentTask.taskUid }}</div>
              <div class="move-task-meta">
                <template v-if="currentTask.action">{{ currentTask.action }}</template>
                <template v-if="currentTask.statusText"> · {{ currentTask.statusText }}</template>
                <template v-if="currentTask.podId"> · 货架 {{ currentTask.podId }}</template>
                <template v-if="Number.isFinite(Number(currentTask.xMm))">
                  <br />目标 X {{ formatMeters(Number(currentTask.xMm) / 1000) }} / Y {{ formatMeters(Number(currentTask.yMm) / 1000) }} m
                </template>
                <template v-if="currentTask.sentAtText"> · {{ currentTask.sentAtText }}</template>
              </div>
              <NButton
                v-if="currentTask.cancellable"
                size="small"
                type="error"
                secondary
                :loading="cancelTaskLoading"
                :disabled="actionBusy"
                @click="confirmCancelMove"
              >
                取消当前任务
              </NButton>
              <NText v-else depth="3" style="font-size: 11px">
                平台任务不能在监控客户端取消，请在平台任务列表中处理。
              </NText>
            </div>
            <template v-if="target">
              <div class="target-card">
                <div class="target-head">{{ targetTitle }}</div>
                <div class="target-line mono">X {{ formatMeters(target.x) }} / Y {{ formatMeters(target.y) }} m</div>
                <div class="target-line mono">{{ target.code }}</div>
                <NSpace size="small" style="margin-top: 8px">
                  <NButton
                    type="primary"
                    size="small"
                    :loading="moveLoading"
                    :disabled="!selectedRobot || !selectedRobot.online || selectedPaused"
                    @click="confirmMove"
                  >
                    下发移动
                  </NButton>
                  <NButton size="small" @click="clearTarget">取消目标</NButton>
                </NSpace>
              </div>
            </template>
            <template v-else>
              <NText depth="3" style="font-size: 12px; display: block; margin-top: 4px">
                {{ selectedRobot ? '点击点位设置目标；线路和空白处无效。' : '请先选择一台机器人。' }}
              </NText>
            </template>
          </div>
        </div>
      </div>
    </NCard>

    <!-- AMR 信息 / 暂停继续 -->
    <RobotInfoModal v-model:show="showRobotModal" :robot="modalRobot" @changed="onRobotControlChanged" />

    <!-- 告警中心 -->
    <AlarmCenterModal
      v-model:show="showAlarmCenter"
      :map-code="mapCode"
      :map-options="mapAlarmOptions"
      :selected-guid="selectedAlarm?.guid || ''"
      @select="handleAlarmSelect"
      @locate="locateAlarm"
      @cleared="selectedAlarm = null; loadActiveAlarms()"
    />

    <NModal
      v-model:show="settingsShow"
      preset="card"
      title="地图监控设置"
      style="max-width: 460px; width: calc(100vw - 32px)"
    >
      <div class="settings-item">
        <div class="settings-text">
          <div class="settings-name">显示轨迹</div>
          <div class="settings-desc">在地图上绘制机器人规划路径</div>
        </div>
        <NSwitch v-model:value="opt.showPaths" />
      </div>
      <div class="settings-item">
        <div class="settings-text">
          <div class="settings-name">重新获取当前拓扑地图</div>
          <div class="settings-desc">从 RCS 重新导出当前地图，并刷新车号→车型缓存（举升按钮按车型显示）</div>
        </div>
        <NButton
          size="small"
          type="primary"
          secondary
          :loading="refreshingMap"
          :disabled="!mapCode"
          @click="refetchCurrentMap"
        >
          获取
        </NButton>
      </div>
      <div class="settings-item">
        <div class="settings-text">
          <div class="settings-name">刷新封锁区</div>
          <div class="settings-desc">立即通过 RCS 监控 UDP 采样一次封锁区并写入缓存</div>
        </div>
        <NButton
          size="small"
          type="warning"
          secondary
          :loading="refreshingBlockCells"
          @click="refreshBlockCells"
        >
          刷新
        </NButton>
      </div>
      <div class="settings-item">
        <div class="settings-text">
          <div class="settings-name">清除本地缓存</div>
          <div class="settings-desc">删除客户端保存的地图缓存，下次打开时重新下载</div>
        </div>
        <NButton
          size="small"
          type="error"
          secondary
          :loading="clearingCache"
          @click="clearMapCache"
        >
          清除
        </NButton>
      </div>
    </NModal>
  </div>
</template>

<style scoped>
.monitor-page {
  box-sizing: border-box;
  padding: 4px 10px 6px;
  height: calc(100vh - 68px);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.monitor-page :deep(.n-card) {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
}

:deep(.n-card__content) {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  padding: 6px 10px 8px;
}

:deep(.n-card-header) {
  flex: 0 0 auto;
  padding: 6px 10px 0;
}

.header-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.title {
  font-size: 16px;
  font-weight: 600;
}

.monitor-toolbar {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
}

.tool-group {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding: 4px 8px;
  border-radius: 6px;
  background: rgba(125, 125, 125, 0.08);
}

.tool-label {
  font-size: 12px;
  color: var(--n-text-color-3, #666);
  white-space: nowrap;
}

.map-select {
  width: 230px;
}

.canvas-area :deep(.alarm-bar .n-button) {
    min-height: 24px;
    height: 24px;
    padding: 0 8px;
    font-size: 11px;
  }

  .canvas-area :deep(.alarm-bar) {
    min-height: 30px;
    padding: 3px 8px;
  }

  .canvas-area :deep(.alarm-bar .mode-btn) {
    padding: 1px 5px;
    font-size: 11px;
  }

  .settings-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 10px 0;
  border-bottom: 1px solid var(--n-border-color, rgba(125, 125, 125, 0.18));
}

.settings-item:last-child {
  border-bottom: none;
}

.settings-text {
  min-width: 0;
}

.settings-name {
  font-size: 14px;
  font-weight: 500;
}

.settings-desc {
  margin-top: 2px;
  font-size: 12px;
  color: var(--n-text-color-3, #777);
  line-height: 1.5;
}

.robot-select {
  width: 190px;
}

.mobile-only,
.mobile-inline,
.mobile-hint,
.mobile-move-bar,
.canvas-tools {
  display: none;
}

.body {
  display: flex;
  flex: 1 1 auto;
  gap: 10px;
  align-items: stretch;
  min-height: 0;
}

.canvas-area {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.canvas-wrap {
  position: relative;
  width: 100%;
  flex: 1 1 auto;
  height: auto;
  min-height: 360px;
  border: 1px solid rgba(125, 125, 125, 0.3);
  border-radius: 8px;
  overflow: hidden;
  touch-action: none;
  user-select: none;
}

.monitor-canvas {
  display: block;
  cursor: default;
  touch-action: none;
}

.canvas-spin {
  position: absolute;
  top: 12px;
  left: 12px;
}

.canvas-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}

.target-hud {
  position: absolute;
  left: 10px;
  bottom: 10px;
  z-index: 12;
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: calc(100% - 20px);
  padding: 5px 8px;
  border-radius: 8px;
  border: 1px solid rgba(217, 119, 6, 0.45);
  background: var(--n-color, #fff);
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.16);
  font-size: 12px;
}

.target-hud-title {
  font-weight: 600;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.target-hud .mono {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.canvas-tools {
  position: absolute;
  right: 8px;
  bottom: 10px;
  z-index: 14;
  flex-direction: column;
  gap: 6px;
}

.canvas-tool {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  padding: 0;
  border: 1px solid rgba(125, 125, 125, 0.35);
  border-radius: 10px;
  background: var(--n-color, #fff);
  color: var(--n-text-color-1, #1f2329);
  box-shadow: 0 3px 10px rgba(0, 0, 0, 0.16);
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.canvas-tool:active {
  transform: scale(0.96);
  background: rgba(56, 189, 248, 0.14);
}

.canvas-tool-locate {
  font-size: 11px;
  font-weight: 600;
}

.statusbar {
  display: flex;
  flex: 0 0 auto;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: nowrap;
  align-items: center;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  padding: 2px 4px 0;
  font-size: 12px;
  color: var(--n-text-color-3, #666);
}

.statusbar > span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}

.statusbar .hint {
  flex: 1 1 auto;
  text-align: right;
  opacity: 0.8;
}

.statusbar .hover-text {
  color: var(--n-text-color-1, #333);
}

.side {
  flex: 0 0 340px;
  width: 340px;
  max-width: 40vw;
  border-left: 1px solid rgba(125, 125, 125, 0.2);
  padding-left: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 0;
  overflow: auto;
}

.side-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
}

.robot-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 300px;
  overflow: auto;
}

.robot-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.robot-filter {
  padding: 2px 8px;
  border: 1px solid rgba(125, 125, 125, 0.25);
  border-radius: 999px;
  background: transparent;
  color: var(--n-text-color-3, #666);
  font-size: 11px;
  cursor: pointer;
}

.robot-filter.active {
  border-color: #38bdf8;
  color: #0284c7;
  background: rgba(56, 189, 248, 0.14);
}

.robot-task {
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #0891b2;
  font-size: 11px;
}

.alarm-text {
  color: #ef4444;
}

.alarm-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 200px;
  overflow: auto;
}

.alarm-row {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 5px 7px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: rgba(125, 125, 125, 0.06);
  color: var(--n-text-color-3, #666);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.alarm-row:hover {
  background: rgba(239, 68, 68, 0.1);
}

.alarm-row.active {
  border-color: #38bdf8;
  background: rgba(56, 189, 248, 0.14);
}

.alarm-row.serious {
  color: rgb(234, 31, 31);
}

.alarm-row-source {
  flex: 0 0 auto;
  font-weight: 600;
}

.alarm-row-text {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.alarm-row-level {
  flex: 0 0 auto;
  font-size: 11px;
  opacity: 0.85;
}

.charger-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 180px;
  overflow: auto;
}

.charger-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  padding: 4px 6px;
  border-radius: 6px;
  background: rgba(125, 125, 125, 0.06);
  font-size: 12px;
}

.charger-id {
  font-weight: 600;
}

.charger-meta {
  color: var(--n-text-color-3, #666);
  font-size: 11px;
}

.robot-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: rgba(125, 125, 125, 0.06);
  color: inherit;
  text-align: left;
  cursor: pointer;
  font-size: 12px;
}

.robot-row:hover {
  background: rgba(56, 189, 248, 0.12);
}

.robot-row.active {
  border-color: #38bdf8;
  background: rgba(56, 189, 248, 0.16);
}

.dot {
  flex: 0 0 auto;
  width: 9px;
  height: 9px;
  border-radius: 50%;
}

.robot-main {
  display: flex;
  flex-direction: column;
  min-width: 64px;
}

.robot-id {
  font-weight: 600;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.robot-status {
  color: var(--n-text-color-3, #666);
  font-size: 11px;
}

.robot-cargo {
  color: var(--n-text-color-3, #666);
  font-size: 11px;
}

.robot-cargo.loaded {
  color: #d97706;
  font-weight: 600;
}

.robot-meta {
  margin-left: auto;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  color: var(--n-text-color-3, #666);
  font-size: 11px;
}

.panel {
  border: 1px solid rgba(125, 125, 125, 0.22);
  border-radius: 8px;
  padding: 9px 10px;
  background: rgba(125, 125, 125, 0.04);
}

.panel-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 6px;
}

.kv {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 10px;
  font-size: 12px;
}

.kv span {
  color: var(--n-text-color-3, #666);
}

.target-card {
  margin-top: 8px;
  padding: 8px;
  border-radius: 6px;
  background: rgba(217, 119, 6, 0.1);
  border: 1px solid rgba(217, 119, 6, 0.35);
}

.target-head {
  font-weight: 600;
  font-size: 12px;
  margin-bottom: 4px;
}

.target-line {
  font-size: 12px;
}

.move-task-card {
  margin-top: 8px;
  padding: 8px;
  border-radius: 6px;
  background: rgba(244, 63, 94, 0.08);
  border: 1px solid rgba(244, 63, 94, 0.35);
}

.move-task-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-weight: 600;
  font-size: 12px;
  margin-bottom: 4px;
}

.move-task-uid {
  font-size: 11px;
  word-break: break-all;
  color: var(--n-text-color-2, #444);
}

.move-task-meta {
  margin: 3px 0 7px;
  font-size: 11px;
  color: var(--n-text-color-3, #666);
}

.empty-text {
  font-size: 12px;
  padding: 6px 2px;
}

:deep(.mono) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

@media (max-width: 1100px) {
  .monitor-page {
    height: auto;
    min-height: calc(100vh - 68px);
    overflow: visible;
  }

  .body {
    flex-direction: column;
  }

  .side {
    flex: 1 1 auto;
    width: 100%;
    max-width: none;
    border-left: none;
    padding-left: 0;
    max-height: none;
  }

  .canvas-wrap {
    flex: 0 0 auto;
    height: 58vh;
    min-height: 320px;
  }
}

@media (max-width: 768px) {
  .monitor-page {
    /* 手机端做成单屏布局：导航下方铺满，地图吃满剩余高度，不再靠上下滚动找操作 */
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    height: calc(100vh - 41px);
    height: calc(100dvh - 41px);
    min-height: 420px;
    padding: 2px 4px calc(4px + env(safe-area-inset-bottom));
    overflow: hidden;
  }

  .monitor-page :deep(.n-card) {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    min-height: 0;
  }

  :deep(.n-card__content) {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    min-height: 0;
    padding: 4px 6px;
  }

  :deep(.n-card-header) {
    flex: 0 0 auto;
    padding: 4px 6px 0;
  }

  .header-row {
    gap: 4px;
  }

  .header-row :deep(.n-tag) {
    height: 20px;
    padding: 0 5px;
    font-size: 11px;
    line-height: 20px;
  }

  .header-optional {
    display: none;
  }

  .title {
    font-size: 14px;
  }

  .monitor-toolbar {
    display: grid;
    flex: 0 0 auto;
    grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr);
    gap: 3px;
    margin-bottom: 4px;
  }

  .map-group {
    grid-column: 1;
    grid-row: 1;
  }

  .robot-group {
    grid-column: 2;
    grid-row: 1;
  }

  .view-group {
    grid-column: 1 / -1;
    grid-row: 2;
  }

  .map-group,
  .robot-group {
    width: auto;
    min-width: 0;
  }

  .map-group .tool-label,
  .robot-group .tool-label {
    display: none;
  }

  .map-select,
  .robot-select {
    flex: 1 1 auto;
    width: 100%;
    min-width: 0;
  }

  .map-select :deep(.n-base-selection-input),
  .robot-select :deep(.n-base-selection-input),
  .map-select :deep(.n-base-selection-input__content),
  .robot-select :deep(.n-base-selection-input__content) {
    font-size: 13px;
  }

  /* 机器人列表与顶部下拉重复，手机端隐藏，把高度留给地图 */
  .side {
    display: none;
  }

  .body {
    flex: 1 1 auto;
    min-height: 0;
  }

  .canvas-area {
    flex: 1 1 auto;
    min-height: 0;
  }

  .canvas-wrap {
    flex: 1 1 auto;
    height: auto;
    min-height: 240px;
    max-height: none;
  }

  .statusbar {
    flex: 0 0 auto;
  }

  .tool-group {
    padding: 2px 5px;
  }

  .view-group {
    gap: 4px;
  }

  .view-group :deep(.n-button) {
    min-height: 26px;
    padding: 0 8px;
    font-size: 11px;
  }

  .canvas-area :deep(.alarm-bar .n-button) {
    min-height: 24px;
    padding: 0 6px;
    font-size: 11px;
  }

  .mobile-only {
    display: flex;
  }

  .mobile-inline {
    display: inline-flex;
  }

  .mobile-move-bar {
    position: sticky;
    /* 顶部导航固定占 41px，操作条贴在它下面，滚动时不会被导航遮住 */
    top: 45px;
    z-index: 20;
    display: flex;
    flex: 0 0 auto;
    flex-direction: column;
    gap: 4px;
    margin: 0 0 4px;
    padding: 5px 6px;
    border-radius: 8px;
    border: 1px solid rgba(56, 189, 248, 0.45);
    background: var(--n-color, #fff);
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.14);
  }

  .mmb-row {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    font-size: 12px;
  }

  .mmb-info-row {
    gap: 8px;
  }

  .mmb-robot {
    display: flex;
    align-items: center;
    flex: 0 0 auto;
    font-weight: 600;
    white-space: nowrap;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }

  .mmb-battery {
    margin-left: 6px;
    font-size: 11px;
    font-weight: 500;
    color: var(--n-text-color-3, #666);
  }

  .mmb-cargo {
    margin-left: 6px;
    font-size: 11px;
    font-weight: 500;
    color: var(--n-text-color-3, #666);
  }

  .mmb-cargo.loaded {
    color: #d97706;
    font-weight: 600;
  }

  .mmb-target {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    align-items: flex-start;
    min-width: 0;
    line-height: 1.35;
  }

  .mmb-target-title,
  .mmb-target-code {
    display: block;
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 11px;
  }

  .mmb-target-title {
    color: var(--n-text-color-3, #666);
  }

  .mmb-target-code {
    color: var(--n-text-color-1, #333);
    font-weight: 600;
  }

  .mmb-hint {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--n-text-color-3, #666);
    font-size: 11px;
  }

  .mmb-close {
    flex: 0 0 auto;
    width: 32px;
    height: 32px;
    padding: 0;
    border: 0;
    border-radius: 50%;
    background: transparent;
    color: var(--n-text-color-3, #666);
    font-size: 20px;
    line-height: 1;
    cursor: pointer;
    -webkit-tap-highlight-color: transparent;
  }

  .mmb-close:active {
    background: rgba(125, 125, 125, 0.14);
  }

  .mmb-actions {
    flex-wrap: nowrap;
    gap: 6px;
  }

  .mmb-actions :deep(.n-button) {
    flex: 1 1 0;
    min-width: 0;
    height: 34px;
    padding: 0 4px;
    font-size: 12px;
    white-space: nowrap;
  }

  .mmb-actions .mmb-move {
    flex: 1.5 1 0;
  }

  .mmb-actions .mmb-cancel-task {
    flex: 1.35 1 0;
    font-size: 11px;
  }

  /* 移动端改用顶部操作条，底部移动面板 / 详情面板不再重复显示 */
  .side .move-panel,
  .side .selected-panel {
    display: none;
  }

  /* 地图代码/版本与地图下拉重复，移动端隐藏以节省一行 */
  .map-meta-tag {
    display: none;
  }

  /* 顶部操作条已展示目标点和取消按钮，画布内 HUD 不再重复 */
  .target-hud {
    display: none;
  }

  .canvas-tools {
    display: flex;
    right: 6px;
    bottom: 6px;
  }

  .canvas-tool {
    width: 38px;
    height: 38px;
  }

  .canvas-wrap {
    height: auto;
    min-height: 240px;
    max-height: none;
    border-radius: 6px;
  }

  .statusbar {
    gap: 4px;
    padding: 2px 2px 0;
    font-size: 11px;
  }

  /* 地图名称/缩放值已在上方选择和浮动按钮中体现，手机端不再占一行 */
  .statusbar .view-stat {
    display: none;
  }

  .statusbar .hover-text,
  .statusbar .mobile-hint,
  .desktop-hint {
    display: none;
  }

  .mobile-hint {
    display: inline;
  }

  .target-hud {
    left: 6px;
    right: 6px;
    bottom: 6px;
    max-width: none;
    justify-content: space-between;
    padding: 4px 7px;
    font-size: 11px;
  }

  .side {
    gap: 8px;
  }

  .robot-list {
    max-height: 220px;
  }

  .robot-row {
    padding: 9px 8px;
  }

  .panel {
    padding: 8px 9px;
  }

  .robot-row,
  .monitor-page :deep(.n-button) {
    -webkit-tap-highlight-color: transparent;
  }

  .monitor-page :deep(.n-button) {
    min-height: 32px;
  }
}
</style>
