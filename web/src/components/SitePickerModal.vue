<script setup>
/**
 * 站点选择弹窗：从拓扑地图点选点位，生成地码作为站点编号。
 * 供任务派发页的绑定解绑、目标路线复用；单指平移、双指缩放，适配移动端。
 */
import { NButton, NModal, NSelect, NSpin, NText } from 'naive-ui'
import { computed, inject, nextTick, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue'
import { makeGroundCode, parseGroundCode, RCS4_GROUND_PAD } from '../composables/agvTopology.js'
import { mapVersion, readCachedMap, removeCachedMap, saveCachedMap } from '../composables/mapCache.js'
import { parseTopologyJson } from '../composables/topologyJson.js'

const props = defineProps({
  show: { type: Boolean, default: false },
  mapCode: { type: String, default: '' },
  initialCode: { type: String, default: '' },
  title: { type: String, default: '从拓扑地图选择站点' },
})
const emit = defineEmits(['update:show', 'select'])
const darkMode = inject('darkMode', ref(false))
const mobileQuery = typeof window !== 'undefined'
  ? window.matchMedia('(max-width: 768px)')
  : null

/* 元素图标与地图监控保持一致：优先 element_<code>.png，少数用语义图片。 */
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
const ELEMENT_FALLBACK_LABELS = {
  '10': '工作点',
  '11': '充电桩',
  '16': '高速点',
  '19': '暂驻点',
  '20': '缓存点',
  '22': '电梯停靠点',
}
const iconCache = new Map()
const elementNames = ref({})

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

/** 与监控页面一致：缩小时普通点用圆点，特殊元素始终保留图标。 */
function shouldDrawIcon(node) {
  const element = String(node.element)
  const mobile = mobileQuery?.matches ?? false
  if (element === '16') return view.scale >= (mobile ? 3 : 4)
  if (element === '20') return view.scale >= (mobile ? 2 : 3)
  if (element === '10') return view.scale >= (mobile ? 1.5 : 2.5)
  if (element === '11' || element === '19') return true
  return view.scale >= (mobile ? 1.5 : 3)
}

function elementIconSize(node) {
  const element = String(node.element)
  const meters = Math.max(0.3, Number(node.width) || 0.5)
  const min = element === '16' ? 5 : element === '20' ? 4 : element === '10' ? 7 : 10
  const max = element === '16' ? 22 : element === '20' ? 34 : 30
  return Math.min(max, Math.max(min, meters * view.scale))
}

const visible = computed({
  get: () => props.show,
  set: (value) => emit('update:show', value),
})

const wrapRef = ref(null)
const canvasRef = ref(null)
const loading = ref(false)
const errorText = ref('')
const mapFiles = ref([])
const currentMapId = ref(null)
const topo = shallowRef(null)
const selected = ref(null)
const size = reactive({ w: 0, h: 0, dpr: 1 })
const view = reactive({ cx: 0, cy: 0, scale: 4 })
// 打开弹窗时输入框里已有的地码；命中对应地图后居中放大
const pendingFocus = ref(null)

const mapOptions = computed(() =>
  mapFiles.value.map((file) => ({
    label: file.mapCode ? `${file.name || file.id} · ${file.mapCode}` : (file.name || file.id),
    value: file.id,
  })),
)
const mapCodeValue = computed(() => String(topo.value?.meta?.mapCode || '').trim())
const selectedCode = computed(() => {
  const node = selected.value
  if (!node || !mapCodeValue.value) return ''
  return makeGroundCode(node.x, node.y, mapCodeValue.value, { pad: RCS4_GROUND_PAD })
})
const selectedType = computed(() =>
  selected.value ? elementMeta(selected.value).label : '',
)

let rafId = 0
function scheduleDraw() {
  if (rafId) return
  rafId = requestAnimationFrame(() => {
    rafId = 0
    draw()
  })
}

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
  return Math.min(400, Math.max(0.02, value))
}

function fitView() {
  const t = topo.value
  if (!t || !size.w) return
  const { minX, maxX, minY, maxY } = t.bounds
  const pad = 30
  view.scale = clampScale(Math.min(
    (size.w - pad * 2) / Math.max(1e-6, maxX - minX),
    (size.h - pad * 2) / Math.max(1e-6, maxY - minY),
  ))
  view.cx = (minX + maxX) / 2
  view.cy = (minY + maxY) / 2
  scheduleDraw()
}

function centerOn(x, y, scale) {
  view.cx = x
  view.cy = y
  if (scale) view.scale = clampScale(scale)
  scheduleDraw()
}

/** 只按已输入的地码定位：地图代码必须与已加载地图一致，否则退回适应视图。 */
function focusMatchesMap(focus) {
  if (!focus?.mapCode) return false
  return focus.mapCode === String(mapCodeValue.value || '').toUpperCase()
}

function nearestNode(x, y, tol = 0.05) {
  const t = topo.value
  if (!t) return null
  let best = null
  let bestDist = tol
  for (const node of t.nodes) {
    const d = Math.hypot(node.x - x, node.y - y)
    if (d <= bestDist) {
      bestDist = d
      best = node
    }
  }
  return best
}

function focusMapId() {
  const focus = pendingFocus.value
  if (!focus?.mapCode) return null
  const matched = mapFiles.value.find(
    (file) => String(file.mapCode || '').trim().toUpperCase() === focus.mapCode,
  )
  return matched?.id || null
}

function applyInitialView() {
  const focus = pendingFocus.value
  if (focusMatchesMap(focus)) {
    const node = nearestNode(focus.x, focus.y)
    if (node) selected.value = node
    const scale = Math.min(60, Math.max(8, Math.min(size.w, size.h) / 14))
    centerOn(focus.x, focus.y, scale)
    return
  }
  fitView()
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

function draw() {
  const canvas = canvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  const { w, h, dpr } = size
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  const dark = Boolean(darkMode.value)
  ctx.fillStyle = dark ? '#0f141a' : '#ffffff'
  ctx.fillRect(0, 0, w, h)

  const t = topo.value
  if (!t) {
    ctx.fillStyle = dark ? '#94a3b8' : '#64748b'
    ctx.font = '13px system-ui, -apple-system, Segoe UI, sans-serif'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.fillText(loading.value ? '正在加载地图…' : (errorText.value || '暂无可选地图'), w / 2, h / 2)
    return
  }

  ctx.strokeStyle = dark ? 'rgba(255,255,255,0.05)' : 'rgba(15,23,42,0.05)'
  ctx.lineWidth = 1
  ctx.beginPath()
  const step = view.scale >= 20 ? 1 : view.scale >= 6 ? 5 : 20
  const vb = {
    minX: toWorld(0, 0).x,
    maxX: toWorld(w, 0).x,
    maxY: toWorld(0, 0).y,
    minY: toWorld(0, h).y,
  }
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

  ctx.strokeStyle = dark ? 'rgba(148,163,184,0.28)' : 'rgba(100,116,139,0.45)'
  ctx.lineWidth = 1
  ctx.beginPath()
  for (const link of t.links) {
    if (
      Math.max(link.ax, link.bx) < vb.minX - 2 ||
      Math.min(link.ax, link.bx) > vb.maxX + 2 ||
      Math.max(link.ay, link.by) < vb.minY - 2 ||
      Math.min(link.ay, link.by) > vb.maxY + 2
    ) continue
    const p0 = toScreen(link.ax, link.ay)
    ctx.moveTo(p0.x, p0.y)
    for (const poly of link.polylines) {
      for (let i = 1; i < poly.points.length; i += 1) {
        const p = toScreen(poly.points[i].x, poly.points[i].y)
        ctx.lineTo(p.x, p.y)
      }
    }
  }
  ctx.stroke()

  // 先收集：有图标的点位按元素绘制，其余用彩色圆点兜底
  const dotNodes = []
  const iconNodes = []
  for (const node of t.nodes) {
    const p = toScreen(node.x, node.y)
    if (p.x < -24 || p.x > w + 24 || p.y < -24 || p.y > h + 24) continue
    const meta = elementMeta(node)
    const img = iconCache.get(meta.icon)
    if (img && shouldDrawIcon(node)) iconNodes.push({ node, p, img })
    else dotNodes.push({ node, p, meta })
  }

  const radius = view.scale >= 12 ? 3 : 2
  for (const item of dotNodes) {
    ctx.beginPath()
    ctx.arc(item.p.x, item.p.y, radius, 0, Math.PI * 2)
    ctx.fillStyle = item.meta.color
    ctx.fill()
  }

  for (const item of iconNodes) {
    const iconSize = elementIconSize(item.node)
    const element = String(item.node.element)
    if (element !== '16') {
      ctx.beginPath()
      ctx.arc(item.p.x, item.p.y, iconSize * 0.62, 0, Math.PI * 2)
      ctx.fillStyle = dark ? 'rgba(15,20,26,0.78)' : 'rgba(255,255,255,0.82)'
      ctx.fill()
    }
    ctx.drawImage(
      item.img,
      item.p.x - iconSize / 2,
      item.p.y - iconSize / 2,
      iconSize,
      iconSize,
    )
  }

  const node = selected.value
  if (node) {
    const p = toScreen(node.x, node.y)
    ctx.beginPath()
    ctx.arc(p.x, p.y, 8, 0, Math.PI * 2)
    ctx.strokeStyle = '#f59e0b'
    ctx.lineWidth = 2
    ctx.stroke()
    ctx.beginPath()
    ctx.arc(p.x, p.y, 3.5, 0, Math.PI * 2)
    ctx.fillStyle = '#f59e0b'
    ctx.fill()

    const text = `${selectedType.value} · ${selectedCode.value}`
    ctx.font = '11px ui-monospace, SFMono-Regular, Menlo, monospace'
    ctx.textAlign = 'left'
    ctx.textBaseline = 'middle'
    const textW = ctx.measureText(text).width
    const boxW = textW + 12
    const boxH = 20
    const bx = Math.max(4, Math.min(w - boxW - 4, p.x + 12))
    const by = Math.max(4, Math.min(h - boxH - 4, p.y - boxH - 4))
    ctx.fillStyle = dark ? 'rgba(2,6,23,0.86)' : 'rgba(255,255,255,0.94)'
    ctx.fillRect(bx, by, boxW, boxH)
    ctx.fillStyle = '#f59e0b'
    ctx.fillText(text, bx + 6, by + boxH / 2)
  }
}

function syncSize() {
  const wrap = wrapRef.value
  const canvas = canvasRef.value
  if (!wrap || !canvas) return
  const prevW = size.w
  const prevH = size.h
  const dpr = window.devicePixelRatio || 1
  const w = Math.max(1, Math.round(wrap.clientWidth))
  const h = Math.max(1, Math.round(wrap.clientHeight))
  size.w = w
  size.h = h
  size.dpr = dpr
  if (canvas.width !== Math.round(w * dpr)) canvas.width = Math.round(w * dpr)
  if (canvas.height !== Math.round(h * dpr)) canvas.height = Math.round(h * dpr)
  canvas.style.width = `${w}px`
  canvas.style.height = `${h}px`
  // 弹窗动画完成前容器可能是 0 尺寸，拿到真实尺寸后再适应视图
  if ((prevW <= 1 || prevH <= 1) && w > 1 && h > 1 && topo.value) {
    fitView()
    return
  }
  scheduleDraw()
}

function hitNode(sx, sy) {
  const t = topo.value
  if (!t) return null
  const tol = mobileQuery?.matches ? 22 : 12
  let best = null
  let bestDist = tol
  for (const node of t.nodes) {
    const p = toScreen(node.x, node.y)
    const d = Math.hypot(p.x - sx, p.y - sy)
    if (d < bestDist) {
      bestDist = d
      best = node
    }
  }
  return best
}

const drag = { mode: null, startX: 0, startY: 0, lastX: 0, lastY: 0, moved: false, touch: false }
const pointers = new Map()
let pinch = null

function canvasPos(event) {
  const rect = canvasRef.value.getBoundingClientRect()
  return { x: event.clientX - rect.left, y: event.clientY - rect.top }
}

function onPointerDown(event) {
  if (!topo.value) return
  const p = canvasPos(event)
  pointers.set(event.pointerId, p)
  if (pointers.size >= 2) {
    const [a, b] = [...pointers.values()]
    pinch = {
      dist: Math.hypot(a.x - b.x, a.y - b.y),
      world: toWorld((a.x + b.x) / 2, (a.y + b.y) / 2),
      scale: view.scale,
    }
    drag.mode = 'pinch'
    return
  }
  try {
    canvasRef.value?.setPointerCapture?.(event.pointerId)
  } catch {
    /* ignore */
  }
  drag.mode = 'pan'
  drag.moved = false
  drag.touch = event.pointerType === 'touch'
  drag.startX = drag.lastX = p.x
  drag.startY = drag.lastY = p.y
}

function onPointerMove(event) {
  if (!topo.value) return
  const p = canvasPos(event)
  if (pointers.has(event.pointerId)) pointers.set(event.pointerId, p)
  if (drag.mode === 'pinch' && pinch && pointers.size >= 2) {
    const [a, b] = [...pointers.values()]
    const dist = Math.hypot(a.x - b.x, a.y - b.y)
    const center = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
    if (pinch.dist > 0) {
      view.scale = clampScale((pinch.scale * dist) / pinch.dist)
      view.cx = pinch.world.x - (center.x - size.w / 2) / view.scale
      view.cy = pinch.world.y + (center.y - size.h / 2) / view.scale
      scheduleDraw()
    }
    return
  }
  if (drag.mode !== 'pan') return
  const threshold = drag.touch ? 10 : 3
  if (Math.abs(p.x - drag.startX) + Math.abs(p.y - drag.startY) > threshold) {
    drag.moved = true
  }
  view.cx -= (p.x - drag.lastX) / view.scale
  view.cy += (p.y - drag.lastY) / view.scale
  drag.lastX = p.x
  drag.lastY = p.y
  scheduleDraw()
}

function onPointerUp(event) {
  pointers.delete(event.pointerId)
  const mode = drag.mode
  drag.mode = null
  if (pointers.size < 2) pinch = null
  if (mode === 'pinch' && pointers.size === 1) {
    const [p] = [...pointers.values()]
    drag.mode = 'pan'
    drag.moved = true
    drag.touch = true
    drag.startX = drag.lastX = p.x
    drag.startY = drag.lastY = p.y
    return
  }
  if (mode === 'pan' && !drag.moved && event.button === 0) {
    const p = canvasPos(event)
    const node = hitNode(p.x, p.y)
    if (node) {
      selected.value = node
      scheduleDraw()
    }
  }
}

function onWheel(event) {
  event.preventDefault()
  const p = canvasPos(event)
  zoomBy(Math.exp(-event.deltaY * (event.deltaMode === 1 ? 0.05 : 0.0015)), p)
}

function onDblClick(event) {
  zoomBy(1.6, canvasPos(event))
}

let mapSeq = 0

function mapCacheKey(id) {
  const file = mapFiles.value.find((item) => item.id === id)
  const code = String(file?.mapCode || '').trim()
  if (code) return code.toUpperCase()
  const text = String(id || '')
  if (text.startsWith('rcs4:')) return text.slice(5).trim().toUpperCase() || text
  return text
}

function applyMap(data, label) {
  topo.value = parseTopologyJson(data, label)
  selected.value = null
  nextTick(() => {
    syncSize()
    applyInitialView()
    scheduleDraw()
  })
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

/** 与地图监控一致：先读浏览器缓存立即渲染，再后台比对版本。 */
async function loadMap(id) {
  if (!id) return
  const seq = ++mapSeq
  const file = mapFiles.value.find((item) => item.id === id)
  const label = file?.name || id
  const cacheKey = mapCacheKey(id)
  errorText.value = ''
  selected.value = null

  let cached = null
  try {
    cached = await readCachedMap(cacheKey)
  } catch {
    cached = null
  }
  if (seq !== mapSeq) return

  if (cached?.data) {
    try {
      loading.value = false
      applyMap(cached.data, label)
      currentMapId.value = id
      scheduleDraw()
      checkMapVersion(id, cacheKey, label, seq, cached.version || mapVersion(cached.data))
      return
    } catch {
      removeCachedMap(cacheKey).catch(() => {})
    }
  }

  loading.value = true
  try {
    const data = await fetchMapData(id)
    if (seq !== mapSeq) return
    applyMap(data, label)
    currentMapId.value = id
    saveCachedMap(cacheKey, data).catch(() => {})
  } catch (error) {
    topo.value = null
    errorText.value = `加载地图失败：${error.message}`
  } finally {
    if (seq === mapSeq) {
      loading.value = false
      scheduleDraw()
    }
  }
}

/** 缓存命中后后台比对版本，有变化才重新下载并重绘。 */
async function checkMapVersion(id, cacheKey, label, seq, cachedVersion) {
  try {
    const version = await fetchMapVersion(id)
    if (seq !== mapSeq || currentMapId.value !== id) return
    if (version && version === cachedVersion) return
    const data = await fetchMapData(id)
    if (seq !== mapSeq || currentMapId.value !== id) return
    applyMap(data, label)
    saveCachedMap(cacheKey, data).catch(() => {})
  } catch {
    /* 版本查询失败时继续使用浏览器缓存 */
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
    /* 名称只是展示优化，失败时使用内置兜底 */
  }
}

async function loadMapFiles() {
  try {
    const resp = await fetch('/api/json_topology/list')
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    const data = await resp.json()
    mapFiles.value = Array.isArray(data.files) ? data.files : []
    if (!mapFiles.value.length) errorText.value = '暂无可选地图（请先配置 RCS）'
  } catch (error) {
    mapFiles.value = []
    errorText.value = `获取地图列表失败：${error.message}`
  }
}

function pickDefaultMap() {
  const wanted = String(props.mapCode || '').trim().toUpperCase()
  const matched = wanted
    ? mapFiles.value.find((file) => String(file.mapCode || '').trim().toUpperCase() === wanted)
    : null
  return matched?.id || mapFiles.value[0]?.id || null
}

function confirmSelect() {
  if (!selected.value || !mapCodeValue.value) return
  emit('select', {
    code: selectedCode.value,
    mapCode: mapCodeValue.value,
    x: selected.value.x,
    y: selected.value.y,
    pointCode: selected.value.pointCode,
    nickName: selected.value.nickName,
  })
  visible.value = false
}

function onMapChange(id) {
  // 手动换地图时不再沿用打开时的地码定位
  pendingFocus.value = null
  loadMap(id)
}

let observer = null
watch(
  () => props.show,
  async (show) => {
    if (!show) return
    errorText.value = ''
    preloadElementIcons()
    if (!Object.keys(elementNames.value).length) loadElementNames()
    if (!mapFiles.value.length) await loadMapFiles()
    const parsed = parseGroundCode(props.initialCode)
    pendingFocus.value = parsed.ok && /^[A-Za-z]{1,2}$/.test(String(parsed.mapCode || ''))
      ? { x: parsed.x, y: parsed.y, mapCode: String(parsed.mapCode).toUpperCase() }
      : null
    const id = focusMapId() || currentMapId.value || pickDefaultMap()
    await nextTick()
    if (!observer && wrapRef.value) {
      observer = new ResizeObserver(() => syncSize())
      observer.observe(wrapRef.value)
    }
    syncSize()
    if (id) await loadMap(id)
    else scheduleDraw()
  },
)

watch(darkMode, scheduleDraw)

onBeforeUnmount(() => {
  observer?.disconnect()
  if (rafId) cancelAnimationFrame(rafId)
})
</script>

<template>
  <NModal
    v-model:show="visible"
    preset="card"
    :title="title"
    :bordered="false"
    style="width: 920px; max-width: 96vw;"
  >
    <div class="picker-toolbar">
      <NSelect
        v-model:value="currentMapId"
        size="small"
        placeholder="选择地图"
        :options="mapOptions"
        class="picker-map-select"
        @update:value="onMapChange"
      />
      <NButton size="small" @click="fitView">适应视图</NButton>
      <NButton size="small" @click="zoomBy(1.35)">放大</NButton>
      <NButton size="small" @click="zoomBy(1 / 1.35)">缩小</NButton>
    </div>

    <NText v-if="errorText" type="error" class="picker-error">{{ errorText }}</NText>
    <div ref="wrapRef" class="picker-canvas-wrap">
      <canvas
        ref="canvasRef"
        class="picker-canvas"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
        @dblclick="onDblClick"
        @wheel="onWheel"
        @contextmenu.prevent
      />
      <NSpin v-if="loading" :show="true" class="picker-spin" />
    </div>

    <div class="picker-footer">
      <div class="picker-selected">
        <span>{{ selected ? '已选择点位，点击「确认选择」' : '点击地图上的点位选择站点' }}</span>
      </div>
      <NButton type="primary" :disabled="!selected" @click="confirmSelect">确认选择</NButton>
    </div>
  </NModal>
</template>

<style scoped>
.picker-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.picker-map-select {
  width: 240px;
  max-width: 100%;
}

.picker-error {
  display: block;
  margin-bottom: 8px;
  font-size: 12px;
}

.picker-canvas-wrap {
  position: relative;
  width: 100%;
  height: 58vh;
  min-height: 320px;
  border: 1px solid rgba(125, 125, 125, 0.3);
  border-radius: 8px;
  overflow: hidden;
  touch-action: none;
  user-select: none;
}

.picker-canvas {
  display: block;
  touch-action: none;
}

.picker-spin {
  position: absolute;
  top: 10px;
  left: 10px;
}

.picker-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 10px;
}

.picker-selected {
  display: flex;
  align-items: center;
  min-width: 0;
  min-height: 20px;
  font-size: 12px;
  line-height: 20px;
  color: var(--n-text-color-3, #666);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

@media (max-width: 768px) {
  .picker-toolbar {
    gap: 6px;
  }

  .picker-map-select {
    width: 100%;
  }

  .picker-canvas-wrap {
    height: 46vh;
    min-height: 220px;
    max-height: 400px;
  }

  .picker-footer {
    flex-direction: column;
    align-items: stretch;
  }

  .picker-footer :deep(.n-button) {
    min-height: 42px;
  }
}
</style>