<template>
  <div ref="wrapRef" class="xy-chart">
    <div v-if="seriesView.length" class="xy-legend">
      <span v-for="s in seriesView" :key="s.key" class="xy-legend-item">
        <i :style="{ background: s.color }"></i>
        {{ s.name }}
      </span>
      <span v-if="unitText" class="muted">{{ unitText }}</span>
    </div>
    <div class="xy-canvas-wrap" :style="{ height: height + 'px' }">
      <svg
        v-if="hasData"
        class="xy-svg"
        :width="size.w"
        :height="height"
        :viewBox="`0 0 ${size.w} ${height}`"
        @mousemove="onMove"
        @mouseleave="hover = null"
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
          <span v-if="unit" class="tt-meaning">{{ unit }}</span>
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

const wrapRef = ref(null)
const size = ref({ w: 800 })
const hover = ref(null)
const isDark = ref(false)
let resizeObserver = null
let themeObserver = null

function syncTheme() {
  isDark.value = document.documentElement.dataset.theme === 'dark'
}

const seriesView = computed(() => {
  const raw = Array.isArray(props.series) ? props.series : []
  const nonZero = raw.filter((s) =>
    (s.points || []).some((p) => Array.isArray(p) && (Number(p[0]) !== 0 || Number(p[1]) !== 0)),
  )
  const list = nonZero.length ? nonZero : raw
  const bounds = globalBounds(list)
  const w = Math.max(220, size.value.w)
  const plotW = w - pad.left - pad.right
  const plotH = Math.max(80, props.height - pad.top - pad.bottom)
  const xspan = bounds.xmax - bounds.xmin || 1
  const yspan = bounds.ymax - bounds.ymin || 1
  const scale = Math.min(plotW / xspan, plotH / yspan)
  const xMid = (bounds.xmin + bounds.xmax) / 2
  const yMid = (bounds.ymin + bounds.ymax) / 2
  const px = (x) => pad.left + plotW / 2 + (x - xMid) * scale
  const py = (y) => pad.top + plotH / 2 - (y - yMid) * scale
  return list.map((s, i) => {
    const pts = Array.isArray(s.points) ? s.points : []
    const pxPoints = pts
      .filter((p) => Array.isArray(p) && p.length >= 2)
      .map((p) => ({ x: px(Number(p[0])), y: py(Number(p[1])), dx: Number(p[0]), dy: Number(p[1]) }))
    return {
      key: `${s.name || s.title || i}-${i}`,
      ...s,
      name: s.name || s.tip || s.title || `轨迹 ${i + 1}`,
      scatter: !!s.scatter,
      color: s.color || (isDark.value ? DARK_PALETTE : PALETTE)[i % PALETTE.length],
      lineWidth: Number(s.lineWidth) || 1.5,
      pxPoints,
      px,
      py,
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

function niceTicks(min, max, count = 5) {
  const span = max - min
  if (!Number.isFinite(span) || span <= 0) return [{ v: min, label: fmt(min) }]
  const raw = span / count
  const mag = Math.pow(10, Math.floor(Math.log10(raw)))
  const norm = raw / mag
  const step = (norm >= 5 ? 10 : norm >= 2 ? 5 : norm >= 1 ? 2 : 1) * mag
  const start = Math.ceil(min / step) * step
  const out = []
  for (let v = start; v <= max + step * 0.001 && out.length < 12; v += step) {
    out.push({ v, label: fmt(v) })
  }
  return out
}

const xTicks = computed(() => {
  const list = seriesView.value
  if (!list.length) return []
  const b = globalBounds(list)
  const s0 = list[0]
  const w = size.value.w
  const plotW = w - pad.left - pad.right
  const xspan = b.xmax - b.xmin || 1
  return niceTicks(b.xmin, b.xmax).map((t) => ({
    ...t,
    px: clamp(s0.px(t.v), pad.left, w - pad.right),
  }))
})

const yTicks = computed(() => {
  const list = seriesView.value
  if (!list.length) return []
  const b = globalBounds(list)
  const s0 = list[0]
  return niceTicks(b.ymin, b.ymax).map((t) => ({
    ...t,
    py: clamp(s0.py(t.v), pad.top, props.height - pad.bottom),
  }))
})

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v))
}

function fmt(v) {
  if (v == null || !Number.isFinite(Number(v))) return ''
  const n = Number(v)
  const a = Math.abs(n)
  if (a >= 100000) return n.toFixed(0)
  if (a >= 10) return parseFloat(n.toFixed(1)).toString()
  if (a >= 1) return parseFloat(n.toFixed(2)).toString()
  return parseFloat(n.toPrecision(3)).toString()
}

function onMove(evt) {
  const rect = wrapRef.value?.getBoundingClientRect()
  if (!rect) return
  const mx = evt.clientX - rect.left
  const my = evt.clientY - rect.top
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
    px: best.p.x,
    py: best.p.y,
    tipLeft,
    tipTop,
  }
}

let drawTimer = 0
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
})

watch(
  () => props.series,
  () => {
    hover.value = null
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
  gap: 12px;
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

.xy-canvas-wrap {
  position: relative;
  width: 100%;
  overflow: visible;
}

.xy-svg {
  display: block;
  max-width: 100%;
  user-select: none;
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