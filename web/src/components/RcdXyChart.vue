<template>
  <div ref="wrapRef" class="xy-chart">
    <div v-if="seriesView.length" class="xy-legend">
      <span v-for="s in seriesView" :key="s.key" class="xy-legend-item">
        <i :style="{ background: s.color }"></i>
        {{ s.name }}
      </span>
      <span v-if="unitText" class="muted">{{ unitText }}</span>
      <span class="xy-legend-spacer"></span>
      <span v-if="zoomText" class="xy-zoom-text">{{ zoomText }}</span>
      <button class="xy-tool-btn" type="button" title="缩小" @click="zoomBy(1 / 1.5)">－</button>
      <button class="xy-tool-btn" type="button" title="放大" @click="zoomBy(1.5)">＋</button>
      <button class="xy-tool-btn" type="button" @click="resetView">重置缩放</button>
      <span class="xy-hint">滚轮缩放 · 拖拽平移 · 双击重置</span>
    </div>
    <div class="xy-canvas-wrap" :style="{ height: height + 'px' }">
      <svg
        v-if="hasData"
        class="xy-svg"
        :class="{ dragging }"
        :width="size.w"
        :height="height"
        :viewBox="`0 0 ${size.w} ${height}`"
        @mousemove="onMove"
        @mouseleave="onMouseLeave"
        @mousedown="onMouseDown"
        @wheel.prevent="onWheel"
        @dblclick="resetView"
      >
        <g class="xy-grid">
          <line
            v-for="tk in xTicks"
            :key="'xg' + tk.v"
            :x1="tk.px"
            :x2="tk.px"
            :y1="pad.top"
            :y2="height - pad.bottom"
          />
          <line
            v-for="tk in yTicks"
            :key="'yg' + tk.v"
            :x1="pad.left"
            :x2="size.w - pad.right"
            :y1="tk.py"
            :y2="tk.py"
          />
        </g>
        <g class="xy-axis">
          <line :x1="pad.left" :x2="size.w - pad.right" :y1="height - pad.bottom" :y2="height - pad.bottom" />
          <line :x1="pad.left" :x2="pad.left" :y1="pad.top" :y2="height - pad.bottom" />
        </g>
        <g class="xy-ticks">
          <text
            v-for="tk in xTicks"
            :key="'xt' + tk.v"
            :x="tk.px"
            :y="height - pad.bottom + 16"
            text-anchor="middle"
          >
            {{ tk.label }}
          </text>
          <text
            v-for="tk in yTicks"
            :key="'yt' + tk.v"
            :x="pad.left - 6"
            :y="tk.py + 4"
            text-anchor="end"
          >
            {{ tk.label }}
          </text>
        </g>
        <g v-for="s in seriesView" :key="s.key">
          <path
            v-if="s.scatter && s.pxPoints.length"
            :d="scatterPath(s.pxPoints)"
            fill="none"
            :stroke="s.color"
            stroke-width="3"
            stroke-linecap="round"
            opacity="0.4"
          />
          <template v-else>
            <polyline
              v-if="s.pxPoints.length > 1"
              :points="s.pxPoints.map((p) => `${p.x},${p.y}`).join(' ') "
              fill="none"
              :stroke="s.color"
              :stroke-width="s.lineWidth"
              stroke-linejoin="round"
              stroke-linecap="round"
              opacity="0.9"
            />
            <circle
              v-else-if="s.pxPoints.length === 1"
              :cx="s.pxPoints[0].x"
              :cy="s.pxPoints[0].y"
              r="3"
              :fill="s.color"
            />
            <circle
              v-if="s.pxPoints.length > 1"
              :cx="s.pxPoints[0].x"
              :cy="s.pxPoints[0].y"
              r="3.5"
              :fill="s.color"
              stroke="#fff"
              stroke-width="1"
            />
          </template>
        </g>
        <g v-if="hover">
          <circle
            :cx="hover.px"
            :cy="hover.py"
            r="5"
            fill="none"
            :stroke="hover.color"
            stroke-width="2"
          />
        </g>
        <text :x="pad.left" :y="13" class="xy-label">Y</text>
        <text :x="size.w - pad.right" :y="height - 4" text-anchor="end" class="xy-label">X</text>
      </svg>
      <div v-else class="chart-empty">暂无可绘制的 XY 轨迹数据</div>
      <div
        v-if="hover"
        class="chart-tooltip"
        :style="{ left: hover.tipLeft + 'px', top: hover.tipTop + 'px' }"
      >
        <div class="tt-time">{{ hover.name }}</div>
        <div class="tt-row">
          <i :style="{ background: hover.color }"></i>
          <span class="tt-val">
            X {{ fmt(hover.x) }} · Y {{ fmt(hover.y) }}
          </span>
          <span v-if="hover.t != null" class="tt-meaning">t = {{ hover.t.toFixed(3) }} s</span>
          <span v-else-if="unit" class="tt-meaning">{{ unit }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  series: { type: Array, default: () => [] },
  height: { type: Number, default: 430 },
})

const PALETTE = ['#2563eb', '#16a34a', '#f59e0b', '#dc2626', '#9333ea', '#0891b2']
const DARK_PALETTE = ['#60a5fa', '#4ade80', '#fbbf24', '#f87171', '#c084fc', '#22d3ee']
const pad = { left: 64, right: 26, top: 20, bottom: 40 }
const MAX_ZOOM = 500

const wrapRef = ref(null)
const size = ref({ w: 800 })
const hover = ref(null)
const isDark = ref(false)
const view = ref({ cx: 0, cy: 0, zoom: 1 })
const dragging = ref(false)
let resizeObserver = null
let themeObserver = null
let dragState = null
let drawTimer = 0

function syncTheme() {
  isDark.value = document.documentElement.dataset.theme === 'dark'
}

const rawList = computed(() => {
  const raw = Array.isArray(props.series) ? props.series : []
  const nonZero = raw.filter((s) =>
    (s.points || []).some((p) => Array.isArray(p) && (Number(p[0]) !== 0 || Number(p[1]) !== 0)),
  )
  return nonZero.length ? nonZero : raw
})

const bounds = computed(() => globalBounds(rawList.value))

const plotW = computed(() => Math.max(60, size.value.w - pad.left - pad.right))
const plotH = computed(() => Math.max(60, props.height - pad.top - pad.bottom))

const baseScaleX = computed(() => {
  const b = bounds.value
  return (b.xmax - b.xmin || 1) / plotW.value
})

const baseScaleY = computed(() => {
  const b = bounds.value
  return (b.ymax - b.ymin || 1) / plotH.value
})

const viewState = computed(() => {
  const b = bounds.value
  const zoom = clamp(Number(view.value.zoom) || 1, 1, MAX_ZOOM)
  const scaleX = baseScaleX.value / zoom
  const scaleY = baseScaleY.value / zoom
  const halfW = (plotW.value * scaleX) / 2
  const halfH = (plotH.value * scaleY) / 2
  const fullCx = (b.xmin + b.xmax) / 2
  const fullCy = (b.ymin + b.ymax) / 2
  const maxDx = Math.max(0, (b.xmax - b.xmin) / 2 - halfW)
  const maxDy = Math.max(0, (b.ymax - b.ymin) / 2 - halfH)
  const cx = zoom <= 1 ? fullCx : clamp(view.value.cx, fullCx - maxDx, fullCx + maxDx)
  const cy = zoom <= 1 ? fullCy : clamp(view.value.cy, fullCy - maxDy, fullCy + maxDy)
  return {
    zoom,
    scaleX,
    scaleY,
    cx,
    cy,
    xmin: cx - halfW,
    xmax: cx + halfW,
    ymin: cy - halfH,
    ymax: cy + halfH,
  }
})

const zoomText = computed(() =>
  viewState.value.zoom > 1.01 ? `${viewState.value.zoom.toFixed(1)}×` : '',
)

function mapX(x) {
  const v = viewState.value
  return pad.left + plotW.value / 2 + (x - v.cx) / v.scaleX
}

function mapY(y) {
  const v = viewState.value
  return pad.top + plotH.value / 2 - (y - v.cy) / v.scaleY
}

const seriesView = computed(() => {
  return rawList.value.map((s, i) => {
    const pts = Array.isArray(s.points) ? s.points : []
    const pxPoints = pts
      .filter((p) => Array.isArray(p) && p.length >= 2)
      .map((p) => ({
        x: mapX(Number(p[0])),
        y: mapY(Number(p[1])),
        dx: Number(p[0]),
        dy: Number(p[1]),
        dt: p.length >= 3 && Number.isFinite(Number(p[2])) ? Number(p[2]) : null,
      }))
    return {
      key: `${s.name || s.title || i}-${i}`,
      ...s,
      name: s.name || s.tip || s.title || `轨迹 ${i + 1}`,
      scatter: !!s.scatter,
      color: s.color || (isDark.value ? DARK_PALETTE : PALETTE)[i % PALETTE.length],
      lineWidth: Number(s.lineWidth) || 1.5,
      pxPoints,
    }
  })
})

function scatterPath(pts) {
  let d = ''
  for (const p of pts) {
    d += `M${p.x.toFixed(1)} ${p.y.toFixed(1)}h0.01`
  }
  return d
}

const unit = computed(() => {
  const u = seriesView.value.map((s) => s.unit).find((v) => !!v)
  return u || ''
})

const unitText = computed(() => {
  const ux = seriesView.value.map((s) => s.unit_x).find((v) => !!v) || ''
  const uy = seriesView.value.map((s) => s.unit_y).find((v) => !!v) || ''
  if (ux || uy) {
    return [ux ? `X：${ux}` : '', uy ? `Y：${uy}` : ''].filter(Boolean).join(' · ')
  }
  return unit.value ? `单位：${unit.value}` : ''
})

const hasData = computed(() => seriesView.value.some((s) => s.pxPoints.length > 0))

function globalBounds(list) {
  let xmin = Infinity
  let xmax = -Infinity
  let ymin = Infinity
  let ymax = -Infinity
  for (const s of list) {
    for (const p of s.points || []) {
      if (!Array.isArray(p) || p.length < 2) continue
      const x = Number(p[0])
      const y = Number(p[1])
      if (!Number.isFinite(x) || !Number.isFinite(y)) continue
      if (x < xmin) xmin = x
      if (x > xmax) xmax = x
      if (y < ymin) ymin = y
      if (y > ymax) ymax = y
    }
  }
  if (!Number.isFinite(xmin)) return { xmin: 0, xmax: 1, ymin: 0, ymax: 1 }
  if (xmin === xmax) {
    const d = Math.abs(xmin) > 1 ? Math.abs(xmin) * 0.01 : 1
    xmin -= d
    xmax += d
  }
  if (ymin === ymax) {
    const d = Math.abs(ymin) > 1 ? Math.abs(ymin) * 0.01 : 1
    ymin -= d
    ymax += d
  }
  const xpad = (xmax - xmin) * 0.06
  const ypad = (ymax - ymin) * 0.06
  return {
    xmin: xmin - xpad,
    xmax: xmax + xpad,
    ymin: ymin - ypad,
    ymax: ymax + ypad,
  }
}

function fmt(v) {
  if (v == null || !Number.isFinite(Number(v))) return ''
  const n = Number(v)
  const a = Math.abs(n)
  if (a >= 10) return parseFloat(n.toFixed(2)).toString()
  if (a >= 1) return parseFloat(n.toFixed(3)).toString()
  return parseFloat(n.toPrecision(4)).toString()
}

function fmtTick(v, step) {
  const digits = step >= 10 ? 0 : step >= 1 ? 1 : Math.min(4, Math.ceil(-Math.log10(step)) + 1)
  return parseFloat(Number(v).toFixed(digits)).toString()
}

function niceTicks(min, max, count = 5) {
  const span = max - min
  if (!Number.isFinite(span) || span <= 0) return [{ v: min, label: fmtTick(min, span || 1) }]
  const raw = span / count
  const mag = Math.pow(10, Math.floor(Math.log10(raw)))
  const norm = raw / mag
  const step = (norm >= 5 ? 10 : norm >= 2 ? 5 : norm >= 1 ? 2 : 1) * mag
  const start = Math.ceil(min / step) * step
  const out = []
  for (let v = start; v <= max + step * 0.001 && out.length < 14; v += step) {
    out.push({ v, label: fmtTick(v, step) })
  }
  return out
}

const xTicks = computed(() => {
  if (!seriesView.value.length) return []
  const v = viewState.value
  const w = size.value.w
  const count = Math.max(3, Math.floor(plotW.value / 90))
  return niceTicks(v.xmin, v.xmax, count).map((t) => ({
    ...t,
    px: clamp(mapX(t.v), pad.left, w - pad.right),
  }))
})

const yTicks = computed(() => {
  if (!seriesView.value.length) return []
  const v = viewState.value
  const count = Math.max(3, Math.floor(plotH.value / 50))
  return niceTicks(v.ymin, v.ymax, count).map((t) => ({
    ...t,
    py: clamp(mapY(t.v), pad.top, props.height - pad.bottom),
  }))
})

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v))
}

function resetView() {
  view.value = { cx: 0, cy: 0, zoom: 1 }
  hover.value = null
}

function applyZoomAt(nextZoom, mx, my) {
  if (!hasData.value) return
  const b = bounds.value
  const zoom = clamp(nextZoom, 1, MAX_ZOOM)
  if (zoom <= 1.0001) {
    view.value = { cx: (b.xmin + b.xmax) / 2, cy: (b.ymin + b.ymax) / 2, zoom: 1 }
    hover.value = null
    return
  }
  const cur = viewState.value
  const newScaleX = baseScaleX.value / zoom
  const newScaleY = baseScaleY.value / zoom
  const dx = mx - (pad.left + plotW.value / 2)
  const dy = my - (pad.top + plotH.value / 2)
  const dataX = cur.cx + dx * cur.scaleX
  const dataY = cur.cy - dy * cur.scaleY
  view.value = {
    cx: dataX - dx * newScaleX,
    cy: dataY + dy * newScaleY,
    zoom,
  }
  hover.value = null
}

function zoomBy(factor) {
  applyZoomAt(
    viewState.value.zoom * factor,
    pad.left + plotW.value / 2,
    pad.top + plotH.value / 2,
  )
}

function onWheel(evt) {
  if (!hasData.value) return
  const rect = wrapRef.value?.getBoundingClientRect()
  if (!rect) return
  const mx = clamp(evt.clientX - rect.left, pad.left, size.value.w - pad.right)
  const my = clamp(evt.clientY - rect.top, pad.top, props.height - pad.bottom)
  const factor = evt.deltaY < 0 ? 1.25 : 1 / 1.25
  applyZoomAt(viewState.value.zoom * factor, mx, my)
}

function onMouseDown(evt) {
  if (evt.button !== 0 || !hasData.value) return
  const rect = wrapRef.value?.getBoundingClientRect()
  if (!rect) return
  const mx = evt.clientX - rect.left
  const my = evt.clientY - rect.top
  if (mx < pad.left || mx > size.value.w - pad.right || my < pad.top || my > props.height - pad.bottom) {
    return
  }
  dragState = {
    startX: evt.clientX,
    startY: evt.clientY,
    cx: viewState.value.cx,
    cy: viewState.value.cy,
    scaleX: viewState.value.scaleX,
    scaleY: viewState.value.scaleY,
    moved: false,
  }
  window.addEventListener('mousemove', onWindowMouseMove)
  window.addEventListener('mouseup', onWindowMouseUp)
}

function onWindowMouseMove(evt) {
  if (!dragState) return
  const dx = evt.clientX - dragState.startX
  const dy = evt.clientY - dragState.startY
  if (!dragState.moved && Math.abs(dx) + Math.abs(dy) > 2) {
    dragState.moved = true
    dragging.value = true
  }
  if (!dragState.moved || viewState.value.zoom <= 1.0001) return
  view.value = {
    cx: dragState.cx - dx * dragState.scaleX,
    cy: dragState.cy + dy * dragState.scaleY,
    zoom: viewState.value.zoom,
  }
  hover.value = null
}

function onWindowMouseUp() {
  window.removeEventListener('mousemove', onWindowMouseMove)
  window.removeEventListener('mouseup', onWindowMouseUp)
  dragState = null
  dragging.value = false
}

function onMove(evt) {
  if (dragState && dragState.moved) return
  const rect = wrapRef.value?.getBoundingClientRect()
  if (!rect) return
  const mx = evt.clientX - rect.left
  const my = evt.clientY - rect.top
  if (mx < pad.left || mx > size.value.w - pad.right || my < pad.top || my > props.height - pad.bottom) {
    hover.value = null
    return
  }
  let best = null
  let bestD = 22 * 22
  for (const s of seriesView.value) {
    for (const p of s.pxPoints) {
      const dx = p.x - mx
      const dy = p.y - my
      const d = dx * dx + dy * dy
      if (d < bestD) {
        bestD = d
        best = { s, p }
      }
    }
  }
  if (!best) {
    hover.value = null
    return
  }
  const tipLeft = Math.min(Math.max(best.p.x + 12, 8), Math.max(8, size.value.w - 290))
  const tipTop = Math.max(best.p.y - 12, 8)
  hover.value = {
    name: best.s.name,
    color: best.s.color,
    x: best.p.dx,
    y: best.p.dy,
    t: best.p.dt,
    px: best.p.x,
    py: best.p.y,
    tipLeft,
    tipTop,
  }
}

function onMouseLeave() {
  if (dragState && dragState.moved) return
  hover.value = null
}

function refreshSize() {
  const el = wrapRef.value
  if (!el) return
  const w = Math.max(220, el.clientWidth || 800)
  if (w !== size.value.w) size.value = { w }
  clearTimeout(drawTimer)
  drawTimer = setTimeout(() => {
    if (el.clientWidth) size.value = { w: Math.max(220, el.clientWidth) }
  }, 0)
}

onMounted(async () => {
  syncTheme()
  await nextTick()
  refreshSize()
  if (typeof ResizeObserver !== 'undefined' && wrapRef.value) {
    resizeObserver = new ResizeObserver(() => refreshSize())
    resizeObserver.observe(wrapRef.value)
  }
  if (typeof MutationObserver !== 'undefined') {
    themeObserver = new MutationObserver(syncTheme)
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme', 'class'],
    })
  }
})

onBeforeUnmount(() => {
  clearTimeout(drawTimer)
  if (resizeObserver) resizeObserver.disconnect()
  if (themeObserver) themeObserver.disconnect()
  window.removeEventListener('mousemove', onWindowMouseMove)
  window.removeEventListener('mouseup', onWindowMouseUp)
})

watch(
  () => props.series,
  () => {
    resetView()
    nextTick(refreshSize)
  },
  { deep: false },
)

watch(
  () => props.height,
  () => nextTick(refreshSize),
)
</script>

<style scoped>
.xy-chart {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.xy-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  align-items: center;
  font-size: 12px;
}

.xy-legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.xy-legend-item i {
  width: 10px;
  height: 10px;
  border-radius: 2px;
  display: inline-block;
}

.xy-legend-spacer {
  flex: 1 1 auto;
}

.xy-tool-btn {
  border: 1px solid var(--rcd-border, #e3e6ec);
  background: var(--rcd-card, #fff);
  color: var(--rcd-muted, #6b7280);
  border-radius: 5px;
  padding: 1px 8px;
  font-size: 11.5px;
  cursor: pointer;
  font-family: inherit;
}

.xy-tool-btn:hover {
  color: var(--rcd-accent, #18a058);
  border-color: var(--rcd-accent, #18a058);
}

.xy-zoom-text {
  color: var(--rcd-accent, #18a058);
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}

.xy-hint {
  color: var(--rcd-muted, #6b7280);
  font-size: 11px;
}

.xy-canvas-wrap {
  position: relative;
  width: 100%;
  overflow: visible;
}

.xy-svg {
  display: block;
  max-width: 100%;
  user-select: none;
  cursor: crosshair;
}

.xy-svg.dragging {
  cursor: grabbing;
}

.xy-grid line {
  stroke: rgba(127, 127, 127, 0.18);
  stroke-width: 1;
}

.xy-axis line {
  stroke: rgba(127, 127, 127, 0.55);
  stroke-width: 1;
}

.xy-ticks text {
  fill: var(--rcd-muted, #6b7280);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.xy-label {
  fill: var(--rcd-muted, #6b7280);
  font-size: 11px;
}

.chart-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  color: var(--rcd-muted, #6b7280);
  font-size: 13px;
}

.chart-tooltip {
  position: absolute;
  z-index: 10;
  padding: 7px 9px;
  border-radius: 7px;
  background: #1f2937;
  color: #f9fafb;
  font-size: 12px;
  line-height: 1.5;
  pointer-events: none;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.25);
  white-space: normal;
  max-width: min(320px, 82vw);
  overflow-wrap: anywhere;
}

.tt-time {
  font-weight: 600;
  margin-bottom: 2px;
}

.tt-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.tt-row i {
  width: 9px;
  height: 9px;
  border-radius: 2px;
  display: inline-block;
}

.tt-val {
  font-variant-numeric: tabular-nums;
}

.tt-meaning {
  color: #cbd5e1;
}
</style>
