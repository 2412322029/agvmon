<script setup>
/**
 * 3D 地图（库位 / 货架 / 拓扑路网 / 实时机器人）
 *
 * 数据来源：
 * - 拓扑：/api/json_topology/list + /api/json_topology/raw（浏览器 IndexedDB 缓存）
 * - 库位 / 货架：/api/store_cache/data?kind=binType|bin|rack（服务面板刷新）
 * - 机器人：/ws/robot-status（实时位置与朝向，毫米 → 米）
 *
 * 坐标：地图 x → three.js x，地图 y → three.js -z，高度 → y，单位统一为米。
 */
import { NButton, NSelect, NSpin, NSwitch, NTag, useMessage } from 'naive-ui'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import {
  computed, inject, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch,
} from 'vue'
import { readCachedMap, saveCachedMap } from '../composables/mapCache.js'
import { parseTopologyJson } from '../composables/topologyJson.js'

const message = useMessage()
const darkMode = inject('darkMode', ref(false))

const pageRef = ref(null)
const canvasRef = ref(null)

const mapLoading = ref(false)
const storeLoading = ref(false)
const loadError = ref('')
const storeError = ref('')
const storeNotice = ref('')
const mapOptions = ref([])
const currentMapId = ref('')
const mapLabel = ref('')
const mapSource = ref('')
const topo = shallowRef(null)
const robots = shallowRef([])
const wsConnected = ref(false)
const selectedRobotId = ref(null)
const infoOpen = ref(true)

const options = reactive({
  areas: true,
  edges: true,
  slots: true,
  totes: true,
  racks: true,
  robots: true,
  labels: true,
})

const isMobile = ref(false)
const mobileQuery = typeof window !== 'undefined'
  ? window.matchMedia('(max-width: 768px)')
  : null

// 非响应式的大数据与 three.js 对象，避免 Vue 深度代理拖慢渲染
let storeBins = []
let storeRacks = []
let storeBinTypes = {}
let binBindings = new Map()
let rackBindings = new Map()
const binBindNotice = ref('')
const summary = reactive({ binCount: 0, boundCount: 0, rackCount: 0, types: [] })

let renderer = null
let scene = null
let camera = null
let controls = null
let root = null
let resizeObserver = null
let disposed = false
let fitTween = null
let pendingFit = false
let lastRawRobots = []

const groups = {}
const robotObjects = new Map()
const robotTargets = new Map()

const BIN_COLORS = {
  1: '#6ea8fe',
  2: '#f4a261',
  3: '#7bd88f',
  4: '#c792ea',
  5: '#ffd166',
  6: '#ef798a',
}
const FALLBACK_BIN_COLOR = '#8ab4f8'

function colorForType(code) {
  return BIN_COLORS[String(code)] || FALLBACK_BIN_COLOR
}

const statsText = computed(() => {
  const meta = topo.value?.meta
  const mapCode = meta?.mapCode || ''
  const parts = []
  if (mapCode) parts.push(`地图 ${mapCode}`)
  parts.push(`仓位 ${summary.binCount}`)
  parts.push(`料箱 ${summary.boundCount}`)
  parts.push(`货架 ${summary.rackCount}`)
  if (topo.value?.stats) {
    parts.push(`点位 ${topo.value.stats.nodeCount}`)
    parts.push(`路径 ${topo.value.stats.linkCount}`)
  }
  return parts.join(' · ')
})

/* ─────────────────────────── 场景 ─────────────────────────── */

function palette() {
  return darkMode.value
    ? {
        bg: 0x0a0f16,
        ground: 0x0f1720,
        grid: 0x22303c,
        gridCenter: 0x33475a,
        edge: 0x3f566b,
        point: 0x7f95ab,
        rack: 0x6fd3c7,
        label: '#e6edf3',
        labelBg: 'rgba(7, 12, 18, 0.72)',
      }
    : {
        bg: 0xeef2f7,
        ground: 0xdbe4ee,
        grid: 0xb7c4d3,
        gridCenter: 0x9aacbf,
        edge: 0x5f7890,
        point: 0x486075,
        rack: 0x0f7a70,
        label: '#1f2933',
        labelBg: 'rgba(255, 255, 255, 0.82)',
      }
}

function initScene() {
  const canvas = canvasRef.value
  if (!canvas) return
  renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, isMobile.value ? 1.5 : 1.75))
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.05

  scene = new THREE.Scene()
  scene.background = new THREE.Color(palette().bg)

  camera = new THREE.PerspectiveCamera(50, 1, 0.1, 6000)
  camera.position.set(30, 30, 30)

  controls = new OrbitControls(camera, renderer.domElement)
  controls.enableDamping = true
  controls.dampingFactor = 0.08
  controls.screenSpacePanning = false
  controls.minDistance = 1
  controls.maxDistance = 3000
  controls.maxPolarAngle = Math.PI * 0.495
  controls.target.set(0, 0, 0)

  const hemi = new THREE.HemisphereLight(0xffffff, 0x243240, 1.15)
  scene.add(hemi)
  const sun = new THREE.DirectionalLight(0xffffff, 1.5)
  sun.position.set(80, 140, 60)
  scene.add(sun)
  const fill = new THREE.DirectionalLight(0xffffff, 0.35)
  fill.position.set(-100, 60, -80)
  scene.add(fill)

  root = new THREE.Group()
  scene.add(root)
  for (const key of ['ground', 'areas', 'edges', 'points', 'slots', 'totes', 'racks', 'labels', 'robots']) {
    groups[key] = new THREE.Group()
    groups[key].name = key
    root.add(groups[key])
  }

  const parent = pageRef.value
  if (parent) {
    resizeObserver = new ResizeObserver(() => resizeRenderer())
    resizeObserver.observe(parent)
  }
  resizeRenderer()
  renderer.setAnimationLoop(renderFrame)
}

function resizeRenderer() {
  if (!renderer || !camera || !pageRef.value) return
  const w = pageRef.value.clientWidth || window.innerWidth
  const h = pageRef.value.clientHeight || window.innerHeight
  renderer.setSize(w, h, false)
  camera.aspect = w / Math.max(1, h)
  camera.updateProjectionMatrix()
}

function renderFrame() {
  if (disposed || !renderer) return
  const now = performance.now()
  const delta = lastFrameAt ? Math.min(0.1, (now - lastFrameAt) / 1000) : 0.016
  lastFrameAt = now
  updateRobots(delta)
  if (fitTween) {
    controls.target.lerp(fitTween.target, 0.14)
    camera.position.lerp(fitTween.camera, 0.14)
    if (controls.target.distanceTo(fitTween.target) < 0.08) fitTween = null
  }
  controls.update()
  renderer.render(scene, camera)
}

let lastFrameAt = 0

/* ─────────────────────────── 几何构建 ─────────────────────────── */

function disposeObject(object) {
  object.traverse((child) => {
    if (child.geometry) child.geometry.dispose()
    const materials = Array.isArray(child.material) ? child.material : [child.material]
    for (const material of materials) {
      if (!material) continue
      if (material.map) material.map.dispose()
      material.dispose()
    }
  })
}

function clearGroup(group) {
  if (!group) return
  for (const child of [...group.children]) {
    group.remove(child)
    disposeObject(child)
  }
}

function mapBounds(bins = currentMapBins()) {
  const parsed = topo.value
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  let minZ = 0
  let maxZ = 0
  if (parsed?.bounds) {
    minX = parsed.bounds.minX
    maxX = parsed.bounds.maxX
    minY = parsed.bounds.minY
    maxY = parsed.bounds.maxY
  }
  for (const bin of bins) {
    minX = Math.min(minX, bin.x - bin.sx / 2)
    maxX = Math.max(maxX, bin.x + bin.sx / 2)
    minY = Math.min(minY, -bin.z - bin.sz / 2)
    maxY = Math.max(maxY, -bin.z + bin.sz / 2)
    minZ = Math.min(minZ, bin.y - bin.sy / 2)
    maxZ = Math.max(maxZ, bin.y + bin.sy / 2)
  }
  if (!Number.isFinite(minX)) {
    return { minX: -10, maxX: 10, minY: -10, maxY: 10, minZ: 0, maxZ: 2, cx: 0, cy: 0 }
  }
  return {
    minX, maxX, minY, maxY, minZ, maxZ,
    cx: (minX + maxX) / 2,
    cy: (minY + maxY) / 2,
  }
}

function currentMapBins() {
  const mapCode = topo.value?.meta?.mapCode || ''
  if (!mapCode) return storeBins
  return storeBins.filter((bin) => !bin.mapCode || bin.mapCode === mapCode)
}

function updateStoreSummary(bins) {
  const counts = {}
  for (const bin of bins) counts[bin.type] = (counts[bin.type] || 0) + 1
  summary.binCount = bins.length
  summary.types = Object.entries(counts)
    .sort((a, b) => a[0].localeCompare(b[0], 'zh-CN', { numeric: true }))
    .map(([code, count]) => ({
      code,
      count,
      name: storeBinTypes[code]?.binTypeName || code,
      color: colorForType(code),
    }))
  const mapCode = topo.value?.meta?.mapCode || ''
  storeNotice.value = topo.value && storeBins.length && !bins.length
    ? `地图 ${mapCode} 没有库位/货架缓存，当前缓存属于 ${[...new Set(storeBins.map((bin) => bin.mapCode).filter(Boolean))].join(' / ') || '其他地图'}`
    : ''
}

function rebuildScene() {
  if (!scene || !root) return
  for (const group of Object.values(groups)) clearGroup(group)
  robotObjects.clear()
  robotTargets.clear()
  if (!topo.value) {
    root.position.set(0, 0, 0)
    for (const robot of robots.value) upsertRobot(robot)
    applyVisibility()
    return
  }

  const c = palette()
  const mapBins = currentMapBins()
  updateStoreSummary(mapBins)
  const bounds = mapBounds(mapBins)
  const width = Math.max(4, bounds.maxX - bounds.minX)
  const depth = Math.max(4, bounds.maxY - bounds.minY)

  root.position.set(-bounds.cx, 0, bounds.cy)

  buildFloor(bounds, width, depth, c)
  buildAreas(c)
  buildEdges(c)
  buildPoints(c)
  buildSlotOutlines(mapBins)
  buildTotes(mapBins)
  buildRacks(mapBins, c)

  for (const robot of robots.value) upsertRobot(robot)
  applyVisibility()
  if (pendingFit) {
    pendingFit = false
    if (mapBins.length) fitBinsView()
    else fitView('iso')
  }
}

function buildFloor(bounds, width, depth, c) {
  const size = Math.max(width, depth) * 1.08
  const plane = new THREE.Mesh(
    new THREE.PlaneGeometry(size, size),
    new THREE.MeshStandardMaterial({
      color: c.ground,
      roughness: 1,
      metalness: 0,
      transparent: true,
      opacity: darkMode.value ? 0.85 : 0.6,
    }),
  )
  plane.rotation.x = -Math.PI / 2
  plane.position.set(bounds.cx, -0.03, -bounds.cy)
  groups.ground.add(plane)

  const divisions = Math.max(20, Math.min(200, Math.round(size / 5)))
  const grid = new THREE.GridHelper(size, divisions, c.gridCenter, c.grid)
  grid.position.set(bounds.cx, -0.01, -bounds.cy)
  const gridMaterial = Array.isArray(grid.material) ? grid.material : [grid.material]
  for (const material of gridMaterial) {
    material.transparent = true
    material.opacity = 0.55
  }
  groups.ground.add(grid)
}

function buildAreas(c) {
  const areas = topo.value?.areas || []
  for (const area of areas) {
    for (const rect of area.rects) {
      const w = Math.max(0.1, rect.maxX - rect.minX)
      const d = Math.max(0.1, rect.maxY - rect.minY)
      const { color, opacity } = parseCssColor(area.color, c.edge, 0.22)
      const mesh = new THREE.Mesh(
        new THREE.PlaneGeometry(w, d),
        new THREE.MeshBasicMaterial({
          color,
          transparent: true,
          opacity,
          depthWrite: false,
          side: THREE.DoubleSide,
        }),
      )
      mesh.rotation.x = -Math.PI / 2
      mesh.position.set(
        (rect.minX + rect.maxX) / 2,
        0.02,
        -(rect.minY + rect.maxY) / 2,
      )
      groups.areas.add(mesh)
    }
  }
}

function buildEdges(c) {
  const links = topo.value?.links || []
  const positions = []
  for (const link of links) {
    const path = link.path || []
    for (let i = 1; i < path.length; i += 1) {
      const a = path[i - 1]
      const b = path[i]
      positions.push(a.x, 0.05, -a.y, b.x, 0.05, -b.y)
    }
  }
  if (!positions.length) return
  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
  const lines = new THREE.LineSegments(
    geometry,
    new THREE.LineBasicMaterial({ color: c.edge, transparent: true, opacity: 0.7 }),
  )
  groups.edges.add(lines)
}

function buildPoints(c) {
  const nodes = topo.value?.nodes || []
  if (!nodes.length) return
  const positions = new Float32Array(nodes.length * 3)
  nodes.forEach((node, index) => {
    positions[index * 3] = node.x
    positions[index * 3 + 1] = 0.08
    positions[index * 3 + 2] = -node.y
  })
  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3))
  const material = new THREE.PointsMaterial({
    color: c.point,
    size: isMobile.value ? 0.34 : 0.26,
    sizeAttenuation: true,
    transparent: true,
    opacity: 0.85,
    depthWrite: false,
  })
  groups.points.add(new THREE.Points(geometry, material))
}

const TOTE_COLORS = { POD: '#f0a020', BOX: '#40a9ff', PALLET: '#9254de', MAT: '#36cfc9' }

function toteColor(category) {
  return TOTE_COLORS[String(category || '').toUpperCase()] || '#f0a020'
}

/** 仓位只画线框：空仓位保持空，绑定的料箱另行绘制。 */
function buildSlotOutlines(bins) {
  if (!bins.length) return
  const positions = []
  const colors = []
  const colorCache = new Map()
  const push = (x, y, z, color) => {
    positions.push(x, y, z)
    colors.push(color.r, color.g, color.b)
  }
  const edge = (ax, ay, az, bx, by, bz, color) => {
    push(ax, ay, az, color)
    push(bx, by, bz, color)
  }
  for (const bin of bins) {
    let color = colorCache.get(bin.type)
    if (!color) {
      color = new THREE.Color(colorForType(bin.type))
      colorCache.set(bin.type, color)
    }
    const x0 = bin.x - bin.sx / 2
    const x1 = bin.x + bin.sx / 2
    const y0 = bin.y - bin.sy / 2
    const y1 = bin.y + bin.sy / 2
    const z0 = bin.z - bin.sz / 2
    const z1 = bin.z + bin.sz / 2
    edge(x0, y0, z0, x1, y0, z0, color)
    edge(x1, y0, z0, x1, y0, z1, color)
    edge(x1, y0, z1, x0, y0, z1, color)
    edge(x0, y0, z1, x0, y0, z0, color)
    edge(x0, y1, z0, x1, y1, z0, color)
    edge(x1, y1, z0, x1, y1, z1, color)
    edge(x1, y1, z1, x0, y1, z1, color)
    edge(x0, y1, z1, x0, y1, z0, color)
    edge(x0, y0, z0, x0, y1, z0, color)
    edge(x1, y0, z0, x1, y1, z0, color)
    edge(x1, y0, z1, x1, y1, z1, color)
    edge(x0, y0, z1, x0, y1, z1, color)
  }
  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
  geometry.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3))
  groups.slots.add(
    new THREE.LineSegments(
      geometry,
      new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.42 }),
    ),
  )
}

/** 只有绑定了料箱（carrierCode）的仓位才绘制实心料箱。 */
function buildTotes(bins) {
  // 站点级绑定：在对应货架的最前排仓位里显示一个料箱
  const rackSlots = new Map()
  const slotKey = (bin) => (bin.level || 0) * 1e6 + (bin.row || 0) * 1e3 + (bin.col || 0)
  for (const bin of bins) {
    if (!bin.rack) continue
    const current = rackSlots.get(bin.rack)
    if (!current || slotKey(bin) < slotKey(current)) rackSlots.set(bin.rack, bin)
  }

  const bound = []
  const used = new Set()
  // 库位级绑定（MQTT binCode 消息）优先，精确显示在对应仓位
  for (const bin of bins) {
    const status = binBindings.get(bin.code)
    if (status?.carrierCode) {
      bound.push({ bin, status })
      used.add(bin.code)
    }
  }
  // 货架站点级绑定：显示在该货架的第一个仓位
  for (const [rackCode, status] of rackBindings) {
    const bin = rackSlots.get(rackCode)
    if (!bin || used.has(bin.code)) continue
    bound.push({ bin, status })
    used.add(bin.code)
  }
  summary.boundCount = bound.length
  if (!bound.length) return

  const byCategory = new Map()
  for (const item of bound) {
    const category = String(item.status.carrierCategory || '')
    if (!byCategory.has(category)) byCategory.set(category, [])
    byCategory.get(category).push(item)
  }
  const matrix = new THREE.Matrix4()
  const position = new THREE.Vector3()
  const scale = new THREE.Vector3()
  const quaternion = new THREE.Quaternion()
  for (const [category, items] of byCategory) {
    const mesh = new THREE.InstancedMesh(
      new THREE.BoxGeometry(1, 1, 1),
      new THREE.MeshStandardMaterial({
        color: toteColor(category),
        roughness: 0.55,
        metalness: 0.08,
      }),
      items.length,
    )
    items.forEach(({ bin }, index) => {
      position.set(bin.x, bin.y, bin.z)
      scale.set(bin.sx * 0.72, bin.sy * 0.62, bin.sz * 0.72)
      matrix.compose(position, quaternion, scale)
      mesh.setMatrixAt(index, matrix)
    })
    mesh.instanceMatrix.needsUpdate = true
    mesh.computeBoundingSphere()
    mesh.name = `totes-${category}`
    groups.totes.add(mesh)
  }
}

function rebuildBinLayers(bins = currentMapBins()) {
  if (!groups.slots) return
  clearGroup(groups.slots)
  clearGroup(groups.totes)
  buildSlotOutlines(bins)
  buildTotes(bins)
  applyVisibility()
}

function buildRacks(bins, c) {
  const byRack = new Map()
  for (const bin of bins) {
    if (!bin.rack) continue
    if (!byRack.has(bin.rack)) byRack.set(bin.rack, [])
    byRack.get(bin.rack).push(bin)
  }
  const box = new THREE.Box3()
  const size = new THREE.Vector3()
  const center = new THREE.Vector3()
  let shown = 0
  for (const rack of storeRacks) {
    const bins = byRack.get(String(rack.rackCode))
    if (!bins?.length) continue
    box.makeEmpty()
    for (const bin of bins) {
      box.expandByPoint(new THREE.Vector3(bin.x - bin.sx / 2, bin.y - bin.sy / 2, bin.z - bin.sz / 2))
      box.expandByPoint(new THREE.Vector3(bin.x + bin.sx / 2, bin.y + bin.sy / 2, bin.z + bin.sz / 2))
    }
    box.getSize(size)
    box.getCenter(center)
    const edges = new THREE.LineSegments(
      new THREE.EdgesGeometry(new THREE.BoxGeometry(size.x, size.y, size.z)),
      new THREE.LineBasicMaterial({ color: c.rack, transparent: true, opacity: 0.55 }),
    )
    edges.position.copy(center)
    groups.racks.add(edges)
    shown += 1

    const label = makeTextSprite(String(rack.rackCode), c, 0.55)
    label.position.set(center.x, box.max.y + 0.45, center.z)
    groups.labels.add(label)
  }
  summary.rackCount = shown
}

function normalizeBins(rawBins, binTypes) {
  const out = []
  for (const bin of rawBins) {
    const x = Number(bin.cooX)
    const y = Number(bin.cooY)
    const z = Number(bin.cooZ)
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue
    // 未落位的库位（货架未连接）坐标为 0，跳过避免堆在原点
    if (x === 0 && y === 0) continue
    const type = binTypes[String(bin.binTypeCode)] || {}
    const length = (Number(type.length) || 600) / 1000
    const width = (Number(type.width) || 400) / 1000
    const height = (Number(type.height) || 400) / 1000
    const level = Number(bin.level) || 1
    // 双深位：同一列的 level 1/2 沿货架宽度方向前后排布
    const depthOffset = (level - 1.5) * width * 1.02
    out.push({
      code: String(bin.binCode || ''),
      x: x / 1000,
      y: (z || 0) / 1000 + height / 2,
      z: -((y / 1000) + depthOffset),
      sx: length,
      sy: height,
      sz: width,
      type: String(bin.binTypeCode ?? ''),
      rack: String(bin.storageCode || ''),
      mapCode: String(bin.mapCode || ''),
      row: Number(bin.rowCount) || 0,
      col: Number(bin.colCount) || 0,
      level: Number(bin.level) || 0,
    })
  }
  return out
}

/* ─────────────────────────── 文字标签 ─────────────────────────── */

function makeTextSprite(text, c, scaleFactor = 0.8) {
  const fontSize = 44
  const padX = 14
  const padY = 8
  const canvas = document.createElement('canvas')
  const measure = canvas.getContext('2d')
  measure.font = `600 ${fontSize}px system-ui, sans-serif`
  const width = Math.ceil(measure.measureText(text).width) + padX * 2
  const height = fontSize + padY * 2
  canvas.width = width
  canvas.height = height
  const ctx = canvas.getContext('2d')
  ctx.font = `600 ${fontSize}px system-ui, sans-serif`
  ctx.fillStyle = c.labelBg
  const radius = 10
  ctx.beginPath()
  ctx.moveTo(radius, 0)
  ctx.arcTo(width, 0, width, height, radius)
  ctx.arcTo(width, height, 0, height, radius)
  ctx.arcTo(0, height, 0, 0, radius)
  ctx.arcTo(0, 0, width, 0, radius)
  ctx.closePath()
  ctx.fill()
  ctx.fillStyle = c.label
  ctx.textBaseline = 'middle'
  ctx.fillText(text, padX, height / 2)

  const texture = new THREE.CanvasTexture(canvas)
  texture.colorSpace = THREE.SRGBColorSpace
  texture.minFilter = THREE.LinearFilter
  const sprite = new THREE.Sprite(
    new THREE.SpriteMaterial({ map: texture, transparent: true, depthWrite: false }),
  )
  const unit = 0.012 * scaleFactor
  sprite.scale.set(width * unit, height * unit, 1)
  return sprite
}

/* ─────────────────────────── 机器人 ─────────────────────────── */

function amrTypeSize(typeCode) {
  const info = amrTypes[String(typeCode)]
  if (!info) return { length: 1.0, width: 0.7, height: 0.4 }
  return {
    length: Math.max(0.4, (Number(info.length) || 1000) / 1000),
    width: Math.max(0.3, (Number(info.width) || 700) / 1000),
    height: Math.max(0.2, (Number(info.height) || 400) / 1000),
  }
}

let amrTypes = {}

function createRobotObject(robot) {
  const size = amrTypeSize(robot.amrType)
  const group = new THREE.Group()
  const body = new THREE.Mesh(
    new THREE.BoxGeometry(size.length, size.height, size.width),
    new THREE.MeshStandardMaterial({
      color: 0x22c55e,
      roughness: 0.5,
      metalness: 0.12,
      emissive: 0x0b3d20,
      emissiveIntensity: 0.55,
    }),
  )
  body.position.y = size.height / 2
  group.add(body)

  const nose = new THREE.Mesh(
    new THREE.ConeGeometry(Math.min(0.18, size.width * 0.25), 0.42, 4),
    new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.4 }),
  )
  nose.rotation.z = -Math.PI / 2
  nose.position.set(size.length / 2 + 0.18, size.height / 2, 0)
  group.add(nose)

  const ring = new THREE.Mesh(
    new THREE.TorusGeometry(Math.max(size.length, size.width) * 0.75, 0.04, 8, 32),
    new THREE.MeshBasicMaterial({ color: 0xffc53d, transparent: true, opacity: 0.95 }),
  )
  ring.rotation.x = Math.PI / 2
  ring.position.y = 0.05
  ring.visible = false
  ring.name = 'robot-ring'
  group.add(ring)

  const label = makeTextSprite(robot.id, palette(), 0.72)
  label.position.set(0, size.height + 0.3, 0)
  label.name = 'robot-label'
  group.add(label)

  group.position.set(robot.x, 0, -robot.y)
  group.rotation.y = (Number(robot.h) || 0) * Math.PI / 180
  group.userData = { robot, ring }
  return group
}

function upsertRobot(robot) {
  let object = robotObjects.get(robot.id)
  if (!object) {
    object = createRobotObject(robot)
    robotObjects.set(robot.id, object)
    groups.robots.add(object)
  }
  robotTargets.set(robot.id, {
    x: robot.x,
    z: -robot.y,
    rotation: (Number(robot.h) || 0) * Math.PI / 180,
  })
  object.userData.robot = robot
  const body = object.children[0]
  if (body?.material) body.material.color.set(robot.online === false ? 0x6b7280 : 0x22c55e)
  object.userData.ring.visible = robot.id === selectedRobotId.value
}

function updateRobots(delta) {
  const lerp = 1 - Math.exp(-delta * 8)
  for (const [id, object] of robotObjects) {
    const target = robotTargets.get(id)
    if (!target) continue
    object.position.x += (target.x - object.position.x) * lerp
    object.position.z += (target.z - object.position.z) * lerp
    let diff = target.rotation - object.rotation.y
    while (diff > Math.PI) diff -= Math.PI * 2
    while (diff < -Math.PI) diff += Math.PI * 2
    object.rotation.y += diff * lerp
  }
}

function normalizeRobot(key, payload) {
  if (!payload || typeof payload !== 'object') return null
  const pos = payload.position && typeof payload.position === 'object' ? payload.position : {}
  const rawX = Number(pos.x ?? payload.x)
  const rawY = Number(pos.y ?? payload.y)
  if (!Number.isFinite(rawX) || !Number.isFinite(rawY)) return null
  const rawH = Number(pos.h ?? payload.direction ?? payload.h)
  return {
    id: String(payload.RobotId ?? payload.robotId ?? key ?? ''),
    x: rawX / 1000,
    y: rawY / 1000,
    h: Number.isFinite(rawH) ? rawH : 0,
    mapCode: String(payload.map_code ?? payload.mapCode ?? ''),
    battery: payload.battery,
    amrType: String(payload.amr_type ?? payload.amrType ?? ''),
    online: payload.online === undefined || payload.online === null
      ? true
      : payload.online === true || String(payload.online) === '1',
    status: payload.status ?? '',
  }
}

/* ─────────────────────────── 相机 ─────────────────────────── */

function fitView(mode = 'iso', boundsHint = null) {
  if (!camera || !controls) return
  const bounds = boundsHint || mapBounds()
  const width = bounds.width ?? Math.max(4, bounds.maxX - bounds.minX)
  const depth = bounds.depth ?? Math.max(4, bounds.maxY - bounds.minY)
  const centerZ = bounds.centerZ ?? (bounds.minZ + bounds.maxZ) / 2
  const size = Math.max(width, depth, 6)
  const distance = size * (isMobile.value ? 1.2 : 0.9)
  const target = new THREE.Vector3(0, Math.max(0.5, centerZ), 0)
  if (mode === 'top') {
    camera.position.set(0, distance, 0.001)
  } else {
    camera.position.set(distance * 0.62, distance * 0.72, distance * 0.62)
  }
  controls.target.copy(target)
  controls.update()
}

/** 聚焦库区（BB 地图的货架与库位），世界坐标 = 地图坐标减去整体偏移。 */
function fitBinsView() {
  if (!camera || !controls) return
  const bins = currentMapBins()
  if (!bins.length) {
    fitView('iso')
    return
  }
  const bounds = mapBounds(bins)
  let minX = Infinity
  let maxX = -Infinity
  let minZ = Infinity
  let maxZ = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  for (const bin of bins) {
    minX = Math.min(minX, bin.x - bin.sx / 2)
    maxX = Math.max(maxX, bin.x + bin.sx / 2)
    minZ = Math.min(minZ, bin.z - bin.sz / 2)
    maxZ = Math.max(maxZ, bin.z + bin.sz / 2)
    minY = Math.min(minY, bin.y - bin.sy / 2)
    maxY = Math.max(maxY, bin.y + bin.sy / 2)
  }
  const centerX = (minX + maxX) / 2 - bounds.cx
  const centerZ = (minZ + maxZ) / 2 + bounds.cy
  const centerY = (minY + maxY) / 2
  const size = Math.max(maxX - minX, maxZ - minZ, 8)
  const distance = size * (isMobile.value ? 1.5 : 1.15)
  const target = new THREE.Vector3(centerX, centerY, centerZ)
  camera.position.set(
    centerX + distance * 0.55,
    centerY + distance * 0.62,
    centerZ + distance * 0.55,
  )
  controls.target.copy(target)
  controls.update()
}

function focusRobot(robot) {
  if (!camera || !controls) return
  selectedRobotId.value = robot.id
  for (const [id, object] of robotObjects) {
    object.userData.ring.visible = id === robot.id
  }
  const offset = camera.position.clone().sub(controls.target)
  offset.setLength(Math.min(Math.max(offset.length() * 0.45, 10), 80))
  const target = new THREE.Vector3(robot.x, 0.8, -robot.y)
  fitTween = {
    target,
    camera: target.clone().add(offset),
  }
}

/* ─────────────────────────── 可见性 ─────────────────────────── */

function applyVisibility() {
  if (!groups.areas) return
  groups.areas.visible = options.areas
  groups.edges.visible = options.edges
  groups.points.visible = options.edges
  groups.slots.visible = options.slots
  groups.totes.visible = options.totes
  groups.racks.visible = options.racks
  groups.robots.visible = options.robots
  groups.labels.visible = options.labels
  for (const object of robotObjects.values()) {
    const label = object.getObjectByName('robot-label')
    if (label) label.visible = options.labels
  }
}

watch(options, applyVisibility, { deep: true })
watch(selectedRobotId, () => {
  for (const [id, object] of robotObjects) {
    object.userData.ring.visible = id === selectedRobotId.value
  }
})
watch(darkMode, () => {
  if (!scene) return
  scene.background = new THREE.Color(palette().bg)
  rebuildScene()
})

/* ─────────────────────────── 数据加载 ─────────────────────────── */

function parseCssColor(value, fallback, fallbackOpacity) {
  const match = /rgba?\(([^)]+)\)/i.exec(String(value || ''))
  if (!match) {
    const color = fallback instanceof THREE.Color ? fallback : new THREE.Color(fallback)
    return { color, opacity: fallbackOpacity }
  }
  const parts = match[1].split(',').map((part) => Number.parseFloat(part.trim()))
  const color = new THREE.Color(
    (parts[0] || 0) / 255,
    (parts[1] || 0) / 255,
    (parts[2] || 0) / 255,
  )
  const alpha = Number.isFinite(parts[3]) ? parts[3] : fallbackOpacity
  return { color, opacity: Math.max(0.08, Math.min(0.6, alpha)) }
}

async function fetchJson(url) {
  const response = await fetch(url)
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    throw new Error(data?.detail || data?.message || `HTTP ${response.status}`)
  }
  return data
}

async function loadStore() {
  storeLoading.value = true
  storeError.value = ''
  try {
    const [binTypes, bins, racks] = await Promise.all([
      fetchJson('/api/store_cache/data?kind=binType'),
      fetchJson('/api/store_cache/data?kind=bin'),
      fetchJson('/api/store_cache/data?kind=rack'),
    ])
    storeBinTypes = {}
    for (const item of Array.isArray(binTypes) ? binTypes : []) {
      storeBinTypes[String(item.binTypeCode ?? item.code ?? '')] = item
    }
    storeBins = normalizeBins(Array.isArray(bins) ? bins : [], storeBinTypes)
    storeRacks = Array.isArray(racks) ? racks : []
    pendingFit = true
    rebuildScene()
  } catch (error) {
    storeBins = []
    storeRacks = []
    summary.binCount = 0
    summary.boundCount = 0
    summary.rackCount = 0
    summary.types = []
    storeError.value = String(error.message || error)
    message.error(`库位/货架数据不可用：${storeError.value}`)
    rebuildScene()
  } finally {
    storeLoading.value = false
  }
}

async function loadRackBindings() {
  binBindNotice.value = ''
  try {
    const mapCode = topo.value?.meta?.mapCode || ''
    const data = await fetchJson(
      `/api/store_cache/rack_bindings?map_code=${encodeURIComponent(mapCode)}`,
    )
    if (!data.success) throw new Error(data.error || '获取货架绑定失败')
    rackBindings = new Map()
    for (const item of data.racks || []) {
      if (item?.rackCode && item.carrierCode) {
        rackBindings.set(String(item.rackCode), item)
      }
    }
    binBindings = new Map()
    for (const item of data.bins || []) {
      if (item?.binCode) binBindings.set(String(item.binCode), item)
    }
    rebuildBinLayers()
  } catch (error) {
    const text = String(error.message || error)
    binBindNotice.value = text.includes('404')
      ? '货架绑定接口尚未生效，请重启服务后重试'
      : `料箱绑定状态不可用：${text}`
  }
}

async function loadMaps() {
  try {
    const data = await fetchJson('/api/json_topology/list')
    const files = Array.isArray(data.files) ? data.files : []
    mapOptions.value = files.map((file) => ({
      label: `${file.mapCode || file.id}${file.mapName ? ` · ${file.mapName}` : ''}`,
      value: file.id,
      code: file.mapCode || '',
    }))
    if (!mapOptions.value.length) {
      loadError.value = 'RCS 未返回可用地图'
      return
    }
    let preferredCode = ''
    try {
      const store = await fetchJson('/api/store_cache/status')
      preferredCode = String(store.mapCodes?.[0] || '')
    } catch {
      /* 缓存状态接口失败不影响地图加载 */
    }
    const preferred = mapOptions.value.find((item) => item.value === currentMapId.value)
      || mapOptions.value.find((item) => item.code === preferredCode)
      || mapOptions.value.find((item) => item.code === 'BB')
      || mapOptions.value[0]
    currentMapId.value = preferred.value
    await loadMap(preferred.value)
    if (preferredCode && preferred.code && preferred.code !== preferredCode) {
      message.info(`库位/货架缓存属于地图 ${preferredCode}，当前地图为 ${preferred.code}`)
    }
  } catch (error) {
    loadError.value = String(error.message || error)
  }
}

async function loadMap(id) {
  if (!id) return
  mapLoading.value = true
  loadError.value = ''
  let rendered = false
  try {
    const cached = await readCachedMap(id)
    if (cached?.data) {
      applyTopology(cached.data, '客户端缓存')
      rendered = true
      // 有缓存先用缓存；版本一致就不再下载整份地图
      let versionMatched = false
      try {
        const info = await fetchJson(
          `/api/json_topology/version?map_id=${encodeURIComponent(id)}`,
        )
        versionMatched = !cached.version || String(info.version || '') === String(cached.version)
      } catch {
        // 版本接口不可用时直接使用缓存
        versionMatched = true
      }
      if (versionMatched) {
        mapSource.value = '客户端缓存'
        return
      }
    }
    const data = await fetchJson(`/api/json_topology/raw?map_id=${encodeURIComponent(id)}`)
    saveCachedMap(id, data)
    applyTopology(data, 'RCS 实时')
  } catch (error) {
    if (!rendered) {
      loadError.value = `地图加载失败：${error.message || error}`
      topo.value = null
      rebuildScene()
    }
  } finally {
    mapLoading.value = false
  }
}

function applyTopology(data, source) {
  const parsed = parseTopologyJson(data, currentMapId.value)
  topo.value = parsed
  mapSource.value = source
  mapLabel.value = `${parsed.meta.mapCode || parsed.meta.name}${parsed.meta.version ? ` · v${parsed.meta.version}` : ''}`
  pendingFit = true
  rebuildScene()
  if (lastRawRobots.length) applyRobots(lastRawRobots)
}

async function loadAmrTypes() {
  try {
    const data = await fetchJson('/api/json_topology/amr_types')
    if (data && typeof data.types === 'object') amrTypes = data.types
  } catch {
    amrTypes = {}
  }
}

async function reloadAll() {
  // 绑定状态按货架站点查询（每站 1 条），后端 60 秒内复用；MQTT 实时消息由后端合并
  await Promise.all([loadMaps(), loadStore(), loadRackBindings()])
}

async function onMapChange(id) {
  currentMapId.value = id
  await loadMap(id)
  loadRackBindings()
}

/* ─────────────────────────── WebSocket ─────────────────────────── */

let robotWs = null
let reconnectTimer = 0
let heartbeatTimer = 0
let pageAlive = true

function connectRobotWs() {
  if (!pageAlive) return
  if (robotWs && (robotWs.readyState === 0 || robotWs.readyState === 1)) return
  try {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    robotWs = new WebSocket(`${proto}//${window.location.host}/ws/robot-status`)
    robotWs.onopen = () => {
      wsConnected.value = true
      if (heartbeatTimer) clearInterval(heartbeatTimer)
      heartbeatTimer = window.setInterval(() => {
        if (robotWs?.readyState === 1) robotWs.send('heartbeat')
      }, 15000)
    }
    robotWs.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data)
        if (!payload || payload.type === 'heartbeat') return
        // 高频位置/速度差异消息：只更新已有机器人的目标位姿
        if (payload.type === 'ROBOT_POSE') {
          applyPose(payload.data)
          return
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
        list.sort((a, b) => a.id.localeCompare(b.id, 'zh-CN', { numeric: true }))
        lastRawRobots = list
        applyRobots(list)
      } catch (error) {
        console.error('解析机器人状态失败', error)
      }
    }
    robotWs.onerror = () => { wsConnected.value = false }
    robotWs.onclose = () => {
      wsConnected.value = false
      if (heartbeatTimer) { clearInterval(heartbeatTimer); heartbeatTimer = 0 }
      robotWs = null
      if (pageAlive && !reconnectTimer) {
        reconnectTimer = window.setTimeout(() => {
          reconnectTimer = 0
          connectRobotWs()
        }, 3000)
      }
    }
  } catch {
    wsConnected.value = false
  }
}

function applyPose(entries) {
  if (!Array.isArray(entries) || !entries.length) return
  for (const entry of entries) {
    if (!entry || typeof entry !== 'object') continue
    const id = String(entry.id ?? entry.RobotId ?? '')
    const robot = robots.value.find((item) => item.id === id)
    if (!robot) continue
    const x = Number(entry.x)
    const y = Number(entry.y)
    const h = Number(entry.h ?? entry.direction)
    if (Number.isFinite(x)) robot.x = x / 1000
    if (Number.isFinite(y)) robot.y = y / 1000
    if (Number.isFinite(h)) robot.h = h
    upsertRobot(robot)
  }
}

function applyRobots(list) {
  const mapCode = topo.value?.meta?.mapCode || ''
  const filtered = list.filter((robot) => !mapCode || !robot.mapCode || robot.mapCode === mapCode)
  robots.value = filtered
  const alive = new Set()
  for (const robot of filtered) {
    alive.add(robot.id)
    upsertRobot(robot)
  }
  for (const [id, object] of [...robotObjects]) {
    if (alive.has(id)) continue
    groups.robots.remove(object)
    disposeObject(object)
    robotObjects.delete(id)
    robotTargets.delete(id)
  }
  if (selectedRobotId.value && !alive.has(selectedRobotId.value)) {
    selectedRobotId.value = null
  }
}

function disconnectRobotWs() {
  pageAlive = false
  if (heartbeatTimer) { clearInterval(heartbeatTimer); heartbeatTimer = 0 }
  if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = 0 }
  if (robotWs) {
    try { robotWs.close() } catch { /* ignore */ }
    robotWs = null
  }
  wsConnected.value = false
}

/* ─────────────────────────── 生命周期 ─────────────────────────── */

function syncMobile() {
  isMobile.value = mobileQuery?.matches ?? false
  if (isMobile.value) infoOpen.value = false
}

let bindingPollTimer = 0

function startBindingPolling() {
  stopBindingPolling()
  // MQTT 绑定消息由后端维护，页面每 15 秒取一次轻量快照（站点查询本身有 60 秒缓存）
  bindingPollTimer = window.setInterval(() => {
    if (document.hidden) return
    loadRackBindings()
  }, 15000)
}

function stopBindingPolling() {
  if (bindingPollTimer) {
    clearInterval(bindingPollTimer)
    bindingPollTimer = 0
  }
}

onMounted(async () => {
  syncMobile()
  document.documentElement.classList.add('map3d-lock')
  document.body.classList.add('map3d-lock')
  mobileQuery?.addEventListener?.('change', syncMobile)
  await loadAmrTypes()
  initScene()
  connectRobotWs()
  await Promise.all([loadStore(), loadMaps(), loadRackBindings()])
  startBindingPolling()
})

onBeforeUnmount(() => {
  disposed = true
  pageAlive = false
  stopBindingPolling()
  document.documentElement.classList.remove('map3d-lock')
  document.body.classList.remove('map3d-lock')
  mobileQuery?.removeEventListener?.('change', syncMobile)
  disconnectRobotWs()
  if (renderer) renderer.setAnimationLoop(null)
  if (resizeObserver) resizeObserver.disconnect()
  if (controls) controls.dispose()
  if (root) disposeObject(root)
  if (scene) scene.clear()
  if (renderer) renderer.dispose()
})
</script>

<template>
  <div ref="pageRef" class="map3d-page">
    <canvas ref="canvasRef" class="map3d-canvas"></canvas>

    <div class="map3d-top">
      <div class="map3d-heading">
        <strong>3D 地图</strong>
        <span class="map3d-sub">{{ mapLabel || '加载中' }}</span>
        <NTag v-if="mapSource" size="small" :bordered="false" round>{{ mapSource }}</NTag>
      </div>
      <div class="map3d-actions">
        <NSelect
          v-model:value="currentMapId"
          size="small"
          :options="mapOptions"
          :consistent-menu-width="false"
          class="map-select"
          @update:value="onMapChange"
        />
        <NButton size="small" type="primary" :loading="mapLoading || storeLoading" @click="reloadAll">
          刷新
        </NButton>
        <NButton size="small" @click="fitView('iso')">适配</NButton>
        <NButton size="small" @click="fitBinsView">库区</NButton>
        <NButton size="small" @click="fitView('top')">俯视</NButton>
        <NButton size="small" quaternary @click="infoOpen = !infoOpen">
          {{ infoOpen ? '收起' : '面板' }}
        </NButton>
      </div>
    </div>

    <div v-if="infoOpen" class="map3d-panel">
      <div class="panel-title">显示</div>
      <div class="panel-row"><span>仓位</span><NSwitch v-model:value="options.slots" size="small" /></div>
      <div class="panel-row"><span>料箱</span><NSwitch v-model:value="options.totes" size="small" /></div>
      <div class="panel-row"><span>货架</span><NSwitch v-model:value="options.racks" size="small" /></div>
      <div class="panel-row"><span>路网 / 点位</span><NSwitch v-model:value="options.edges" size="small" /></div>
      <div class="panel-row"><span>区域</span><NSwitch v-model:value="options.areas" size="small" /></div>
      <div class="panel-row"><span>机器人</span><NSwitch v-model:value="options.robots" size="small" /></div>
      <div class="panel-row"><span>标签</span><NSwitch v-model:value="options.labels" size="small" /></div>

      <div class="panel-title">统计</div>
      <div class="panel-stats">{{ statsText }}</div>

      <div v-if="summary.types.length" class="panel-title">库位类型</div>
      <div v-if="summary.types.length" class="legend">
        <span v-for="item in summary.types" :key="item.code" class="legend-item">
          <i :style="{ background: item.color }"></i>{{ item.name }} · {{ item.count }}
        </span>
      </div>

      <div v-if="storeError" class="panel-warn">
        {{ storeError }}（请在「服务管理 → 库位 / 货架缓存」刷新）
      </div>
      <div v-if="binBindNotice" class="panel-warn">{{ binBindNotice }}</div>
      <div v-if="storeNotice" class="panel-warn">{{ storeNotice }}</div>
    </div>

    <div v-if="infoOpen" class="map3d-robots">
      <div class="robots-head">
        <span>机器人 {{ robots.length }}</span>
        <em :class="wsConnected ? 'live' : 'offline'">{{ wsConnected ? '实时' : '离线' }}</em>
      </div>
      <div class="robots-list">
        <button
          v-for="robot in robots"
          :key="robot.id"
          class="robot-item"
          :class="{ selected: robot.id === selectedRobotId }"
          @click="focusRobot(robot)"
        >
          <b>{{ robot.id }}</b>
          <span>{{ robot.battery === undefined || robot.battery === null ? '-' : `${robot.battery}%` }}</span>
          <i :class="robot.online === false ? 'dot off' : 'dot on'"></i>
        </button>
        <div v-if="!robots.length" class="robots-empty">暂无机器人数据</div>
      </div>
    </div>

    <div v-if="mapLoading" class="map3d-loading">
      <NSpin size="large" description="加载地图..." />
    </div>

    <div v-if="loadError" class="map3d-error">
      {{ loadError }}
      <NButton size="tiny" @click="reloadAll">重试</NButton>
    </div>
  </div>
</template>

<style scoped>
.map3d-page {
  position: relative;
  width: 100vw;
  margin-left: calc(50% - 50vw);
  height: calc(100vh - 63px);
  overflow: hidden;
  background: #0a0f16;
}

.map3d-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
  touch-action: none;
}

.map3d-top {
  position: absolute;
  top: 10px;
  left: 10px;
  right: 10px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  pointer-events: none;
}

.map3d-heading {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 12px;
  background: rgba(10, 16, 24, 0.66);
  color: #e6edf3;
  backdrop-filter: blur(10px);
  pointer-events: auto;
}

.map3d-sub {
  font-size: 12px;
  opacity: 0.75;
}

.map3d-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 8px;
  border-radius: 12px;
  background: rgba(10, 16, 24, 0.66);
  backdrop-filter: blur(10px);
  pointer-events: auto;
  flex-wrap: wrap;
}

.map-select {
  width: 150px;
}

.map3d-panel {
  position: absolute;
  top: 74px;
  left: 10px;
  width: 220px;
  max-height: calc(100% - 150px);
  overflow: auto;
  padding: 12px;
  border-radius: 12px;
  background: rgba(10, 16, 24, 0.72);
  color: #dbe4ec;
  backdrop-filter: blur(12px);
  font-size: 13px;
}

.panel-title {
  margin: 8px 0 6px;
  font-size: 11px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  opacity: 0.55;
}

.panel-title:first-child {
  margin-top: 0;
}

.panel-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 3px 0;
}

.panel-stats {
  font-size: 12px;
  line-height: 1.6;
  opacity: 0.85;
}

.legend {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.legend-item {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  opacity: 0.9;
}

.legend-item i {
  width: 10px;
  height: 10px;
  border-radius: 2px;
  flex: none;
}

.panel-warn {
  margin-top: 8px;
  padding: 8px;
  border-radius: 8px;
  background: rgba(240, 160, 32, 0.16);
  color: #f0b45a;
  font-size: 12px;
  line-height: 1.5;
}

.map3d-robots {
  position: absolute;
  right: 10px;
  bottom: 10px;
  width: 210px;
  max-height: 46%;
  display: flex;
  flex-direction: column;
  padding: 10px;
  border-radius: 12px;
  background: rgba(10, 16, 24, 0.72);
  color: #dbe4ec;
  backdrop-filter: blur(12px);
}

.robots-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  margin-bottom: 6px;
}

.robots-head em {
  font-style: normal;
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
}

.robots-head em.live {
  color: #52c41a;
  background: rgba(82, 196, 26, 0.14);
}

.robots-head em.offline {
  color: #ff7875;
  background: rgba(255, 120, 117, 0.14);
}

.robots-list {
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.robot-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.05);
  color: inherit;
  font-size: 12px;
  cursor: pointer;
  text-align: left;
}

.robot-item.selected {
  border-color: #ffc53d;
  background: rgba(255, 197, 61, 0.12);
}

.robot-item b {
  flex: 1;
  font-weight: 600;
}

.robot-item span {
  opacity: 0.72;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: none;
}

.dot.on { background: #52c41a; }
.dot.off { background: #8c8c8c; }

.robots-empty {
  font-size: 12px;
  opacity: 0.55;
  padding: 6px 4px;
}

.map3d-loading {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(5, 8, 12, 0.35);
  pointer-events: none;
}

.map3d-error {
  position: absolute;
  left: 50%;
  bottom: 18px;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 10px;
  background: rgba(180, 40, 40, 0.9);
  color: #fff;
  font-size: 13px;
  max-width: min(92vw, 520px);
}

@media (max-width: 992px) {
  .map3d-page {
    height: calc(100vh - 33px - env(safe-area-inset-top));
  }
}

@media (max-width: 768px) {
  .map3d-top {
    top: calc(6px + env(safe-area-inset-top));
    left: 6px;
    right: 6px;
    gap: 6px;
    flex-direction: column;
    align-items: stretch;
  }

  .map3d-heading {
    display: none;
  }

  .map3d-actions {
    padding: 5px 6px;
    gap: 4px;
    flex-wrap: nowrap;
    overflow-x: auto;
    justify-content: flex-start;
    scrollbar-width: none;
  }

  .map3d-actions::-webkit-scrollbar {
    display: none;
  }

  .map3d-actions :deep(.n-button),
  .map3d-actions :deep(.n-select) {
    flex: none;
  }

  .map-select {
    width: 110px;
  }

  .map3d-panel {
    top: auto;
    bottom: 10px;
    left: 6px;
    right: 6px;
    width: auto;
    max-height: 38%;
    padding: 10px;
    display: grid;
    grid-template-columns: 1fr 1fr;
    column-gap: 12px;
  }

  .map3d-panel .panel-title,
  .map3d-panel .panel-stats,
  .map3d-panel .legend,
  .map3d-panel .panel-warn {
    grid-column: 1 / -1;
  }

  .map3d-robots {
    right: 6px;
    bottom: 10px;
    width: 172px;
    max-height: 34%;
  }

  /* 移动端面板展开时机器人列表上移，避免重叠 */
  .map3d-panel ~ .map3d-robots {
    bottom: calc(38% + 16px);
  }
}
</style>

<style>
/* 3D 页面占满视口，避免页面本身出现滚动条 */
html.map3d-lock,
body.map3d-lock {
  overflow: hidden;
}
</style>