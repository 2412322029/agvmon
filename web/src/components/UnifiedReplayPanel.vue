<template>
  <div class="ur-panel">
    <div v-if="loading && !data" class="ur-state">
      <n-spin size="large" />
      <span>正在准备统一时间轴与激光轮廓…</span>
    </div>
    <div v-else-if="error" class="ur-state error">
      <div>{{ error }}</div>
      <n-button size="small" @click="loadReplay">重试</n-button>
    </div>
    <template v-else-if="data">
      <!-- 轮廓画布 -->
      <div ref="stage" class="card ur-stage">
        <canvas
          ref="cv"
          @wheel.prevent="onWheel"
          @mousedown="onDown"
          @mousemove="onMove"
          @mouseup="onUp"
          @mouseleave="onUp"
        />

        <div class="ur-hud">
          <div class="ur-hud-time">
            <span class="mono">{{ fmtClock(curMs) }}</span>
            <span class="ur-hud-rel mono">{{ fmtRel(curMs - startMs) }} / {{ fmtRel(durationMs) }}</span>
          </div>
          <div class="ur-hud-row">
            <span class="ur-dot laser" />
            <span>
              激光轮廓
              <b>{{ hud.laserName || '—' }}</b>
              <template v-if="hud.laserName">
                · 帧 {{ hud.laserIndex + 1 }}/{{ hud.laserFrames }}
                · 有效 {{ hud.valid }}/{{ hud.beams }}
              </template>
            </span>
          </div>
          <div v-if="hud.pose" class="ur-hud-row">
            <span class="ur-hud-indent" />
            位姿 x={{ hud.pose.x.toFixed(2) }} m · y={{ hud.pose.y.toFixed(2) }} m · θ={{ degText(hud.pose.th) }}°
            <span class="ur-hud-src">{{ hud.poseSource }}</span>
          </div>
          <div class="ur-hud-row">
            <span class="ur-dot obs" />
            <span v-if="showObstacles">
              感知障碍物 <b>{{ hud.obsCount }}</b> 个
              <template v-if="hud.obsTime != null">
                · 帧时间 {{ fmtClock(hud.obsTime) }}
                <span class="ur-hud-src">差 {{ Math.round(hud.obsDiff) }} ms</span>
              </template>
              <template v-else>
                <span class="ur-hud-src">该时刻附近无感知障碍物帧</span>
              </template>
            </span>
            <span v-else>感知障碍物已隐藏</span>
          </div>
          <div v-if="hud.sensPose" class="ur-hud-row ur-hud-dim">
            <span class="ur-hud-indent" />
            SENS 轨迹位姿 x={{ (hud.sensPose.x / 1000).toFixed(2) }} m · y={{ (hud.sensPose.y / 1000).toFixed(2) }} m
            · θ={{ degText(hud.sensPose.th) }}°
          </div>
        </div>

        <div class="ur-legend">
          <span><i class="lg lg-laser" /> 激光轮廓</span>
          <span><i class="lg lg-obs" /> 感知障碍物</span>
          <span><i class="lg lg-trail" /> SENS 轨迹</span>
          <span><i class="lg lg-robot" /> 车体</span>
        </div>

        <div class="ur-hint">滚轮 缩放 · 拖拽 平移 · 空格 播放/暂停 · ←/→ 100ms（Shift 1s）</div>

        <div v-if="laserLoadingNames.length && data.lasers.length" class="ur-loading-chip">
          正在加载激光日志：{{ laserLoadingNames[0] }}
        </div>
        <div
          v-if="data.lasers.length && !coveringMetas.length && !laserLoadingNames.length"
          class="ur-nolaser"
        >
          该时刻没有激光日志覆盖（EVT / SENS / RCD 时间线仍可查看）
        </div>
        <div v-if="!data.lasers.length" class="ur-empty-overlay">
          <div class="ur-empty-title">诊断包里没有激光日志</div>
          <div class="ur-empty-sub">
            上传日志目录时会自动索引其中的 lidar 日志；也可以从激光日志库直接关联（只写入索引）。
          </div>
          <n-button size="small" type="primary" @click="openLaserPicker">关联激光日志</n-button>
        </div>
      </div>

      <!-- 播放控制 + 总进度条 -->
      <div class="card ur-toolbar">
        <div class="ur-controls">
          <button class="ur-play" type="button" @click="togglePlay">
            {{ playing ? '⏸ 暂停' : '▶ 播放' }}
          </button>
          <span class="ur-clock mono">{{ fmtClock(curMs) }}</span>
          <span class="ur-rel mono">{{ fmtRel(curMs - startMs) }} / {{ fmtRel(durationMs) }}</span>
          <label class="ur-ctl">
            速度
            <select v-model.number="speed" class="ur-sel" @change="onSpeedChange">
              <option :value="0.25">0.25×</option>
              <option :value="0.5">0.5×</option>
              <option :value="1">1×</option>
              <option :value="2">2×</option>
              <option :value="5">5×</option>
              <option :value="10">10×</option>
              <option :value="20">20×</option>
            </select>
          </label>
          <span class="ur-sep" />
          <label class="ur-ctl" title="同时显示感知日志记录的障碍物位置">
            <input v-model="showObstacles" type="checkbox" /> 感知障碍物
          </label>
          <label class="ur-ctl"><input v-model="showTrail" type="checkbox" /> 轨迹</label>
          <label class="ur-ctl" title="视角跟随当前机器人位置">
            <input v-model="follow" type="checkbox" /> 跟随
          </label>
          <button class="ur-btn" type="button" title="缩小" @click="zoomBy(0.77)">－</button>
          <button class="ur-btn" type="button" title="放大" @click="zoomBy(1.3)">＋</button>
          <button class="ur-btn" type="button" title="回到当前车体周围 ±18m" @click="resetView">适配</button>
          <span class="ur-zoom mono">{{ zoomText }}</span>
          <span class="ur-spacer" />
          <n-button size="tiny" secondary @click="openLaserPicker">
            关联激光日志{{ laserCount ? ` (${laserCount})` : '' }}
          </n-button>
        </div>

        <div
          class="ur-scrub"
          @pointerdown="onScrubDown"
          @pointermove="onScrubMove"
          @pointerup="onScrubUp"
          @pointercancel="onScrubUp"
        >
          <div class="ur-scrub-track">
            <div class="ur-scrub-fill" :style="{ width: pct + '%' }" />
            <div
              v-for="(m, i) in markers"
              :key="i"
              class="ur-mark"
              :class="'lv-' + m.level"
              :style="{ left: m.pct + '%' }"
              :title="m.text"
            />
            <div class="ur-scrub-cursor" :style="{ left: pct + '%' }" />
          </div>
          <div class="ur-ticks">
            <span v-for="tk in ticks" :key="tk.i" :style="{ left: tk.pct + '%' }">
              {{ tk.label }}
            </span>
          </div>
        </div>
      </div>

      <!-- 联合时间线 -->
      <div class="card ur-lanes-card">
        <div class="ur-card-head">
          <div class="ur-card-title">总时间轴</div>
          <span class="ur-cursor-time mono">
            当前位置 {{ fmtClock(curMs) }} · {{ fmtRel(curMs - startMs) }}
          </span>
          <div class="ur-muted small">
            EVT 告警 / 决策状态 / 任务，SENS 障碍距离 / 感知状态，RCD 状态告警与激光日志覆盖，
            全部对齐到同一时间轴；点击色块可跳转到对应时刻，点击轨道的空白处可定位
          </div>
        </div>
        <RcdTimeline
          v-if="data.lanes.length"
          :lanes="data.lanes"
          :duration="data.duration"
          :wall-start-ms="data.start_ms"
          :selected="selectedTimelineSeg"
          :cursor="cursorSeconds"
          seekable
          @select="onLaneSelect"
          @seek="onTimelineSeek"
        />
        <div v-else class="ur-empty-line">暂无可展示的状态时间线</div>

        <div
          v-if="selectedSeg"
          class="ur-sel-detail"
          :class="'lv-' + selectedSeg.seg.level"
        >
          <div class="ur-sel-head">
            <span class="ur-sel-mod">{{ selectedSeg.lane.module }} · {{ selectedSeg.lane.tip }}</span>
            <b>{{ selectedSeg.seg.text }}</b>
            <span class="ur-muted small">
              {{ fmtClock(startMs + selectedSeg.seg.start * 1000) }} ~
              {{ fmtClock(startMs + selectedSeg.seg.end * 1000) }}
            </span>
            <button class="ur-link" type="button" @click="selectedSeg = null">关闭</button>
          </div>
          <div v-if="selectedSeg.seg.advice" class="ur-sel-advice">
            排查建议：{{ selectedSeg.seg.advice }}
          </div>
        </div>

        <div v-if="activeSegments.length" class="ur-active">
          <span class="ur-active-label">当前时刻状态</span>
          <div class="ur-active-list">
            <div
              v-for="(a, i) in activeSegments"
              :key="i"
              class="ur-active-chip"
              :class="'lv-' + a.seg.level"
            >
              <span class="ur-mod">{{ a.lane.module }}</span>
              <span class="ur-active-tip">{{ a.lane.tip }}：</span>
              <span class="ur-active-text">{{ a.seg.text }}</span>
            </div>
          </div>
        </div>
      </div>

      <n-modal
        v-model:show="showLaserPicker"
        preset="card"
        title="关联激光日志库文件"
        :bordered="false"
        style="width: 560px; max-width: 94vw"
      >
        <div class="ur-picker">
          <div class="ur-muted small">
            从「HK 地图 / 激光」的日志库中选择已有激光日志；关联后只在诊断包索引中新增条目，不复制文件内容。
          </div>
          <n-select
            v-model:value="laserPickIds"
            multiple
            filterable
            :options="laserOptions"
            :loading="laserPickLoading"
            placeholder="选择激光日志（可多选）"
          />
          <div class="ur-picker-actions">
            <n-button size="small" @click="showLaserPicker = false">取消</n-button>
            <n-button
              size="small"
              type="primary"
              :loading="laserAttaching"
              :disabled="!laserPickIds.length"
              @click="attachSelectedLasers"
            >
              关联到诊断包
            </n-button>
          </div>
        </div>
      </n-modal>
    </template>
  </div>
</template>

<script setup>
import { NButton, NModal, NSelect, NSpin, useMessage } from 'naive-ui'
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import RcdTimeline from '@/components/RcdTimeline.vue'
import {
  attachLaserToBundle,
  fetchEvtSensReplay,
  fetchReplayLaserData,
  fetchReplayObstacles,
} from '@/composables/evtSens'
import { laserFiles, loadLaserFiles } from '@/composables/hkFiles'
import { MapViewport, resizeCanvasTo } from '@/composables/hkMapCanvas'

const props = defineProps({
  bundleId: { type: String, default: '' },
  distThreshold: { type: Number, default: 800 },
  active: { type: Boolean, default: false },
})
const emit = defineEmits(['changed'])

const message = useMessage()
const DEG = Math.PI / 180
const INVALID_DIST = 50000
const LASER_COLORS = ['#38bdf8', '#f472b6', '#a3e635', '#facc15']
const BG_COLOR = '#0a1220'

const data = ref(null)
const loading = ref(false)
const error = ref('')
const curMs = ref(0)
const playing = ref(false)
const speed = ref(1)
const showObstacles = ref(true)
const showTrail = ref(true)
const follow = ref(true)
const selectedSeg = ref(null)
const zoomText = ref('')
const laserLoadingNames = ref([])
const laserErrors = reactive({})

const stage = ref(null)
const cv = ref(null)

const showLaserPicker = ref(false)
const laserPickIds = ref([])
const laserPickLoading = ref(false)
const laserAttaching = ref(false)

const hud = reactive({
  laserName: '',
  laserIndex: 0,
  laserFrames: 0,
  valid: 0,
  beams: 0,
  pose: null,
  poseSource: '',
  obsCount: 0,
  obsTime: null,
  obsDiff: null,
  sensPose: null,
})

const vp = new MapViewport()
let W = 1
let H = 1
let dpr = 1
let initializedView = false
let resizeObserver = null

let loadToken = 0
let obsFetching = false
let obsNeed = false
let obsToken = 0

// 浏览器侧缓存（不参与 Vue 响应式，加载完成后主动 scheduleRender）
let laserCache = new Map()
let obsFrameMap = new Map()
let obsFrameTimes = []
let obsRange = { s: null, e: null }
const obsRevision = ref(0)
const laserRevision = ref(0)

let rafId = 0
let lastTick = 0
let renderPending = false
let renderTimer = 0
let draggingView = false
let dragLast = { x: 0, y: 0 }
let draggingScrub = false

const startMs = computed(() => Number(data.value?.start_ms) || 0)
const durationMs = computed(() => {
  const d = Number(data.value?.duration) || 0
  if (d > 0) return d * 1000
  return Math.max(0, (Number(data.value?.end_ms) || 0) - startMs.value)
})
const endMs = computed(() => startMs.value + durationMs.value)
const laserCount = computed(() => data.value?.lasers?.length || 0)

const pct = computed(() => {
  const dur = durationMs.value
  if (!dur) return 0
  return Math.max(0, Math.min(100, ((curMs.value - startMs.value) / dur) * 100))
})

const cursorSeconds = computed(() => {
  const v = Number(data.value?.duration) > 0 ? (curMs.value - startMs.value) / 1000 : null
  return v == null ? null : Math.max(0, Math.min(Number(data.value.duration), v))
})

const ticks = computed(() => {
  const dur = durationMs.value
  const out = []
  for (let i = 0; i < 5; i++) {
    const ratio = i / 4
    out.push({
      i,
      pct: ratio * 100,
      label: fmtClockShort(startMs.value + dur * ratio),
    })
  }
  return out
})

const markers = computed(() => {
  const out = []
  const dur = durationMs.value
  if (!dur || !data.value) return out
  const seen = new Set()
  for (const lane of data.value.lanes || []) {
    for (const seg of lane.segments || []) {
      if (!seg.level || seg.level === 'normal') continue
      const p = Math.max(0, Math.min(100, (seg.start / dur) * 100))
      const key = `${Math.round(p * 2)}:${seg.level}`
      if (seen.has(key)) continue
      seen.add(key)
      out.push({
        pct: p,
        level: seg.level,
        text: `${lane.module} · ${lane.tip}：${seg.text}`,
      })
      if (out.length >= 360) return out
    }
  }
  return out
})

const selectedTimelineSeg = computed(() => {
  const sel = selectedSeg.value
  if (!sel) return null
  return { ...sel.seg, lane_key: sel.lane?.key }
})

const activeSegments = computed(() => {
  void curMs.value
  const d = data.value
  if (!d) return []
  const rel = (curMs.value - startMs.value) / 1000
  const out = []
  for (const lane of d.lanes || []) {
    for (const seg of lane.segments || []) {
      if (seg.start <= rel + 1e-6 && seg.end >= rel - 1e-6) {
        out.push({ lane, seg })
        if (out.length >= 10) return out
      }
    }
  }
  const rank = { error: 0, alarm: 1, normal: 2 }
  out.sort((a, b) => (rank[a.seg.level] ?? 3) - (rank[b.seg.level] ?? 3))
  return out.slice(0, 8)
})

const coveringMetas = computed(() => {
  void curMs.value
  const d = data.value
  if (!d) return []
  const t = curMs.value
  return (d.lasers || []).filter(
    (l) =>
      !l.error &&
      l.start_ms != null &&
      l.frames > 0 &&
      t >= l.start_ms - 120 &&
      t <= (l.end_ms != null ? l.end_ms : l.start_ms) + 160,
  )
})

const laserOptions = computed(() =>
  (laserFiles.value || []).map((f) => ({
    label: `${f.name}${f.kind ? ` · ${f.kind}` : ''}${f.size ? ` · ${fmtSize(f.size)}` : ''}`,
    value: f.id,
  })),
)

// ── 格式化 ─────────────────────────────────────────────────────────────
function pad(n, w = 2) {
  return String(n).padStart(w, '0')
}
function fmtClock(ms) {
  const d = new Date(Number(ms) || 0)
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`
}
function fmtClockShort(ms) {
  const d = new Date(Number(ms) || 0)
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}
function fmtRel(ms) {
  const total = Math.max(0, Number(ms) || 0) / 1000
  const m = Math.floor(total / 60)
  const s = total - m * 60
  return `${m}:${s.toFixed(1).padStart(4, '0')}`
}
function fmtSize(n) {
  const v = Number(n) || 0
  if (v < 1024) return `${v} B`
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`
  return `${(v / 1024 / 1024).toFixed(1)} MB`
}
function degText(rad) {
  return ((Number(rad) || 0) * 180 / Math.PI).toFixed(1)
}

// ── 数据加载 ───────────────────────────────────────────────────────────
function resetAll() {
  loadToken++
  cancelAnimationFrame(rafId)
  playing.value = false
  lastTick = 0
  data.value = null
  error.value = ''
  loading.value = false
  selectedSeg.value = null
  laserCache = new Map()
  laserLoadingNames.value = []
  for (const k of Object.keys(laserErrors)) delete laserErrors[k]
  obsFrameMap = new Map()
  obsFrameTimes = []
  obsRange = { s: null, e: null }
  obsRevision.value++
  laserRevision.value++
  obsFetching = false
  obsNeed = false
  initializedView = false
}

function observeStage() {
  if (resizeObserver || !stage.value || typeof ResizeObserver === 'undefined') return
  resizeObserver = new ResizeObserver(() => resize())
  resizeObserver.observe(stage.value)
}

async function loadReplay() {
  const bid = props.bundleId
  if (!bid) {
    data.value = null
    return
  }
  const token = ++loadToken
  loading.value = true
  error.value = ''
  try {
    const res = await fetchEvtSensReplay(bid, props.distThreshold)
    if (token !== loadToken) return
    data.value = res
    curMs.value = Number(res.start_ms) || 0
    initializedView = false
    obsFrameMap = new Map()
    obsFrameTimes = []
    obsRange = { s: null, e: null }
    obsRevision.value++
    selectedSeg.value = null
    await nextTick()
    observeStage()
    resize()
    ensureLaserForTime(curMs.value)
    ensureObstaclesForTime(curMs.value)
    scheduleRender()
  } catch (e) {
    if (token !== loadToken) return
    error.value = e.response?.data?.detail || e.message || '加载统一回放数据失败'
    data.value = null
  } finally {
    if (token === loadToken) loading.value = false
  }
}

// ── 激光数据 ───────────────────────────────────────────────────────────
function parseLaser(meta, ab) {
  const n = Number(meta.frames) || 0
  const nb = Number(meta.beams) || 0
  if (!n || !nb) throw new Error('激光日志元数据不完整')
  const need = n * 4 + n * 12 + n * nb * 2
  if (!ab || ab.byteLength < need) throw new Error('激光回放数据长度不匹配')
  const times = new Float32Array(ab, 0, n)
  const poses = new Float32Array(ab, n * 4, n * 3)
  const beams = new Uint16Array(ab, n * 4 + n * 12, n * nb)
  const cosRel = new Float32Array(nb)
  const sinRel = new Float32Array(nb)
  const startDeg = Number(meta.start_deg) || 0
  const stepDeg = Number(meta.step_deg) || 0
  for (let j = 0; j < nb; j++) {
    const a = (startDeg + j * stepDeg) * DEG
    cosRel[j] = Math.cos(a)
    sinRel[j] = Math.sin(a)
  }
  return {
    name: meta.name,
    meta,
    times,
    poses,
    beams,
    cosRel,
    sinRel,
    frames: n,
    beamsCount: nb,
    startMs: Number(meta.start_ms) || 0,
    endMs: Number(meta.end_ms) || (Number(meta.start_ms) || 0) + (Number(meta.duration_ms) || 0),
  }
}

async function loadLaser(meta) {
  const bid = props.bundleId
  if (laserCache.has(meta.name) || laserLoadingNames.value.includes(meta.name)) return
  laserLoadingNames.value = [...laserLoadingNames.value, meta.name]
  try {
    const ab = await fetchReplayLaserData(bid, meta.name)
    if (props.bundleId !== bid || !data.value) return
    const entry = parseLaser(meta, ab)
    laserCache.set(meta.name, entry)
    laserRevision.value++
    if (laserCache.size > 4) {
      for (const key of laserCache.keys()) {
        if (laserCache.size <= 4) break
        if (!coveringMetas.value.some((m) => m.name === key)) laserCache.delete(key)
      }
    }
    scheduleRender()
  } catch (e) {
    if (props.bundleId !== bid) return
    laserErrors[meta.name] = e.response?.data?.detail || e.message || '加载失败'
    scheduleRender()
  } finally {
    laserLoadingNames.value = laserLoadingNames.value.filter((n) => n !== meta.name)
  }
}

function ensureLaserForTime(t) {
  const d = data.value
  if (!d) return
  for (const meta of d.lasers || []) {
    if (meta.error || meta.start_ms == null || !meta.frames) continue
    if (t >= meta.start_ms - 120 && t <= (meta.end_ms ?? meta.start_ms) + 160) {
      if (!laserCache.has(meta.name) && !laserErrors[meta.name]) loadLaser(meta)
    }
  }
  const upcoming = (d.lasers || []).find(
    (m) =>
      !m.error &&
      m.start_ms != null &&
      m.start_ms > t &&
      m.start_ms - t <= 4000 &&
      !laserCache.has(m.name) &&
      !laserErrors[m.name],
  )
  if (upcoming) loadLaser(upcoming)
}

function lruTouch(f) {
  if (!laserCache.has(f.name)) return
  laserCache.delete(f.name)
  laserCache.set(f.name, f)
}

function frameAt(f, t) {
  const rel = t - f.startMs
  if (rel < -150 || rel > (f.endMs - f.startMs) + 200) return -1
  const times = f.times
  const n = times.length
  if (!n) return -1
  if (rel <= 0) return 0
  let lo = 0
  let hi = n - 1
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (times[mid] <= rel) lo = mid
    else hi = mid - 1
  }
  return lo
}

function getPose(f, idx) {
  if (!f.meta.pose_valid || idx < 0 || idx >= f.frames) return null
  const p = f.poses
  const x = p[idx * 3]
  const y = p[idx * 3 + 1]
  const th = p[idx * 3 + 2]
  if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(th)) return null
  return [x, y, th]
}

// ── 感知障碍物窗口加载 ─────────────────────────────────────────────────
function obsRangeCovers(t) {
  if (obsRange.s == null || obsRange.e == null) return false
  if (t < obsRange.s || t > obsRange.e) return false
  const nearEnd = obsRange.e < endMs.value - 100 && t > obsRange.e - 5000
  const nearStart = obsRange.s > startMs.value + 100 && t < obsRange.s + 5000
  return !nearEnd && !nearStart
}

async function ensureObstaclesForTime(t) {
  const d = data.value
  if (!showObstacles.value || !d?.sens?.available || !d.sens.obstacle_frames) return
  if (obsRangeCovers(t)) return
  if (obsFetching) {
    obsNeed = true
    return
  }
  obsFetching = true
  const bid = props.bundleId
  const target = Math.max(startMs.value, Math.min(endMs.value, t))
  const w0 = Math.max(startMs.value, target - 15000)
  const w1 = Math.min(endMs.value, target + 45000)
  const token = ++obsToken
  try {
    const res = await fetchReplayObstacles(bid, {
      start_ms: w0,
      end_ms: w1,
      max_points: 20000,
    })
    if (props.bundleId !== bid || token !== obsToken) return
    if (res.available) {
      for (const fr of res.frames || []) obsFrameMap.set(fr.wall_ms, fr.points)
      obsFrameTimes = Array.from(obsFrameMap.keys()).sort((a, b) => a - b)
      pruneObsCache(target)
      obsRevision.value++
    }
    obsRange = { s: w0, e: w1 }
    scheduleRender()
  } catch (e) {
    obsRange = { s: w0, e: w1 }
  } finally {
    obsFetching = false
    if (props.bundleId === bid) {
      const t2 = curMs.value
      if (obsNeed || (showObstacles.value && !obsRangeCovers(t2))) {
        obsNeed = false
        ensureObstaclesForTime(t2)
      }
    }
  }
}

function pruneObsCache(aroundMs) {
  if (obsFrameTimes.length <= 4500) return
  const keepFrom = aroundMs - 180000
  const keepTo = aroundMs + 180000
  for (const t of obsFrameTimes) {
    if (t < keepFrom || t > keepTo) obsFrameMap.delete(t)
  }
  obsFrameTimes = Array.from(obsFrameMap.keys()).sort((a, b) => a - b)
}

function getObstacleFrame(t) {
  void obsRevision.value
  const times = obsFrameTimes
  const n = times.length
  if (!n) return null
  let lo = 0
  let hi = n - 1
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (times[mid] <= t) lo = mid
    else hi = mid - 1
  }
  const cand = []
  if (times[lo] <= t) cand.push(lo)
  if (lo + 1 < n) cand.push(lo + 1)
  if (lo > 0) cand.push(lo - 1)
  let best = null
  let bestDiff = Infinity
  for (const i of cand) {
    const diff = Math.abs(times[i] - t)
    if (diff < bestDiff) {
      bestDiff = diff
      best = i
    }
  }
  if (best == null) return null
  if (bestDiff > 1200) return null
  const pts = obsFrameMap.get(times[best])
  if (!pts || !pts.length) return null
  return { wall_ms: times[best], points: pts, diff_ms: bestDiff }
}

function sensPoseAt(t) {
  const arr = data.value?.sens?.trajectory || []
  if (!arr.length) return null
  let lo = 0
  let hi = arr.length - 1
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (arr[mid].wall_ms < t) lo = mid + 1
    else hi = mid
  }
  let best = null
  let bestDiff = Infinity
  for (const i of [lo - 1, lo]) {
    if (i < 0 || i >= arr.length) continue
    const diff = Math.abs(arr[i].wall_ms - t)
    if (diff < bestDiff) {
      bestDiff = diff
      best = arr[i]
    }
  }
  if (!best || bestDiff > 2000) return null
  return {
    x: best.x,
    y: best.y,
    th: ((best.th || 0) / 1000) * DEG,
    wall_ms: best.wall_ms,
    diff_ms: bestDiff,
  }
}

// ── 渲染 ───────────────────────────────────────────────────────────────
function scheduleRender() {
  if (renderPending) return
  renderPending = true
  const run = () => {
    if (!renderPending) return
    renderPending = false
    if (renderTimer) {
      clearTimeout(renderTimer)
      renderTimer = 0
    }
    render()
  }
  requestAnimationFrame(run)
  // 后台标签页 rAF 会被暂停，用定时器兜底保证定位后仍能刷新
  renderTimer = setTimeout(run, 40)
}

function resize() {
  if (!cv.value || !stage.value) return
  const r = resizeCanvasTo(cv.value, stage.value)
  W = r.W
  H = r.H
  dpr = r.dpr
  vp.setSize(W, H)
  updateZoomText()
  scheduleRender()
}

function pickGridStep() {
  const targetWorld = 85 / Math.max(vp.pxPerMm, 1e-6)
  const steps = [500, 1000, 2000, 5000, 10000, 20000, 50000, 100000]
  for (const s of steps) {
    if (s >= targetWorld) return s
  }
  return steps[steps.length - 1]
}

function drawGrid(ctx) {
  const step = pickGridStep()
  const [ax, ay] = vp.screenToWorld(0, 0)
  const [bx, by] = vp.screenToWorld(W, H)
  const minX = Math.floor(Math.min(ax, bx) / step) * step
  const maxX = Math.ceil(Math.max(ax, bx) / step) * step
  const minY = Math.floor(Math.min(ay, by) / step) * step
  const maxY = Math.ceil(Math.max(ay, by) / step) * step
  ctx.save()
  ctx.strokeStyle = 'rgba(148,163,184,0.14)'
  ctx.lineWidth = 1
  ctx.beginPath()
  let count = 0
  for (let x = minX; x <= maxX && count < 200; x += step, count++) {
    const [sx] = vp.worldToScreen(x, 0)
    ctx.moveTo(sx, 0)
    ctx.lineTo(sx, H)
  }
  count = 0
  for (let y = minY; y <= maxY && count < 200; y += step, count++) {
    const [, sy] = vp.worldToScreen(0, y)
    ctx.moveTo(0, sy)
    ctx.lineTo(W, sy)
  }
  ctx.stroke()
  ctx.restore()
}

function drawScaleBar(ctx) {
  const options = [1, 2, 5, 10, 20, 50, 100]
  let meters = options[0]
  for (const m of options) {
    if (m * 1000 * vp.pxPerMm <= 130) meters = m
    else break
  }
  const lenPx = meters * 1000 * vp.pxPerMm
  const x = W - lenPx - 18
  const y = H - 18
  ctx.save()
  ctx.strokeStyle = 'rgba(226,232,240,0.8)'
  ctx.fillStyle = 'rgba(226,232,240,0.8)'
  ctx.lineWidth = 1.5
  ctx.beginPath()
  ctx.moveTo(x, y)
  ctx.lineTo(x + lenPx, y)
  ctx.moveTo(x, y - 4)
  ctx.lineTo(x, y + 4)
  ctx.moveTo(x + lenPx, y - 4)
  ctx.lineTo(x + lenPx, y + 4)
  ctx.stroke()
  ctx.font = '11px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'
  ctx.textAlign = 'left'
  ctx.textBaseline = 'bottom'
  ctx.fillText(`${meters} m`, x, y - 6)
  ctx.restore()
}

function drawTrajectory(ctx, t) {
  const traj = data.value?.sens?.trajectory || []
  if (!showTrail.value || traj.length < 2) return
  ctx.save()
  const full = new Path2D()
  let started = false
  for (const row of traj) {
    const [sx, sy] = vp.worldToScreen(row.x, row.y)
    if (!started) {
      full.moveTo(sx, sy)
      started = true
    } else full.lineTo(sx, sy)
  }
  ctx.strokeStyle = 'rgba(167,139,250,0.25)'
  ctx.lineWidth = 1
  ctx.stroke(full)
  const done = new Path2D()
  started = false
  for (const row of traj) {
    if (row.wall_ms > t) break
    const [sx, sy] = vp.worldToScreen(row.x, row.y)
    if (!started) {
      done.moveTo(sx, sy)
      started = true
    } else done.lineTo(sx, sy)
  }
  ctx.strokeStyle = 'rgba(167,139,250,0.78)'
  ctx.lineWidth = 1.6
  ctx.stroke(done)
  ctx.restore()
}

function drawObstacles(ctx, frame) {
  if (!frame || !frame.points?.length) return
  const size = 4
  ctx.save()
  const path = new Path2D()
  let drawn = 0
  for (const pt of frame.points) {
    const [sx, sy] = vp.worldToScreen(pt[0], pt[1])
    if (sx < -20 || sx > W + 20 || sy < -20 || sy > H + 20) continue
    path.moveTo(sx, sy - size)
    path.lineTo(sx + size, sy)
    path.lineTo(sx, sy + size)
    path.lineTo(sx - size, sy)
    path.closePath()
    drawn++
  }
  if (drawn) {
    ctx.fillStyle = 'rgba(251,146,60,0.95)'
    ctx.fill(path)
    ctx.lineWidth = 1
    ctx.strokeStyle = 'rgba(255,237,213,0.9)'
    ctx.stroke(path)
  }
  ctx.restore()
}

function drawLaserFrame(ctx, f, meta, color) {
  const t = curMs.value
  const idx = frameAt(f, t)
  if (idx < 0) return null
  lruTouch(f)
  let robotPose = getPose(f, idx)
  let poseSource = '激光位姿'
  if (!robotPose) {
    const sp = sensPoseAt(t)
    robotPose = sp ? [sp.x, sp.y, sp.th] : [0, 0, 0]
    poseSource = sp ? 'SENS 轨迹位姿（激光无位姿·居中）' : '无位姿·原点居中'
  }
  const ext = f.meta.extrinsics
  let lx = robotPose[0]
  let ly = robotPose[1]
  let lth = robotPose[2]
  if (ext) {
    const c = Math.cos(lth)
    const s = Math.sin(lth)
    lx += c * ext.x_mm - s * ext.y_mm
    ly += s * ext.x_mm + c * ext.y_mm
    lth += ext.theta_rad
  }
  const ct = Math.cos(lth)
  const st = Math.sin(lth)
  const base = idx * f.beamsCount
  const nb = f.beamsCount
  const beams = f.beams
  const cosRel = f.cosRel
  const sinRel = f.sinRel
  const dotPath = new Path2D()
  const linePath = new Path2D()
  let lineStarted = false
  let valid = 0
  let lastValidJ = -2
  let lastValidD = 0
  for (let j = 0; j < nb; j++) {
    const d = beams[base + j]
    if (!d || d >= INVALID_DIST) {
      lastValidJ = -2
      lineStarted = false
      continue
    }
    const tol = d > 2000 ? d * 0.12 : 300
    let supported = false
    if (j > 0) {
      const p = beams[base + j - 1]
      if (p > 0 && p < INVALID_DIST && Math.abs(p - d) <= tol) supported = true
    }
    if (!supported && j + 1 < nb) {
      const nxt = beams[base + j + 1]
      if (nxt > 0 && nxt < INVALID_DIST && Math.abs(nxt - d) <= tol) supported = true
    }
    if (!supported) {
      lastValidJ = -2
      lineStarted = false
      continue
    }
    valid++
    const cr = cosRel[j]
    const sr = sinRel[j]
    const wx = lx + d * (ct * cr - st * sr)
    const wy = ly + d * (st * cr + ct * sr)
    const [sx, sy] = vp.worldToScreen(wx, wy)
    const visible = sx >= -6 && sx <= W + 6 && sy >= -6 && sy <= H + 6
    if (visible) {
      dotPath.rect(sx - 1.25, sy - 1.25, 2.5, 2.5)
      const closeEnough =
        lastValidJ === j - 1 && Math.abs(d - lastValidD) <= Math.max(350, d * 0.18)
      if (closeEnough && lineStarted) {
        linePath.lineTo(sx, sy)
      } else {
        linePath.moveTo(sx, sy)
        lineStarted = true
      }
    } else {
      lineStarted = false
    }
    lastValidJ = j
    lastValidD = d
  }
  ctx.save()
  ctx.strokeStyle = color
  ctx.lineWidth = 1.2
  ctx.globalAlpha = 0.72
  ctx.stroke(linePath)
  ctx.globalAlpha = 1
  ctx.fillStyle = color
  ctx.fill(dotPath)
  ctx.restore()
  return {
    name: meta.name,
    idx,
    frames: f.frames,
    beams: nb,
    valid,
    robotPose,
    poseSource,
    origin: [lx, ly, lth],
  }
}

function findLaserPoseAt(t) {
  for (const meta of data.value?.lasers || []) {
    const f = laserCache.get(meta.name)
    if (!f || meta.start_ms == null) continue
    if (t < meta.start_ms - 120 || t > (meta.end_ms ?? meta.start_ms) + 160) continue
    const idx = frameAt(f, t)
    if (idx < 0) continue
    const p = getPose(f, idx)
    if (p && meta.pose_valid) return { x: p[0], y: p[1], th: p[2], source: '激光位姿' }
  }
  return null
}

function currentRobotPose(t) {
  const lp = findLaserPoseAt(t)
  if (lp) return lp
  const sp = sensPoseAt(t)
  if (sp) return { x: sp.x, y: sp.y, th: sp.th, source: 'SENS 轨迹位姿' }
  return null
}

function drawRobot(ctx, pose) {
  if (!pose) return
  const [sx, sy] = vp.worldToScreen(pose.x, pose.y)
  ctx.save()
  ctx.beginPath()
  ctx.arc(sx, sy, 7, 0, Math.PI * 2)
  ctx.fillStyle = pose.source === '激光位姿' ? '#22c55e' : '#fbbf24'
  ctx.fill()
  ctx.lineWidth = 1.6
  ctx.strokeStyle = '#f8fafc'
  ctx.stroke()
  ctx.beginPath()
  ctx.moveTo(sx, sy)
  ctx.lineTo(sx + Math.cos(pose.th) * 19, sy - Math.sin(pose.th) * 19)
  ctx.strokeStyle = '#f8fafc'
  ctx.lineWidth = 2.2
  ctx.stroke()
  ctx.restore()
}

function render() {
  if (!cv.value || !data.value) return
  if (!W || W <= 1 || !stage.value || stage.value.clientWidth < 2) return
  const ctx = cv.value.getContext('2d')
  ctx.save()
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.fillStyle = BG_COLOR
  ctx.fillRect(0, 0, W, H)

  const t = curMs.value
  const pose = currentRobotPose(t)
  if (!initializedView) {
    initializedView = true
    vp.pxPerMm = Math.min(W, H) / 36000
    if (pose) vp.centerOn(pose.x, pose.y)
    else {
      const lg = (data.value.lasers || []).find((l) => l.bounds)
      if (lg) vp.centerOn((lg.bounds[0] + lg.bounds[2]) / 2, (lg.bounds[1] + lg.bounds[3]) / 2)
      else vp.centerOn(0, 0)
    }
    updateZoomText()
  }
  if (follow.value && pose) vp.centerOn(pose.x, pose.y)

  drawGrid(ctx)
  drawTrajectory(ctx, t)

  const obsFrame = showObstacles.value ? getObstacleFrame(t) : null
  if (obsFrame) drawObstacles(ctx, obsFrame)

  let primary = null
  if (data.value.lasers.length) {
    data.value.lasers.forEach((meta, li) => {
      const f = laserCache.get(meta.name)
      if (!f || meta.start_ms == null) return
      if (t < meta.start_ms - 120 || t > (meta.end_ms ?? meta.start_ms) + 160) return
      const info = drawLaserFrame(ctx, f, meta, LASER_COLORS[li % LASER_COLORS.length])
      if (info && (!primary || (meta.pose_valid && !primary.poseValid))) {
        primary = { ...info, poseValid: !!meta.pose_valid }
      }
    })
  }

  let robotPose = null
  if (primary) {
    robotPose = {
      x: primary.robotPose[0],
      y: primary.robotPose[1],
      th: primary.robotPose[2],
      source: primary.poseSource,
    }
  } else if (pose) {
    robotPose = pose
  }
  if (follow.value && robotPose) vp.centerOn(robotPose.x, robotPose.y)
  drawRobot(ctx, robotPose)
  drawScaleBar(ctx)
  ctx.restore()

  const sp = sensPoseAt(t)
  hud.laserName = primary?.name || ''
  hud.laserIndex = primary?.idx ?? 0
  hud.laserFrames = primary?.frames ?? 0
  hud.valid = primary?.valid ?? 0
  hud.beams = primary?.beams ?? 0
  hud.pose = robotPose ? { x: robotPose.x / 1000, y: robotPose.y / 1000, th: robotPose.th } : null
  hud.poseSource = robotPose?.source || ''
  hud.obsCount = obsFrame?.points?.length || 0
  hud.obsTime = obsFrame?.wall_ms ?? null
  hud.obsDiff = obsFrame?.diff_ms ?? null
  hud.sensPose = sp
  updateZoomText()
}

function updateZoomText() {
  if (!vp.pxPerMm) return
  const meters = (Math.min(W, H) / vp.pxPerMm) / 1000
  zoomText.value = `视野约 ${meters.toFixed(0)} m`
}

// ── 播放控制 ───────────────────────────────────────────────────────────
function tick(ts) {
  if (!playing.value) return
  const dt = lastTick ? Math.min(250, ts - lastTick) : 0
  lastTick = ts
  const next = curMs.value + dt * speed.value
  if (next >= endMs.value) {
    curMs.value = endMs.value
    playing.value = false
    lastTick = 0
    scheduleRender()
    return
  }
  curMs.value = next
  rafId = requestAnimationFrame(tick)
}

function startPlay() {
  if (!data.value) return
  if (curMs.value >= endMs.value - 5) curMs.value = startMs.value
  playing.value = true
  lastTick = 0
  cancelAnimationFrame(rafId)
  rafId = requestAnimationFrame(tick)
}

function togglePlay() {
  if (playing.value) {
    playing.value = false
    lastTick = 0
    cancelAnimationFrame(rafId)
    scheduleRender()
  } else {
    startPlay()
  }
}

function onSpeedChange() {
  if (playing.value) lastTick = 0
}

function seek(ms) {
  if (!data.value) return
  const v = Math.max(startMs.value, Math.min(endMs.value, Number(ms) || 0))
  curMs.value = v
  if (playing.value) lastTick = 0
  scheduleRender()
}

function onScrubDown(e) {
  if (!data.value) return
  draggingScrub = true
  if (playing.value) {
    playing.value = false
    cancelAnimationFrame(rafId)
  }
  try {
    e.currentTarget.setPointerCapture?.(e.pointerId)
  } catch {
    /* ignore */
  }
  scrubToPointer(e)
}
function onScrubMove(e) {
  if (draggingScrub) scrubToPointer(e)
}
function onScrubUp() {
  draggingScrub = false
  draggingView = false
}
function scrubToPointer(e) {
  const el = e.currentTarget
  const track = el?.querySelector?.('.ur-scrub-track') || el
  const rect = track.getBoundingClientRect()
  if (!rect.width) return
  const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
  seek(startMs.value + ratio * durationMs.value)
}

function onLaneSelect(payload) {
  if (!payload?.seg) return
  selectedSeg.value = payload
  if (playing.value) {
    playing.value = false
    cancelAnimationFrame(rafId)
  }
  seek(startMs.value + (Number(payload.seg.start) || 0) * 1000)
}

function onTimelineSeek(seconds) {
  if (playing.value) {
    playing.value = false
    cancelAnimationFrame(rafId)
  }
  selectedSeg.value = null
  seek(startMs.value + (Number(seconds) || 0) * 1000)
}

// ── 视图交互 ───────────────────────────────────────────────────────────
function zoomBy(factor) {
  if (!data.value) return
  if (follow.value) {
    vp.pxPerMm = Math.max(0.002, Math.min(2.0, vp.pxPerMm * factor))
  } else {
    vp.zoomAt(factor, W / 2, H / 2)
  }
  updateZoomText()
  scheduleRender()
}

function resetView() {
  if (!data.value) return
  const pose = currentRobotPose(curMs.value)
  follow.value = !!pose
  vp.pxPerMm = Math.min(W, H) / 36000
  if (pose) vp.centerOn(pose.x, pose.y)
  updateZoomText()
  scheduleRender()
}

function localPos(e) {
  const rect = cv.value.getBoundingClientRect()
  return [e.clientX - rect.left, e.clientY - rect.top]
}

function onWheel(e) {
  if (!data.value) return
  const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18
  if (follow.value) {
    vp.pxPerMm = Math.max(0.002, Math.min(2.0, vp.pxPerMm * factor))
  } else {
    const [sx, sy] = localPos(e)
    vp.zoomAt(factor, sx, sy)
  }
  updateZoomText()
  scheduleRender()
}

function onDown(e) {
  if (!data.value) return
  draggingView = true
  const [sx, sy] = localPos(e)
  dragLast = { x: sx, y: sy }
  e.currentTarget.style.cursor = 'grabbing'
}

function onMove(e) {
  if (!draggingView || !data.value) return
  const [sx, sy] = localPos(e)
  const dx = sx - dragLast.x
  const dy = sy - dragLast.y
  if (!dx && !dy) return
  follow.value = false
  vp.cx -= dx / vp.pxPerMm
  vp.cy += dy / vp.pxPerMm
  dragLast = { x: sx, y: sy }
  scheduleRender()
}

function onUp(e) {
  if (!draggingView) return
  draggingView = false
  if (e?.currentTarget?.style) e.currentTarget.style.cursor = 'grab'
}

function onKeydown(e) {
  if (!props.active || !data.value) return
  const tag = (e.target?.tagName || '').toUpperCase()
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.target?.isContentEditable) return
  if (e.code === 'Space') {
    e.preventDefault()
    togglePlay()
  } else if (e.code === 'ArrowLeft' || e.code === 'ArrowRight') {
    e.preventDefault()
    if (playing.value) {
      playing.value = false
      cancelAnimationFrame(rafId)
    }
    const step = e.shiftKey ? 1000 : 100
    seek(curMs.value + (e.code === 'ArrowRight' ? step : -step))
  }
}

// ── 激光库关联 ─────────────────────────────────────────────────────────
async function openLaserPicker() {
  showLaserPicker.value = true
  laserPickIds.value = []
  laserPickLoading.value = true
  try {
    await loadLaserFiles()
  } catch (e) {
    message.error('加载激光日志库失败：' + (e.response?.data?.detail || e.message))
  } finally {
    laserPickLoading.value = false
  }
}

async function attachSelectedLasers() {
  const bid = props.bundleId
  if (!bid || !laserPickIds.value.length) return
  laserAttaching.value = true
  try {
    const res = await attachLaserToBundle(bid, laserPickIds.value)
    message.success(`已关联 ${res.added?.length || 0} 个激光日志`)
    for (const s of (res.skipped || []).slice(0, 2)) {
      message.warning(`跳过 ${s.name || s.id}：${s.reason}`)
    }
    showLaserPicker.value = false
    laserPickIds.value = []
    emit('changed')
    await loadReplay()
  } catch (e) {
    message.error('关联失败：' + (e.response?.data?.detail || e.message))
  } finally {
    laserAttaching.value = false
  }
}

// ── 监听 ───────────────────────────────────────────────────────────────
watch(
  () => props.bundleId,
  () => {
    resetAll()
    if (props.active && props.bundleId) loadReplay()
  },
)

watch(
  () => props.active,
  (val) => {
    if (!val) {
      if (playing.value) {
        playing.value = false
        cancelAnimationFrame(rafId)
      }
      return
    }
    if (props.bundleId && (!data.value || data.value.id !== props.bundleId)) {
      resetAll()
      loadReplay()
    } else {
      nextTick(() => {
        resize()
        ensureLaserForTime(curMs.value)
        ensureObstaclesForTime(curMs.value)
        scheduleRender()
      })
    }
  },
)

watch(
  () => props.distThreshold,
  () => {
    if (props.active && props.bundleId && data.value) loadReplay()
  },
)

watch(curMs, (t) => {
  ensureLaserForTime(t)
  ensureObstaclesForTime(t)
  scheduleRender()
})

watch(showObstacles, (v) => {
  if (v) ensureObstaclesForTime(curMs.value)
  scheduleRender()
})

watch(showTrail, () => scheduleRender())
watch(follow, () => scheduleRender())

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('pointerup', onScrubUp)
  window.addEventListener('pointercancel', onScrubUp)
  observeStage()
  if (props.active && props.bundleId) loadReplay()
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('pointerup', onScrubUp)
  window.removeEventListener('pointercancel', onScrubUp)
  resizeObserver?.disconnect()
  resizeObserver = null
  cancelAnimationFrame(rafId)
  if (renderTimer) clearTimeout(renderTimer)
  renderTimer = 0
  playing.value = false
})
</script>

<style scoped>
.ur-panel {
  --rcd-card: var(--es-card, #ffffff);
  --rcd-border: var(--es-border, #e3e6ec);
  --rcd-muted: var(--es-muted, #6b7280);
  display: flex;
  flex-direction: column;
  gap: 0;
}
.ur-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 240px;
  color: var(--es-muted, #6b7280);
  font-size: 13px;
}
.ur-state.error {
  color: #dc2626;
}
.ur-muted {
  color: var(--es-muted, #6b7280);
}
.small {
  font-size: 12px;
}
.mono {
  font-variant-numeric: tabular-nums;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.card {
  border: 1px solid var(--es-border, #e3e6ec);
  border-radius: 10px;
  background: var(--es-card, #ffffff);
  padding: 8px 10px;
}
.ur-toolbar {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 7px 10px 8px;
  border-top: none;
  border-radius: 0 0 10px 10px;
}
.ur-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
  font-size: 12.5px;
}
.ur-play {
  border: none;
  border-radius: 7px;
  padding: 5px 12px;
  background: #2563eb;
  color: #fff;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  font-family: inherit;
}
.ur-play:hover {
  background: #1d4ed8;
}
.ur-clock {
  font-size: 14px;
  font-weight: 600;
  min-width: 104px;
}
.ur-rel {
  color: var(--es-muted, #6b7280);
  font-size: 12px;
}
.ur-ctl {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
  cursor: pointer;
  user-select: none;
}
.ur-ctl input {
  margin: 0;
}
.ur-sel {
  border: 1px solid var(--es-border, #e3e6ec);
  border-radius: 6px;
  background: var(--es-card, #ffffff);
  color: inherit;
  padding: 2px 4px;
  font-size: 12px;
}
.ur-btn {
  border: 1px solid var(--es-border, #e3e6ec);
  border-radius: 6px;
  background: var(--es-sub, #f6f7f9);
  color: inherit;
  padding: 3px 8px;
  font-size: 12px;
  cursor: pointer;
  font-family: inherit;
}
.ur-btn:hover {
  border-color: #2563eb;
  color: #2563eb;
}
.ur-sep {
  width: 1px;
  height: 16px;
  background: var(--es-border, #e3e6ec);
  margin: 0 2px;
}
.ur-spacer {
  flex: 1 1 auto;
}
.ur-zoom {
  color: var(--es-muted, #6b7280);
  font-size: 11.5px;
}

.ur-scrub {
  position: relative;
  padding: 6px 2px 2px;
  cursor: pointer;
  user-select: none;
  touch-action: none;
}
.ur-scrub-track {
  position: relative;
  height: 14px;
  border-radius: 7px;
  background: var(--es-sub, #eef1f5);
  border: 1px solid var(--es-border, #e3e6ec);
  overflow: visible;
}
.ur-scrub-fill {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  border-radius: 7px 0 0 7px;
  background: rgba(37, 99, 235, 0.22);
  pointer-events: none;
}
.ur-mark {
  position: absolute;
  top: 2px;
  width: 3px;
  height: 8px;
  margin-left: -1.5px;
  border-radius: 2px;
  pointer-events: none;
}
.ur-mark.lv-alarm {
  background: #f59e0b;
}
.ur-mark.lv-error {
  background: #dc2626;
}
.ur-mark.lv-alert {
  background: #e11d48;
}
.ur-scrub-cursor {
  position: absolute;
  top: -4px;
  bottom: -4px;
  width: 2px;
  margin-left: -1px;
  background: #2563eb;
  border-radius: 1px;
  pointer-events: none;
}
.ur-ticks {
  position: relative;
  height: 16px;
  margin-top: 2px;
  font-size: 10.5px;
  color: var(--es-muted, #6b7280);
}
.ur-ticks span {
  position: absolute;
  top: 0;
  transform: translateX(-50%);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.ur-ticks span:first-child {
  transform: none;
}
.ur-ticks span:last-child {
  transform: translateX(-100%);
}

.ur-lanes-card {
  margin-top: 8px;
  padding: 8px 10px;
}
.ur-lanes-card :deep(.tl-rows) {
  max-height: 250px;
}
.ur-cursor-time {
  font-size: 12px;
  font-weight: 600;
  color: #2563eb;
  white-space: nowrap;
}
[data-theme='dark'] .ur-cursor-time {
  color: #7dd3fc;
}
.ur-card-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 4px;
}
.ur-card-title {
  font-size: 13px;
  font-weight: 700;
}
.ur-empty-line {
  color: var(--es-muted, #6b7280);
  font-size: 12px;
  padding: 6px 0;
}
.ur-sel-detail {
  margin-top: 6px;
  border: 1px solid var(--es-border, #e3e6ec);
  border-left: 3px solid #94a3b8;
  border-radius: 7px;
  padding: 6px 8px;
  font-size: 12px;
  background: var(--es-sub, #f6f7f9);
}
.ur-sel-detail.lv-alarm {
  border-left-color: #f59e0b;
}
.ur-sel-detail.lv-error {
  border-left-color: #dc2626;
}
.ur-sel-detail.lv-alert {
  border-left-color: #e11d48;
}
.ur-sel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.ur-sel-mod {
  font-weight: 600;
  color: var(--es-muted, #6b7280);
  font-size: 11.5px;
}
.ur-sel-advice {
  margin-top: 4px;
  color: #92400e;
  line-height: 1.5;
  white-space: pre-line;
}
.ur-link {
  border: none;
  background: transparent;
  color: #2563eb;
  cursor: pointer;
  font-size: 12px;
  font-family: inherit;
}
.ur-active {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--es-border, #e3e6ec);
}
.ur-active-label {
  font-size: 11.5px;
  color: var(--es-muted, #6b7280);
  font-weight: 600;
}
.ur-active-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  min-width: 0;
}
.ur-active-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
  padding: 2px 6px;
  border-radius: 5px;
  border: 1px solid var(--es-border, #e3e6ec);
  background: var(--es-sub, #f6f7f9);
  font-size: 11.5px;
  line-height: 1.4;
}
.ur-active-chip.lv-alarm {
  border-color: rgba(245, 158, 11, 0.45);
  background: rgba(245, 158, 11, 0.09);
}
.ur-active-chip.lv-error {
  border-color: rgba(220, 38, 38, 0.45);
  background: rgba(220, 38, 38, 0.09);
}
.ur-active-chip.lv-alert {
  border-color: rgba(225, 29, 72, 0.45);
  background: rgba(225, 29, 72, 0.09);
}
.ur-mod {
  font-weight: 700;
  font-size: 10.5px;
  color: var(--es-muted, #6b7280);
}
.ur-active-tip {
  color: var(--es-muted, #6b7280);
  flex: 0 0 auto;
}
.ur-active-text {
  white-space: normal;
  overflow: visible;
  max-width: none;
  word-break: break-word;
}

.ur-stage {
  position: relative;
  height: clamp(340px, 52vh, 560px);
  padding: 0;
  overflow: hidden;
  background: #0a1220;
  border-color: rgba(148, 163, 184, 0.22);
  border-bottom: none;
  border-radius: 10px 10px 0 0;
  user-select: none;
}
.ur-stage canvas {
  position: absolute;
  inset: 0;
  display: block;
  width: 100%;
  height: 100%;
  cursor: grab;
}
.ur-hud {
  position: absolute;
  top: 10px;
  left: 10px;
  max-width: min(72%, 520px);
  padding: 8px 10px;
  border-radius: 9px;
  border: 1px solid rgba(148, 163, 184, 0.22);
  background: rgba(8, 15, 28, 0.76);
  backdrop-filter: blur(6px);
  color: #e2e8f0;
  font-size: 12px;
  line-height: 1.55;
  pointer-events: none;
}
.ur-hud-time {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  font-size: 14px;
  font-weight: 600;
  margin-bottom: 2px;
}
.ur-hud-rel {
  font-size: 11.5px;
  font-weight: 400;
  color: rgba(226, 232, 240, 0.62);
}
.ur-hud-row {
  display: flex;
  align-items: baseline;
  gap: 5px;
  word-break: break-all;
}
.ur-hud-row b {
  font-weight: 600;
  color: #f8fafc;
}
.ur-hud-indent {
  width: 7px;
  flex: 0 0 auto;
}
.ur-hud-src {
  margin-left: 4px;
  color: rgba(226, 232, 240, 0.55);
  font-size: 11px;
}
.ur-hud-dim {
  color: rgba(226, 232, 240, 0.68);
}
.ur-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex: 0 0 auto;
  margin-right: 2px;
}
.ur-dot.laser {
  background: #38bdf8;
}
.ur-dot.obs {
  background: #fb923c;
}
.ur-legend {
  position: absolute;
  top: 10px;
  right: 10px;
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  padding: 5px 9px;
  border-radius: 8px;
  border: 1px solid rgba(148, 163, 184, 0.2);
  background: rgba(8, 15, 28, 0.7);
  color: rgba(226, 232, 240, 0.88);
  font-size: 11.5px;
  pointer-events: none;
}
.ur-legend span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.lg {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 2px;
}
.lg-laser {
  background: #38bdf8;
}
.lg-obs {
  background: #fb923c;
  transform: rotate(45deg);
  width: 7px;
  height: 7px;
}
.lg-trail {
  background: #a78bfa;
  height: 2px;
  width: 13px;
  border-radius: 1px;
}
.lg-robot {
  background: #22c55e;
  border-radius: 50%;
}
.ur-hint {
  position: absolute;
  left: 10px;
  bottom: 9px;
  color: rgba(226, 232, 240, 0.56);
  font-size: 11px;
  pointer-events: none;
}
.ur-loading-chip {
  position: absolute;
  left: 50%;
  bottom: 36px;
  transform: translateX(-50%);
  padding: 4px 10px;
  border-radius: 999px;
  background: rgba(37, 99, 235, 0.85);
  color: #fff;
  font-size: 12px;
  pointer-events: none;
}
.ur-nolaser {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  padding: 6px 12px;
  border-radius: 8px;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(148, 163, 184, 0.22);
  color: rgba(226, 232, 240, 0.86);
  font-size: 12px;
  pointer-events: none;
}
.ur-empty-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 16px;
  text-align: center;
  background: rgba(10, 18, 32, 0.86);
  color: #e2e8f0;
}
.ur-empty-title {
  font-size: 15px;
  font-weight: 600;
}
.ur-empty-sub {
  font-size: 12px;
  color: rgba(226, 232, 240, 0.68);
  max-width: 420px;
  line-height: 1.55;
}
.ur-picker {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ur-picker-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
[data-theme='dark'] .ur-panel .ur-link {
  color: #60a5fa;
}
[data-theme='dark'] .ur-panel .ur-sel-advice {
  color: #fcd34d;
}

@media (max-width: 760px) {
  .ur-stage {
    height: 360px;
  }
  .ur-legend {
    top: auto;
    bottom: 30px;
    right: 10px;
  }
  .ur-clock {
    min-width: 0;
  }
}
</style>