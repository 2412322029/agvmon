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
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef } from 'vue'
import { distanceToPolyline, formatMeters, makeGroundCode, RCS4_GROUND_PAD } from '../composables/agvTopology.js'
import { parseMapColor } from '../composables/topologyJson.js'

const message = useMessage()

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
const searchText = ref('')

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
// 只允许当前页面存活期间回调
let pageAlive = true

// 地图固定使用白色背景，配色与地图监控页浅色主题一致
const palette = {
  edge: 'rgba(100, 116, 139, 0.45)',
  edgeSelected: '#d97706',
  edgeHover: '#0284c7',
  labelBg: 'rgba(255, 255, 255, 0.88)',
  label: '#0f172a',
  iconBg: 'rgba(255, 255, 255, 0.82)',
}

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
    const poly = [
      { x: start.x, y: start.y },
      ...ctrlPoints,
      { x: end.x, y: end.y },
    ]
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

async function loadMap(id) {
  if (!id) return
  loading.value = true
  try {
    const resp = await fetch(`/api/json_topology/raw?map_id=${encodeURIComponent(id)}`)
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    const data = await resp.json()
    const file = mapFiles.value.find((item) => item.id === id)
    const result = parseTopologyJson(data, file?.name || id)
    parsed.value = result
    currentMapId.value = id
    selected.value = null
    hover.value = null
    searchText.value = ''
    await nextTick()
    syncSize()
    fitView()
    message.success(`已加载 ${result.mapCode || result.label}`)
  } catch (error) {
    message.error(`加载地图失败：${error.message}`)
  } finally {
    loading.value = false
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

/* ─────────────────────────── 命中测试 ─────────────────────────── */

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

  const world = toWorld(sx, sy)
  const tolerance = 6 / view.scale
  let bestEdgeDistance = tolerance
  for (const edge of t.edges) {
    const distance = distanceToPolyline(world.x, world.y, edge.poly)
    if (distance < bestEdgeDistance) {
      bestEdgeDistance = distance
      best = { kind: 'edge', item: edge }
    }
  }
  return best
}

function queueHover(sx, sy) {
  hoverPos = { sx, sy }
  if (hoverRaf) return
  hoverRaf = requestAnimationFrame(() => {
    hoverRaf = 0
    if (!pageAlive || !hoverPos) return
    const hit = hitTest(hoverPos.sx, hoverPos.sy)
    hover.value = hit
    if (canvasRef.value) {
      canvasRef.value.style.cursor = hit ? 'pointer' : dragState ? 'grabbing' : 'grab'
    }
    scheduleDraw()
  })
}

/* ─────────────────────────── 选择 / 搜索 ─────────────────────────── */

function selectItem(kind, item, focus = true) {
  selected.value = { kind, item }
  if (focus) {
    if (kind === 'point') {
      centerOn(item.x, item.y)
    } else {
      const mid = item.poly[Math.floor(item.poly.length / 2)]
      centerOn(mid.x, mid.y)
    }
  }
  scheduleDraw()
}

function selectPointUuid(uuid) {
  const point = parsed.value?.pointByUuid?.get(rawValue(uuid))
  if (point) selectItem('point', point)
}

const searchResults = computed(() => {
  const query = searchText.value.trim().toLowerCase()
  const t = parsed.value
  if (!query || !t) return []
  const results = []
  for (const point of t.points) {
    if (
      point.code.toLowerCase().includes(query) ||
      point.uuid.toLowerCase().includes(query) ||
      point.nickName.toLowerCase().includes(query)
    ) {
      results.push({
        kind: 'point',
        item: point,
        label: `点 ${point.code || point.uuid}${point.nickName ? ` · ${point.nickName}` : ''}`,
      })
      if (results.length >= 40) return results
    }
  }
  for (const edge of t.edges) {
    if (edge.code.toLowerCase().includes(query) || edge.uuid.toLowerCase().includes(query)) {
      results.push({
        kind: 'edge',
        item: edge,
        label: `线 ${edge.code || edge.uuid} · ${edge.start.code || edge.start.uuid} → ${edge.end.code || edge.end.uuid}`,
      })
      if (results.length >= 40) return results
    }
  }
  return results
})

function selectSearchResult(result) {
  selectItem(result.kind, result.item)
}

function selectFirstResult() {
  const first = searchResults.value[0]
  if (first) selectSearchResult(first)
  else if (searchText.value.trim()) message.info('没有匹配的点或线')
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
      { label: 'UUID', value: point.uuid || '—' },
      { label: '昵称', value: point.nickName || '—' },
      { label: '地图代码', value: t.mapCode || '—' },
      { label: '坐标 (mm)', value: `${point.xmm}, ${point.ymm}` },
      { label: '坐标 (m)', value: `X ${formatMeters(point.x)} / Y ${formatMeters(point.y)}` },
      { label: '地码', value: makeGroundCode(point.x, point.y, t.mapCode, { pad: RCS4_GROUND_PAD }) },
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
    { label: 'UUID', value: edge.uuid || '—' },
    { label: '起点', value: `${edge.start.code || edge.start.uuid} (${edge.start.uuid})` },
    { label: '终点', value: `${edge.end.code || edge.end.uuid} (${edge.end.uuid})` },
    { label: '长度 (mm)', value: edge.lengthMm || '—' },
    { label: '长度 (m)', value: formatMeters(edge.distance) },
    { label: '曲线类型', value: rawValue(edge.attr.CurveType) || '—' },
    { label: '虚拟线', value: Number(edge.attr.virtualLine) === 1 ? '是' : '否' },
    { label: '控制点', value: `${edge.ctrlPoints.length} 个` },
    { label: '速度 (mm/s)', value: rawValue(amrAttr.speed) || '—' },
    { label: '允许通行', value: rawValue(amrAttr.allowPass) || '—' },
    { label: '无载具通行', value: rawValue(amrAttr.allowPassWithoutCarrier) || '—' },
  ]
})

const attributeRows = computed(() => {
  const sel = selected.value
  if (!sel) return []
  const rows = []
  const seen = new Set()
  for (const row of basicRows.value) seen.add(row.label)
  for (const row of flattenAttributes(sel.item.raw)) {
    // 基础信息已经展示过的字段不重复
    if (seen.has(row.label)) continue
    rows.push(row)
  }
  return rows
})

const prettyRaw = computed(() => {
  try {
    return JSON.stringify(selected.value?.item?.raw ?? null, null, 2)
  } catch {
    return ''
  }
})

const hoverText = computed(() => {
  const h = hover.value
  if (!h) {
    if (!parsed.value) return '未加载地图'
    return '滚轮缩放 · 拖动平移 · 点击点或线查看属性'
  }
  if (h.kind === 'point') {
    const point = h.item
    return `点 ${point.code || point.uuid}${point.nickName ? ` · ${point.nickName}` : ''} · ${elementLabel(point.element)} · X ${formatMeters(point.x)} / Y ${formatMeters(point.y)} m`
  }
  const edge = h.item
  return `线 ${edge.code || edge.uuid} · ${edge.start.code || edge.start.uuid} → ${edge.end.code || edge.end.uuid} · ${formatMeters(edge.distance)} m`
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
  const colors = palette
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
        ctx.fillStyle = palette.iconBg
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
    [hoverPoint, palette.edgeHover, 4],
    [selectedPoint, palette.edgeSelected, 7],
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
  const labelPoint = selectedPoint || hoverPoint
  if (labelPoint) {
    const p = toScreen(labelPoint.x, labelPoint.y)
    drawLabel(ctx, `${labelPoint.code || labelPoint.uuid}${labelPoint.nickName ? ` ${labelPoint.nickName}` : ''}`, p.x + 10, p.y - 24)
  }
  const selectedEdge = selected.value?.kind === 'edge' ? selected.value.item : null
  if (selectedEdge) {
    const mid = selectedEdge.poly[Math.floor(selectedEdge.poly.length / 2)]
    const p = toScreen(mid.x, mid.y)
    drawLabel(ctx, `线 ${selectedEdge.code || selectedEdge.uuid}`, p.x + 10, p.y - 24)
  }
}

function drawLabel(ctx, text, x, y) {
  const h = 20
  ctx.font = '600 12px system-ui, -apple-system, Segoe UI, sans-serif'
  const width = ctx.measureText(text).width + 12
  const left = Math.max(4, Math.min(size.w - width - 4, x))
  const top = Math.max(4, Math.min(size.h - h - 4, y))
  ctx.fillStyle = palette.labelBg
  ctx.fillRect(left, top, width, h)
  ctx.fillStyle = palette.label
  ctx.textAlign = 'left'
  ctx.textBaseline = 'top'
  ctx.fillText(text, left + 6, top + 4)
}

function viewBounds() {
  const tl = toWorld(0, 0)
  const br = toWorld(size.w, size.h)
  return { minX: tl.x, maxX: br.x, minY: br.y, maxY: tl.y }
}

function draw() {
  const canvas = canvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(size.dpr, 0, 0, size.dpr, 0, 0)
  ctx.clearRect(0, 0, size.w, size.h)
  const t = parsed.value
  if (!t) return
  drawAreas(ctx)
  drawEdges(ctx)
  drawPoints(ctx)
}

/* ─────────────────────────── 交互 ─────────────────────────── */

function canvasPoint(event) {
  const rect = canvasRef.value?.getBoundingClientRect()
  if (!rect) return { x: 0, y: 0 }
  return { x: event.clientX - rect.left, y: event.clientY - rect.top }
}

function onPointerDown(event) {
  if (event.pointerType === 'mouse' && event.button !== 0) return
  const p = canvasPoint(event)
  pointerDownAt = p
  dragState = {
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    cx: view.cx,
    cy: view.cy,
    moved: false,
  }
  canvasRef.value?.setPointerCapture?.(event.pointerId)
  if (canvasRef.value) canvasRef.value.style.cursor = 'grabbing'
}

function onPointerMove(event) {
  const p = canvasPoint(event)
  if (dragState) {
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
  queueHover(p.x, p.y)
}

function onPointerUp(event) {
  if (!dragState) return
  const moved = dragState.moved
  dragState = null
  if (canvasRef.value) canvasRef.value.style.cursor = hover.value ? 'pointer' : 'grab'
  if (!moved && pointerDownAt) {
    selected.value = hitTest(pointerDownAt.x, pointerDownAt.y)
    scheduleDraw()
  }
  pointerDownAt = null
  canvasRef.value?.releasePointerCapture?.(event.pointerId)
}

function onPointerCancel() {
  dragState = null
  pointerDownAt = null
  hover.value = null
  scheduleDraw()
}

function onPointerLeave() {
  if (dragState) return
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
    selected.value = null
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

onMounted(async () => {
  observer = new ResizeObserver(() => syncSize())
  if (wrapRef.value) observer.observe(wrapRef.value)
  window.addEventListener('keydown', onKeyDown)
  await nextTick()
  syncSize()
  preloadElementIcons()
  loadElementNames()
  await loadMapList()
})

onBeforeUnmount(() => {
  pageAlive = false
  if (rafId) cancelAnimationFrame(rafId)
  if (hoverRaf) cancelAnimationFrame(hoverRaf)
  observer?.disconnect()
  window.removeEventListener('keydown', onKeyDown)
})
</script>

<template>
  <div class="map-page">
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
        <NButton size="small" @click="fitView">适应视图</NButton>
        <NInput
          v-model:value="searchText"
          class="search-input"
          size="small"
          clearable
          placeholder="搜索点编号 / 边编号 / UUID，回车定位"
          @keyup.enter="selectFirstResult"
        />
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
          <!-- NSpin 无默认插槽时 show 不会隐藏图标，必须配合 v-if 使用 -->
          <NSpin v-if="loading" :show="true" class="loading-mask" />
        </div>

        <aside class="prop-panel">
          <div class="panel-head">
            <span class="panel-title">属性</span>
            <NTag v-if="selected" size="tiny" :bordered="false" type="warning">
              {{ selected.kind === 'point' ? '点' : '线' }}
            </NTag>
            <span v-if="selected" class="panel-code mono">
              {{ selected.item.code || selected.item.uuid }}
            </span>
          </div>

          <div v-if="searchText.trim()" class="search-results">
            <div class="search-title">
              搜索结果 {{ searchResults.length }}<template v-if="searchResults.length >= 40">（仅显示前 40 条）</template>
            </div>
            <button
              v-for="result in searchResults"
              :key="`${result.kind}-${result.item.uuid}-${result.item.code}`"
              type="button"
              class="search-item"
              @click="selectSearchResult(result)"
            >
              {{ result.label }}
            </button>
            <div v-if="!searchResults.length" class="search-empty">没有匹配的点或线</div>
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

            <div class="section-title">完整属性</div>
            <div class="kv-list">
              <div v-for="row in attributeRows" :key="row.label" class="kv-row">
                <span class="kv-key">{{ row.label }}</span>
                <span class="kv-value mono">{{ row.value }}</span>
              </div>
            </div>

            <details class="raw-box">
              <summary>原始 JSON</summary>
              <pre>{{ prettyRaw }}</pre>
            </details>
          </div>

          <div v-else class="prop-empty">
            <div class="empty-title">{{ parsed ? (parsed.mapCode || parsed.label) : '未加载地图' }}</div>
            <p class="empty-desc">点击地图上的点或线查看属性，也可以在上方搜索编号后回车定位。</p>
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

.tool-label {
  font-size: 12px;
  opacity: 0.75;
}

.map-select {
  width: 220px;
}

.search-input {
  width: 280px;
  margin-left: auto;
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

.quick-links {
  display: flex;
  gap: 8px;
  margin-top: 8px;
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

.search-results {
  flex: 0 0 auto;
  max-height: 180px;
  overflow: auto;
  margin-top: 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.22);
}

.search-title {
  font-size: 12px;
  opacity: 0.7;
  margin-bottom: 4px;
}

.search-item {
  display: block;
  width: 100%;
  text-align: left;
  padding: 5px 6px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: inherit;
  font-size: 12px;
  cursor: pointer;
}

.search-item:hover {
  background: rgba(59, 130, 246, 0.12);
}

.search-empty {
  font-size: 12px;
  opacity: 0.6;
  padding: 4px 2px;
}

@media (max-width: 900px) {
  .viewer {
    flex-direction: column;
    height: auto;
  }

  .canvas-wrap {
    height: 58vh;
    flex: 0 0 auto;
  }

  .prop-panel {
    flex: 0 0 auto;
    width: 100%;
    max-width: none;
    max-height: 46vh;
  }

  .search-input {
    margin-left: 0;
    width: 100%;
  }

  .map-select {
    width: 100%;
  }
}
</style>
