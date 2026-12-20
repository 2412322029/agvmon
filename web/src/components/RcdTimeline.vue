<template>
  <div ref="wrapRef" class="tl-wrap">
    <div class="tl-axis-row">
      <div class="tl-label-spacer"></div>
      <div class="tl-axis">
        <span
          v-for="tk in ticks"
          :key="tk.i"
          class="tl-tick"
          :style="{ left: tk.pct + '%' }"
        >
          {{ tk.label }}
        </span>
      </div>
    </div>
    <div class="tl-rows">
      <div
        v-for="lane in lanes"
        :key="lane.key"
        :ref="(el) => setRowRef(lane.key, el)"
        class="tl-row"
        :class="{ focused: focus && focus.lane_key === lane.key }"
      >
        <div
          class="tl-label"
          :title="`${lane.module} · ${lane.tip}（${lane.topic}.${lane.label}）`"
        >
          <span class="tl-mod">{{ lane.module }}</span>
          <span class="tl-name">{{ lane.tip }}</span>
        </div>
        <div
          class="tl-track"
          :class="{ seekable: seekable }"
          @mouseleave="hover = null"
          @click="onTrackClick"
        >
          <div
            v-for="(seg, si) in lane.segments"
            :key="si"
            class="tl-seg"
            :class="[
              'lv-' + seg.level,
              {
                selected: isSelected(lane, seg),
                focusseg: isFocusedSeg(lane, seg),
              },
            ]"
            :style="segStyle(seg)"
            @mousemove.stop="onSegMove($event, lane, seg)"
            @click.stop="onSegClick(lane, seg)"
          ></div>
          <div
            v-if="focusBand"
            class="tl-focus-band"
            :style="{ left: focusBand.left + '%', width: focusBand.width + '%' }"
          ></div>
        </div>
      </div>
    </div>
    <div ref="cursorEl" class="tl-cursor-layer" />
    <div
      v-if="hover"
      class="tl-tooltip"
      :style="{ left: hover.left + 'px', top: hover.top + 'px' }"
    >
      <div class="tt-head">
        <span class="tt-mod">{{ hover.lane.module }}</span>
        <span class="tt-name">{{ hover.lane.tip }}</span>
      </div>
      <div class="tt-text" :class="'lv-' + hover.seg.level">{{ hover.seg.text }}</div>
      <div class="tt-meta">
        {{ fmtRel(hover.seg.start) }} → {{ fmtRel(hover.seg.end) }}
        <template v-if="wallStartMs != null">（{{ fmtWall(hover.seg.start) }}）</template>
        · 持续 {{ fmtDur(hover.seg.end - hover.seg.start) }}
      </div>
      <div v-if="hover.seg.value !== undefined && hover.seg.value !== null" class="tt-meta">
        原始值：{{ hover.seg.value }}
      </div>
      <div v-if="hover.seg.advice" class="tt-advice">排查建议：{{ hover.seg.advice }}</div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  lanes: { type: Array, default: () => [] },
  duration: { type: Number, default: 0 },
  wallStartMs: { type: Number, default: null },
  focus: { type: Object, default: null },
  selected: { type: Object, default: null },
  cursor: { type: Number, default: null },
  seekable: { type: Boolean, default: false },
})

const emit = defineEmits(['select', 'seek'])

const wrapRef = ref(null)
const cursorEl = ref(null)
const hover = ref(null)
const rowRefs = new Map()
let resizeObserver = null

const total = computed(() => Math.max(Number(props.duration) || 0, 0.001))

const ticks = computed(() => {
  const d = Number(props.duration) || 0
  const n = 5
  const out = []
  for (let i = 0; i < n; i++) {
    const ratio = i / (n - 1)
    out.push({
      i,
      pct: ratio * 100,
      label: fmtRel(d * ratio),
    })
  }
  return out
})

const focusBand = computed(() => {
  const f = props.focus
  if (!f) return null
  const start = Math.max(0, Math.min(total.value, Number(f.start) || 0))
  const end = Math.max(start, Math.min(total.value, Number(f.end) || start))
  const left = (start / total.value) * 100
  const width = Math.max(0.4, ((end - start) / total.value) * 100)
  return { left: Math.min(left, 99.6), width: Math.min(width, 100 - left) }
})

function setRowRef(key, el) {
  if (el) rowRefs.set(key, el)
  else rowRefs.delete(key)
}

function segStyle(seg) {
  const start = Math.max(0, Math.min(total.value, seg.start))
  const end = Math.max(start, Math.min(total.value, seg.end))
  const left = (start / total.value) * 100
  const width = ((end - start) / total.value) * 100
  return {
    left: left + '%',
    width: `max(2px, ${width}%)`,
  }
}

function isSelected(lane, seg) {
  const sel = props.selected
  return !!(
    sel &&
    sel.lane_key === lane.key &&
    sel.start === seg.start &&
    sel.end === seg.end
  )
}

function isFocusedSeg(lane, seg) {
  const f = props.focus
  if (!f || f.lane_key !== lane.key) return false
  return seg.end >= f.start && seg.start <= f.end
}

function onSegMove(evt, lane, seg) {
  const rect = wrapRef.value?.getBoundingClientRect()
  if (!rect) return
  const left = Math.min(
    Math.max(evt.clientX - rect.left + 12, 8),
    Math.max(8, rect.width - 400),
  )
  const top = Math.max(evt.clientY - rect.top + 14, 8)
  hover.value = { lane, seg, left, top }
}

function onSegClick(lane, seg) {
  hover.value = null
  emit('select', { lane, seg })
}

function onTrackClick(evt) {
  if (!props.seekable) return
  const el = evt.currentTarget
  const rect = el?.getBoundingClientRect()
  if (!rect || !rect.width) return
  const ratio = Math.max(0, Math.min(1, (evt.clientX - rect.left) / rect.width))
  hover.value = null
  emit('seek', ratio * total.value)
}

function updateCursor() {
  const el = cursorEl.value
  const wrap = wrapRef.value
  if (!el || !wrap) return
  const val = props.cursor
  if (val == null || !Number.isFinite(Number(val))) {
    el.style.display = 'none'
    return
  }
  const axis = wrap.querySelector('.tl-axis')
  const rows = wrap.querySelector('.tl-rows')
  if (!axis || !rows) {
    el.style.display = 'none'
    return
  }
  const wr = wrap.getBoundingClientRect()
  const ar = axis.getBoundingClientRect()
  const rr = rows.getBoundingClientRect()
  const track = wrap.querySelector('.tl-track')
  const tr = track ? track.getBoundingClientRect() : ar
  if (!wr.width || !ar.width || !tr.width) {
    el.style.display = 'none'
    return
  }
  const pct = Math.max(0, Math.min(1, Number(val) / total.value))
  const x = tr.left - wr.left + pct * tr.width
  const top = Math.max(0, ar.bottom - wr.top - 4)
  const bottom = Math.min(wr.height, rr.bottom - wr.top)
  if (bottom <= top) {
    el.style.display = 'none'
    return
  }
  el.style.display = 'block'
  el.style.left = `${x}px`
  el.style.top = `${top}px`
  el.style.height = `${bottom - top}px`
}

onMounted(() => {
  if (typeof ResizeObserver !== 'undefined' && wrapRef.value) {
    resizeObserver = new ResizeObserver(() => updateCursor())
    resizeObserver.observe(wrapRef.value)
  }
  nextTick(updateCursor)
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
})

watch(
  () => props.cursor,
  () => updateCursor(),
)

watch(
  () => [props.lanes, props.duration],
  () => nextTick(updateCursor),
)

function fmtRel(t) {
  const v = Number(t) || 0
  if (v < 60) return `+${v.toFixed(v < 10 ? 2 : 1)}s`
  const m = Math.floor(v / 60)
  const s = v - m * 60
  return `+${m}:${s.toFixed(0).padStart(2, '0')}`
}

function fmtWall(t) {
  if (props.wallStartMs == null || t == null) return ''
  const d = new Date(props.wallStartMs + t * 1000)
  const p = (x, n = 2) => String(x).padStart(n, '0')
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(
    d.getMilliseconds(),
    3,
  )}`
}

function fmtDur(sec) {
  const s = Number(sec) || 0
  if (s < 1) return `${(s * 1000).toFixed(0)} ms`
  if (s < 60) return `${s.toFixed(s < 10 ? 2 : 1)} s`
  const m = Math.floor(s / 60)
  return `${m} 分 ${(s - m * 60).toFixed(0)} 秒`
}

watch(
  () => props.focus,
  async (f) => {
    if (!f || !f.lane_key) return
    await nextTick()
    const el = rowRefs.get(f.lane_key)
    if (el && el.scrollIntoView) {
      el.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
    }
  },
)
</script>

<style scoped>
.tl-wrap {
  position: relative;
  font-size: 12px;
  padding-top: 2px;
}

.tl-axis-row,
.tl-row {
  display: grid;
  grid-template-columns: 210px minmax(0, 1fr);
  align-items: center;
  gap: 8px;
}
@media (max-width: 640px) {
  .tl-axis-row,
  .tl-row {
    grid-template-columns: 132px minmax(0, 1fr);
  }
}

.tl-axis-row {
  position: sticky;
  top: 0;
  z-index: 2;
  padding: 2px 0 4px;
  background: var(--rcd-card, #fff);
}

.tl-axis {
  position: relative;
  height: 18px;
  border-bottom: 1px solid var(--rcd-border, rgba(127, 127, 127, 0.2));
}

.tl-tick {
  position: absolute;
  top: 0;
  transform: translateX(-50%);
  font-size: 11px;
  color: var(--rcd-muted, #6b7280);
  white-space: nowrap;
}

.tl-tick:first-child {
  transform: none;
}

.tl-tick:last-child {
  transform: translateX(-100%);
}

.tl-rows {
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 520px;
  overflow: auto;
  padding-right: 6px;
  overscroll-behavior: contain;
}

.tl-rows::-webkit-scrollbar {
  width: 6px;
}

.tl-rows::-webkit-scrollbar-thumb {
  background: rgba(100, 116, 139, 0.32);
  border-radius: 999px;
}

.tl-row {
  min-height: 28px;
  padding: 2px 0;
  border-radius: 6px;
  transition: background 0.15s ease;
}

.tl-row.focused {
  background: rgba(37, 99, 235, 0.08);
}

.tl-row.focused .tl-label {
  color: #2563eb;
  font-weight: 600;
}
[data-theme='dark'] .tl-row.focused .tl-label {
  color: #93c5fd;
}

.tl-label {
  display: flex;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 3px 5px;
  min-width: 0;
  padding: 4px 0;
  color: var(--rcd-muted, #6b7280);
}

.tl-mod {
  flex: 0 0 auto;
  max-width: none;
  overflow: visible;
  white-space: nowrap;
  font-size: 10.5px;
  line-height: 16px;
  padding: 0 4px;
  border-radius: 4px;
  background: rgba(127, 127, 127, 0.14);
}

.tl-name {
  min-width: 0;
  flex: 1 1 80px;
  overflow: visible;
  white-space: normal;
  word-break: break-word;
  line-height: 1.35;
  color: inherit;
}

.tl-track {
  position: relative;
  height: 20px;
  border-radius: 4px;
  background: rgba(127, 127, 127, 0.1);
  overflow: hidden;
}

.tl-track.seekable {
  cursor: pointer;
}

.tl-cursor-layer {
  position: absolute;
  display: none;
  width: 2px;
  margin-left: -1px;
  background: #2563eb;
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.35);
  border-radius: 1px;
  pointer-events: none;
  z-index: 6;
}

.tl-cursor-layer::before {
  content: '';
  position: absolute;
  top: -1px;
  left: 50%;
  width: 0;
  height: 0;
  margin-left: -5px;
  border-left: 5px solid transparent;
  border-right: 5px solid transparent;
  border-top: 7px solid #2563eb;
}

[data-theme='dark'] .tl-cursor-layer {
  background: #60a5fa;
  box-shadow: 0 0 0 1px rgba(15, 23, 42, 0.6);
}

[data-theme='dark'] .tl-cursor-layer::before {
  border-top-color: #60a5fa;
}

.tl-seg {
  position: absolute;
  top: 3px;
  bottom: 3px;
  border-radius: 3px;
  cursor: pointer;
  transition: filter 0.12s ease, box-shadow 0.12s ease;
}

.tl-seg:hover {
  filter: brightness(1.08);
  z-index: 1;
}

.tl-seg.lv-normal {
  background: rgba(34, 197, 94, 0.5);
}

.tl-seg.lv-alarm {
  background: rgba(245, 158, 11, 0.88);
}

.tl-seg.lv-error {
  background: rgba(239, 68, 68, 0.88);
}

.tl-seg.selected,
.tl-seg.focusseg {
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.55);
  z-index: 2;
}

.tl-focus-band {
  position: absolute;
  top: 0;
  bottom: 0;
  background: rgba(37, 99, 235, 0.14);
  border-left: 1px solid rgba(37, 99, 235, 0.55);
  border-right: 1px solid rgba(37, 99, 235, 0.55);
  pointer-events: none;
  z-index: 3;
}

.tl-tooltip {
  position: absolute;
  z-index: 20;
  max-width: min(390px, 86vw);
  padding: 8px 10px;
  border-radius: 8px;
  background: #1f2937;
  color: #f9fafb;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.28);
  pointer-events: none;
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.tt-head {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  align-items: center;
  margin-bottom: 2px;
}

.tt-mod {
  font-size: 10.5px;
  padding: 0 4px;
  border-radius: 4px;
  background: rgba(255, 255, 255, 0.16);
}

.tt-name {
  font-weight: 600;
}

.tt-text {
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 2px;
}

.tt-text.lv-alarm {
  color: #fbbf24;
}

.tt-text.lv-error {
  color: #fca5a5;
}

.tt-text.lv-normal {
  color: #86efac;
}

.tt-meta {
  color: #cbd5e1;
  font-size: 11.5px;
}

.tt-advice {
  margin-top: 4px;
  padding-top: 4px;
  border-top: 1px solid rgba(255, 255, 255, 0.15);
  color: #e5e7eb;
  font-size: 11.5px;
  white-space: pre-wrap;
}
</style>