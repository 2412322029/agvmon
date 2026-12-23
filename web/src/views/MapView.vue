<script setup>
/**
 * 拓扑地图属性查看
 *
 * 数据来源：/api/json_topology/list 与 /api/json_topology/raw
 * - RCS 4.x 可访问时读取实时地图，并自动缓存到 util/data/cache
 * - RCS 不可访问时后端直接回退本地缓存，页面仍可查看离线地图
 *
 * 交互：
 * - 滚轮缩放、拖动平移、点击点/线查看完整属性
 * - 支持按点编号 / 边编号 / UUID 搜索并定位
 */
import {
  NAlert, NButton, NCard, NInput, NSelect, NSpin, NTag, useMessage,
} from 'naive-ui'
import { computed, defineAsyncComponent, inject, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { distanceToPolyline, formatMeters, makeGroundCode, normalizeGroundCode, parseGroundCode, RCS4_GROUND_PAD } from '../composables/agvTopology.js'
import { unlockScanAudio } from '../composables/scanAudio.js'
import { mapVersion, readCachedMap, removeCachedMap, saveCachedMap } from '../composables/mapCache.js'
import { parseMapColor } from '../composables/topologyJson.js'

const DmCameraScanner = defineAsyncComponent(() => import('../components/DmCameraScanner.vue'))

const message = useMessage()
const darkMode = inject('darkMode', ref(false))

const MM_PER_M = 1000
const MIN_SCALE = 0.02
const MAX_SCALE = 4000
const DEFAULT_AREA_COLOR = 'rgba(99, 102, 241, 0.10)'

// 元素名称接口不可用时的常用兜底名称（与地图监控页保持一致）
const ELEMENT_FALLBACK_LABELS = {
  10: '工作点',
  11: '充电桩',
  16: '高速点',
  19: '暂驻点',
  20: '缓存点',
  22: '电梯停靠点',
}
const ELEMENT_COLORS = {
  10: '#ef4444',
  11: '#10b981',
  16: '#1d4ed8',
  19: '#2563eb',
  20: '#059669',
  22: '#7c3aed',
  46: '#0ea5e9',
}
const DEFAULT_ELEMENT_COLOR = '#64748b'

// 地图元素图片：与地图监控页使用同一套 /api/map_img 资源
const ELEMENT_IMAGE_BY_CODE = {
  10: 'work.png',
  11: 'battery.png',
  12: 'queue.png',
  13: 'spin.png',
  19: 'rest.png',
  26: 'conveyor.png',
  28: 'self.png',
  32: 'battery.png',
  60: 'shelf.png',
  61: 'barrier.png',
  70: 'hole.png',
  '-1': 'barrier.png',
  2012: 'element_2012.png',
}
const ELEMENT_IMAGE_CODES = new Set([
  '1', '9', '15', '16', '18', '20', '21', '22', '30', '33', '34', '35',
  '36', '37', '45', '46', '52', '53', '54', '55', '56', '80', '81', '82',
  '83', '84',
])
const DEFAULT_ELEMENT = { icon: 'element_16.png', label: '普通点', color: '#64748b' }
const iconCache = new Map()

// 地图参数未收录的基础字段统一使用中文名称
const ATTRIBUTE_FALLBACK_LABELS = {
  uuid: '唯一标识',
  pointCode: '点编号',
  edgeCode: '边编号',
  cooX: 'X坐标(mm)',
  cooY: 'Y坐标(mm)',
  nickName: '昵称',
  element: '元素类型',
  areaCode: '区域编号',
  areaName: '区域名称',
  areaType: '区域类型',
  heightLimit: '限高(mm)',
  height: '高度(mm)',
  width: '宽度(mm)',
  virtualPoint: '是否为虚拟点',
  virtualLine: '是否为虚拟线',
  CurveType: '曲线类型',
  ctrlPoint: '控制点',
  length: '长度(mm)',
  startNodeUuid: '起点唯一标识',
  endNodeUuid: '终点唯一标识',
  startPointCode: '起点编号',
  endPointCode: '终点编号',
  outlook: '点位外观',
  backColor: '背景颜色',
  areaShape: '区域形状',
  areaRect: '区域矩形',
  speed: '速度(mm/s)',
  version: '版本',
  mapCode: '地图代码',
}

/* ─────────────────────────── 状态 ─────────────────────────── */

const mapFiles = ref([])
const currentMapId = ref(null)
const mapSource = ref('')
const sourceError = ref('')
const loading = ref(false)
const elementNames = ref({})

// 解析后的地图（点数/线段数可达上万，使用 shallowRef 避免深度响应式开销）
const parsed = shallowRef(null)
const selected = shallowRef(null) // { kind: 'point' | 'edge', item }
const hover = shallowRef(null)
const groundCodeInput = ref('')
const groundMarker = ref(null)
const groundScanShow = ref(false)
const mapArguments = ref({ nodeTree: [], attributes: [] })
const measureMode = ref(false)
const measureAnchor = ref(null)
const measurements = ref([])
const MEASURE_KIND_KEY = 'map_topology_measure_kind_v1'
const measureKindOptions = [
  { label: '直线距离', value: 'distance' },
  { label: 'X/Y 测量', value: 'xy' },
]
function readMeasureKind() {
  try {
    const saved = localStorage.getItem(MEASURE_KIND_KEY)
    if (saved === 'xy' || saved === 'distance') return saved
  } catch {
    /* 本地存储不可用时使用默认模式 */
  }
  return 'distance'
}
const measureKind = ref(readMeasureKind())
// 当前点击位置命中的重叠线数量 / 当前选中的是第几条
const overlapCount = ref(0)
const overlapIndex = ref(0)

const wrapRef = ref(null)
const canvasRef = ref(null)
const size = reactive({ w: 1, h: 1, dpr: 1 })
const view = reactive({ cx: 0, cy: 0, scale: 2 })

let observer = null
let rafId = 0
let hoverRaf = 0
let hoverPos = null
let dragState = null
let pointerDownAt = null
const activePointers = new Map()
let pinchState = null
const MEASURE_STORAGE_PREFIX = 'map_topology_measure_v1'
// 只允许当前页面存活期间回调
let pageAlive = true

const mobileQuery = typeof window !== 'undefined' ? window.matchMedia('(max-width: 900px)') : null
const isMobileLayout = ref(mobileQuery?.matches ?? false)
const panelOpen = ref(false)
function syncMobileLayout(event) {
  isMobileLayout.value = event ? event.matches : mobileQuery?.matches ?? false
  if (!isMobileLayout.value) panelOpen.value = false
}

// 配色与地图监控页保持一致，随全局暗色模式切换
const palette = computed(() =>
  darkMode.value
    ? {
        bg: '#0f141a',
        grid: 'rgba(255, 255, 255, 0.045)',
        axis: 'rgba(255, 255, 255, 0.25)',
        edge: 'rgba(148, 163, 184, 0.28)',
        edgeDir: 'rgba(56, 189, 248, 0.75)',
        edgeSelected: '#f59e0b',
        edgeHover: '#38bdf8',
        labelBg: 'rgba(2, 6, 23, 0.82)',
        label: '#e2e8f0',
        iconBg: 'rgba(15, 20, 26, 0.78)',
        measure: '#fb7185',
        measureBg: 'rgba(2, 6, 23, 0.88)',
        ground: '#38bdf8',
        groundFg: '#7dd3fc',
      }
    : {
        bg: '#ffffff',
        grid: 'rgba(15, 23, 42, 0.05)',
        axis: 'rgba(15, 23, 42, 0.28)',
        edge: 'rgba(100, 116, 139, 0.45)',
        edgeDir: 'rgba(2, 132, 199, 0.62)',
        edgeSelected: '#d97706',
        edgeHover: '#0284c7',
        labelBg: 'rgba(255, 255, 255, 0.88)',
        label: '#0f172a',
        iconBg: 'rgba(255, 255, 255, 0.82)',
        measure: '#e11d48',
        measureBg: 'rgba(255, 255, 255, 0.92)',
        ground: '#0ea5e9',
        groundFg: '#0e7490',
      },
)

const mapCode = computed(() => String(parsed.value?.mapCode ?? '').trim())

/* ─────────────────────────── 解析 ─────────────────────────── */

function toNumber(value, fallback = 0) {
  const n = Number.parseFloat(value)
  return Number.isFinite(n) ? n : fallback
}

function rawValue(value) {
  if (value === null || value === undefined || value === '') return ''
  return String(value)
}

/** 解析 edge.attribute.ctrlPoint，兼容 cooX/cooY、xpos/ypos、x/y 与数组 */
function parseCtrlPoints(raw) {
  const list = Array.isArray(raw) ? raw : []
  const points = []
  for (const item of list) {
    let x
    let y
    if (Array.isArray(item) && item.length >= 2) {
      x = item[0]
      y = item[1]
    } else if (item && typeof item === 'object') {
      x = item.cooX ?? item.xpos ?? item.x
      y = item.cooY ?? item.ypos ?? item.y
    } else {
      continue
    }
    const px = Number.parseFloat(x)
    const py = Number.parseFloat(y)
    if (Number.isFinite(px) && Number.isFinite(py)) {
      points.push({ x: px / MM_PER_M, y: py / MM_PER_M })
    }
  }
  return points
}

/** 贝塞尔曲线采样（de Casteljau），controls 为 [起点, ...控制点, 终点] */
function sampleBezier(controls) {
  const n = controls.length - 1
  if (n < 1) return controls.map((p) => ({ x: p.x, y: p.y }))
  let chord = 0
  for (let i = 1; i < controls.length; i += 1) {
    chord += Math.hypot(controls[i].x - controls[i - 1].x, controls[i].y - controls[i - 1].y)
  }
  // 约每 40mm 采样一个点，限制在 24~200 段
  const steps = Math.max(24, Math.min(200, Math.ceil(chord / 0.04)))
  const out = []
  for (let step = 0; step <= steps; step += 1) {
    const t = step / steps
    const work = controls.map((p) => ({ x: p.x, y: p.y }))
    for (let level = n; level > 0; level -= 1) {
      for (let i = 0; i < level; i += 1) {
        work[i].x = work[i].x * (1 - t) + work[i + 1].x * t
        work[i].y = work[i].y * (1 - t) + work[i + 1].y * t
      }
    }
    out.push({ x: work[0].x, y: work[0].y })
  }
  return out
}

/**
 * 线段几何：无控制点为直线；有控制点时按贝塞尔曲线
 * （控制点序列为 起点 + ctrlPoint + 终点，支持任意阶）
 */
function buildEdgePoly(start, end, ctrlPoints) {
  const s = { x: start.x, y: start.y }
  const e = { x: end.x, y: end.y }
  if (!ctrlPoints.length) return [s, e]
  return sampleBezier([s, ...ctrlPoints, e])
}

function parseAreaRects(attr) {
  const rectsRaw = Array.isArray(attr?.areaShape?.areaRect) ? attr.areaShape.areaRect : []
  const rects = []
  for (const rect of rectsRaw) {
    const minX = toNumber(rect.startX) / MM_PER_M
    const minY = toNumber(rect.startY) / MM_PER_M
    const maxX = toNumber(rect.endX) / MM_PER_M
    const maxY = toNumber(rect.endY) / MM_PER_M
    rects.push({
      minX: Math.min(minX, maxX),
      maxX: Math.max(minX, maxX),
      minY: Math.min(minY, maxY),
      maxY: Math.max(minY, maxY),
    })
  }
  return rects
}

function parseTopologyJson(data, label) {
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    throw new Error('不是有效的拓扑地图 JSON')
  }
  const pointList = Array.isArray(data.pointList) ? data.pointList : []
  if (!pointList.length) throw new Error('地图中没有 pointList 数据')
  const info = data.mapInfo && typeof data.mapInfo === 'object' ? data.mapInfo : {}

  const points = []
  const pointByUuid = new Map()
  for (const raw of pointList) {
    const attr = raw?.attribute && typeof raw.attribute === 'object' ? raw.attribute : {}
    const uuid = rawValue(attr.uuid)
    const xmm = toNumber(attr.cooX)
    const ymm = toNumber(attr.cooY)
    if (!uuid && attr.pointCode === undefined) continue
    const outlook = attr.outlook && typeof attr.outlook === 'object' ? attr.outlook : {}
    const item = {
      kind: 'point',
      raw,
      attr,
      uuid,
      code: rawValue(attr.pointCode),
      nickName: rawValue(attr.nickName),
      element: rawValue(attr.element),
      xmm,
      ymm,
      x: xmm / MM_PER_M,
      y: ymm / MM_PER_M,
      widthMm: toNumber(outlook.width),
      heightMm: toNumber(outlook.height),
      edgeCount: 0,
    }
    points.push(item)
    if (uuid && !pointByUuid.has(uuid)) pointByUuid.set(uuid, item)
  }

  const edges = []
  let dangling = 0
  for (const raw of data.edgeList ?? []) {
    const attr = raw?.attribute && typeof raw.attribute === 'object' ? raw.attribute : {}
    const start = pointByUuid.get(rawValue(attr.startNodeUuid))
    const end = pointByUuid.get(rawValue(attr.endNodeUuid))
    if (!start || !end) {
      dangling += 1
      continue
    }
    const ctrlPoints = parseCtrlPoints(attr.ctrlPoint)
    const poly = buildEdgePoly(start, end, ctrlPoints)
    const angleDeg = ((Math.atan2(end.y - start.y, end.x - start.x) * 180) / Math.PI + 360) % 360
    const item = {
      kind: 'edge',
      raw,
      attr,
      uuid: rawValue(attr.uuid),
      code: rawValue(attr.edgeCode),
      start,
      end,
      ctrlPoints,
      poly,
      lengthMm: toNumber(attr.length),
      distance: 0,
      directionDeg: angleDeg,
    }
    // 没有 length 字段时按折线长度兜底
    if (item.lengthMm > 0) {
      item.distance = item.lengthMm / MM_PER_M
    } else {
      let total = 0
      for (let i = 1; i < poly.length; i += 1) {
        total += Math.hypot(poly[i].x - poly[i - 1].x, poly[i].y - poly[i - 1].y)
      }
      item.distance = total
    }
    start.edgeCount += 1
    end.edgeCount += 1
    edges.push(item)
  }

  const areas = []
  for (const raw of data.areaList ?? []) {
    const attr = raw?.attribute && typeof raw.attribute === 'object' ? raw.attribute : {}
    const rects = parseAreaRects(attr)
    if (!rects.length) continue
    areas.push({
      raw,
      code: rawValue(attr.areaCode),
      name: rawValue(attr.areaName),
      type: rawValue(attr.areaType),
      color: parseMapColor(attr.backColor, DEFAULT_AREA_COLOR),
      rects,
    })
  }

  // 视图范围（米）
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  const expand = (x, y) => {
    if (x < minX) minX = x
    if (x > maxX) maxX = x
    if (y < minY) minY = y
    if (y > maxY) maxY = y
  }
  for (const point of points) expand(point.x, point.y)
  for (const area of areas) {
    for (const rect of area.rects) {
      expand(rect.minX, rect.minY)
      expand(rect.maxX, rect.maxY)
    }
  }
  if (!Number.isFinite(minX)) {
    minX = -10
    maxX = 10
    minY = -10
    maxY = 10
  }

  return {
    label,
    info,
    mapCode: rawValue(info.mapCode),
    version: rawValue(info.version),
    points,
    edges,
    areas,
    dangling,
    pointByUuid,
    bounds: { minX, maxX, minY, maxY },
  }
}

/* ─────────────────────────── 元素名称 ─────────────────────────── */

function elementLabel(code) {
  const key = String(code ?? '')
  return elementNames.value[key] || ELEMENT_FALLBACK_LABELS[key] || `元素 ${key || '-'}`
}

function elementColor(code) {
  return ELEMENT_COLORS[String(code ?? '')] || DEFAULT_ELEMENT_COLOR
}

function elementIconFile(code) {
  const key = String(code ?? '')
  if (ELEMENT_IMAGE_BY_CODE[key]) return ELEMENT_IMAGE_BY_CODE[key]
  if (ELEMENT_IMAGE_CODES.has(key)) return `element_${key}.png`
  return DEFAULT_ELEMENT.icon
}

function elementMeta(code) {
  const key = String(code ?? '')
  return {
    icon: elementIconFile(key),
    label: elementLabel(key) || DEFAULT_ELEMENT.label,
    color: elementColor(key),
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

function elementIconSize(point) {
  const element = String(point.element)
  const meters = Math.max(0.3, (Number(point.widthMm) || 0) / MM_PER_M || 0.5)
  const min = element === '16' ? 5 : element === '20' ? 4 : element === '10' ? 7 : 10
  const max = element === '16' ? 22 : element === '20' ? 34 : 30
  return Math.min(max, Math.max(min, meters * view.scale))
}

/** 缩小时隐藏大批量普通点，避免图标重叠；与地图监控页阈值一致 */
function shouldDrawElement(point) {
  const element = String(point.element)
  if (element === '16') return view.scale >= 4
  if (element === '20') return view.scale >= 3
  if (element === '10') return view.scale >= 2.5
  if (element === '11' || element === '19') return true
  return view.scale >= 3
}

/* ─────────────────────────── 地图加载 ─────────────────────────── */

async function configuredMapCode() {
  try {
    const resp = await fetch('/api/rcms/get_config?keys=rcms.map_code')
    const data = await resp.json()
    return String(data?.data?.['rcms.map_code'] ?? '').trim().toUpperCase()
  } catch {
    return ''
  }
}

async function loadMapList() {
  loading.value = true
  try {
    const resp = await fetch('/api/json_topology/list')
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    const data = await resp.json()
    mapFiles.value = Array.isArray(data.files) ? data.files : []
    mapSource.value = String(data.source ?? '')
    sourceError.value = String(data.error ?? '')
    if (!mapFiles.value.length) {
      message.warning('未找到可用地图：RCS 不可达且本地没有缓存')
      return
    }
    const configured = await configuredMapCode()
    const preferred =
      (configured && mapFiles.value.find((file) => rawValue(file.mapCode).trim().toUpperCase() === configured)) ||
      mapFiles.value[0]
    await loadMap(preferred.id)
  } catch (error) {
    mapSource.value = ''
    sourceError.value = ''
    mapFiles.value = []
    message.error(`获取地图列表失败：${error.message}`)
  } finally {
    loading.value = false
  }
}

/** 与 /topology 共用 IndexedDB 地图缓存，键统一为地图代码（如 AA / BB）。 */
function mapCacheKey(id) {
  const file = mapFiles.value.find((item) => item.id === id)
  const code = rawValue(file?.mapCode).trim()
  if (code) return code.toUpperCase()
  const text = rawValue(id)
  if (text.startsWith('rcs4:')) return text.slice(5).trim().toUpperCase() || text
  return text
}

async function fetchMapData(id) {
  const resp = await fetch(`/api/json_topology/raw?map_id=${encodeURIComponent(id)}`)
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
  return resp.json()
}

async function fetchMapVersion(id) {
  const resp = await fetch(`/api/json_topology/version?map_id=${encodeURIComponent(id)}`)
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
  const data = await resp.json()
  if (data?.success === false) throw new Error(data?.error || '版本查询失败')
  return String(data?.version ?? '').trim()
}

async function applyTopologyData(data, id, notice) {
  const file = mapFiles.value.find((item) => item.id === id)
  const result = parseTopologyJson(data, file?.name || id)
  parsed.value = result
  currentMapId.value = id
  selected.value = null
  overlapCount.value = 0
  overlapIndex.value = 0
  hover.value = null
  groundMarker.value = null
  measureAnchor.value = null
  loadMeasurements()
  await nextTick()
  syncSize()
  fitView()
  if (notice) message.success(notice(result))
  return result
}

let mapLoadSeq = 0

async function checkMapVersion(id, cacheKey, seq, cachedVersion) {
  try {
    const version = await fetchMapVersion(id)
    if (seq !== mapLoadSeq || currentMapId.value !== id) return
    if (version && version === cachedVersion) return
    const data = await fetchMapData(id)
    if (seq !== mapLoadSeq || currentMapId.value !== id) return
    await applyTopologyData(data, id, (result) => {
      const versionText = result.version ? `（版本 ${result.version}）` : ''
      return `地图 ${result.mapCode || result.label} 已更新${versionText}`
    })
    saveCachedMap(cacheKey, data).catch(() => {})
  } catch {
    /* 版本查询失败时继续使用客户端缓存 */
  }
}

async function loadMap(id, options = {}) {
  if (!id) return
  const seq = ++mapLoadSeq
  const fresh = Boolean(options?.fresh)
  const cacheKey = mapCacheKey(id)

  // 先读 /topology 共用的客户端缓存立即渲染，后台只对比版本号
  if (!fresh) {
    const cached = await readCachedMap(cacheKey).catch(() => null)
    if (seq !== mapLoadSeq) return
    if (cached?.data) {
      try {
        await applyTopologyData(cached.data, id, (result) => `已加载 ${result.mapCode || result.label}（客户端缓存）`)
        loading.value = false
        checkMapVersion(id, cacheKey, seq, cached.version || mapVersion(cached.data))
        return
      } catch {
        removeCachedMap(cacheKey).catch(() => {})
      }
    }
  }

  loading.value = true
  try {
    const data = await fetchMapData(id)
    if (seq !== mapLoadSeq) return
    await applyTopologyData(data, id, (result) => `已加载 ${result.mapCode || result.label}`)
    saveCachedMap(cacheKey, data).catch(() => {})
  } catch (error) {
    if (seq === mapLoadSeq) message.error(`加载地图失败：${error.message}`)
  } finally {
    if (seq === mapLoadSeq) loading.value = false
  }
}

async function loadElementNames() {
  try {
    const resp = await fetch('/api/json_topology/map_elements')
    if (!resp.ok) return
    const data = await resp.json()
    if (data?.success && data.elements && typeof data.elements === 'object') {
      elementNames.value = data.elements
    }
  } catch {
    /* 离线时使用内置兜底名称 */
  }
}

async function loadMapArguments() {
  try {
    const resp = await fetch('/api/json_topology/map_arguments')
    if (!resp.ok) return
    const data = await resp.json()
    mapArguments.value = {
      nodeTree: Array.isArray(data?.nodeTree) ? data.nodeTree : [],
      attributes: Array.isArray(data?.attributes) ? data.attributes : [],
    }
  } catch {
    /* 无地图参数时回退原始字段名 */
  }
}

/* ─────────────────────────── 视图变换 ─────────────────────────── */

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

function clampScale(value) {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, value))
}

function fitView() {
  const t = parsed.value
  if (!t || !size.w || !size.h) return
  const { minX, maxX, minY, maxY } = t.bounds
  const pad = 36
  const sx = (size.w - pad * 2) / Math.max(1e-6, maxX - minX)
  const sy = (size.h - pad * 2) / Math.max(1e-6, maxY - minY)
  view.scale = clampScale(Math.min(sx, sy))
  view.cx = (minX + maxX) / 2
  view.cy = (minY + maxY) / 2
  scheduleDraw()
}

function centerOn(x, y, minScale = 6) {
  view.cx = x
  view.cy = y
  view.scale = clampScale(Math.max(view.scale, minScale))
  scheduleDraw()
}

/* ─────────────────────────── 距离测量 ─────────────────────────── */

function measurementStorageKey() {
  const code = rawValue(parsed.value?.mapCode) || rawValue(currentMapId.value)
  const file = mapFiles.value.find((item) => item.id === currentMapId.value)
  const host = rawValue(file?.host) || mapSource.value || 'local'
  return `${MEASURE_STORAGE_PREFIX}:${host}:${code}`
}

function persistMeasurements() {
  try {
    localStorage.setItem(measurementStorageKey(), JSON.stringify(measurements.value))
  } catch {
    /* 本地存储不可用时仅当前页面保留 */
  }
}

function loadMeasurements() {
  let raw = []
  try {
    raw = JSON.parse(localStorage.getItem(measurementStorageKey()) || '[]')
  } catch {
    raw = []
  }
  const list = []
  for (const [index, item] of (Array.isArray(raw) ? raw : []).entries()) {
    if (!item || typeof item !== 'object') continue
    const s = item.start || {}
    const e = item.end || {}
    const sx = Number(s.xmm)
    const sy = Number(s.ymm)
    const ex = Number(e.xmm)
    const ey = Number(e.ymm)
    if (![sx, sy, ex, ey].every(Number.isFinite)) continue
    const dx = ex - sx
    const dy = ey - sy
    list.push({
      id: rawValue(item.id) || `m-${index}`,
      start: { xmm: sx, ymm: sy, code: rawValue(s.code), uuid: rawValue(s.uuid) },
      end: { xmm: ex, ymm: ey, code: rawValue(e.code), uuid: rawValue(e.uuid) },
      dxMm: Math.round(dx),
      dyMm: Math.round(dy),
      distanceMm: Math.round(Math.hypot(dx, dy)),
    })
  }
  measurements.value = list
}

function pointGroundCode(point) {
  return makeGroundCode(point.x, point.y, parsed.value?.mapCode, { pad: RCS4_GROUND_PAD })
}

function pointCaption(point) {
  return `${point.code || point.uuid} · ${pointGroundCode(point)}`
}

function toggleMeasureMode() {
  measureMode.value = !measureMode.value
  measureAnchor.value = null
  if (canvasRef.value) {
    canvasRef.value.style.cursor = measureMode.value ? 'crosshair' : hover.value ? 'pointer' : 'grab'
  }
  scheduleDraw()
}

function signedMm(value) {
  const n = Math.round(value)
  return `${n > 0 ? '+' : ''}${n}`
}

function addMeasurementPoint(point) {
  const anchor = measureAnchor.value
  if (!anchor) {
    measureAnchor.value = point
    scheduleDraw()
    return
  }
  if (anchor === point || (anchor.uuid && anchor.uuid === point.uuid)) {
    message.info('起点和终点不能是同一个点')
    return
  }
  const start = { xmm: anchor.xmm, ymm: anchor.ymm, code: anchor.code, uuid: anchor.uuid }
  const end = { xmm: point.xmm, ymm: point.ymm, code: point.code, uuid: point.uuid }
  const dxMm = Math.round(end.xmm - start.xmm)
  const dyMm = Math.round(end.ymm - start.ymm)
  const distanceMm = Math.round(Math.hypot(dxMm, dyMm))
  measurements.value = [
    ...measurements.value,
    {
      id: `${Date.now()}-${Math.random().toString(16).slice(2, 8)}`,
      start,
      end,
      dxMm,
      dyMm,
      distanceMm,
    },
  ]
  measureAnchor.value = null
  persistMeasurements()
  scheduleDraw()
}

function clearMeasurements() {
  measurements.value = []
  measureAnchor.value = null
  persistMeasurements()
  scheduleDraw()
}

/* ─────────────────────────── 命中测试 ─────────────────────────── */

function hitPointAt(sx, sy, maxDistance = 14) {
  const t = parsed.value
  if (!t) return null
  let best = null
  let bestDistance = maxDistance
  for (const point of t.points) {
    const p = toScreen(point.x, point.y)
    const distance = Math.hypot(p.x - sx, p.y - sy)
    if (distance <= bestDistance) {
      bestDistance = distance
      best = point
    }
  }
  return best
}

function edgeCandidatesAt(sx, sy, tolerancePx = 8) {
  const t = parsed.value
  if (!t) return []
  const world = toWorld(sx, sy)
  const tolerance = tolerancePx / view.scale
  const candidates = []
  for (const edge of t.edges) {
    const distance = distanceToPolyline(world.x, world.y, edge.poly)
    if (distance < tolerance) candidates.push({ edge, distance })
  }
  if (!candidates.length) return []
  // 只保留与最近线真正重叠的线（如正反向两条线），避免把附近平行线全算进来
  const minDistance = Math.min(...candidates.map((item) => item.distance))
  return candidates
    .filter((item) => item.distance <= minDistance + 0.02)
    .sort(
      (a, b) =>
        a.distance - b.distance ||
        (a.edge.code || a.edge.uuid).localeCompare(b.edge.code || b.edge.uuid, 'zh-CN'),
    )
    .map((item) => item.edge)
}

function hitTest(sx, sy) {
  const t = parsed.value
  if (!t) return null
  let best = null
  let bestDistance = 10
  for (const point of t.points) {
    const p = toScreen(point.x, point.y)
    const distance = Math.hypot(p.x - sx, p.y - sy)
    if (distance <= bestDistance) {
      bestDistance = distance
      best = { kind: 'point', item: point }
    }
  }
  if (best) return best

  const candidates = edgeCandidatesAt(sx, sy, 6)
  return candidates.length ? { kind: 'edge', item: candidates[0] } : null
}

function pickSelectionAt(sx, sy) {
  const t = parsed.value
  if (!t) return { selection: null, edgeIndex: 0, edgeTotal: 0 }
  let bestPoint = null
  let bestDistance = isMobileLayout.value ? 22 : 12
  for (const point of t.points) {
    const p = toScreen(point.x, point.y)
    const distance = Math.hypot(p.x - sx, p.y - sy)
    if (distance <= bestDistance) {
      bestDistance = distance
      bestPoint = point
    }
  }
  if (bestPoint) {
    return { selection: { kind: 'point', item: bestPoint }, edgeIndex: 0, edgeTotal: 0 }
  }

  const candidates = edgeCandidatesAt(sx, sy, isMobileLayout.value ? 14 : 8)
  if (!candidates.length) return { selection: null, edgeIndex: 0, edgeTotal: 0 }
  // 正反向重叠线距离相同，再次点击同一位置时依次切换
  let index = 0
  const current = selected.value?.kind === 'edge' ? selected.value.item : null
  const currentIndex = current ? candidates.indexOf(current) : -1
  if (currentIndex !== -1) index = (currentIndex + 1) % candidates.length
  return {
    selection: { kind: 'edge', item: candidates[index] },
    edgeIndex: index + 1,
    edgeTotal: candidates.length,
  }
}

function queueHover(sx, sy) {
  hoverPos = { sx, sy }
  if (hoverRaf) return
  hoverRaf = requestAnimationFrame(() => {
    hoverRaf = 0
    if (!pageAlive || !hoverPos) return
    if (measureMode.value) {
      const point = hitPointAt(hoverPos.sx, hoverPos.sy, isMobileLayout.value ? 24 : 16)
      hover.value = point ? { kind: 'point', item: point } : null
    } else {
      hover.value = hitTest(hoverPos.sx, hoverPos.sy)
    }
    if (canvasRef.value) {
      canvasRef.value.style.cursor = measureMode.value
        ? 'crosshair'
        : hover.value ? 'pointer' : dragState ? 'grabbing' : 'grab'
    }
    scheduleDraw()
  })
}

/* ─────────────────────────── 选择 / 搜索 ─────────────────────────── */

function polylineMidpoint(poly) {
  if (!poly?.length) return { x: 0, y: 0 }
  if (poly.length === 1) return poly[0]
  let total = 0
  const lengths = []
  for (let i = 1; i < poly.length; i += 1) {
    const len = Math.hypot(poly[i].x - poly[i - 1].x, poly[i].y - poly[i - 1].y)
    lengths.push(len)
    total += len
  }
  let remain = total / 2
  for (let i = 0; i < lengths.length; i += 1) {
    if (remain <= lengths[i] || i === lengths.length - 1) {
      const ratio = lengths[i] ? remain / lengths[i] : 0
      return {
        x: poly[i].x + (poly[i + 1].x - poly[i].x) * ratio,
        y: poly[i].y + (poly[i + 1].y - poly[i].y) * ratio,
      }
    }
    remain -= lengths[i]
  }
  return poly[poly.length - 1]
}

function selectItem(kind, item, focus = true) {
  selected.value = { kind, item }
  overlapCount.value = 0
  overlapIndex.value = 0
  if (focus) {
    if (kind === 'point') {
      centerOn(item.x, item.y)
    } else {
      const mid = polylineMidpoint(item.poly)
      centerOn(mid.x, mid.y)
    }
  }
  scheduleDraw()
}

function selectPointUuid(uuid) {
  const point = parsed.value?.pointByUuid?.get(rawValue(uuid))
  if (point) selectItem('point', point)
}

async function locateByGroundCode() {
  const text = rawValue(groundCodeInput.value).trim()
  if (!text) {
    message.warning('请输入地码')
    return
  }
  const currentCode = rawValue(parsed.value?.mapCode).trim().toUpperCase()
  const codeInfo = parseGroundCode(text, currentCode)
  if (!codeInfo.ok) {
    message.warning('地码格式无效，示例：0382390BB0369894')
    return
  }
  const wantedCode = rawValue(codeInfo.mapCode || currentCode).trim().toUpperCase()
  if (wantedCode && currentCode && wantedCode !== currentCode) {
    const file = mapFiles.value.find(
      (item) => rawValue(item.mapCode).trim().toUpperCase() === wantedCode,
    )
    if (!file) {
      message.warning(`地码属于地图 ${wantedCode}，当前没有可用地图`)
      return
    }
    await loadMap(file.id)
  }
  if (!parsed.value) {
    message.warning('地图尚未加载')
    return
  }
  const targetX = Number(codeInfo.x)
  const targetY = Number(codeInfo.y)
  let matchedPoint = null
  let bestDistance = 0.05
  for (const point of parsed.value.points) {
    const distance = Math.hypot(point.x - targetX, point.y - targetY)
    if (distance <= bestDistance) {
      bestDistance = distance
      matchedPoint = point
    }
  }
  const targetScale = Math.max(view.scale, 12)
  if (matchedPoint) {
    groundMarker.value = null
    selectItem('point', matchedPoint, false)
    centerOn(matchedPoint.x, matchedPoint.y, targetScale)
    message.success(`已定位地码 ${pointGroundCode(matchedPoint)}`)
  } else {
    groundMarker.value = { x: targetX, y: targetY, code: text }
    selected.value = null
    overlapCount.value = 0
    overlapIndex.value = 0
    centerOn(targetX, targetY, targetScale)
    message.success(
      `已定位地码位置 X ${formatMeters(targetX)} / Y ${formatMeters(targetY)} m`,
    )
  }
  scheduleDraw()
}

function openGroundScan() {
  // 在点击（用户手势）里解锁提示音，弹窗是异步组件，等它挂载就来不及了
  unlockScanAudio()
  groundScanShow.value = true
}

function onGroundScanDetected(payload) {
  const results = (payload?.results || []).filter((item) => item?.data)
  const currentCode = rawValue(parsed.value?.mapCode).trim().toUpperCase()
  const ground = results.find((item) => parseGroundCode(item.data, currentCode).ok)
  const code = String(ground?.data || payload?.text || results[0]?.data || '').trim()
  groundScanShow.value = false
  if (!code) return
  groundCodeInput.value = normalizeGroundCode(code, currentCode) || code
  locateByGroundCode()
}

/* ─────────────────────────── 属性 ─────────────────────────── */

function formatValue(value) {
  if (value === null || value === undefined || value === '') return '—'
  if (Array.isArray(value)) {
    if (!value.length) return '[]'
    if (value.every((item) => typeof item !== 'object')) return value.join(', ')
    return `${value.length} 项 · ${JSON.stringify(value)}`
  }
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

/** 把原始属性展开成 `group.key` 形式的键值对，便于查看全部字段 */
function flattenAttributes(raw, prefix = '', out = []) {
  if (!raw || typeof raw !== 'object') return out
  for (const [key, value] of Object.entries(raw)) {
    const label = prefix ? `${prefix}.${key}` : key
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      flattenAttributes(value, label, out)
    } else {
      out.push({ label, value: formatValue(value) })
    }
  }
  return out
}

const basicRows = computed(() => {
  const sel = selected.value
  const t = parsed.value
  if (!sel || !t) return []
  if (sel.kind === 'point') {
    const point = sel.item
    return [
      { label: '点编号', value: point.code || '—' },
      { label: '唯一标识', value: point.uuid || '—' },
      { label: '地码', value: pointGroundCode(point) },
      { label: '地图代码', value: t.mapCode || '—' },
      { label: '坐标 (mm)', value: `${point.xmm}, ${point.ymm}` },
      { label: '坐标 (m)', value: `X ${formatMeters(point.x)} / Y ${formatMeters(point.y)}` },
      { label: '元素代码', value: point.element || '—' },
      { label: '元素名称', value: elementLabel(point.element) },
      { label: '区域代码', value: rawValue(point.attr.areaCode) || '—' },
      { label: '虚拟点', value: Number(point.attr.virtualPoint) === 1 ? '是' : '否' },
      { label: '限高 (mm)', value: rawValue(point.attr.heightLimit) || '—' },
      { label: '外廓 (mm)', value: `${point.widthMm || '—'} × ${point.heightMm || '—'}` },
      { label: '关联线段', value: `${point.edgeCount} 条` },
    ]
  }
  const edge = sel.item
  const amrAttr = edge.raw?.amr?.attribute && typeof edge.raw.amr.attribute === 'object'
    ? edge.raw.amr.attribute
    : {}
  return [
    { label: '边编号', value: edge.code || '—' },
    { label: '唯一标识', value: edge.uuid || '—' },
    { label: '起点', value: `${edge.start.code || edge.start.uuid} (${edge.start.uuid})` },
    { label: '终点', value: `${edge.end.code || edge.end.uuid} (${edge.end.uuid})` },
    { label: '长度 (mm)', value: edge.lengthMm || '—' },
    { label: '长度 (m)', value: formatMeters(edge.distance) },
    {
      label: '方向',
      value: `${Number(edge.directionDeg || 0).toFixed(1)}°（${edge.start.code || edge.start.uuid} → ${edge.end.code || edge.end.uuid}）`,
    },
    { label: '曲线类型', value: rawValue(edge.attr.CurveType) || '—' },
    { label: '虚拟线', value: Number(edge.attr.virtualLine) === 1 ? '是' : '否' },
    { label: '控制点', value: `${edge.ctrlPoints.length} 个` },
    { label: '速度 (mm/s)', value: rawValue(amrAttr.speed) || '—' },
    { label: '允许通行', value: rawValue(amrAttr.allowPass) || '—' },
    { label: '无载具通行', value: rawValue(amrAttr.allowPassWithoutCarrier) || '—' },
  ]
})

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function buildArgumentIndex(data) {
  const nodes = new Map()
  const childrenByValue = new Map()
  let seq = 0
  const walk = (list, parentId, pathLabels) => {
    for (const node of Array.isArray(list) ? list : []) {
      if (!node || typeof node !== 'object') continue
      const id = rawValue(node.id)
      if (!id) continue
      const labels = [...pathLabels, rawValue(node.label) || id]
      nodes.set(id, { id, node, labels, order: seq })
      seq += 1
      if (parentId) {
        if (!childrenByValue.has(parentId)) childrenByValue.set(parentId, new Map())
        const valueKey = rawValue(node.value)
        if (valueKey) childrenByValue.get(parentId).set(valueKey, nodes.get(id))
      }
      walk(node.children, id, labels)
    }
  }
  walk(data?.nodeTree, '', [])
  const attrs = new Map()
  for (const item of Array.isArray(data?.attributes) ? data.attributes : []) {
    if (!item || typeof item !== 'object') continue
    const id = rawValue(item.id)
    if (id) attrs.set(id, item)
  }
  return { nodes, childrenByValue, attrs }
}

const argumentIndex = computed(() => buildArgumentIndex(mapArguments.value))

function childArgumentInfo(index, parentId, value) {
  return index.childrenByValue.get(parentId)?.get(rawValue(value)) || null
}

/** 按 RCS 地图参数的树结构，把点的/线的原始属性按分组和中文名称展开 */
function collectArgumentGroups(kind, raw) {
  const index = argumentIndex.value
  const isPoint = kind === 'point'
  const baseId = isPoint ? '1.1' : '2.1'
  const amrId = isPoint ? '1.2' : '2.2'
  const carrierId = isPoint ? '1.3' : '2.3'
  const businessId = isPoint ? '1.4' : ''
  const groups = new Map()

  const addLeaf = (prefix, key, value, fallbackLabel) => {
    if (!prefix) return
    const attrId = `${prefix}.${key}`
    const tailKey = key.includes('.') ? key.slice(key.lastIndexOf('.') + 1) : key
    let def = index.attrs.get(attrId)
    if (!def && key.includes('.')) {
      def = index.attrs.get(`${prefix}.${tailKey}`)
    }
    const label = def?.label || ATTRIBUTE_FALLBACK_LABELS[tailKey] || fallbackLabel || tailKey
    const group = groups.get(prefix) || { prefix, items: new Map() }
    group.items.set(attrId, {
      id: attrId,
      label,
      weight: Number(def?.weight ?? 0),
      value: formatValue(value),
    })
    groups.set(prefix, group)
  }

  const addObject = (prefix, obj, parentKey = '') => {
    if (!prefix) return
    for (const [key, value] of Object.entries(obj || {})) {
      const leafKey = parentKey ? `${parentKey}.${key}` : key
      if (isPlainObject(value)) addObject(prefix, value, leafKey)
      else addLeaf(prefix, leafKey, value, leafKey)
    }
  }

  const addSection = (prefix, section) => {
    if (!prefix || !isPlainObject(section)) return
    if (isPlainObject(section.attribute)) addObject(prefix, section.attribute)
    for (const [key, value] of Object.entries(section)) {
      if (key === 'attribute' || !isPlainObject(value)) continue
      const child = childArgumentInfo(index, prefix, key)
      if (child) {
        if (isPlainObject(value.attribute)) addObject(child.id, value.attribute)
        for (const [subKey, subValue] of Object.entries(value)) {
          if (subKey === 'attribute' || !isPlainObject(subValue)) continue
          const subChild = childArgumentInfo(index, child.id, subKey)
          if (subChild && isPlainObject(subValue.attribute)) {
            addObject(subChild.id, subValue.attribute)
          }
        }
      } else if (isPlainObject(value.attribute)) {
        addObject(prefix, value.attribute, key)
      } else {
        addObject(prefix, value, key)
      }
    }
  }

  for (const [topKey, topValue] of Object.entries(raw || {})) {
    if (!isPlainObject(topValue)) continue
    if (topKey === 'attribute') {
      addObject(baseId, topValue)
    } else if (topKey === 'amr') {
      addSection(amrId, topValue)
    } else if (topKey === 'carrier') {
      addSection(carrierId, topValue)
    } else if (topKey === 'business' && businessId) {
      for (const [code, conf] of Object.entries(topValue)) {
        const child = childArgumentInfo(index, businessId, code)
        const prefix = child?.id || `${businessId}.${code}`
        if (isPlainObject(conf?.attribute)) addObject(prefix, conf.attribute)
        else if (isPlainObject(conf)) addObject(prefix, conf)
      }
    }
  }

  const result = []
  for (const group of groups.values()) {
    const info = index.nodes.get(group.prefix)
    const rows = [...group.items.values()].sort((a, b) => {
      const diff = (Number(b.weight) || 0) - (Number(a.weight) || 0)
      if (diff !== 0) return diff
      return a.label.localeCompare(b.label, 'zh-CN')
    })
    if (rows.length) {
      result.push({
        prefix: group.prefix,
        label: info?.labels?.join(' / ') || group.prefix,
        order: info?.order ?? 9999,
        rows,
      })
    }
  }
  result.sort((a, b) => a.order - b.order || a.prefix.localeCompare(b.prefix, 'zh-CN'))
  return result
}

const attributeGroups = computed(() => {
  const sel = selected.value
  if (!sel) return []
  const groups = collectArgumentGroups(sel.kind, sel.item.raw)
  if (groups.length) return groups
  const seen = new Set()
  for (const row of basicRows.value) seen.add(row.label)
  const rows = flattenAttributes(sel.item.raw).filter((row) => !seen.has(row.label))
  return rows.length ? [{ prefix: 'raw', label: '完整属性', order: 0, rows }] : []
})

const prettyRaw = computed(() => {
  try {
    return JSON.stringify(selected.value?.item?.raw ?? null, null, 2)
  } catch {
    return ''
  }
})

const hoverText = computed(() => {
  if (measureMode.value) {
    const anchor = measureAnchor.value
    const prefix = measureKind.value === 'xy' ? 'X/Y 测量（显示 ΔX/ΔY）' : '距离测量'
    if (anchor) {
      return `${prefix}：起点 ${pointCaption(anchor)}，点击终点点位（仅支持点位，不支持线段）`
    }
    return `${prefix}：点击起点点位（点到点，仅支持点位，不支持线段）`
  }
  const h = hover.value
  if (!h) {
    if (!parsed.value) return '未加载地图'
    return '滚轮/双指缩放 · 拖动平移 · 点击点或线查看属性'
  }
  if (h.kind === 'point') {
    const point = h.item
    return `点 ${point.code || point.uuid} · 地码 ${pointGroundCode(point)} · ${elementLabel(point.element)} · X ${formatMeters(point.x)} / Y ${formatMeters(point.y)} m`
  }
  const edge = h.item
  return `线 ${edge.code || edge.uuid} · ${edge.start.code || edge.start.uuid} → ${edge.end.code || edge.end.uuid} · ${formatMeters(edge.distance)} m · 方向 ${Number(edge.directionDeg || 0).toFixed(1)}°`
})

/* ─────────────────────────── 绘制 ─────────────────────────── */

function scheduleDraw() {
  if (!pageAlive || rafId) return
  rafId = requestAnimationFrame(() => {
    rafId = 0
    draw()
  })
}

function edgeVisible(edge, bounds) {
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  for (const point of edge.poly) {
    if (point.x < minX) minX = point.x
    if (point.x > maxX) maxX = point.x
    if (point.y < minY) minY = point.y
    if (point.y > maxY) maxY = point.y
  }
  return maxX >= bounds.minX && minX <= bounds.maxX && maxY >= bounds.minY && minY <= bounds.maxY
}

function drawAreas(ctx) {
  const t = parsed.value
  for (const area of t.areas) {
    ctx.fillStyle = area.color || DEFAULT_AREA_COLOR
    for (const rect of area.rects) {
      const tl = toScreen(rect.minX, rect.maxY)
      const br = toScreen(rect.maxX, rect.minY)
      const width = br.x - tl.x
      const height = br.y - tl.y
      if (width < 0.5 || height < 0.5) continue
      ctx.fillRect(tl.x, tl.y, width, height)
    }
  }
}

function drawEdges(ctx) {
  const t = parsed.value
  const colors = palette.value
  const bounds = viewBounds()
  ctx.beginPath()
  for (const edge of t.edges) {
    if (!edgeVisible(edge, bounds)) continue
    const first = toScreen(edge.poly[0].x, edge.poly[0].y)
    ctx.moveTo(first.x, first.y)
    for (let i = 1; i < edge.poly.length; i += 1) {
      const point = toScreen(edge.poly[i].x, edge.poly[i].y)
      ctx.lineTo(point.x, point.y)
    }
  }
  ctx.strokeStyle = colors.edge
  ctx.lineWidth = 1
  ctx.lineJoin = 'round'
  ctx.lineCap = 'round'
  ctx.stroke()

  // 高亮的线单独绘制，避免混在批量路径里
  const hoverEdge = hover.value?.kind === 'edge' ? hover.value.item : null
  const selectedEdge = selected.value?.kind === 'edge' ? selected.value.item : null
  for (const [edge, color, width] of [
    [hoverEdge, colors.edgeHover, 2.5],
    [selectedEdge, colors.edgeSelected, 3.5],
  ]) {
    if (!edge) continue
    ctx.beginPath()
    const first = toScreen(edge.poly[0].x, edge.poly[0].y)
    ctx.moveTo(first.x, first.y)
    for (let i = 1; i < edge.poly.length; i += 1) {
      const point = toScreen(edge.poly[i].x, edge.poly[i].y)
      ctx.lineTo(point.x, point.y)
    }
    ctx.strokeStyle = color
    ctx.lineWidth = width
    ctx.stroke()
  }
}

function drawPoints(ctx) {
  const t = parsed.value
  const bounds = viewBounds()
  const hoverPoint = hover.value?.kind === 'point' ? hover.value.item : null
  const selectedPoint = selected.value?.kind === 'point' ? selected.value.item : null

  for (const point of t.points) {
    if (
      point.x < bounds.minX || point.x > bounds.maxX ||
      point.y < bounds.minY || point.y > bounds.maxY
    ) continue
    // 普通点数量大，缩小到一定程度后隐藏；选中/悬停的点始终绘制
    const highlighted = point === selectedPoint || point === hoverPoint
    if (!highlighted && !shouldDrawElement(point)) continue

    const p = toScreen(point.x, point.y)
    const iconSize = elementIconSize(point)
    const meta = elementMeta(point.element)
    const img = iconCache.get(meta.icon)
    const drawAsImage = Boolean(img) && (String(point.element) === '20' ? iconSize >= 3 : true)
    if (drawAsImage) {
      // 特殊元素加浅色底，避免透明 PNG 在白色背景上看不清
      if (String(point.element) !== '16') {
        ctx.beginPath()
        ctx.arc(p.x, p.y, iconSize * 0.62, 0, Math.PI * 2)
        ctx.fillStyle = palette.value.iconBg
        ctx.fill()
      }
      ctx.drawImage(img, p.x - iconSize / 2, p.y - iconSize / 2, iconSize, iconSize)
    } else {
      // 图片未加载完成时先用彩色圆点占位
      ctx.beginPath()
      ctx.arc(p.x, p.y, Math.max(1.8, iconSize / 2), 0, Math.PI * 2)
      ctx.fillStyle = meta.color
      ctx.fill()
    }
  }

  for (const [point, color, extra] of [
    [hoverPoint, palette.value.edgeHover, 4],
    [selectedPoint, palette.value.edgeSelected, 7],
  ]) {
    if (!point) continue
    const p = toScreen(point.x, point.y)
    const ring = elementIconSize(point) / 2 + extra
    ctx.beginPath()
    ctx.arc(p.x, p.y, ring, 0, Math.PI * 2)
    ctx.strokeStyle = color
    ctx.lineWidth = 2
    ctx.stroke()
  }

  // 选中对象标签（屏幕像素字号，不随地图缩放变化）
  if (hoverPoint && hoverPoint !== selectedPoint) {
    const p = toScreen(hoverPoint.x, hoverPoint.y)
    drawLabel(
      ctx,
      `${hoverPoint.code || hoverPoint.uuid} · ${pointGroundCode(hoverPoint)}`,
      p.x + 10,
      p.y - 24,
    )
  }
  if (selectedPoint) {
    const p = toScreen(selectedPoint.x, selectedPoint.y)
    drawLabel(ctx, `地码：${pointGroundCode(selectedPoint)}`, p.x + 10, p.y - 24)
  }
  const selectedEdge = selected.value?.kind === 'edge' ? selected.value.item : null
  if (selectedEdge) {
    const mid = polylineMidpoint(selectedEdge.poly)
    const p = toScreen(mid.x, mid.y)
    const suffix = overlapCount.value > 1
      ? `（${overlapIndex.value}/${overlapCount.value}）`
      : ''
    drawLabel(
      ctx,
      `线 ${selectedEdge.code || selectedEdge.uuid}${suffix}`,
      p.x + 10,
      p.y - 24,
    )
  }
}

function drawEdgeDirections(ctx) {
  const t = parsed.value
  const bounds = viewBounds()
  const hoverEdge = hover.value?.kind === 'edge' ? hover.value.item : null
  const selectedEdge = selected.value?.kind === 'edge' ? selected.value.item : null

  const drawArrow = (edge, color, arrowSize, highlighted = false) => {
    if (!edge || edge.poly.length < 2) return
    const screen = edge.poly.map((point) => toScreen(point.x, point.y))
    const segmentLengths = []
    let total = 0
    for (let i = 1; i < screen.length; i += 1) {
      const len = Math.hypot(
        screen[i].x - screen[i - 1].x,
        screen[i].y - screen[i - 1].y,
      )
      segmentLengths.push(len)
      total += len
    }
    if (total < (highlighted ? 5 : arrowSize * 2.4)) return
    const size = highlighted
      ? Math.min(arrowSize, Math.max(3.5, total * 0.32))
      : arrowSize
    // 箭头放在靠近终点一侧，并给终点留出少量间距
    let remain = total - Math.max(8, Math.min(total * 0.25, 28))
    let segmentIndex = 1
    while (
      segmentIndex < screen.length - 1 &&
      remain > segmentLengths[segmentIndex - 1]
    ) {
      remain -= segmentLengths[segmentIndex - 1]
      segmentIndex += 1
    }
    const a = screen[segmentIndex - 1]
    const b = screen[segmentIndex]
    const segLen = segmentLengths[segmentIndex - 1] || 1
    const ratio = Math.min(1, Math.max(0, remain / segLen))
    const mx = a.x + (b.x - a.x) * ratio
    const my = a.y + (b.y - a.y) * ratio
    ctx.save()
    ctx.translate(mx, my)
    ctx.rotate(Math.atan2(b.y - a.y, b.x - a.x))
    ctx.beginPath()
    ctx.moveTo(size, 0)
    ctx.lineTo(-size * 0.78, size * 0.62)
    ctx.lineTo(-size * 0.34, 0)
    ctx.lineTo(-size * 0.78, -size * 0.62)
    ctx.closePath()
    ctx.fillStyle = color
    ctx.fill()
    ctx.restore()
  }

  if (view.scale >= 2.2) {
    for (const edge of t.edges) {
      if (edge === hoverEdge || edge === selectedEdge) continue
      if (!edgeVisible(edge, bounds)) continue
      drawArrow(edge, palette.value.edgeDir, 5)
    }
  }
  if (hoverEdge && edgeVisible(hoverEdge, bounds)) {
    drawArrow(hoverEdge, palette.value.edgeHover, 7.5, true)
  }
  if (selectedEdge && edgeVisible(selectedEdge, bounds)) {
    drawArrow(selectedEdge, palette.value.edgeSelected, 9, true)
  }
}

function drawMeasurements(ctx) {
  const color = palette.value.measure
  const xyMode = measureKind.value === 'xy'
  for (const item of measurements.value) {
    const a = toScreen(item.start.xmm / MM_PER_M, item.start.ymm / MM_PER_M)
    const b = toScreen(item.end.xmm / MM_PER_M, item.end.ymm / MM_PER_M)
    const dx = item.end.xmm - item.start.xmm
    const dy = item.end.ymm - item.start.ymm
    const distanceMm = Math.round(Math.hypot(dx, dy))
    ctx.save()
    if (xyMode) {
      // X/Y 模式：以直角折线分别展示 X、Y 分量，斜线保留总距离
      const corner = { x: b.x, y: a.y }
      ctx.strokeStyle = color
      ctx.lineWidth = 2
      ctx.setLineDash([7, 5])
      ctx.beginPath()
      ctx.moveTo(a.x, a.y)
      ctx.lineTo(corner.x, corner.y)
      ctx.lineTo(b.x, b.y)
      ctx.stroke()
      ctx.setLineDash([3, 4])
      ctx.globalAlpha = 0.45
      ctx.beginPath()
      ctx.moveTo(a.x, a.y)
      ctx.lineTo(b.x, b.y)
      ctx.stroke()
      ctx.globalAlpha = 1
      ctx.setLineDash([])
      // 直角标记
      const sx = Math.sign(b.x - a.x) || 1
      const sy = Math.sign(b.y - a.y) || 1
      const leg = Math.min(10, Math.abs(b.x - a.x), Math.abs(b.y - a.y))
      if (leg > 2) {
        ctx.beginPath()
        ctx.moveTo(corner.x - sx * leg, corner.y)
        ctx.lineTo(corner.x - sx * leg, corner.y + sy * leg)
        ctx.lineTo(corner.x, corner.y + sy * leg)
        ctx.strokeStyle = color
        ctx.lineWidth = 1
        ctx.stroke()
      }
      for (const p of [a, b]) {
        ctx.beginPath()
        ctx.arc(p.x, p.y, 4.5, 0, Math.PI * 2)
        ctx.fillStyle = palette.value.bg
        ctx.fill()
        ctx.strokeStyle = color
        ctx.lineWidth = 2
        ctx.stroke()
      }
      const hMid = { x: (a.x + corner.x) / 2, y: (a.y + corner.y) / 2 }
      drawLabel(ctx, `ΔX ${signedMm(dx)} mm`, hMid.x + 8, hMid.y - 24, {
        bg: palette.value.measureBg,
        fg: color,
        border: color,
      })
      const vMid = { x: (corner.x + b.x) / 2, y: (corner.y + b.y) / 2 }
      drawLabel(ctx, `ΔY ${signedMm(dy)} mm`, vMid.x + 8, vMid.y - 10, {
        bg: palette.value.measureBg,
        fg: color,
        border: color,
      })
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
      drawLabel(ctx, `${distanceMm} mm`, mid.x + 8, mid.y + 6, {
        bg: palette.value.measureBg,
        fg: color,
      })
    } else {
      ctx.setLineDash([7, 5])
      ctx.strokeStyle = color
      ctx.lineWidth = 2
      ctx.beginPath()
      ctx.moveTo(a.x, a.y)
      ctx.lineTo(b.x, b.y)
      ctx.stroke()
      ctx.setLineDash([])
      for (const p of [a, b]) {
        ctx.beginPath()
        ctx.arc(p.x, p.y, 4.5, 0, Math.PI * 2)
        ctx.fillStyle = palette.value.bg
        ctx.fill()
        ctx.strokeStyle = color
        ctx.lineWidth = 2
        ctx.stroke()
      }
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
      drawLabel(ctx, `${distanceMm} mm`, mid.x + 8, mid.y - 24, {
        bg: palette.value.measureBg,
        fg: color,
        border: color,
      })
    }
    ctx.restore()
  }
  if (measureMode.value && measureAnchor.value) {
    const anchor = measureAnchor.value
    const p = toScreen(anchor.x, anchor.y)
    ctx.beginPath()
    ctx.arc(p.x, p.y, 10, 0, Math.PI * 2)
    ctx.strokeStyle = color
    ctx.lineWidth = 2.5
    ctx.stroke()
  }
}

function drawLabel(ctx, text, x, y, options = {}) {
  const h = 20
  const bg = options.bg || palette.value.labelBg
  const fg = options.fg || palette.value.label
  ctx.font = '600 12px system-ui, -apple-system, Segoe UI, sans-serif'
  const width = ctx.measureText(text).width + 12
  const left = Math.max(4, Math.min(size.w - width - 4, x))
  const top = Math.max(4, Math.min(size.h - h - 4, y))
  ctx.fillStyle = bg
  ctx.fillRect(left, top, width, h)
  if (options.border) {
    ctx.strokeStyle = options.border
    ctx.lineWidth = 1
    ctx.strokeRect(left + 0.5, top + 0.5, width - 1, h - 1)
  }
  ctx.fillStyle = fg
  ctx.textAlign = 'left'
  ctx.textBaseline = 'top'
  ctx.fillText(text, left + 6, top + 4)
}

function viewBounds() {
  const tl = toWorld(0, 0)
  const br = toWorld(size.w, size.h)
  return { minX: tl.x, maxX: br.x, minY: br.y, maxY: tl.y }
}

function gridStep() {
  const steps = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200]
  for (const step of steps) {
    if (step * view.scale >= 70) return step
  }
  return 500
}

function drawGrid(ctx) {
  const c = palette.value
  const { w, h } = size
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

function drawGroundMarker(ctx) {
  const marker = groundMarker.value
  if (!marker) return
  const p = toScreen(marker.x, marker.y)
  ctx.save()
  ctx.strokeStyle = palette.value.ground
  ctx.lineWidth = 2
  ctx.beginPath()
  ctx.arc(p.x, p.y, 8, 0, Math.PI * 2)
  ctx.stroke()
  ctx.beginPath()
  ctx.moveTo(p.x - 14, p.y)
  ctx.lineTo(p.x + 14, p.y)
  ctx.moveTo(p.x, p.y - 14)
  ctx.lineTo(p.x, p.y + 14)
  ctx.stroke()
  drawLabel(ctx, `地码 ${marker.code}`, p.x + 12, p.y - 28, {
    bg: palette.value.measureBg,
    fg: palette.value.groundFg,
    border: palette.value.ground,
  })
  ctx.restore()
}

function draw() {
  const canvas = canvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(size.dpr, 0, 0, size.dpr, 0, 0)
  const c = palette.value
  ctx.fillStyle = c.bg
  ctx.fillRect(0, 0, size.w, size.h)
  const t = parsed.value
  if (!t) return
  drawGrid(ctx)
  drawAreas(ctx)
  drawEdges(ctx)
  drawEdgeDirections(ctx)
  drawPoints(ctx)
  drawMeasurements(ctx)
  drawGroundMarker(ctx)
}

/* ─────────────────────────── 交互 ─────────────────────────── */

function canvasPoint(event) {
  const rect = canvasRef.value?.getBoundingClientRect()
  if (!rect) return { x: 0, y: 0 }
  return { x: event.clientX - rect.left, y: event.clientY - rect.top }
}

function setCanvasCursor(cursor = null) {
  if (!canvasRef.value) return
  if (cursor) {
    canvasRef.value.style.cursor = cursor
    return
  }
  if (measureMode.value) {
    canvasRef.value.style.cursor = 'crosshair'
    return
  }
  canvasRef.value.style.cursor = dragState ? 'grabbing' : hover.value ? 'pointer' : 'grab'
}

function updatePinchStart() {
  const points = [...activePointers.values()]
  if (points.length < 2) return
  const [a, b] = points
  const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
  pinchState = {
    startDist: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)),
    startScale: view.scale,
    world: toWorld(mid.x, mid.y),
  }
}

function updatePinch() {
  if (!pinchState) return
  const points = [...activePointers.values()]
  if (points.length < 2) return
  const [a, b] = points
  const dist = Math.max(1, Math.hypot(a.x - b.x, a.y - b.y))
  const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
  const scale = clampScale(pinchState.startScale * (dist / pinchState.startDist))
  view.scale = scale
  view.cx = pinchState.world.x - (mid.x - size.w / 2) / scale
  view.cy = pinchState.world.y - (size.h / 2 - mid.y) / scale
  scheduleDraw()
}

function handleTapAt(p) {
  if (measureMode.value) {
    const point = hitPointAt(p.x, p.y, isMobileLayout.value ? 24 : 16)
    if (point) addMeasurementPoint(point)
    return
  }
  const result = pickSelectionAt(p.x, p.y)
  selected.value = result.selection
  overlapCount.value = result.edgeTotal
  overlapIndex.value = result.edgeIndex
  if (isMobileLayout.value && result.selection) panelOpen.value = true
  scheduleDraw()
}

function onPointerDown(event) {
  if (event.pointerType === 'mouse' && event.button !== 0) return
  const p = canvasPoint(event)
  activePointers.set(event.pointerId, {
    x: p.x,
    y: p.y,
    clientX: event.clientX,
    clientY: event.clientY,
  })
  canvasRef.value?.setPointerCapture?.(event.pointerId)
  if (activePointers.size === 1) {
    pointerDownAt = p
    dragState = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      cx: view.cx,
      cy: view.cy,
      moved: false,
    }
    pinchState = null
    setCanvasCursor('grabbing')
  } else {
    // 第二根手指按下：进入双指缩放，取消拖动与点击
    dragState = null
    pointerDownAt = null
    hover.value = null
    pinchState = null
    updatePinchStart()
    scheduleDraw()
  }
}

function onPointerMove(event) {
  if (!activePointers.has(event.pointerId)) {
    if (event.pointerType === 'mouse') {
      const p = canvasPoint(event)
      queueHover(p.x, p.y)
    }
    return
  }
  const p = canvasPoint(event)
  activePointers.set(event.pointerId, {
    x: p.x,
    y: p.y,
    clientX: event.clientX,
    clientY: event.clientY,
  })
  if (activePointers.size >= 2) {
    updatePinch()
    return
  }
  if (dragState && dragState.pointerId === event.pointerId) {
    const dx = event.clientX - dragState.startX
    const dy = event.clientY - dragState.startY
    if (Math.abs(dx) + Math.abs(dy) > 3) dragState.moved = true
    if (dragState.moved) {
      view.cx = dragState.cx - dx / view.scale
      view.cy = dragState.cy + dy / view.scale
      scheduleDraw()
    }
    return
  }
  if (event.pointerType === 'mouse') queueHover(p.x, p.y)
}

function onPointerUp(event) {
  const wasPinching = activePointers.size >= 2 || Boolean(pinchState)
  activePointers.delete(event.pointerId)
  canvasRef.value?.releasePointerCapture?.(event.pointerId)

  if (wasPinching) {
    pinchState = null
    if (activePointers.size >= 2) {
      updatePinchStart()
      return
    }
    if (activePointers.size === 1) {
      // 松开一根手指后，剩余手指继续拖动但不触发点击
      const [pointerId, pointer] = activePointers.entries().next().value
      dragState = {
        pointerId,
        startX: pointer.clientX,
        startY: pointer.clientY,
        cx: view.cx,
        cy: view.cy,
        moved: true,
      }
      pointerDownAt = null
    } else {
      dragState = null
      pointerDownAt = null
    }
    setCanvasCursor()
    return
  }

  if (!dragState || dragState.pointerId !== event.pointerId) {
    pointerDownAt = null
    setCanvasCursor()
    return
  }
  const moved = dragState.moved
  const downAt = pointerDownAt
  dragState = null
  pointerDownAt = null
  setCanvasCursor()
  if (!moved && downAt) handleTapAt(downAt)
}

function onPointerCancel(event) {
  activePointers.delete(event.pointerId)
  pinchState = null
  dragState = null
  pointerDownAt = null
  hover.value = null
  setCanvasCursor()
  scheduleDraw()
}

function onPointerLeave(event) {
  if (dragState || pinchState || activePointers.size > 0) return
  if (event?.pointerType && event.pointerType !== 'mouse') return
  hover.value = null
  hoverPos = null
  scheduleDraw()
}

function onWheel(event) {
  const p = canvasPoint(event)
  const before = toWorld(p.x, p.y)
  const factor = Math.exp(-event.deltaY * 0.0015)
  view.scale = clampScale(view.scale * factor)
  const after = toWorld(p.x, p.y)
  view.cx += before.x - after.x
  view.cy += before.y - after.y
  scheduleDraw()
}

function onKeyDown(event) {
  if (event.key === 'Escape') {
    if (panelOpen.value && isMobileLayout.value) {
      panelOpen.value = false
      return
    }
    if (measureAnchor.value) {
      measureAnchor.value = null
      scheduleDraw()
      return
    }
    if (measureMode.value) {
      measureMode.value = false
      setCanvasCursor()
      scheduleDraw()
      return
    }
    selected.value = null
    overlapCount.value = 0
    overlapIndex.value = 0
    scheduleDraw()
  }
}

/* ─────────────────────────── 尺寸 / 生命周期 ─────────────────────────── */

function syncSize() {
  const el = wrapRef.value
  const canvas = canvasRef.value
  if (!el || !canvas) return
  const dpr = window.devicePixelRatio || 1
  const w = Math.max(1, Math.round(el.clientWidth))
  const h = Math.max(1, Math.round(el.clientHeight))
  const bw = Math.round(w * dpr)
  const bh = Math.round(h * dpr)
  const changed = w !== size.w || h !== size.h || dpr !== size.dpr
  size.w = w
  size.h = h
  size.dpr = dpr
  if (canvas.width !== bw) canvas.width = bw
  if (canvas.height !== bh) canvas.height = bh
  canvas.style.width = `${w}px`
  canvas.style.height = `${h}px`
  if (changed) scheduleDraw()
}

watch(darkMode, () => scheduleDraw())
watch(measureKind, (value) => {
  try {
    localStorage.setItem(MEASURE_KIND_KEY, value)
  } catch {
    /* 本地存储不可用时仅当前页面生效 */
  }
  scheduleDraw()
})

onMounted(async () => {
  observer = new ResizeObserver(() => syncSize())
  if (wrapRef.value) observer.observe(wrapRef.value)
  window.addEventListener('keydown', onKeyDown)
  syncMobileLayout()
  if (mobileQuery?.addEventListener) mobileQuery.addEventListener('change', syncMobileLayout)
  else if (mobileQuery?.addListener) mobileQuery.addListener(syncMobileLayout)
  await nextTick()
  syncSize()
  preloadElementIcons()
  loadElementNames()
  loadMapArguments()
  await loadMapList()
})

onBeforeUnmount(() => {
  pageAlive = false
  if (rafId) cancelAnimationFrame(rafId)
  if (hoverRaf) cancelAnimationFrame(hoverRaf)
  observer?.disconnect()
  window.removeEventListener('keydown', onKeyDown)
  if (mobileQuery?.removeEventListener) mobileQuery.removeEventListener('change', syncMobileLayout)
  else if (mobileQuery?.removeListener) mobileQuery.removeListener(syncMobileLayout)
})
</script>

<template>
  <div class="map-page" :class="{ 'is-dark': darkMode }" data-no-pull-refresh>
    <NCard :bordered="false" size="small">
      <template #header>
        <div class="header-row">
          <span class="title">拓扑地图</span>
          <NTag v-if="parsed" size="small" :bordered="false" type="info">
            地图代码 {{ parsed.mapCode || '-' }} · 版本 {{ parsed.version || '-' }}
          </NTag>
          <NTag
            size="small"
            :bordered="false"
            :type="mapSource === 'rcs4' ? 'success' : mapSource === 'cache' ? 'warning' : 'default'"
          >
            {{ mapSource === 'rcs4' ? 'RCS 实时' : mapSource === 'cache' ? '离线缓存' : '未连接' }}
          </NTag>
          <NTag size="small" :bordered="false">点 {{ parsed?.points.length ?? 0 }}</NTag>
          <NTag size="small" :bordered="false">线 {{ parsed?.edges.length ?? 0 }}</NTag>
          <NTag v-if="parsed?.areas.length" size="small" :bordered="false">
            区域 {{ parsed.areas.length }}
          </NTag>
        </div>
      </template>

      <div class="toolbar">
        <div class="toolbar-group">
          <span class="tool-label">地图</span>
          <NSelect
            v-model:value="currentMapId"
            class="map-select"
            size="small"
            placeholder="选择地图"
            :options="mapFiles.map((file) => ({ label: file.name, value: file.id }))"
            @update:value="loadMap"
          />
          <NButton size="small" :loading="loading" @click="loadMapList">刷新</NButton>
        </div>
        <div class="toolbar-group">
          <NButton size="small" @click="fitView">{{ isMobileLayout ? '适应' : '适应视图' }}</NButton>
          <span class="tool-label">测量模式</span>
          <NSelect
            v-model:value="measureKind"
            class="measure-mode-select"
            size="small"
            :options="measureKindOptions"
          />
          <NButton
            size="small"
            :type="measureMode ? 'primary' : 'default'"
            @click="toggleMeasureMode"
          >
            {{ measureMode ? '结束测量' : measureKind === 'xy' ? 'X/Y 测量' : '距离测量' }}
          </NButton>
          <NButton v-if="measurements.length" size="small" @click="clearMeasurements">
            {{ isMobileLayout ? '清除' : '清除测量' }} ({{ measurements.length }})
          </NButton>
        </div>
        <div class="toolbar-group toolbar-ground">
          <NInput
            v-model:value="groundCodeInput"
            class="ground-input"
            size="small"
            clearable
            placeholder="输入地码定位，如 0382390BB0369894"
            @keyup.enter="locateByGroundCode"
          />
          <NButton size="small" @click="locateByGroundCode">地码定位</NButton>
          <NButton size="small" secondary @click="openGroundScan">相机扫描</NButton>
        </div>
      </div>

      <NAlert
        v-if="mapSource === 'cache'"
        type="info"
        :bordered="false"
        class="source-alert"
      >
        当前 RCS 不可达，正在查看本地缓存地图（{{ mapFiles.length }} 张）。
        {{ sourceError }}
      </NAlert>
      <NAlert
        v-else-if="sourceError && mapSource === 'rcs4'"
        type="warning"
        :bordered="false"
        class="source-alert"
      >
        {{ sourceError }}
      </NAlert>

      <div class="viewer">
        <div ref="wrapRef" class="canvas-wrap">
          <canvas
            ref="canvasRef"
            @pointerdown="onPointerDown"
            @pointermove="onPointerMove"
            @pointerup="onPointerUp"
            @pointercancel="onPointerCancel"
            @pointerleave="onPointerLeave"
            @wheel.prevent="onWheel"
          />
          <div class="canvas-hint">{{ hoverText }}</div>
          <button
            v-if="isMobileLayout && !panelOpen && parsed"
            type="button"
            class="panel-fab"
            @click="panelOpen = true"
          >
            属性<span v-if="selected" class="panel-fab-dot" />
          </button>
          <!-- NSpin 无默认插槽时 show 不会隐藏图标，必须配合 v-if 使用 -->
          <NSpin v-if="loading" :show="true" class="loading-mask" />
        </div>

        <div
          v-if="isMobileLayout && panelOpen"
          class="sheet-backdrop"
          @click="panelOpen = false"
        />
        <aside class="prop-panel" :class="{ open: panelOpen }">
          <div class="panel-grip" />
          <div class="panel-head">
            <span class="panel-title">属性</span>
            <NTag v-if="selected" size="tiny" :bordered="false" type="warning">
              {{ selected.kind === 'point' ? '点' : '线' }}
            </NTag>
            <span v-if="selected" class="panel-code mono">
              {{ selected.item.code || selected.item.uuid }}
            </span>
            <button
              v-if="isMobileLayout"
              type="button"
              class="panel-close"
              @click="panelOpen = false"
            >
              收起
            </button>
          </div>

          
          <div v-if="selected" class="prop-body">
            <div class="kv-list">
              <div v-for="row in basicRows" :key="row.label" class="kv-row">
                <span class="kv-key">{{ row.label }}</span>
                <span class="kv-value mono">{{ row.value }}</span>
              </div>
            </div>

            <div v-if="selected.kind === 'edge'" class="quick-links">
              <NButton size="tiny" secondary @click="selectPointUuid(selected.item.start.uuid)">
                查看起点
              </NButton>
              <NButton size="tiny" secondary @click="selectPointUuid(selected.item.end.uuid)">
                查看终点
              </NButton>
            </div>
            <div v-if="selected.kind === 'edge' && overlapCount > 1" class="overlap-note">
              当前位置有 {{ overlapCount }} 条重叠线，再次点击地图可切换（当前 {{ overlapIndex }}/{{ overlapCount }}）
            </div>

            <div class="section-title">完整属性</div>
            <div v-for="group in attributeGroups" :key="group.prefix" class="arg-group">
              <div class="arg-group-title">{{ group.label }}</div>
              <div class="kv-list">
                <div v-for="row in group.rows" :key="row.id || row.label" class="kv-row">
                  <span class="kv-key">{{ row.label }}</span>
                  <span class="kv-value mono">{{ row.value }}</span>
                </div>
              </div>
            </div>

            <details class="raw-box">
              <summary>原始 JSON</summary>
              <pre>{{ prettyRaw }}</pre>
            </details>
          </div>

          <div v-else class="prop-empty">
            <div class="empty-title">{{ parsed ? (parsed.mapCode || parsed.label) : '未加载地图' }}</div>
            <p class="empty-desc">点击地图上的点或线查看属性（线方向箭头靠近终点，点击点位显示地码），也可以输入地码定位站点。</p>
            <div v-if="parsed" class="summary">
              <div class="summary-row"><span>来源</span><b>{{ parsed.label }}</b></div>
              <div class="summary-row"><span>点数量</span><b>{{ parsed.points.length }}</b></div>
              <div class="summary-row"><span>线数量</span><b>{{ parsed.edges.length }}</b></div>
              <div class="summary-row"><span>区域数量</span><b>{{ parsed.areas.length }}</b></div>
              <div v-if="parsed.dangling" class="summary-row">
                <span>悬空线段</span><b>{{ parsed.dangling }}</b>
              </div>
            </div>
          </div>
        </aside>
      </div>
    </NCard>

    <DmCameraScanner
      v-if="groundScanShow"
      v-model:show="groundScanShow"
      title="扫描地码"
      :formats="['DATA_MATRIX', 'QR_CODE']"
      @detected="onGroundScanDetected"
    />
  </div>
</template>

<style scoped>
.map-page {
  min-height: 100vh;
  padding: 12px;
  box-sizing: border-box;
}

.header-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.title {
  font-size: 16px;
  font-weight: 600;
  margin-right: 4px;
}

.toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}

.toolbar-group {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.toolbar-ground {
  margin-left: auto;
}

.tool-label {
  font-size: 12px;
  opacity: 0.75;
}

.map-select {
  width: 220px;
}

.measure-mode-select {
  width: 112px;
}

.ground-input {
  width: 250px;
}

.source-alert {
  margin-bottom: 10px;
}

.viewer {
  display: flex;
  gap: 12px;
  min-height: 0;
  height: calc(100vh - 210px);
}

.canvas-wrap {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid rgba(148, 163, 184, 0.28);
  background: #ffffff;
}

.map-page.is-dark .canvas-wrap {
  background: #0f141a;
}

.map-page.is-dark .arg-group-title {
  color: #7dd3fc;
  border-bottom-color: rgba(56, 189, 248, 0.3);
}

.map-page.is-dark .raw-box pre {
  background: rgba(255, 255, 255, 0.06);
}

.canvas-wrap canvas {
  display: block;
  touch-action: none;
  cursor: grab;
}

.canvas-hint {
  position: absolute;
  left: 10px;
  bottom: 10px;
  max-width: calc(100% - 20px);
  padding: 5px 8px;
  border-radius: 6px;
  background: rgba(15, 23, 42, 0.72);
  color: #e2e8f0;
  font-size: 12px;
  line-height: 1.4;
  pointer-events: none;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.loading-mask {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}

.prop-panel {
  flex: 0 0 340px;
  width: 340px;
  min-width: 280px;
  max-width: 42%;
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-radius: 8px;
  border: 1px solid rgba(148, 163, 184, 0.28);
  padding: 10px;
  box-sizing: border-box;
  overflow: hidden;
}

.panel-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.22);
  flex: 0 0 auto;
}

.panel-title {
  font-weight: 600;
  font-size: 13px;
}

.panel-code {
  margin-left: auto;
  font-size: 12px;
  opacity: 0.8;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.prop-body,
.prop-empty {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding-top: 8px;
}

.kv-list {
  display: flex;
  flex-direction: column;
}

.kv-row {
  display: grid;
  grid-template-columns: minmax(86px, 40%) 1fr;
  gap: 8px;
  padding: 3px 0;
  border-bottom: 1px dashed rgba(148, 163, 184, 0.16);
  font-size: 12px;
  line-height: 1.5;
}

.kv-key {
  opacity: 0.72;
}

.kv-value {
  word-break: break-all;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.section-title {
  margin: 12px 0 4px;
  font-size: 12px;
  font-weight: 600;
  opacity: 0.8;
}

.arg-group {
  margin-bottom: 8px;
}

.arg-group-title {
  margin: 8px 0 3px;
  padding-bottom: 3px;
  font-size: 12px;
  font-weight: 600;
  color: #0369a1;
  border-bottom: 1px solid rgba(2, 132, 199, 0.22);
}

.quick-links {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}

.overlap-note {
  margin-top: 6px;
  padding: 5px 8px;
  border-radius: 6px;
  background: rgba(245, 158, 11, 0.12);
  color: #b45309;
  font-size: 12px;
  line-height: 1.5;
}

.map-page.is-dark .overlap-note {
  color: #fcd34d;
  background: rgba(245, 158, 11, 0.16);
}

.raw-box {
  margin-top: 12px;
  font-size: 12px;
}

.raw-box summary {
  cursor: pointer;
  opacity: 0.8;
}

.raw-box pre {
  max-height: 240px;
  overflow: auto;
  margin: 6px 0 0;
  padding: 8px;
  border-radius: 6px;
  background: rgba(15, 23, 42, 0.06);
  font-size: 11px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-all;
}

.prop-empty {
  padding: 6px 2px;
}

.empty-title {
  font-size: 14px;
  font-weight: 600;
}

.empty-desc {
  margin: 8px 0 14px;
  font-size: 12px;
  line-height: 1.6;
  opacity: 0.7;
}

.summary {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}

.summary-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
}

.summary-row span {
  opacity: 0.7;
}

.summary-row b {
  font-weight: 600;
  word-break: break-all;
  text-align: right;
}

.panel-grip,
.panel-close,
.panel-fab,
.sheet-backdrop {
  display: none;
}

@media (max-width: 900px) {
  .map-page {
    /* 手机端单屏布局：地图吃满剩余高度，属性面板改为底部抽屉 */
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    height: calc(100dvh - 46px - env(safe-area-inset-top));
    min-height: 0;
    margin-top: 10px;
    padding: 0 4px calc(6px + env(safe-area-inset-bottom));
    overflow: hidden;
    -webkit-tap-highlight-color: transparent;
  }

  .map-page :deep(.n-card) {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    min-height: 0;
    border-radius: 12px;
  }

  .map-page :deep(.n-card__content) {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    min-height: 0;
    padding: 8px;
  }

  .map-page :deep(.n-card-header) {
    flex: 0 0 auto;
    min-height: 0;
    padding: 8px 8px 0;
  }

  .map-page :deep(.n-card-header__main) {
    line-height: 1.3;
  }

  .header-row {
    flex-wrap: nowrap;
    overflow-x: auto;
    gap: 5px;
    padding-bottom: 2px;
    scrollbar-width: none;
  }

  .header-row::-webkit-scrollbar {
    display: none;
  }

  .header-row > * {
    flex: 0 0 auto;
    white-space: nowrap;
  }

  .header-row :deep(.n-tag) {
    height: 22px;
    padding: 0 6px;
    font-size: 11px;
  }

  .title {
    font-size: 14px;
  }

  .toolbar {
    flex: 0 0 auto;
    gap: 5px;
    margin-bottom: 6px;
  }

  .toolbar-group {
    width: 100%;
    flex-wrap: nowrap;
    gap: 5px;
  }

  .toolbar-group > .n-button {
    flex: 0 0 auto;
    height: 34px;
    padding: 0 9px;
  }

  .toolbar-group > .n-button :deep(.n-button__content) {
    font-size: 12.5px;
  }

  .toolbar-ground {
    margin-left: 0;
  }

  .tool-label {
    display: none;
  }

  .map-select,
  .ground-input {
    flex: 1 1 auto;
    width: auto;
    min-width: 0;
  }

  .measure-mode-select {
    flex: 0 0 98px;
    width: 98px;
  }

  .map-select :deep(.n-base-selection),
  .measure-mode-select :deep(.n-base-selection) {
    min-height: 34px;
  }

  .map-select :deep(.n-base-selection-label),
  .measure-mode-select :deep(.n-base-selection-label) {
    height: 34px;
  }

  .map-select :deep(.n-base-selection-input__content),
  .measure-mode-select :deep(.n-base-selection-input__content) {
    font-size: 12.5px;
  }

  .ground-input :deep(.n-input) {
    height: 34px;
  }

  .ground-input :deep(.n-input-wrapper) {
    align-items: center;
  }

  .ground-input :deep(.n-input__input-el) {
    height: 32px;
    line-height: 32px;
    font-size: 12.5px;
  }

  .viewer {
    position: relative;
    flex: 1 1 auto;
    flex-direction: column;
    height: auto;
    min-height: 0;
    gap: 0;
  }

  .canvas-wrap {
    flex: 1 1 auto;
    height: auto;
    min-height: 0;
    border-radius: 10px;
  }

  .canvas-hint {
    left: 8px;
    bottom: 8px;
    max-width: calc(100% - 16px);
    padding: 4px 7px;
    font-size: 11px;
    line-height: 1.45;
    white-space: normal;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
  }

  .panel-fab {
    position: absolute;
    top: 8px;
    right: 8px;
    z-index: 6;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    height: 34px;
    padding: 0 12px;
    border-radius: 999px;
    border: 1px solid rgba(148, 163, 184, 0.35);
    background: rgba(255, 255, 255, 0.94);
    color: #0f172a;
    font-size: 12.5px;
    font-weight: 600;
    box-shadow: 0 2px 10px rgba(0, 0, 0, 0.12);
  }

  .map-page.is-dark .panel-fab {
    background: rgba(15, 23, 42, 0.9);
    color: #e2e8f0;
  }

  .panel-fab-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #f59e0b;
  }

  .sheet-backdrop {
    display: block;
    position: absolute;
    inset: 0;
    z-index: 20;
    border-radius: 10px;
    background: rgba(0, 0, 0, 0.32);
  }

  .prop-panel {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 25;
    flex: none;
    width: auto;
    min-width: 0;
    max-width: none;
    max-height: min(56dvh, 440px);
    padding: 6px 12px calc(12px + env(safe-area-inset-bottom));
    border: 0;
    border-radius: 14px 14px 0 0;
    background: #fff;
    box-shadow: 0 -12px 34px rgba(0, 0, 0, 0.22);
    transform: translateY(105%);
    visibility: hidden;
    transition: transform 0.22s ease, visibility 0.22s;
  }

  .map-page.is-dark .prop-panel {
    background: #0f141a;
  }

  .prop-panel.open {
    transform: translateY(0);
    visibility: visible;
  }

  .panel-grip {
    display: block;
    flex: 0 0 auto;
    width: 36px;
    height: 4px;
    margin: 0 auto 6px;
    border-radius: 999px;
    background: rgba(148, 163, 184, 0.45);
  }

  .panel-head {
    gap: 6px;
    padding-bottom: 7px;
  }

  .panel-close {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    margin-left: auto;
    height: 28px;
    padding: 0 10px;
    border-radius: 999px;
    border: 1px solid rgba(148, 163, 184, 0.35);
    background: transparent;
    color: inherit;
    font-size: 12px;
  }

  .panel-code {
    margin-left: 0;
    font-size: 11.5px;
  }

  .prop-body,
  .prop-empty {
    padding-top: 6px;
    padding-bottom: 48px;
  }

  .kv-row {
    grid-template-columns: minmax(78px, 38%) 1fr;
    gap: 6px;
    padding: 4px 0;
    font-size: 11.5px;
  }

  .quick-links :deep(.n-button) {
    --n-height: 32px;
  }
}
</style>
