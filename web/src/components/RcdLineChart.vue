<template>
  <div ref="containerRef" class="rcd-chart">
    <div class="rcd-chart-legend">
      <span
        v-for="s in seriesView"
        :key="s.key"
        class="legend-item"
        :title="`${s.tip || s.title}（${s.title}）`"
      >
        <i :style="{ background: s.color }"></i>
        <span class="legend-name">{{ s.name }}</span>
        <span class="legend-axis">{{ s.axis === 'right' ? '右轴' : '左轴' }}</span>
      </span>
      <span class="legend-spacer"></span>
      <button class="chart-reset" type="button" @click="resetView">重置缩放</button>
      <span class="chart-hint">滚轮缩放 · 拖拽平移 · 双击重置</span>
    </div>
    <div class="rcd-chart-canvas-wrap" :style="{ height: height + 'px' }">
      <canvas
        ref="canvasRef"
        @mousemove="onMouseMove"
        @mouseleave="onMouseLeave"
        @wheel.prevent="onWheel"
        @mousedown="onMouseDown"
        @dblclick="resetView"
      ></canvas>
      <div v-if="!hasData" class="chart-empty">暂无可绘制的曲线数据</div>
      <div
        v-if="hover"
        class="chart-tooltip"
        :style="{ left: hover.tipLeft + 'px', top: hover.tipTop + 'px' }"
      >
        <div class="tt-time">{{ hover.timeLabel }}</div>
        <div v-for="r in hover.rows" :key="r.key" class="tt-row">
          <i :style="{ background: r.color }"></i>
          <span class="tt-name">{{ r.name }}</span>
          <span class="tt-val">{{ r.valueText }}</span>
          <span v-if="r.meaning" class="tt-meaning">{{ r.meaning }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  series: { type: Array, default: () => [] },
  wallStartMs: { type: Number, default: null },
  height: { type: Number, default: 420 },
})

const PALETTE = [
  '#2563eb',
  '#16a34a',
  '#f59e0b',
  '#dc2626',
  '#9333ea',
  '#0891b2',
  '#db2777',
  '#65a30d',
  '#ea580c',
  '#4f46e5',
  '#0d9488',
  '#a16207',
]

const DARK_PALETTE = [
  '#60a5fa',
  '#4ade80',
  '#fbbf24',
  '#f87171',
  '#c084fc',
  '#22d3ee',
  '#f472b6',
  '#a3e635',
  '#fb923c',
  '#818cf8',
  '#2dd4bf',
  '#facc15',
]

const containerRef = ref(null)
const canvasRef = ref(null)
const isDark = ref(false)
const size = ref({ w: 800, h: props.height })
const view = ref({ t0: 0, t1: 1 })
const fullRange = ref({ t0: 0, t1: 1 })
const hover = ref(null)

let rafId = 0
let drawFallbackTimer = 0
let resizeObserver = null
let themeObserver = null
let dragState = null
let geom = { left: 0, top: 0, plotW: 0, plotH: 0, w: 0, h: 0 }

const seriesView = computed(() => {
  const list = Array.isArray(props.series) ? props.series : []
  return list.map((s, i) => {
    const points = Array.isArray(s.points) ? s.points : []
    return {
      ...s,
      key: `${s.topic_id ?? ''}:${s.label ?? ''}:${s.title ?? i}`,
      points,
      color: s.color || (isDark.value ? DARK_PALETTE : PALETTE)[i % PALETTE.length],
      axis: s.axis === 'right' ? 'right' : 'left',
      name: s.tip || s.title || `曲线 ${i + 1}`,
      valueLabels: s.value_labels || null,
      unit: s.unit || '',
      lineWidth: Number(s.lineWidth) || 1.5,
    }
  })
})

const hasData = computed(() => seriesView.value.some((s) => s.points.length > 0))

const hasRightAxis = computed(() => seriesView.value.some((s) => s.axis === 'right'))

function fmtNum(v, digits = 4) {
  if (v === null || v === undefined || !Number.isFinite(Number(v))) return '—'
  const n = Number(v)
  if (Number.isInteger(n)) return String(n)
  const a = Math.abs(n)
  if (a >= 100000) return n.toFixed(2).replace(/\.?0+$/, '')
  if (a >= 1) return parseFloat(n.toFixed(digits)).toString()
  return parseFloat(n.toPrecision(4)).toString()
}

function fmtAxisTick(v, step) {
  const a = Math.abs(v)
  if (a >= 1e6) return `${parseFloat((v / 1e6).toFixed(2))}M`
  if (a >= 1e4) return `${parseFloat((v / 1e3).toFixed(2))}k`
  const digits = step < 1 ? Math.min(6, Math.max(0, Math.ceil(-Math.log10(step)) + 1)) : 0
  return Number.isInteger(v) && digits === 0 ? String(v) : parseFloat(v.toFixed(digits)).toString()
}

function fmtWallTime(t) {
  if (props.wallStartMs == null || t == null) return ''
  const d = new Date(props.wallStartMs + t * 1000)
  const p = (x, n = 2) => String(x).padStart(n, '0')
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`
}

function niceStep(range, count) {
  if (!(range > 0)) return 1
  const raw = range / Math.max(1, count)
  const mag = Math.pow(10, Math.floor(Math.log10(raw)))
  const norm = raw / mag
  let mult = 10
  if (norm <= 1) mult = 1
  else if (norm <= 2) mult = 2
  else if (norm <= 2.5) mult = 2.5
  else if (norm <= 5) mult = 5
  return mult * mag
}

function computeFullRange() {
  let minT = Infinity
  let maxT = -Infinity
  for (const s of seriesView.value) {
    for (const pt of s.points) {
      const t = Number(pt[0])
      if (!Number.isFinite(t)) continue
      if (t < minT) minT = t
      if (t > maxT) maxT = t
    }
  }
  if (!Number.isFinite(minT) || !Number.isFinite(maxT)) {
    return { t0: 0, t1: 1 }
  }
  if (maxT <= minT) {
    const pad = Math.max(0.5, Math.abs(minT) * 0.05)
    return { t0: minT - pad, t1: maxT + pad }
  }
  return { t0: minT, t1: maxT }
}

function resetView() {
  const r = computeFullRange()
  fullRange.value = r
  view.value = { ...r }
  hover.value = null
  scheduleDraw()
}

function lowerBound(points, t) {
  let lo = 0
  let hi = points.length
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (Number(points[mid][0]) < t) lo = mid + 1
    else hi = mid
  }
  return lo
}

function valueAt(s, t) {
  const pts = s.points
  if (!pts.length) return null
  if (s.step) {
    const i = lowerBound(pts, t)
    const idx = Math.max(0, Math.min(pts.length - 1, i > 0 ? i - 1 : 0))
    if (pts[idx][1] === null || pts[idx][1] === undefined) return null
    return { index: idx, t: Number(pts[idx][0]), v: Number(pts[idx][1]) }
  }
  const i = lowerBound(pts, t)
  let idx = i
  if (i >= pts.length) idx = pts.length - 1
  else if (i > 0) {
    const d0 = Math.abs(Number(pts[i - 1][0]) - t)
    const d1 = Math.abs(Number(pts[i][0]) - t)
    idx = d0 <= d1 ? i - 1 : i
  }
  if (pts[idx][1] === null || pts[idx][1] === undefined) return null
  return { index: idx, t: Number(pts[idx][0]), v: Number(pts[idx][1]) }
}

function pxToT(px) {
  const { left, plotW } = geom
  if (!(plotW > 0)) return view.value.t0
  return view.value.t0 + ((px - left) / plotW) * (view.value.t1 - view.value.t0)
}

function tToPx(t) {
  const { left, plotW } = geom
  const span = view.value.t1 - view.value.t0 || 1
  return left + ((t - view.value.t0) / span) * plotW
}

function axisDomain(axis, side) {
  const { t0, t1 } = view.value
  let min = Infinity
  let max = -Infinity
  for (const s of seriesView.value) {
    if (s.axis !== axis) continue
    for (const pt of s.points) {
      const t = Number(pt[0])
      if (t < t0 || t > t1) continue
      if (pt[1] === null || pt[1] === undefined) continue
      const v = Number(pt[1])
      if (!Number.isFinite(v)) continue
      if (v < min) min = v
      if (v > max) max = v
    }
  }
  if (!Number.isFinite(min) || !Number.isFinite(max)) {
    return { min: 0, max: 1 }
  }
  if (max === min) {
    const pad = Math.max(1, Math.abs(max) * 0.05)
    return { min: min - pad, max: max + pad }
  }
  const pad = (max - min) * 0.06
  return { min: min - pad, max: max + pad }
}

function yToPx(v, domain) {
  const { top, plotH } = geom
  const span = domain.max - domain.min || 1
  return top + plotH - ((v - domain.min) / span) * plotH
}

function scheduleDraw() {
  if (rafId || drawFallbackTimer) return
  const run = () => {
    if (rafId) cancelAnimationFrame(rafId)
    if (drawFallbackTimer) clearTimeout(drawFallbackTimer)
    rafId = 0
    drawFallbackTimer = 0
    draw()
  }
  rafId = requestAnimationFrame(run)
  // 后台标签页/隐藏窗口中 rAF 可能完全不触发，超时兜底保证画布仍能绘制
  drawFallbackTimer = setTimeout(run, 80)
}

function readCssVar(name, fallback) {
  const el = containerRef.value
  if (!el) return fallback
  const val = getComputedStyle(el).getPropertyValue(name).trim()
  return val || fallback
}

function draw() {
  const canvas = canvasRef.value
  const wrap = canvas?.parentElement
  if (!canvas || !wrap) return
  const w = Math.max(200, wrap.clientWidth || size.value.w || 800)
  const h = Math.max(120, wrap.clientHeight || props.height)
  const dpr = window.devicePixelRatio || 1
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr)
    canvas.height = Math.round(h * dpr)
  }
  canvas.style.width = `${w}px`
  canvas.style.height = `${h}px`
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)

  const muted = readCssVar('--rcd-muted', '#6b7280')
  const border = readCssVar('--rcd-border', '#e3e6ec')
  const hasRight = hasRightAxis.value
  const left = 64
  const right = hasRight ? 64 : 20
  const top = 16
  const bottom = 34
  const plotW = Math.max(10, w - left - right)
  const plotH = Math.max(10, h - top - bottom)
  geom = { left, top, plotW, plotH, w, h }

  const xDomain = { t0: view.value.t0, t1: view.value.t1 }
  const leftDom = axisDomain('left', left)
  const rightDom = hasRight ? axisDomain('right', right) : { min: 0, max: 1 }

  ctx.save()
  ctx.font = '11px system-ui, -apple-system, "Segoe UI", sans-serif'
  ctx.textBaseline = 'middle'

  // 网格与刻度
  ctx.strokeStyle = border
  ctx.lineWidth = 1
  ctx.globalAlpha = isDark.value ? 1 : 0.65
  const yTicks = 5
  for (let i = 0; i < yTicks; i++) {
    const frac = i / (yTicks - 1)
    const y = top + frac * plotH
    ctx.beginPath()
    ctx.moveTo(left, Math.round(y) + 0.5)
    ctx.lineTo(left + plotW, Math.round(y) + 0.5)
    ctx.stroke()
  }
  const xStep = niceStep(xDomain.t1 - xDomain.t0, Math.max(4, Math.floor(plotW / 100)))
  const xStart = Math.ceil(xDomain.t0 / xStep) * xStep
  for (let t = xStart; t <= xDomain.t1 + xStep * 1e-6; t += xStep) {
    const x = tToPx(t)
    if (x < left - 0.5 || x > left + plotW + 0.5) continue
    ctx.beginPath()
    ctx.moveTo(Math.round(x) + 0.5, top)
    ctx.lineTo(Math.round(x) + 0.5, top + plotH)
    ctx.stroke()
  }
  ctx.globalAlpha = 1

  // 坐标轴边框
  ctx.strokeStyle = border
  ctx.strokeRect(left + 0.5, top + 0.5, plotW - 1, plotH - 1)

  // Y 轴刻度（左）
  ctx.fillStyle = muted
  ctx.textAlign = 'right'
  for (let i = 0; i < yTicks; i++) {
    const frac = i / (yTicks - 1)
    const y = top + frac * plotH
    const val = leftDom.max - frac * (leftDom.max - leftDom.min)
    ctx.fillText(fmtAxisTick(val, (leftDom.max - leftDom.min) / (yTicks - 1)), left - 8, y)
  }
  if (hasRight) {
    ctx.textAlign = 'left'
    for (let i = 0; i < yTicks; i++) {
      const frac = i / (yTicks - 1)
      const y = top + frac * plotH
      const val = rightDom.max - frac * (rightDom.max - rightDom.min)
      ctx.fillText(fmtAxisTick(val, (rightDom.max - rightDom.min) / (yTicks - 1)), left + plotW + 8, y)
    }
  }

  // X 轴刻度
  ctx.textAlign = 'center'
  ctx.textBaseline = 'top'
  for (let t = xStart; t <= xDomain.t1 + xStep * 1e-6; t += xStep) {
    const x = tToPx(t)
    if (x < left - 0.5 || x > left + plotW + 0.5) continue
    const label = `${fmtNum(t, 2)}s`
    ctx.fillText(label, x, top + plotH + 8)
  }
  ctx.textBaseline = 'middle'

  // 折线
  ctx.save()
  ctx.beginPath()
  ctx.rect(left, top, plotW, plotH)
  ctx.clip()
  for (const s of seriesView.value) {
    const dom = s.axis === 'right' ? rightDom : leftDom
    const pts = s.points
    if (!pts.length) continue
    let startIdx = Math.max(0, lowerBound(pts, xDomain.t0) - 1)
    let endIdx = Math.min(pts.length, lowerBound(pts, xDomain.t1) + 1)
    if (endIdx <= startIdx) {
      startIdx = Math.max(0, Math.min(pts.length - 1, startIdx))
      endIdx = startIdx + 1
    }
    ctx.strokeStyle = s.color
    ctx.lineWidth = s.lineWidth || 1.5
    ctx.lineJoin = 'round'
    ctx.beginPath()
    let started = false
    let prevY = 0
    for (let i = startIdx; i < endIdx; i++) {
      const t = Number(pts[i][0])
      if (pts[i][1] === null || pts[i][1] === undefined) {
        started = false
        continue
      }
      const rawV = Number(pts[i][1])
      if (!Number.isFinite(rawV)) {
        started = false
        continue
      }
      const v = rawV
      const x = tToPx(t)
      const y = yToPx(v, dom)
      if (!started) {
        ctx.moveTo(x, y)
        started = true
      } else if (s.step) {
        ctx.lineTo(x, prevY)
        ctx.lineTo(x, y)
      } else {
        ctx.lineTo(x, y)
      }
      prevY = y
    }
    if (started && endIdx - startIdx === 1) {
      ctx.lineTo(tToPx(Number(pts[startIdx][0])) + 0.1, yToPx(Number(pts[startIdx][1]), dom))
    }
    ctx.stroke()
  }

  // 悬停标记
  if (hover.value) {
    const hx = hover.value.px
    ctx.strokeStyle = muted
    ctx.globalAlpha = 0.6
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.moveTo(Math.round(hx) + 0.5, top)
    ctx.lineTo(Math.round(hx) + 0.5, top + plotH)
    ctx.stroke()
    ctx.globalAlpha = 1
    for (const r of hover.value.rows) {
      ctx.beginPath()
      ctx.fillStyle = r.color
      ctx.arc(r.px, r.py, 3, 0, Math.PI * 2)
      ctx.fill()
    }
  }
  ctx.restore()
  ctx.restore()
}

function updateHover(px, py) {
  const { left, top, plotW, plotH } = geom
  if (px < left || px > left + plotW || py < top || py > top + plotH) {
    hover.value = null
    return
  }
  const t = pxToT(px)
  const leftDom = axisDomain('left', left)
  const rightDom = hasRightAxis.value ? axisDomain('right', left) : { min: 0, max: 1 }
  const rows = []
  for (const s of seriesView.value) {
    const hit = valueAt(s, t)
    if (!hit) continue
    const dom = s.axis === 'right' ? rightDom : leftDom
    const valKey = Number.isInteger(hit.v) ? String(hit.v) : String(hit.v)
    const meaning = s.valueLabels ? s.valueLabels[valKey] || '' : ''
    rows.push({
      key: s.key,
      name: s.name,
      color: s.color,
      px: tToPx(hit.t),
      py: yToPx(hit.v, dom),
      valueText: `${fmtNum(hit.v)}${s.unit ? ` ${s.unit}` : ''}`,
      meaning,
    })
  }
  if (!rows.length) {
    hover.value = null
    return
  }
  const tipW = Math.min(360, Math.max(180, size.value.w * 0.55))
  const tipH = 34 + rows.length * 24
  let tipLeft = px + 14
  if (tipLeft + tipW > size.value.w) tipLeft = Math.max(8, px - tipW - 14)
  let tipTop = Math.min(py + 12, Math.max(8, size.value.h - tipH - 8))
  hover.value = {
    px,
    py,
    tipLeft,
    tipTop,
    timeLabel: `t = ${t.toFixed(3)} s${fmtWallTime(t) ? ` · ${fmtWallTime(t)}` : ''}`,
    rows,
  }
}

function localPoint(e) {
  const rect = canvasRef.value.getBoundingClientRect()
  return { px: e.clientX - rect.left, py: e.clientY - rect.top }
}

function onMouseMove(e) {
  if (dragState) return
  const { px, py } = localPoint(e)
  updateHover(px, py)
  scheduleDraw()
}

function onMouseLeave() {
  if (dragState) return
  hover.value = null
  scheduleDraw()
}

function onMouseDown(e) {
  if (e.button !== 0) return
  const { px, py } = localPoint(e)
  const { left, top, plotW, plotH } = geom
  if (px < left || px > left + plotW || py < top || py > top + plotH) return
  dragState = {
    startX: e.clientX,
    startView: { ...view.value },
    moved: false,
  }
  hover.value = null
  window.addEventListener('mousemove', onWindowMouseMove)
  window.addEventListener('mouseup', onWindowMouseUp)
}

function onWindowMouseMove(e) {
  if (!dragState || !geom.plotW) return
  const dx = e.clientX - dragState.startX
  if (Math.abs(dx) > 2) dragState.moved = true
  const span = dragState.startView.t1 - dragState.startView.t0
  const shift = -(dx / geom.plotW) * span
  let t0 = dragState.startView.t0 + shift
  let t1 = dragState.startView.t1 + shift
  const full = fullRange.value
  if (t0 < full.t0) {
    t0 = full.t0
    t1 = full.t0 + span
  }
  if (t1 > full.t1) {
    t1 = full.t1
    t0 = full.t1 - span
  }
  view.value = { t0, t1 }
  scheduleDraw()
}

function onWindowMouseUp() {
  dragState = null
  window.removeEventListener('mousemove', onWindowMouseMove)
  window.removeEventListener('mouseup', onWindowMouseUp)
  scheduleDraw()
}

function onWheel(e) {
  const { px, py } = localPoint(e)
  const { left, top, plotW, plotH } = geom
  if (px < left || px > left + plotW || py < top || py > top + plotH) return
  const full = fullRange.value
  const fullSpan = full.t1 - full.t0
  if (!(fullSpan > 0)) return
  const cur = view.value
  const span = cur.t1 - cur.t0
  const factor = e.deltaY > 0 ? 1.18 : 1 / 1.18
  const minSpan = Math.max(fullSpan / 2000, 1e-4)
  const nextSpan = Math.max(minSpan, Math.min(fullSpan, span * factor))
  if (nextSpan === span) return
  const cursorT = pxToT(px)
  const ratio = (cursorT - cur.t0) / span
  let t0 = cursorT - ratio * nextSpan
  let t1 = t0 + nextSpan
  if (t0 < full.t0) {
    t0 = full.t0
    t1 = full.t0 + nextSpan
  }
  if (t1 > full.t1) {
    t1 = full.t1
    t0 = full.t1 - nextSpan
  }
  view.value = { t0, t1 }
  hover.value = null
  scheduleDraw()
}

function onResize() {
  if (!containerRef.value) return
  const rect = containerRef.value.getBoundingClientRect()
  size.value = { w: Math.max(200, rect.width), h: props.height }
  scheduleDraw()
}

watch(
  () => props.series,
  () => {
    resetView()
  },
  { deep: false },
)

watch(hasRightAxis, () => {
  scheduleDraw()
})

watch(
  () => props.height,
  () => {
    size.value = { ...size.value, h: props.height }
    scheduleDraw()
  },
)

function syncTheme() {
  isDark.value = document.documentElement.dataset.theme === 'dark'
}

onMounted(() => {
  syncTheme()
  onResize()
  if (typeof ResizeObserver !== 'undefined' && containerRef.value) {
    resizeObserver = new ResizeObserver(onResize)
    resizeObserver.observe(containerRef.value)
  }
  if (typeof MutationObserver !== 'undefined') {
    themeObserver = new MutationObserver(() => {
      syncTheme()
      scheduleDraw()
    })
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme', 'class'],
    })
  }
  resetView()
})

onBeforeUnmount(() => {
  if (rafId) cancelAnimationFrame(rafId)
  if (drawFallbackTimer) clearTimeout(drawFallbackTimer)
  if (resizeObserver) resizeObserver.disconnect()
  if (themeObserver) themeObserver.disconnect()
  window.removeEventListener('mousemove', onWindowMouseMove)
  window.removeEventListener('mouseup', onWindowMouseUp)
})
</script>

<style scoped>
.rcd-chart {
  width: 100%;
  min-width: 0;
}

.rcd-chart-legend {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-bottom: 6px;
  font-size: 12px;
}

.legend-item {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  min-width: 0;
  max-width: 100%;
}

.legend-item i,
.tt-row i {
  display: inline-block;
  width: 14px;
  height: 3px;
  border-radius: 2px;
  flex-shrink: 0;
}

.legend-name {
  max-width: none;
  overflow: visible;
  white-space: normal;
  word-break: break-word;
  line-height: 1.4;
}

.legend-axis {
  color: var(--rcd-muted, #6b7280);
  font-size: 11px;
}

.legend-spacer {
  flex: 1 1 auto;
}

.chart-reset {
  border: 1px solid var(--rcd-border, #e3e6ec);
  background: var(--rcd-card, #fff);
  color: var(--rcd-muted, #6b7280);
  border-radius: 5px;
  padding: 1px 8px;
  font-size: 11.5px;
  cursor: pointer;
  font-family: inherit;
}

.chart-reset:hover {
  color: var(--rcd-accent, #18a058);
  border-color: var(--rcd-accent, #18a058);
}

.chart-hint {
  color: var(--rcd-muted, #6b7280);
  font-size: 11px;
}

.rcd-chart-canvas-wrap {
  position: relative;
  width: 100%;
  border: 1px solid var(--rcd-border, #e3e6ec);
  border-radius: 8px;
  background: var(--rcd-card, #fff);
  overflow: visible;
}

.rcd-chart-canvas-wrap canvas {
  display: block;
  cursor: crosshair;
}

.chart-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--rcd-muted, #6b7280);
  font-size: 13px;
  pointer-events: none;
}

.chart-tooltip {
  position: absolute;
  z-index: 3;
  min-width: 170px;
  max-width: min(440px, 82vw);
  padding: 6px 8px;
  border-radius: 7px;
  border: 1px solid var(--rcd-border, #e3e6ec);
  background: var(--rcd-card, #fff);
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.18);
  pointer-events: none;
  font-size: 11.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.tt-time {
  color: var(--rcd-muted, #6b7280);
  margin-bottom: 3px;
  font-variant-numeric: tabular-nums;
}

.tt-row {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 5px;
  white-space: normal;
}

.tt-name {
  max-width: none;
  white-space: normal;
  word-break: break-word;
}

.tt-val {
  margin-left: auto;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-weight: 600;
  white-space: nowrap;
}

.tt-meaning {
  color: var(--rcd-accent, #18a058);
  max-width: none;
  white-space: normal;
  word-break: break-word;
}
</style>