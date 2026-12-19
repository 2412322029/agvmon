<template>
  <div class="hk-playback">
    <div
      ref="stage"
      class="stage"
      :class="{ dragging }"
    >
      <canvas
        ref="cv"
        @wheel.prevent="onWheel"
        @mousedown="onDown"
        @mousemove="onMove"
        @mouseup="onUp"
        @mouseleave="onLeave"
      />

      <div class="hud">
        <div class="hud-title">{{ info.name }}</div>
        <template v-if="hud">
          <div>
            关键帧: <b>{{ hud.frame }}</b> / {{ Math.max(0, nF - 1) }}
            （原始序号 {{ hud.orig }}）
          </div>
          <div>
            位姿: x=<b>{{ hud.x }}</b> m  y=<b>{{ hud.y }}</b> m  朝向=<b>{{ hud.th }}</b>°
          </div>
          <div>
            有效波束: <b>{{ hud.valid }}</b> / {{ hud.nb }}
            <template v-if="hud.valid"> · 距离 {{ hud.dmin }} ~ {{ hud.dmax }} m</template>
          </div>
          <div>计数: {{ hud.counter }}</div>
        </template>
        <div v-else-if="!loading && !loadError" class="hud-hint">等待播放</div>
      </div>

      <div class="hint">
        空格 播放/暂停 · ←/→ 单帧（Shift ×10）<br />
        滚轮 缩放 · 拖拽 平移 · F 跟随锁定 · 定位机器人<br />
        跟随时视角锁定机器人，取消勾选后自由平移缩放
      </div>

      <div v-if="!loaded || loading || loadError" class="overlay">
        <template v-if="loadError">
          <div class="overlay-error">{{ loadError }}</div>
          <button class="overlay-btn" @click="loadAll">重试</button>
        </template>
        <template v-else-if="loading">
          <n-spin size="large" />
          <div class="overlay-text">{{ loadText }}</div>
        </template>
        <template v-else>
          <div class="overlay-text">尚未加载关键帧激光回放数据</div>
          <button class="overlay-btn primary" @click="loadAll">加载关键帧回放</button>
        </template>
      </div>

      <div class="bar">
        <button class="btn primary" @click="togglePlay">{{ playing ? '⏸ 暂停' : '▶ 播放' }}</button>
        <input
          class="seek"
          type="range"
          :min="0"
          :max="Math.max(0, nF - 1)"
          :value="frame"
          step="1"
          :disabled="nF === 0"
          @input="onSeek"
        />
        <span class="counter">{{ frame }} / {{ Math.max(0, nF - 1) }}</span>
        <label class="ctl">
          速度
          <select v-model.number="fps" class="sel">
            <option :value="1">1 帧/秒</option>
            <option :value="2">2 帧/秒</option>
            <option :value="5">5 帧/秒</option>
            <option :value="10">10 帧/秒</option>
            <option :value="20">20 帧/秒</option>
            <option :value="40">40 帧/秒</option>
            <option :value="80">80 帧/秒</option>
            <option :value="160">160 帧/秒</option>
          </select>
        </label>
        <span class="realtime">≈ {{ realtimeText }}× 实时</span>
        <label class="ctl" title="锁定跟随时视角始终跟着机器人，鼠标拖拽/缩放不会解除；取消勾选后可自由平移缩放">
          <input v-model="follow" type="checkbox" /> 跟随锁定
        </label>
        <button class="btn locate" title="把视角定位到当前机器人位置" @click="locateRobot">
          定位机器人
        </button>
        <label class="ctl"><input v-model="showTrail" type="checkbox" /> 轨迹</label>
        <label class="ctl"><input v-model="showFullPath" type="checkbox" /> 全程轨迹</label>
        <label class="ctl"><input v-model="showRays" type="checkbox" /> 射线</label>
        <button class="btn" @click="zoomBy(1 / 1.3)">－</button>
        <button class="btn" @click="zoomBy(1.3)">＋</button>
        <button class="btn" @click="fitMap">全图</button>
        <span class="zoom">{{ zoomText }}</span>
      </div>
    </div>
  </div>
</template>

<script setup>
import axios from 'axios'
import { NSpin } from 'naive-ui'
import { computed, onBeforeUnmount, onMounted, ref, shallowReactive, watch } from 'vue'
import {
  DEG,
  MapViewport,
  imageUrl,
  loadImageElement,
  resizeCanvasTo,
} from '@/composables/hkMapCanvas'

const props = defineProps({
  hkId: { type: String, required: true },
  info: { type: Object, required: true },
})

const IMAGE_SCALE = 8

const frame = ref(0)
const nF = ref(0)
const nb = ref(0)
const playing = ref(false)
const fps = ref(40)
const follow = ref(true)
const showTrail = ref(true)
const showFullPath = ref(true)
const showRays = ref(false)
const loading = ref(false)
const loaded = ref(false)
const loadError = ref('')
const loadText = ref('')
const hud = ref(null)
const zoomText = ref('')

const meta = ref(null)
const realtimeText = computed(() => {
  const sec = meta.value?.real_frame_sec ?? 0.61
  return (fps.value * sec).toFixed(1)
})

let poses = null
let counts = null
let beams = null
let indices = []
let cosRel = null
let sinRel = null

const stage = ref(null)
const cv = ref(null)
const vp = new MapViewport()
let ctx = null
let W = 0
let H = 0
let dpr = 1
let dirty = true
let rafId = 0
let lastT = 0
let acc = 0
let loadToken = 0
let lastHudFrame = -1

const images = shallowReactive({})

const colors = ['#ffd166', '#ffb547', '#ff9436', '#ff7335', '#ff5548', '#e86bd8', '#9b8cff', '#4cc9f0']

function getPose(i) {
  if (!poses || i < 0 || i >= nF.value) return null
  const x = poses[i * 3]
  const y = poses[i * 3 + 1]
  const th = poses[i * 3 + 2]
  if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(th)) return null
  return [x, y, th]
}

function ensureBaseImage() {
  const key = `base@${IMAGE_SCALE}`
  if (images[key]) return
  loadImageElement(imageUrl(props.hkId, 'base', IMAGE_SCALE))
    .then((img) => {
      images[key] = img
      dirty = true
    })
    .catch(() => {
      // 底图失败不阻塞激光回放
    })
}

async function loadAll() {
  const token = ++loadToken
  loading.value = true
  loaded.value = false
  loadError.value = ''
  loadText.value = '读取关键帧索引…'
  playing.value = false
  frame.value = 0
  nF.value = 0
  nb.value = 0
  hud.value = null
  lastHudFrame = -1
  poses = null
  counts = null
  beams = null
  indices = []
  for (const k of Object.keys(images)) delete images[k]

  if (!props.info?.hkk) {
    loadError.value = '该地图包不含 .hkk 关键帧数据，无法回放'
    loading.value = false
    return
  }

  try {
    const metaRes = await axios.get(`/hk/${encodeURIComponent(props.hkId)}/replay/meta`)
    if (token !== loadToken) return
    const m = metaRes.data
    meta.value = m
    loadText.value = `下载激光数据（${m.frames} 帧 × ${m.beams} 束）…`

    const dataRes = await axios.get(`/hk/${encodeURIComponent(props.hkId)}/replay/data`, {
      responseType: 'arraybuffer',
    })
    if (token !== loadToken) return
    const ab = dataRes.data instanceof ArrayBuffer ? dataRes.data : dataRes.data.buffer
    const n = m.frames
    const nBeams = m.beams
    poses = new Float32Array(ab, 0, n * 3)
    counts = new Uint32Array(ab, n * 12, n)
    beams = new Uint16Array(ab, n * 16, n * nBeams)
    indices = m.indices || []
    cosRel = new Float64Array(nBeams)
    sinRel = new Float64Array(nBeams)
    for (let j = 0; j < nBeams; j++) {
      const a = (m.start_deg + j * m.step_deg) * DEG
      cosRel[j] = Math.cos(a)
      sinRel[j] = Math.sin(a)
    }
    nF.value = n
    nb.value = nBeams
    frame.value = 0
    ensureBaseImage()

    loadText.value = '加载底图…'
    // 首次视角：跟随机器人，约 30m 宽视野
    const p0 = getPose(0)
    if (p0) {
      vp.centerOn(p0[0] * 1000, p0[1] * 1000)
      vp.pxPerMm = W > 0 ? W / 30000 : 0.03
    }
    follow.value = true
    loading.value = false
    loaded.value = true
    dirty = true
    render()
  } catch (e) {
    if (token !== loadToken) return
    loadError.value = `加载回放数据失败：${e.response?.data?.detail || e.message}`
    loading.value = false
    loaded.value = false
  }
}

function resetLoaded() {
  loadToken++
  loaded.value = false
  loading.value = false
  loadError.value = ''
  loadText.value = ''
  playing.value = false
  frame.value = 0
  nF.value = 0
  nb.value = 0
  hud.value = null
  lastHudFrame = -1
  poses = null
  counts = null
  beams = null
  indices = []
  for (const k of Object.keys(images)) delete images[k]
  dirty = true
  if (cv.value) render()
}

function resize() {
  if (!cv.value || !stage.value) return
  const r = resizeCanvasTo(cv.value, stage.value)
  W = r.W
  H = r.H
  dpr = r.dpr
  vp.setSize(W, H)
  dirty = true
}

function render() {
  if (!cv.value) return
  if (!ctx) ctx = cv.value.getContext('2d')
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.fillStyle = '#14161c'
  ctx.fillRect(0, 0, W, H)

  const f = frame.value
  const p = getPose(f)
  if (follow.value && p) {
    vp.centerOn(p[0] * 1000, p[1] * 1000)
  }

  const w = props.info.world
  const baseImg = images[`base@${IMAGE_SCALE}`]
  if (baseImg) vp.drawMapImage(ctx, baseImg, w, IMAGE_SCALE, 1)

  const zoomTxt = `${(vp.pxPerMm * 1000).toFixed(0)} px/m`
  if (zoomText.value !== zoomTxt) zoomText.value = zoomTxt

  if (!poses) return

  const n = nF.value

  // 全程轨迹（淡色）
  if (showFullPath.value && n > 1) {
    const path = new Path2D()
    let started = false
    for (let i = 0; i < n; i++) {
      const x = poses[i * 3]
      const y = poses[i * 3 + 1]
      if (!Number.isFinite(x) || !Number.isFinite(y)) continue
      const [sx, sy] = vp.worldToScreen(x * 1000, y * 1000)
      if (!started) {
        path.moveTo(sx, sy)
        started = true
      } else {
        path.lineTo(sx, sy)
      }
    }
    ctx.strokeStyle = 'rgba(255,255,255,0.13)'
    ctx.lineWidth = 1
    ctx.stroke(path)
  }

  // 已走过的轨迹
  if (showTrail.value && f > 0) {
    const path = new Path2D()
    let started = false
    for (let i = 0; i <= f && i < n; i++) {
      const x = poses[i * 3]
      const y = poses[i * 3 + 1]
      if (!Number.isFinite(x) || !Number.isFinite(y)) continue
      const [sx, sy] = vp.worldToScreen(x * 1000, y * 1000)
      if (!started) {
        path.moveTo(sx, sy)
        started = true
      } else {
        path.lineTo(sx, sy)
      }
    }
    ctx.strokeStyle = 'rgba(76,201,240,0.85)'
    ctx.lineWidth = 1.6
    ctx.stroke(path)
  }

  let validN = 0
  let dmin = Infinity
  let dmax = 0
  if (p && beams) {
    const pxm = p[0] * 1000
    const pym = p[1] * 1000
    const th = p[2]
    const [rx, ry] = vp.worldToScreen(pxm, pym)
    const base = f * nb.value
    const count = nb.value
    const cosT = Math.cos(th)
    const sinT = Math.sin(th)
    const r = 1.6
    const paths = []
    for (let b = 0; b < 8; b++) paths.push(new Path2D())
    const rayPath = showRays.value ? new Path2D() : null
    for (let j = 0; j < count; j++) {
      const d = beams[base + j]
      if (d >= 50000) continue
      validN++
      if (d < dmin) dmin = d
      if (d > dmax) dmax = d
      const c = cosT * cosRel[j] - sinT * sinRel[j]
      const s = sinT * cosRel[j] + cosT * sinRel[j]
      const [sx, sy] = vp.worldToScreen(pxm + d * c, pym + d * s)
      if (sx < -8 || sx > W + 8 || sy < -8 || sy > H + 8) continue
      const bi = Math.min(7, Math.floor((d / 50000) * 8) | 0)
      paths[bi].rect(sx - r, sy - r, 2 * r, 2 * r)
      if (rayPath) {
        rayPath.moveTo(rx, ry)
        rayPath.lineTo(sx, sy)
      }
    }
    if (rayPath) {
      ctx.strokeStyle = 'rgba(255,190,100,0.16)'
      ctx.lineWidth = 1
      ctx.stroke(rayPath)
    }
    for (let bi = 0; bi < 8; bi++) {
      ctx.fillStyle = colors[bi]
      ctx.fill(paths[bi])
    }
    // 机器人本体 + 朝向
    ctx.beginPath()
    ctx.arc(rx, ry, 6.5, 0, Math.PI * 2)
    ctx.fillStyle = '#2f7dff'
    ctx.fill()
    ctx.lineWidth = 1.6
    ctx.strokeStyle = '#ffffff'
    ctx.stroke()
    ctx.beginPath()
    ctx.moveTo(rx, ry)
    ctx.lineTo(rx + cosT * 17, ry - sinT * 17)
    ctx.strokeStyle = '#7fd1ff'
    ctx.lineWidth = 2.2
    ctx.stroke()
  }

  if (f !== lastHudFrame) {
    lastHudFrame = f
    if (p) {
      hud.value = {
        frame: f,
        orig: indices[f] ?? f,
        x: p[0].toFixed(3),
        y: p[1].toFixed(3),
        th: (p[2] / DEG).toFixed(1),
        valid: validN,
        nb: nb.value,
        dmin: validN ? (dmin / 1000).toFixed(2) : '-',
        dmax: validN ? (dmax / 1000).toFixed(2) : '-',
        counter: counts ? counts[f] : 0,
      }
    } else {
      hud.value = null
    }
  }
}

function scheduleRender() {
  dirty = true
}

function tick(now) {
  rafId = requestAnimationFrame(tick)
  if (!lastT) lastT = now
  const dt = Math.min(100, now - lastT)
  lastT = now
  let changed = false
  if (playing.value && nF.value > 0) {
    acc += (dt / 1000) * fps.value
    if (acc >= 1) {
      const steps = Math.floor(acc)
      acc -= steps
      let nf = frame.value + steps
      if (nf >= nF.value - 1) {
        nf = nF.value - 1
        playing.value = false
      }
      frame.value = nf
      changed = true
    }
  }
  if (changed || dirty) {
    dirty = false
    render()
  }
}

function togglePlay() {
  if (nF.value === 0) return
  if (!playing.value && frame.value >= nF.value - 1) {
    frame.value = 0
    dirty = true
  }
  playing.value = !playing.value
  acc = 0
}

function onSeek(e) {
  const v = Number(e.target.value)
  if (!Number.isFinite(v)) return
  frame.value = Math.max(0, Math.min(nF.value - 1, Math.round(v)))
  dirty = true
}

function locateRobot() {
  const p = getPose(frame.value) || getPose(0)
  if (p) vp.centerOn(p[0] * 1000, p[1] * 1000)
  follow.value = true
  dirty = true
}

function fitMap() {
  const w = props.info.world
  vp.fitBounds(
    w.x0,
    w.y0,
    w.x0 + w.raster_w * w.cell_mm,
    w.y0 + w.raster_h * w.cell_mm,
    0.02,
  )
  follow.value = false
  dirty = true
}

function zoomBy(factor) {
  vp.zoomAt(factor, W / 2, H / 2)
  dirty = true
}

// ---- 鼠标交互 ----
let dragState = null
const dragging = ref(false)

function localPos(e) {
  const rect = cv.value.getBoundingClientRect()
  return [e.clientX - rect.left, e.clientY - rect.top]
}

function onWheel(e) {
  const [x, y] = localPos(e)
  // 跟随锁定状态下始终以机器人（画面中心）为缩放中心，不解除跟随
  const zx = follow.value ? W / 2 : x
  const zy = follow.value ? H / 2 : y
  vp.zoomAt(e.deltaY < 0 ? 1.18 : 1 / 1.18, zx, zy)
  dirty = true
}

function onDown(e) {
  if (e.button !== 0) return
  const [x, y] = localPos(e)
  dragState = { x, y }
  dragging.value = true
}

function onMove(e) {
  if (!dragState) return
  const [x, y] = localPos(e)
  const dx = x - dragState.x
  const dy = y - dragState.y
  dragState.x = x
  dragState.y = y
  // 跟随锁定（默认）下拖拽不解除跟随，也不平移画面；取消勾选后才可自由平移
  if (follow.value) return
  vp.cx -= dx / vp.pxPerMm
  vp.cy += dy / vp.pxPerMm
  dirty = true
}

function onUp() {
  dragState = null
  dragging.value = false
}

function onLeave() {
  // 拖拽时鼠标移出画布，继续收到 window 的 mousemove/mouseup
}

function onWindowMove(e) {
  if (dragState) onMove(e)
}
function onWindowUp() {
  if (dragState) onUp()
}

function onKeydown(e) {
  const tag = e.target?.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
  if (e.code === 'Space') {
    e.preventDefault()
    togglePlay()
  } else if (e.code === 'ArrowRight') {
    e.preventDefault()
    frame.value = Math.min(nF.value - 1, frame.value + (e.shiftKey ? 10 : 1))
    playing.value = false
    dirty = true
  } else if (e.code === 'ArrowLeft') {
    e.preventDefault()
    frame.value = Math.max(0, frame.value - (e.shiftKey ? 10 : 1))
    playing.value = false
    dirty = true
  } else if (e.key === 'f' || e.key === 'F') {
    if (follow.value) follow.value = false
    else locateRobot()
  } else if (e.key === '+' || e.key === '=') {
    zoomBy(1.25)
  } else if (e.key === '-') {
    zoomBy(1 / 1.25)
  }
}

let ro = null

watch(follow, (v) => {
  if (v) {
    const p = getPose(frame.value)
    if (p) vp.centerOn(p[0] * 1000, p[1] * 1000)
  }
  dirty = true
})
watch([showTrail, showFullPath, showRays], () => {
  dirty = true
})
watch(
  () => props.hkId,
  () => {
    resetLoaded()
  },
)

onMounted(() => {
  resize()
  ro = new ResizeObserver(() => resize())
  if (stage.value) ro.observe(stage.value)
  window.addEventListener('mousemove', onWindowMove)
  window.addEventListener('mouseup', onWindowUp)
  window.addEventListener('keydown', onKeydown)
  rafId = requestAnimationFrame(tick)
})

onBeforeUnmount(() => {
  cancelAnimationFrame(rafId)
  if (ro) ro.disconnect()
  window.removeEventListener('mousemove', onWindowMove)
  window.removeEventListener('mouseup', onWindowUp)
  window.removeEventListener('keydown', onKeydown)
})
</script>

<style scoped>
.hk-playback {
  --hk-border: #e3e6ec;
}

[data-theme='dark'] .hk-playback {
  --hk-border: rgba(255, 255, 255, 0.12);
}

.stage {
  position: relative;
  height: clamp(360px, calc(100vh - 140px), 840px);
  border-radius: 12px;
  overflow: hidden;
  border: 1px solid var(--hk-border);
  background: #14161c;
  cursor: grab;
  user-select: none;
  touch-action: none;
}

.stage.dragging {
  cursor: grabbing;
}

.stage canvas {
  display: block;
}

.hud {
  position: absolute;
  left: 12px;
  top: 12px;
  max-width: min(560px, calc(100% - 24px));
  padding: 10px 14px;
  border-radius: 10px;
  background: rgba(15, 17, 23, 0.78);
  color: #dfe3ea;
  font-size: 13px;
  line-height: 1.65;
  pointer-events: none;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.4);
}

.hud b {
  color: #7fd1ff;
  font-weight: 600;
}

.hud-title {
  color: #ffffff;
  font-weight: 600;
  margin-bottom: 2px;
  word-break: break-all;
}

.hud-hint {
  color: #9aa4b5;
}

.hint {
  position: absolute;
  right: 12px;
  top: 12px;
  padding: 8px 12px;
  border-radius: 10px;
  background: rgba(15, 17, 23, 0.7);
  font-size: 12px;
  line-height: 1.7;
  color: #9aa4b5;
  pointer-events: none;
}

.overlay {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  background: rgba(20, 22, 28, 0.94);
  color: #cbd5e1;
  font-size: 14px;
  z-index: 4;
  padding: 20px;
  text-align: center;
}

.overlay-error {
  color: #ff9c9c;
  max-width: 520px;
}

.overlay-btn {
  background: #2a3140;
  color: #e8edf5;
  border: 1px solid #3a4356;
  border-radius: 7px;
  padding: 6px 16px;
  font-size: 13px;
  cursor: pointer;
}

.overlay-btn.primary {
  background: #1f4f8f;
  border-color: #2f6fc0;
}

.bar {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  padding: 9px 14px;
  background: rgba(28, 32, 41, 0.94);
  border-top: 1px solid #2d3340;
  font-size: 13px;
  color: #c3cbd8;
  user-select: none;
}

.btn {
  background: #2a3140;
  color: #e8edf5;
  border: 1px solid #3a4356;
  border-radius: 7px;
  padding: 5px 12px;
  font-size: 13px;
  cursor: pointer;
  white-space: nowrap;
}

.btn:hover {
  background: #354055;
}

.btn.primary {
  background: #1f4f8f;
  border-color: #2f6fc0;
}

.btn.locate {
  background: #1e5a46;
  border-color: #2f8a6c;
  color: #e6fff5;
}

.btn.locate:hover {
  background: #27725a;
}

.sel {
  background: #2a3140;
  color: #e8edf5;
  border: 1px solid #3a4356;
  border-radius: 6px;
  padding: 4px 6px;
}

.seek {
  flex: 1 1 220px;
  min-width: 150px;
  accent-color: #4cc9f0;
}

.counter {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.realtime {
  color: #9aa4b5;
  white-space: nowrap;
}

.zoom {
  min-width: 64px;
  text-align: center;
  color: #9aa4b5;
  white-space: nowrap;
}

.ctl {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #c3cbd8;
  white-space: nowrap;
}

@media (max-width: 720px) {
  .stage {
    height: clamp(420px, 68vh, 640px);
  }
  .hint {
    display: none;
  }
  .hud {
    left: 8px;
    top: 8px;
    font-size: 12px;
    padding: 8px 10px;
  }
  .bar {
    gap: 6px 8px;
    padding: 7px 10px;
    font-size: 12px;
  }
  .btn {
    padding: 4px 9px;
    font-size: 12px;
  }
}
</style>