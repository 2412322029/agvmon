<template>
  <div
    class="hk-laser"
    @dragover.prevent="onDragOver"
    @dragleave="onDragLeave"
    @drop.prevent="onDrop"
  >
    <div class="log-toolbar">
      <button
        class="file-trigger"
        :title="selectedNames || '选择或管理激光日志'"
        @click="emit('open-files')"
      >
        <span class="file-trigger-name">{{ selectedNames || '选择激光日志（可多选）' }}</span>
        <span v-if="selectedIds.length" class="file-trigger-count">
          {{ selectedIds.length }} 个
        </span>
        <span class="file-trigger-caret">▾</span>
      </button>
      <n-button size="small" type="primary" :loading="uploading" @click="pickFiles">
        上传日志
      </n-button>
      <span class="toolbar-hint">支持 .hiklog / SLM_*，多选后按时间轴同时回放</span>
      <input
        ref="fileInput"
        type="file"
        multiple
        style="display: none"
        @change="onFileInputChange"
      />
    </div>

    <div ref="stage" class="stage" :class="{ dragging }">
      <canvas
        ref="cv"
        @wheel.prevent="onWheel"
        @mousedown="onDown"
        @mousemove="onMove"
        @mouseup="onUp"
        @mouseleave="onLeave"
      />

      <div class="hud">
        <div class="hud-time">{{ clockText }}</div>
        <div v-if="!loadedFiles.length && !loading" class="hud-hint">
          {{ selectedIds.length ? '已选择日志，等待点击加载' : '请选择至少一个激光日志文件' }}
        </div>
        <div
          v-for="row in hudRows"
          :key="row.id"
          class="hud-row"
          :class="{
            clickable: row.clickable,
            selected: soloId === row.id,
            dim: soloId && soloId !== row.id,
          }"
          :title="
            row.clickable
              ? soloId === row.id
                ? '点击恢复同时显示全部文件'
                : '点击单独显示该文件'
              : ''
          "
          @click="row.clickable && pickSoloById(row.id)"
        >
          <span class="dot" :style="{ background: row.color }" />
          <span class="hud-name" :title="row.name">{{ row.name }}</span>
          <template v-if="row.active">
            帧 <b>{{ row.frame }}</b>/{{ Math.max(0, row.frames - 1) }}
            <template v-if="row.pose">
              · x=<b>{{ row.pose.x }}</b> m y=<b>{{ row.pose.y }}</b> m θ=<b>{{ row.pose.th }}</b>°
            </template>
            · 有效 <b>{{ row.valid }}</b>/{{ row.beams }}
            <span v-if="row.poseValid === false" class="tag">无位姿·居中</span>
          </template>
          <template v-else>{{ row.status }}</template>
        </div>
      </div>

      <div class="hint">
        空格 播放/暂停 · ←/→ 100ms（Shift 1s）<br />
        滚轮 缩放 · 拖拽 平移 · F 跟随锁定
      </div>

      <div v-if="!loadedFiles.length || loading || loadError" class="overlay">
        <template v-if="loadError">
          <div class="overlay-error">{{ loadError }}</div>
          <button class="overlay-btn" @click="loadSelected(selectedIds)">重试</button>
        </template>
        <template v-else-if="loading">
          <n-spin size="large" />
          <div class="overlay-text">{{ loadText }}</div>
        </template>
        <template v-else-if="selectedIds.length">
          <div class="overlay-text">
            已选择 {{ selectedIds.length }} 个日志文件，点击加载后开始回放
          </div>
          <div class="overlay-actions">
            <button class="overlay-btn primary" @click="loadSelected(selectedIds)">
              加载回放
            </button>
            <button class="overlay-btn" @click="emit('open-files')">选择/管理日志</button>
          </div>
        </template>
        <template v-else>
          <div class="overlay-text">请选择激光日志文件后点击加载</div>
          <button class="overlay-btn" @click="emit('open-files')">选择/管理日志</button>
        </template>
      </div>

      <div class="bar">
        <button class="btn primary" @click="togglePlay">
          {{ playing ? '⏸ 暂停' : '▶ 播放' }}
        </button>
        <div class="timeline">
          <div
            class="tl-bar"
            :class="{ disabled: !timeline.duration }"
            title="色块为每个文件的时间范围，点击可切换单文件回放；点击空白处定位时间"
            @click="onTimelineClick"
          >
            <div
              v-for="f in loadedFiles"
              :key="f.id"
              class="tl-seg"
              :class="{
                selected: soloId === f.id,
                dim: soloId && soloId !== f.id,
                current: isFileCurrent(f),
              }"
              :style="segmentStyle(f)"
              :title="`${f.name}（点击${soloId === f.id ? '恢复多文件' : '单独回放'}）`"
              @click.stop="pickSolo(f)"
            />
            <div
              v-if="timeline.duration"
              class="tl-cursor"
              :style="{ left: progressPct + '%' }"
            />
          </div>
          <input
            class="seek"
            type="range"
            :min="0"
            :max="timeline.duration || 0"
            :value="curOffset"
            step="10"
            :disabled="!timeline.duration"
            @input="onSeek"
          />
        </div>
        <span class="counter">{{ relativeText }}</span>
        <label class="ctl">
          速度
          <select v-model.number="speed" class="sel">
            <option :value="0.25">0.25×</option>
            <option :value="0.5">0.5×</option>
            <option :value="1">1×</option>
            <option :value="2">2×</option>
            <option :value="5">5×</option>
            <option :value="10">10×</option>
            <option :value="20">20×</option>
            <option :value="50">50×</option>
          </select>
        </label>
        <label class="ctl" title="锁定跟随时视角始终跟着当前机器人，鼠标拖拽/缩放不会解除">
          <input v-model="follow" type="checkbox" :disabled="!activeHasPose" /> 跟随锁定
        </label>
        <label v-if="info" class="ctl">
          <input v-model="showMap" type="checkbox" @change="showMapTouched = true" /> 底图
        </label>
        <label class="ctl"><input v-model="showTrail" type="checkbox" /> 轨迹</label>
        <label class="ctl"><input v-model="showFullPath" type="checkbox" /> 全程轨迹</label>
        <label class="ctl"><input v-model="showRays" type="checkbox" /> 射线</label>
        <label
          class="ctl"
          title="按占用栅格统计每格被激光命中/穿过的次数，保留长期稳定命中和连续墙面格点，过滤孤立杂点"
        >
          <input v-model="showCloud" type="checkbox" /> 保留点云
        </label>
        <button class="btn" title="调节点云参数并查看实现说明" @click="openCloudSettings">
          点云设置
        </button>
        <button class="btn" @click="zoomBy(1 / 1.3)">－</button>
        <button class="btn" @click="zoomBy(1.3)">＋</button>
        <button class="btn" @click="fitData()">适配</button>
        <button v-if="info" class="btn" @click="fitMap">全图</button>
        <span class="zoom">{{ zoomText }}</span>
      </div>

      <div v-if="draggingOver" class="drop-mask">
        <div class="drop-mask-inner">松开上传激光日志</div>
      </div>
    </div>

    <n-modal
      v-model:show="settingsOpen"
      preset="card"
      title="点云设置与实现说明"
      :bordered="false"
      style="width: 640px; max-width: 94vw"
    >
      <div class="cloud-settings">
        <div class="cs-grid">
          <label class="cs-field">
            <span>占用格大小</span>
            <select v-model.number="draftSettings.cellSize" class="sel">
              <option v-for="v in [20, 40, 60, 80]" :key="v" :value="v">{{ v }} mm</option>
            </select>
          </label>
          <label class="cs-field">
            <span>固定像素大小</span>
            <select v-model.number="draftSettings.pixelSize" class="sel">
              <option v-for="v in [10, 20, 40]" :key="v" :value="v">{{ v }} mm/像素</option>
            </select>
          </label>
          <label class="cs-field">
            <span>重建射线预算</span>
            <input
              v-model.number="draftSettings.rebuildRays"
              type="range"
              min="30000"
              max="500000"
              step="10000"
            />
            <b>{{ draftSettings.rebuildRays }}</b>
          </label>
          <label class="cs-field">
            <span>最小命中次数</span>
            <input
              v-model.number="draftSettings.minHits"
              type="range"
              min="1"
              max="10"
              step="1"
            />
            <b>{{ draftSettings.minHits }}</b>
          </label>
          <label class="cs-field">
            <span>穿过惩罚系数</span>
            <input
              v-model.number="draftSettings.missPenalty"
              type="range"
              min="0"
              max="1"
              step="0.05"
            />
            <b>{{ draftSettings.missPenalty.toFixed(2) }}</b>
          </label>
          <label class="cs-field">
            <span>占用最低评分</span>
            <input
              v-model.number="draftSettings.scoreMin"
              type="range"
              min="0"
              max="5"
              step="0.1"
            />
            <b>{{ draftSettings.scoreMin.toFixed(1) }}</b>
          </label>
          <label class="cs-field">
            <span>点云亮度</span>
            <input
              v-model.number="draftSettings.opacity"
              type="range"
              min="0.3"
              max="1.5"
              step="0.05"
            />
            <b>{{ draftSettings.opacity.toFixed(2) }}</b>
          </label>
          <label class="cs-check">
            <input v-model="draftSettings.keepSingleHit" type="checkbox" />
            单次命中邻域补全
          </label>
        </div>
        <div class="cs-actions">
          <n-button size="small" type="primary" @click="applyCloudSettings">应用</n-button>
          <n-button size="small" secondary @click="resetCloudSettings">恢复默认</n-button>
          <span class="cs-note">修改占用格/像素大小/重建预算会重建当前时间点云</span>
        </div>
        <div class="cs-help">
          <div class="cs-help-title">实现方法</div>
          <ol>
            <li>
              <b>占用栅格统计：</b>从每帧激光位姿出发，对有效光束做 DDA 栅格射线追踪，终点格命中 +1，
              经过的格记一次穿过（free）+1；相邻扫描束距离差过大的孤立点会先被剔除。
            </li>
            <li>
              <b>时间稳定性过滤：</b>评分 = 命中次数 − 穿过次数 × 穿过惩罚系数；命中次数达到最小命中门槛
              且评分 ≥ 占用最低评分的格子才作为轮廓显示。开启“单次命中邻域补全”时，周围至少有两个已占用邻格的
              单次命中格也会保留，用于补齐稀疏墙面，同时过滤孤立杂点。
            </li>
            <li>
              <b>固定世界像素显示：</b>每个文件缓存一张离屏占用位图，按固定 mm/像素（默认 20mm，与地图栅格一致）
              绘制；每个占用格对应固定大小的像素块，不随屏幕像素或设备 DPR 改变。只有状态变化的格点会增量重绘，
              平移/缩放直接复用位图；缩到亚像素时开启平滑避免断线。像素大小取与占用格对齐的公约数。
            </li>
            <li>
              <b>性能优化：</b>DDA 增量维护格点 key；高线束扫描仪（&gt;2000 束）按 3 束抽样追踪；高速播放或
              大跨度跳转按帧步长抽样；跳转到某个时间点时按“重建射线预算”抽取帧，重建该时间之前的历史统计。
            </li>
          </ol>
        </div>
      </div>
    </n-modal>
  </div>
</template>

<script setup>
import axios from 'axios'
import { NButton, NModal, NSpin, useMessage } from 'naive-ui'
import {
  computed,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  shallowReactive,
  watch,
} from 'vue'
import {
  laserFiles as files,
  loadLaserFiles,
  uploadLaserFile,
} from '@/composables/hkFiles'
import {
  DEG,
  MapViewport,
  imageUrl,
  loadImageElement,
  resizeCanvasTo,
} from '@/composables/hkMapCanvas'

const props = defineProps({
  hkId: { type: String, default: null },
  info: { type: Object, default: null },
  selectedIds: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:selectedIds', 'open-files'])

const IMAGE_SCALE = 8
const INVALID_DIST = 50000
const COLORS = [
  '#4cc9f0',
  '#ffb547',
  '#7ee787',
  '#ff6bd6',
  '#ffd166',
  '#b392f0',
  '#ff7b72',
  '#56d4dd',
]

const message = useMessage()

const selectedIds = computed(() =>
  Array.isArray(props.selectedIds) ? props.selectedIds : [],
)
const uploading = ref(false)
const draggingOver = ref(false)
const fileInput = ref(null)

const loadedFiles = ref([])
const loading = ref(false)
const loadError = ref('')
const loadText = ref('')
const playing = ref(false)
const speed = ref(1)
const follow = ref(true)
const showMap = ref(false)
const showMapTouched = ref(false)
const showTrail = ref(true)
const showFullPath = ref(true)
const showRays = ref(false)
const showCloud = ref(false)
const curMs = ref(0)
const soloId = ref('')

const DEFAULT_CLOUD_SETTINGS = Object.freeze({
  cellSize: 40,
  pixelSize: 20,
  rebuildRays: 150000,
  minHits: 2,
  missPenalty: 0.3,
  scoreMin: 0.8,
  keepSingleHit: true,
  opacity: 1,
})

function loadCloudSettings() {
  try {
    const raw = JSON.parse(localStorage.getItem('hk_cloud_cfg') || '{}')
    if (raw && typeof raw === 'object') {
      const merged = { ...DEFAULT_CLOUD_SETTINGS }
      for (const k of Object.keys(DEFAULT_CLOUD_SETTINGS)) {
        if (typeof raw[k] === typeof DEFAULT_CLOUD_SETTINGS[k] && Number.isFinite(Number(raw[k]))) {
          merged[k] = typeof raw[k] === 'boolean' ? !!raw[k] : Number(raw[k])
        }
      }
      return merged
    }
  } catch {
    /* ignore */
  }
  return { ...DEFAULT_CLOUD_SETTINGS }
}

const cloudSettings = reactive(loadCloudSettings())
const draftSettings = reactive({ ...cloudSettings })
const settingsOpen = ref(false)

function openCloudSettings() {
  Object.assign(draftSettings, cloudSettings)
  settingsOpen.value = true
}

function resetCloudSettings() {
  Object.assign(draftSettings, DEFAULT_CLOUD_SETTINGS)
}

function applyCloudSettings() {
  const next = { ...draftSettings }
  next.cellSize = Math.max(20, Math.min(120, Math.round(next.cellSize)))
  next.pixelSize = Math.max(5, Math.min(80, Math.round(next.pixelSize)))
  next.rebuildRays = Math.max(5000, Math.min(1000000, Math.round(next.rebuildRays)))
  next.minHits = Math.max(1, Math.min(20, Math.round(next.minHits)))
  next.missPenalty = Math.max(0, Math.min(2, Number(next.missPenalty) || 0))
  next.scoreMin = Math.max(0, Math.min(20, Number(next.scoreMin) || 0))
  next.keepSingleHit = !!next.keepSingleHit
  next.opacity = Math.max(0.1, Math.min(2, Number(next.opacity) || 1))
  const cellChanged = next.cellSize !== cloudSettings.cellSize
  const pixelChanged = next.pixelSize !== cloudSettings.pixelSize
  const rebuildChanged = next.rebuildRays !== cloudSettings.rebuildRays
  Object.assign(cloudSettings, next)
  try {
    localStorage.setItem('hk_cloud_cfg', JSON.stringify(cloudSettings))
  } catch {
    /* ignore */
  }
  if (cellChanged || rebuildChanged) {
    cloudStates.clear()
  } else if (pixelChanged) {
    for (const st of cloudStates.values()) {
      st.bmpPixMm = 0
      st.bmpDirtyAll = true
    }
  } else {
    for (const st of cloudStates.values()) st.bmpDirtyAll = true
  }
  settingsOpen.value = false
  lastSig = null
  dirty = true
}
const hudRows = ref([])
const zoomText = ref('')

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
let lastSig = null
let loadToken = 0
const cache = new Map()

const images = shallowReactive({})

const timeline = computed(() => {
  const fs = loadedFiles.value
  if (!fs.length) return { start: 0, end: 0, duration: 0, hasPose: false }
  let start = Infinity
  let end = -Infinity
  let hasPose = false
  for (const f of fs) {
    if (f.startMs < start) start = f.startMs
    if (f.endMs > end) end = f.endMs
    if (f.meta.pose_valid) hasPose = true
  }
  return {
    start,
    end,
    duration: Math.max(0, end - start),
    hasPose,
  }
})

const curOffset = computed(() => {
  const tl = timeline.value
  if (!tl.duration) return 0
  return Math.max(0, Math.min(tl.duration, curMs.value - tl.start))
})

const soloFile = computed(
  () => loadedFiles.value.find((f) => f.id === soloId.value) || null,
)

const activeFiles = computed(() => {
  const one = soloFile.value
  return one ? [one] : loadedFiles.value
})

const activeHasPose = computed(() => activeFiles.value.some((f) => f.meta.pose_valid))

const playStart = computed(() =>
  soloFile.value ? soloFile.value.startMs : timeline.value.start,
)
const playEnd = computed(() => (soloFile.value ? soloFile.value.endMs : timeline.value.end))

const progressPct = computed(() => {
  const tl = timeline.value
  if (!tl.duration) return 0
  return (curOffset.value / tl.duration) * 100
})

function segmentStyle(f) {
  const tl = timeline.value
  if (!tl.duration) return { left: '0%', width: '100%', background: f.color }
  const start = Math.max(0, Math.min(tl.duration, f.startMs - tl.start))
  const end = Math.max(0, Math.min(tl.duration, f.endMs - tl.start))
  const left = (start / tl.duration) * 100
  const width = Math.max(0.6, ((end - start) / tl.duration) * 100)
  return { left: `${left}%`, width: `${width}%`, background: f.color }
}

function isFileCurrent(f) {
  const t = curMs.value
  return t >= f.startMs && t <= f.endMs
}

function pickSoloById(id) {
  soloId.value = soloId.value === id ? '' : id
}

function pickSolo(f) {
  pickSoloById(f.id)
}

function onTimelineClick(e) {
  if (!e.currentTarget || !timeline.value.duration) return
  const rect = e.currentTarget.getBoundingClientRect()
  if (!rect.width) return
  const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
  const tl = timeline.value
  curMs.value = tl.start + ratio * tl.duration
  playing.value = false
  lastSig = null
  dirty = true
}

const clockText = computed(() => {
  if (!loadedFiles.value.length) return '--'
  return formatClock(curMs.value)
})

const relativeText = computed(() => {
  const tl = timeline.value
  return `${fmtElapsed(curOffset.value)} / ${fmtElapsed(tl.duration)}`
})

function fmtElapsed(ms) {
  const total = Math.max(0, ms) / 1000
  const m = Math.floor(total / 60)
  const s = total - m * 60
  return `${String(m).padStart(2, '0')}:${s.toFixed(1).padStart(4, '0')}`
}

function formatClock(ms) {
  if (!Number.isFinite(ms)) return '--'
  const d = new Date(ms)
  const p = (x, n = 2) => String(x).padStart(n, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(
    d.getMinutes(),
  )}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`
}

function withAlpha(hex, a) {
  const n = parseInt(hex.slice(1), 16)
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`
}

function fileLabel(id) {
  return files.value.find((f) => f.id === id)?.name || id
}

const selectedNames = computed(() => {
  const ids = selectedIds.value
  if (!ids.length) return ''
  return ids.map((id) => fileLabel(id)).join('、')
})

function pruneCache() {
  if (cache.size <= 10) return
  const keep = new Set(selectedIds.value)
  for (const key of cache.keys()) {
    if (cache.size <= 10) break
    if (!keep.has(key)) cache.delete(key)
  }
}

// ---- 文件列表 / 上传 ----
let panelReady = false
let currentSelectionKey = ''

function clearLoaded() {
  loadToken++
  loadedFiles.value = []
  soloId.value = ''
  cloudStates.clear()
  hudRows.value = []
  loading.value = false
  loadError.value = ''
  playing.value = false
  lastSig = null
  currentSelectionKey = ''
  dirty = true
}

async function reloadFiles() {
  try {
    const list = await loadLaserFiles()
    const exist = new Set(list.map((f) => f.id))
    const filtered = props.selectedIds.filter((id) => exist.has(id))
    if (filtered.length !== props.selectedIds.length) {
      emit('update:selectedIds', filtered)
    }
    return filtered
  } catch (e) {
    message.error(`获取激光日志列表失败：${e.response?.data?.detail || e.message}`)
    return props.selectedIds
  }
}

function pickFiles() {
  fileInput.value?.click()
}

function onFileInputChange(e) {
  const list = Array.from(e.target.files || [])
  e.target.value = ''
  if (list.length) uploadFiles(list)
}

async function uploadFiles(fileList) {
  const list = Array.from(fileList || [])
  if (!list.length) return
  uploading.value = true
  const uploadedIds = []
  let dupCount = 0
  try {
    for (const file of list) {
      try {
        const data = await uploadLaserFile(file)
        uploadedIds.push(data.id)
        if (data.duplicated) dupCount++
      } catch (e) {
        message.error(`上传失败 ${file.name}：${e.response?.data?.detail || e.message}`)
      }
    }
    if (uploadedIds.length) {
      const added = uploadedIds.length - dupCount
      if (!added) message.info('相同文件已存在，无需重复上传')
      else if (dupCount) {
        message.success(`已上传 ${added} 个激光日志，${dupCount} 个文件已存在`)
      } else {
        message.success(`已上传 ${added} 个激光日志`)
      }
      await loadLaserFiles()
      const merged = Array.from(new Set([...props.selectedIds, ...uploadedIds]))
      emit('update:selectedIds', merged)
    }
  } finally {
    uploading.value = false
  }
}

// ---- 加载回放数据 ----
async function loadSelected(ids) {
  const list = Array.from(ids || [])
  if (!list.length) return
  currentSelectionKey = list.join(',')
  const token = ++loadToken
  loading.value = true
  loadError.value = ''
  playing.value = false
  hudRows.value = []
  loadText.value = '读取日志信息…'
  try {
    const entries = []
    for (let k = 0; k < list.length; k++) {
      const id = list[k]
      let entry = cache.get(id)
      if (!entry) {
        loadText.value = `加载激光日志 ${k + 1}/${list.length}：${fileLabel(id)}`
        const metaRes = await axios.get(`/hk/laser/${encodeURIComponent(id)}/meta`)
        if (token !== loadToken) return
        const meta = metaRes.data
        const dataRes = await axios.get(
          `/hk/laser/${encodeURIComponent(id)}/replay/data`,
          { responseType: 'arraybuffer', timeout: 0 },
        )
        if (token !== loadToken) return
        const ab =
          dataRes.data instanceof ArrayBuffer ? dataRes.data : dataRes.data.buffer
        const n = meta.frames
        const nb = meta.beams
        const cosRel = new Float64Array(nb)
        const sinRel = new Float64Array(nb)
        for (let j = 0; j < nb; j++) {
          const a = (meta.start_deg + j * meta.step_deg) * DEG
          cosRel[j] = Math.cos(a)
          sinRel[j] = Math.sin(a)
        }
        entry = {
          id,
          meta,
          name: meta.name || fileLabel(id),
          times: new Float32Array(ab, 0, n),
          poses: new Float32Array(ab, n * 4, n * 3),
          beams: new Uint16Array(ab, n * 4 + n * 12, n * nb),
          cosRel,
          sinRel,
          startMs: meta.start_ms,
          endMs: meta.start_ms + meta.duration_ms,
          color: COLORS[entries.length % COLORS.length],
        }
        cache.set(id, entry)
        pruneCache()
      }
      entry.color = COLORS[entries.length % COLORS.length]
      entries.push(entry)
    }
    if (token !== loadToken) return
    loadedFiles.value = entries
    soloId.value = ''
    cloudStates.clear()
    const tl = timeline.value
    curMs.value = tl.start
    follow.value = tl.hasPose
    if (!showMapTouched.value) showMap.value = !!props.hkId && tl.hasPose
    lastSig = null
    loading.value = false
    ensureBaseImage()

    const firstPose = entries.find((f) => f.meta.pose_valid)
    if (firstPose) {
      const p = getPose(firstPose, 0)
      if (p && W > 0) {
        vp.centerOn(p[0], p[1])
        vp.pxPerMm = W / 30000
      }
    } else if (tl.duration >= 0) {
      fitData(true)
    }
    dirty = true
    render()
  } catch (e) {
    if (token !== loadToken) return
    loadError.value = `加载激光日志失败：${e.response?.data?.detail || e.message}`
    loading.value = false
    dirty = true
  }
}

function ensureBaseImage() {
  const id = props.hkId
  if (!id) return
  const key = `base@${id}`
  if (images[key]) return
  loadImageElement(imageUrl(id, 'base', IMAGE_SCALE))
    .then((img) => {
      if (props.hkId !== id) return
      images[key] = img
      dirty = true
    })
    .catch(() => {
      // 底图失败不阻塞激光回放
    })
}

// ---- 帧索引 ----
function frameAt(f, t) {
  const rel = t - f.startMs
  if (rel < 0 || rel > f.meta.duration_ms) return -1
  const times = f.times
  const n = times.length
  if (!n) return -1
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
  if (!f.meta.pose_valid || idx < 0 || idx >= f.meta.frames) return null
  const p = f.poses
  const x = p[idx * 3]
  const y = p[idx * 3 + 1]
  const th = p[idx * 3 + 2]
  if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(th)) return null
  return [x, y, th]
}

function activeSignature() {
  const t = curMs.value
  let sig = ''
  for (const f of activeFiles.value) sig += `${frameAt(f, t)},`
  return sig
}

// ---- 渲染 ----
function resize() {
  if (!cv.value || !stage.value) return
  const r = resizeCanvasTo(cv.value, stage.value)
  W = r.W
  H = r.H
  dpr = r.dpr
  vp.setSize(W, H)
  dirty = true
}

function drawPosePath(ctx, f, endIdx, stroke, width) {
  if (endIdx < 1) return
  const n = Math.min(endIdx, f.meta.frames - 1)
  const path = new Path2D()
  let started = false
  const poses = f.poses
  for (let i = 0; i <= n; i++) {
    const x = poses[i * 3]
    const y = poses[i * 3 + 1]
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue
    const [sx, sy] = vp.worldToScreen(x, y)
    if (!started) {
      path.moveTo(sx, sy)
      started = true
    } else {
      path.lineTo(sx, sy)
    }
  }
  ctx.strokeStyle = stroke
  ctx.lineWidth = width
  ctx.stroke(path)
}

function drawFileFrame(ctx, f, idx) {
  const meta = f.meta
  const nb = meta.beams
  const base = idx * nb
  let rx = 0
  let ry = 0
  let rth = 0
  let lx = 0
  let ly = 0
  let lth = 0
  let hasPose = false
  if (meta.pose_valid) {
    const p = getPose(f, idx)
    if (p) {
      hasPose = true
      rx = p[0]
      ry = p[1]
      rth = p[2]
      const ext = meta.extrinsics
      if (ext) {
        const c = Math.cos(rth)
        const s = Math.sin(rth)
        lx = rx + c * ext.x_mm - s * ext.y_mm
        ly = ry + s * ext.x_mm + c * ext.y_mm
        lth = rth + ext.theta_rad
      } else {
        lx = rx
        ly = ry
        lth = rth
      }
    }
  }
  const ct = Math.cos(lth)
  const st = Math.sin(lth)
  const [orx, ory] = vp.worldToScreen(lx, ly)
  const radius = nb > 2000 ? 1.15 : 1.5
  const dotPath = new Path2D()
  const rayPath = showRays.value ? new Path2D() : null
  const seenPixels = new Set()
  let valid = 0
  const beams = f.beams
  const cosRel = f.cosRel
  const sinRel = f.sinRel
  const hw = W / 2
  const hh = H / 2
  const ppm = vp.pxPerMm
  const vcx = vp.cx
  const vcy = vp.cy
  for (let j = 0; j < nb; j++) {
    const d = beams[base + j]
    if (!d || d >= INVALID_DIST) continue
    // 去除孤立杂点：相邻扫描束都没有相近距离时视为噪点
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
    if (!supported) continue
    valid++
    const c = cosRel[j]
    const s = sinRel[j]
    const wx = lx + d * (ct * c - st * s)
    const wy = ly + d * (st * c + ct * s)
    const sx = hw + (wx - vcx) * ppm
    if (sx < -4 || sx > W + 4) continue
    const sy = hh - (wy - vcy) * ppm
    if (sy < -4 || sy > H + 4) continue
    // 屏幕空间合并：2px 网格内只绘制一个点
    const pixKey = ((Math.floor(sx / 2) + 4096) << 14) | (Math.floor(sy / 2) + 4096)
    if (seenPixels.has(pixKey)) continue
    seenPixels.add(pixKey)
    dotPath.rect(sx - radius, sy - radius, radius * 2, radius * 2)
    if (rayPath) {
      rayPath.moveTo(orx, ory)
      rayPath.lineTo(sx, sy)
    }
  }
  if (rayPath) {
    ctx.strokeStyle = withAlpha(f.color, 0.16)
    ctx.lineWidth = 1
    ctx.stroke(rayPath)
  }
  ctx.fillStyle = f.color
  ctx.fill(dotPath)

  const [brx, bry] = vp.worldToScreen(hasPose ? rx : 0, hasPose ? ry : 0)
  ctx.beginPath()
  ctx.arc(brx, bry, 6, 0, Math.PI * 2)
  ctx.fillStyle = f.color
  ctx.fill()
  ctx.lineWidth = 1.5
  ctx.strokeStyle = '#ffffff'
  ctx.stroke()
  const hth = hasPose ? rth : 0
  ctx.beginPath()
  ctx.moveTo(brx, bry)
  ctx.lineTo(brx + Math.cos(hth) * 16, bry - Math.sin(hth) * 16)
  ctx.strokeStyle = '#ffffff'
  ctx.lineWidth = 2
  ctx.stroke()
  return { valid }
}

// ---- 累积点云（占用栅格：按时间统计命中/穿过次数，只保留长期轮廓） ----
const CLOUD_BUDGET = 150000
const CLOUD_KEY_OFFSET = 131072
const CLOUD_KEY_STRIDE = 524288
const CLOUD_MAX_BITMAP_PIXELS = 8000000
const CLOUD_ALPHAS = [0.28, 0.55, 0.85]
const cloudStates = new Map()

function gcdInt(a, b) {
  while (b) {
    const t = a % b
    a = b
    b = t
  }
  return a || 1
}

function cloudCellKey(gx, gy) {
  return (gx + CLOUD_KEY_OFFSET) * CLOUD_KEY_STRIDE + (gy + CLOUD_KEY_OFFSET)
}

function ensureCloudState(f) {
  let st = cloudStates.get(f.id)
  if (!st) {
    const perFile = Math.floor(CLOUD_BUDGET / Math.max(1, loadedFiles.value.length))
    const cap = Math.max(18000, Math.min(CLOUD_BUDGET, perFile))
    st = {
      gxs: new Int32Array(cap),
      gys: new Int32Array(cap),
      sumX: new Float64Array(cap),
      sumY: new Float64Array(cap),
      hits: new Uint32Array(cap),
      misses: new Uint32Array(cap),
      neighbor: new Uint8Array(cap),
      index: new Map(),
      count: 0,
      cap,
      cellSize: cloudSettings.cellSize,
      endIdx: -1,
      painted: new Int8Array(cap).fill(-1),
      dirtyFlag: new Uint8Array(cap),
      dirty: [],
      bmpCanvas: null,
      bmpCtx: null,
      bmpW: 0,
      bmpH: 0,
      bmpPixMm: 0,
      bmpX0: 0,
      bmpY1: 0,
      bmpDirtyAll: true,
      color: '#ffffff',
    }
    cloudStates.set(f.id, st)
  }
  return st
}

function lidarPoseAt(f, idx) {
  const meta = f.meta
  if (meta.pose_valid) {
    const p = getPose(f, idx)
    if (p) {
      const rx = p[0]
      const ry = p[1]
      const rth = p[2]
      const ext = meta.extrinsics
      if (ext) {
        const c = Math.cos(rth)
        const s = Math.sin(rth)
        return [
          rx + c * ext.x_mm - s * ext.y_mm,
          ry + s * ext.x_mm + c * ext.y_mm,
          rth + ext.theta_rad,
        ]
      }
      return [rx, ry, rth]
    }
  }
  return [0, 0, 0]
}

function markCloudDirty(st, i) {
  if (!st.dirtyFlag[i]) {
    st.dirtyFlag[i] = 1
    st.dirty.push(i)
  }
}

function cloudBucket(st, i) {
  const cfg = cloudSettings
  const h = st.hits[i]
  const miss = st.misses[i]
  if (h < 1) return -1
  if (h < cfg.minHits) {
    // 单次命中补全：仅在两侧都有邻近轮廓点且没有被射线穿过时保留
    if (cfg.keepSingleHit && h === 1 && st.neighbor[i] >= 2 && miss === 0) return 0
    return -1
  }
  // 近似 log-odds 打分：允许格子被少量射线穿过，避免真实墙面被误删
  const score = h - miss * cfg.missPenalty
  if (score < cfg.scoreMin) return -1
  const ratio = h / (h + miss)
  if (h >= Math.max(4, cfg.minHits * 2) && (score >= 4 || ratio >= 0.85)) return 2
  if (h >= 2 && (score >= 1.8 || ratio >= 0.65)) return 1
  return 0
}

function addCloudHit(st, wx, wy) {
  if (st.count >= st.cap) compactCloudGrid(st)
  const gx = Math.floor(wx / st.cellSize)
  const gy = Math.floor(wy / st.cellSize)
  const key = cloudCellKey(gx, gy)
  const existing = st.index.get(key)
  if (existing !== undefined) {
    st.sumX[existing] += wx
    st.sumY[existing] += wy
    st.hits[existing]++
    markCloudDirty(st, existing)
    return
  }
  if (st.count >= st.cap) return
  const i = st.count
  st.gxs[i] = gx
  st.gys[i] = gy
  st.sumX[i] = wx
  st.sumY[i] = wy
  st.hits[i] = 1
  st.misses[i] = 0
  st.painted[i] = -1
  st.index.set(key, i)
  let n = 0
  for (let dx = -1; dx <= 1; dx++) {
    for (let dy = -1; dy <= 1; dy++) {
      if (dx === 0 && dy === 0) continue
      const nidx = st.index.get(key + dx * CLOUD_KEY_STRIDE + dy)
      if (nidx !== undefined && nidx !== i) {
        if (st.neighbor[nidx] < 255) st.neighbor[nidx]++
        if (st.hits[nidx] === 1) markCloudDirty(st, nidx)
        n++
      }
    }
  }
  st.neighbor[i] = n > 255 ? 255 : n
  st.count++
  markCloudDirty(st, i)
}

// 与建图一致的射线穿过统计：光束走过的格子记一次 free，终点格记一次 hit
function traceCloudRay(st, x0, y0, x1, y1) {
  const cs = st.cellSize
  let gx = Math.floor(x0 / cs)
  let gy = Math.floor(y0 / cs)
  const tgx = Math.floor(x1 / cs)
  const tgy = Math.floor(y1 / cs)
  if (gx === tgx && gy === tgy) {
    addCloudHit(st, x1, y1)
    return
  }
  const dx = x1 - x0
  const dy = y1 - y0
  const stepX = dx > 0 ? 1 : dx < 0 ? -1 : 0
  const stepY = dy > 0 ? 1 : dy < 0 ? -1 : 0
  let tMaxX = Infinity
  let tMaxY = Infinity
  let tDeltaX = Infinity
  let tDeltaY = Infinity
  if (stepX > 0) {
    tMaxX = ((gx + 1) * cs - x0) / dx
    tDeltaX = cs / dx
  } else if (stepX < 0) {
    tMaxX = (gx * cs - x0) / dx
    tDeltaX = -cs / dx
  }
  if (stepY > 0) {
    tMaxY = ((gy + 1) * cs - y0) / dy
    tDeltaY = cs / dy
  } else if (stepY < 0) {
    tMaxY = (gy * cs - y0) / dy
    tDeltaY = -cs / dy
  }
  let key = cloudCellKey(gx, gy)
  const keyStepX = stepX * CLOUD_KEY_STRIDE
  const keyStepY = stepY
  let guard = 0
  while (gx !== tgx || gy !== tgy) {
    const idx = st.index.get(key)
    if (idx !== undefined) {
      st.misses[idx]++
      markCloudDirty(st, idx)
    }
    if (tMaxX < tMaxY) {
      gx += stepX
      key += keyStepX
      tMaxX += tDeltaX
    } else {
      gy += stepY
      key += keyStepY
      tMaxY += tDeltaY
    }
    if (++guard > 4096) break
  }
  addCloudHit(st, x1, y1)
}

function compactCloudGrid(st) {
  const oldCount = st.count
  const oldGxs = st.gxs
  const oldGys = st.gys
  const oldSumX = st.sumX
  const oldSumY = st.sumY
  const oldHits = st.hits
  const oldMisses = st.misses
  const cap = st.cap
  st.cellSize *= 2
  const gxs = new Int32Array(cap)
  const gys = new Int32Array(cap)
  const sumX = new Float64Array(cap)
  const sumY = new Float64Array(cap)
  const hits = new Uint32Array(cap)
  const misses = new Uint32Array(cap)
  const neighbor = new Uint8Array(cap)
  const index = new Map()
  let w = 0
  for (let i = 0; i < oldCount; i++) {
    const gx = oldGxs[i] >> 1
    const gy = oldGys[i] >> 1
    const key = cloudCellKey(gx, gy)
    const existing = index.get(key)
    if (existing !== undefined) {
      sumX[existing] += oldSumX[i]
      sumY[existing] += oldSumY[i]
      hits[existing] += oldHits[i]
      misses[existing] += oldMisses[i]
      continue
    }
    gxs[w] = gx
    gys[w] = gy
    sumX[w] = oldSumX[i]
    sumY[w] = oldSumY[i]
    hits[w] = oldHits[i]
    misses[w] = oldMisses[i]
    index.set(key, w)
    w++
  }
  for (let i = 0; i < w; i++) {
    const key = cloudCellKey(gxs[i], gys[i])
    let n = 0
    for (let dx = -1; dx <= 1; dx++) {
      for (let dy = -1; dy <= 1; dy++) {
        if (dx === 0 && dy === 0) continue
        if (index.has(key + dx * CLOUD_KEY_STRIDE + dy)) n++
      }
    }
    neighbor[i] = n > 255 ? 255 : n
  }
  st.gxs = gxs
  st.gys = gys
  st.sumX = sumX
  st.sumY = sumY
  st.hits = hits
  st.misses = misses
  st.neighbor = neighbor
  st.index = index
  st.count = w
  st.painted = new Int8Array(cap).fill(-1)
  st.dirtyFlag = new Uint8Array(cap)
  st.dirty = []
  st.bmpDirtyAll = true
}

function appendCloudFrame(st, f, idx) {
  const nb = f.meta.beams
  const beams = f.beams
  const base = idx * nb
  const [lx, ly, lth] = lidarPoseAt(f, idx)
  const ct = Math.cos(lth)
  const stt = Math.sin(lth)
  const cosRel = f.cosRel
  const sinRel = f.sinRel
  // 高线束扫描仪降低点云射线密度，墙格仍会被多帧重复命中
  const beamStride = nb > 2000 ? 3 : 1
  for (let j = 0; j < nb; j += beamStride) {
    const d = beams[base + j]
    if (!d || d >= INVALID_DIST) continue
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
    if (!supported) continue
    const c = cosRel[j]
    const s = sinRel[j]
    const wx = lx + d * (ct * c - stt * s)
    const wy = ly + d * (stt * c + ct * s)
    traceCloudRay(st, lx, ly, wx, wy)
  }
}

function resetCloudState(st) {
  st.count = 0
  st.index.clear()
  st.neighbor.fill(0)
  st.painted.fill(-1)
  st.dirtyFlag.fill(0)
  st.dirty.length = 0
  st.bmpDirtyAll = true
  st.cellSize = cloudSettings.cellSize
  st.endIdx = -1
}

function rebuildCloud(st, f, endIdx) {
  resetCloudState(st)
  if (endIdx < 0) return
  const totalRays = (endIdx + 1) * f.meta.beams
  const frameStep = Math.max(1, Math.ceil(totalRays / cloudSettings.rebuildRays))
  for (let i = 0; i <= endIdx; i += frameStep) {
    appendCloudFrame(st, f, i)
  }
  st.endIdx = endIdx
}

function updateCloud(t) {
  for (const f of activeFiles.value) {
    const rel = t - f.startMs
    let target = -1
    if (rel >= 0) {
      if (rel > f.meta.duration_ms) {
        target = f.meta.frames - 1
      } else {
        const idx = frameAt(f, t)
        target = idx >= 0 ? idx - 1 : -1
      }
    }
    const st = ensureCloudState(f)
    if (target < 0) {
      if (st.endIdx !== -1) resetCloudState(st)
      continue
    }
    if (
      target < st.endIdx ||
      (st.endIdx === -1 && target > 120) ||
      target - st.endIdx > 200
    ) {
      rebuildCloud(st, f, target)
    } else if (target > st.endIdx) {
      const gap = target - st.endIdx
      const stride = gap > 8 ? Math.ceil(gap / 8) : 1
      for (let i = st.endIdx + stride; i < target; i += stride) {
        appendCloudFrame(st, f, i)
      }
      appendCloudFrame(st, f, target)
      st.endIdx = target
    }
  }
}

function ensureCloudBitmap(st, f) {
  const cs = st.cellSize
  // 固定世界像素：取与占用格大小对齐的公约数，保证格边界落在像素边界上
  let pixMm = gcdInt(cloudSettings.pixelSize, cs)
  const b = f.meta && f.meta.bounds
  let bx0, by0, bx1, by1
  if (Array.isArray(b) && b.length === 4 && b[2] > b[0] && b[3] > b[1]) {
    bx0 = b[0]
    by0 = b[1]
    bx1 = b[2]
    by1 = b[3]
  } else {
    bx0 = -10000
    by0 = -10000
    bx1 = 10000
    by1 = 10000
  }
  const pad = 2000
  bx0 -= pad
  by0 -= pad
  bx1 += pad
  by1 += pad
  let x0, y0, x1, y1, w, h
  for (;;) {
    x0 = Math.floor(bx0 / pixMm) * pixMm
    y0 = Math.floor(by0 / pixMm) * pixMm
    x1 = Math.ceil(bx1 / pixMm) * pixMm
    y1 = Math.ceil(by1 / pixMm) * pixMm
    w = Math.max(1, Math.round((x1 - x0) / pixMm))
    h = Math.max(1, Math.round((y1 - y0) / pixMm))
    if (w * h <= CLOUD_MAX_BITMAP_PIXELS || pixMm >= cs) break
    const doubled = pixMm * 2
    pixMm = doubled <= cs && cs % doubled === 0 ? doubled : cs
  }
  if (!st.bmpCanvas) {
    st.bmpCanvas = document.createElement('canvas')
    st.bmpCtx = st.bmpCanvas.getContext('2d')
  }
  if (
    st.bmpW !== w ||
    st.bmpH !== h ||
    st.bmpPixMm !== pixMm ||
    st.bmpX0 !== x0 ||
    st.bmpY1 !== y1
  ) {
    st.bmpW = w
    st.bmpH = h
    st.bmpPixMm = pixMm
    st.bmpX0 = x0
    st.bmpY1 = y1
    st.bmpCanvas.width = w
    st.bmpCanvas.height = h
    st.bmpDirtyAll = true
  }
  st.color = f.color
  if (st.bmpDirtyAll) {
    st.bmpCtx.clearRect(0, 0, w, h)
    st.painted.fill(-1)
    st.dirtyFlag.fill(0)
    st.dirty.length = 0
    for (let i = 0; i < st.count; i++) {
      const bucket = cloudBucket(st, i)
      st.painted[i] = bucket
      if (bucket >= 0) paintCloudCell(st, i, bucket)
    }
    st.bmpDirtyAll = false
  }
}

function paintCloudCell(st, i, bucket) {
  const cs = st.cellSize
  const pix = st.bmpPixMm
  const size = Math.max(1, Math.round(cs / pix))
  const col = Math.floor((st.gxs[i] * cs - st.bmpX0) / pix)
  const row = Math.floor((st.bmpY1 - (st.gys[i] + 1) * cs) / pix)
  if (col < 0 || row < 0 || col + size > st.bmpW || row + size > st.bmpH) return
  const c = st.bmpCtx
  c.clearRect(col, row, size, size)
  if (bucket >= 0) {
    c.fillStyle = withAlpha(
      st.color,
      Math.min(1, CLOUD_ALPHAS[bucket] * cloudSettings.opacity),
    )
    c.fillRect(col, row, size, size)
  }
}

function drawCloud(ctx) {
  for (const f of activeFiles.value) {
    const st = cloudStates.get(f.id)
    if (!st || st.count < 1) continue
    ensureCloudBitmap(st, f)
    if (st.dirty.length) {
      for (let k = 0; k < st.dirty.length; k++) {
        const i = st.dirty[k]
        st.dirtyFlag[i] = 0
        if (i >= st.count) continue
        const bucket = cloudBucket(st, i)
        if (bucket === st.painted[i]) continue
        st.painted[i] = bucket
        paintCloudCell(st, i, bucket)
      }
      st.dirty.length = 0
    }
    const [sx, sy] = vp.worldToScreen(st.bmpX0, st.bmpY1)
    const dw = st.bmpW * st.bmpPixMm * vp.pxPerMm
    const dh = st.bmpH * st.bmpPixMm * vp.pxPerMm
    if (dw <= 0 || dh <= 0) continue
    if (sx > W || sy > H || sx + dw < 0 || sy + dh < 0) continue
    ctx.save()
    // 固定世界像素栅格（20mm/像素，与地图栅格一致），仅随视角整体缩放
    ctx.imageSmoothingEnabled = st.bmpPixMm * vp.pxPerMm * dpr < 1
    ctx.drawImage(st.bmpCanvas, sx, sy, dw, dh)
    ctx.restore()
  }
}

function render() {
  if (!cv.value) return
  if (!ctx) ctx = cv.value.getContext('2d')
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.fillStyle = '#14161c'
  ctx.fillRect(0, 0, W, H)

  const t = curMs.value
  const active = new Map()
  let primaryPose = null
  for (const f of activeFiles.value) {
    const idx = frameAt(f, t)
    if (idx >= 0) {
      active.set(f.id, idx)
      if (!primaryPose && f.meta.pose_valid) {
        const p = getPose(f, idx)
        if (p) primaryPose = p
      }
    }
  }
  if (follow.value && primaryPose) {
    vp.centerOn(primaryPose[0], primaryPose[1])
  }

  const zoomTxt = `${(vp.pxPerMm * 1000).toFixed(0)} px/m`
  if (zoomText.value !== zoomTxt) zoomText.value = zoomTxt

  if (showMap.value && props.info && props.hkId) {
    const img = images[`base@${props.hkId}`]
    if (img) vp.drawMapImage(ctx, img, props.info.world, IMAGE_SCALE, 1)
  }

  for (const f of activeFiles.value) {
    if (!f.meta.pose_valid) continue
    if (showFullPath.value) {
      drawPosePath(ctx, f, f.meta.frames - 1, withAlpha(f.color, 0.16), 1)
    }
    if (showTrail.value) {
      const rel = t - f.startMs
      let endIdx = -1
      if (rel >= 0 && rel <= f.meta.duration_ms) endIdx = frameAt(f, t)
      else if (rel > f.meta.duration_ms) endIdx = f.meta.frames - 1
      if (endIdx > 0) drawPosePath(ctx, f, endIdx, withAlpha(f.color, 0.8), 1.6)
    }
  }

  if (showCloud.value) {
    updateCloud(t)
    drawCloud(ctx)
  }

  const rows = []
  const multi = loadedFiles.value.length > 1
  const activeIds = new Set(activeFiles.value.map((f) => f.id))
  for (const f of loadedFiles.value) {
    if (!activeIds.has(f.id)) {
      rows.push({
        id: f.id,
        name: f.name,
        color: f.color,
        active: false,
        frames: f.meta.frames,
        beams: f.meta.beams,
        poseValid: f.meta.pose_valid,
        status: '已隐藏',
        clickable: multi,
      })
      continue
    }
    const idx = active.get(f.id)
    if (idx === undefined) {
      rows.push({
        id: f.id,
        name: f.name,
        color: f.color,
        active: false,
        frames: f.meta.frames,
        beams: f.meta.beams,
        poseValid: f.meta.pose_valid,
        status: t < f.startMs ? '未开始' : '已结束',
        clickable: multi,
      })
      continue
    }
    const res = drawFileFrame(ctx, f, idx)
    let pose = null
    if (f.meta.pose_valid) {
      const p = getPose(f, idx)
      if (p) {
        pose = {
          x: (p[0] / 1000).toFixed(3),
          y: (p[1] / 1000).toFixed(3),
          th: ((((p[2] / DEG) % 360) + 360) % 360).toFixed(1),
        }
      }
    }
    rows.push({
      id: f.id,
      name: f.name,
      color: f.color,
      active: true,
      frame: idx,
      frames: f.meta.frames,
      beams: f.meta.beams,
      poseValid: f.meta.pose_valid,
      pose,
      valid: res.valid,
      clickable: multi,
    })
  }
  hudRows.value = rows
}

// ---- 时间轴 / 播放 ----
function tick(now) {
  rafId = requestAnimationFrame(tick)
  if (!lastT) lastT = now
  const dt = Math.min(100, now - lastT)
  lastT = now
  const tl = timeline.value
  if (playing.value && tl.duration > 0) {
    let next = curMs.value + dt * speed.value
    if (next >= playEnd.value) {
      next = playEnd.value
      playing.value = false
    }
    curMs.value = next
    const sig = activeSignature()
    if (sig !== lastSig) {
      lastSig = sig
      dirty = true
    }
  }
  if (dirty) {
    dirty = false
    render()
  }
}

function togglePlay() {
  if (!activeFiles.value.length || playEnd.value <= playStart.value) return
  if (!playing.value && curMs.value >= playEnd.value - 1) {
    curMs.value = playStart.value
  } else if (!playing.value && curMs.value < playStart.value) {
    curMs.value = playStart.value
  }
  playing.value = !playing.value
  lastSig = null
  dirty = true
}

function onSeek(e) {
  const v = Number(e.target.value)
  if (!Number.isFinite(v)) return
  const tl = timeline.value
  curMs.value = tl.start + Math.max(0, Math.min(tl.duration, v))
  lastSig = null
  dirty = true
}

function locateRobot() {
  let p = null
  for (const f of activeFiles.value) {
    if (!f.meta.pose_valid) continue
    const idx = frameAt(f, curMs.value)
    p = getPose(f, idx >= 0 ? idx : 0)
    if (p) break
  }
  if (p) vp.centerOn(p[0], p[1])
  else vp.centerOn(0, 0)
  follow.value = true
  dirty = true
}

function fitData(silent = false) {
  const fs = activeFiles.value
  let x0 = Infinity
  let y0 = Infinity
  let x1 = -Infinity
  let y1 = -Infinity
  for (const f of fs) {
    const b = f.meta.bounds
    if (!b) continue
    x0 = Math.min(x0, b[0])
    y0 = Math.min(y0, b[1])
    x1 = Math.max(x1, b[2])
    y1 = Math.max(y1, b[3])
  }
  if (!Number.isFinite(x0)) {
    if (!silent) {
      follow.value = false
      dirty = true
    }
    return
  }
  if (x1 - x0 < 2000) {
    x0 -= 1000
    x1 += 1000
  }
  if (y1 - y0 < 2000) {
    y0 -= 1000
    y1 += 1000
  }
  vp.fitBounds(x0, y0, x1, y1, 0.08)
  follow.value = false
  dirty = true
}

function fitMap() {
  const w = props.info?.world
  if (!w) {
    fitData()
    return
  }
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

// ---- 鼠标 / 键盘 ----
let dragState = null
const dragging = ref(false)

function localPos(e) {
  const rect = cv.value.getBoundingClientRect()
  return [e.clientX - rect.left, e.clientY - rect.top]
}

function onWheel(e) {
  const [x, y] = localPos(e)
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
  // 拖拽时移出画布仍由 window 监听继续处理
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
  const tl = timeline.value
  if (e.code === 'Space') {
    e.preventDefault()
    togglePlay()
  } else if (e.code === 'ArrowRight' || e.code === 'ArrowLeft') {
    if (!tl.duration) return
    e.preventDefault()
    const step = e.shiftKey ? 1000 : 100
    const delta = e.code === 'ArrowRight' ? step : -step
    curMs.value = Math.max(
      playStart.value,
      Math.min(playEnd.value, curMs.value + delta),
    )
    playing.value = false
    lastSig = null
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

// ---- 拖拽上传 ----
function onDragOver(e) {
  if (e.dataTransfer?.types?.includes('Files')) draggingOver.value = true
}

function onDragLeave(e) {
  if (!e.currentTarget?.contains(e.relatedTarget)) draggingOver.value = false
}

function onDrop(e) {
  draggingOver.value = false
  const list = Array.from(e.dataTransfer?.files || [])
  if (list.length) uploadFiles(list)
}

// ---- 生命周期 ----
let ro = null

watch(follow, (v) => {
  if (v) {
    for (const f of activeFiles.value) {
      if (!f.meta.pose_valid) continue
      const idx = frameAt(f, curMs.value)
      const p = getPose(f, idx >= 0 ? idx : 0)
      if (p) {
        vp.centerOn(p[0], p[1])
        break
      }
    }
  }
  dirty = true
})

watch([showTrail, showFullPath, showRays], () => {
  dirty = true
})

watch(showCloud, (v) => {
  if (!v) cloudStates.clear()
  dirty = true
})

watch(soloId, (id) => {
  if (id) {
    const f = loadedFiles.value.find((x) => x.id === id)
    if (f && (curMs.value < f.startMs || curMs.value > f.endMs)) {
      curMs.value = f.startMs
      playing.value = false
    }
  }
  lastSig = null
  dirty = true
})

watch(
  () => props.hkId,
  () => {
    for (const k of Object.keys(images)) delete images[k]
    if (props.hkId && loadedFiles.value.length && showMap.value) {
      ensureBaseImage()
    }
    if (!showMapTouched.value) {
      showMap.value = !!props.hkId && activeHasPose.value && loadedFiles.value.length > 0
    }
    dirty = true
  },
)

watch(showMap, (v) => {
  if (v && props.hkId && loadedFiles.value.length) ensureBaseImage()
  dirty = true
})

watch(
  () => props.selectedIds,
  (ids) => {
    if (!panelReady) return
    const list = Array.isArray(ids) ? ids : []
    const key = list.join(',')
    if (key === currentSelectionKey) return
    if (
      currentSelectionKey ||
      loadedFiles.value.length ||
      loading.value ||
      loadError.value
    ) {
      clearLoaded()
    } else {
      dirty = true
    }
  },
)

onMounted(async () => {
  resize()
  ro = new ResizeObserver(() => resize())
  if (stage.value) ro.observe(stage.value)
  window.addEventListener('mousemove', onWindowMove)
  window.addEventListener('mouseup', onWindowUp)
  window.addEventListener('keydown', onKeydown)
  rafId = requestAnimationFrame(tick)

  await reloadFiles()
  panelReady = true
  dirty = true
})

onBeforeUnmount(() => {
  loadToken++
  cancelAnimationFrame(rafId)
  if (ro) ro.disconnect()
  window.removeEventListener('mousemove', onWindowMove)
  window.removeEventListener('mouseup', onWindowUp)
  window.removeEventListener('keydown', onKeydown)
})
</script>

<style scoped>
.hk-laser {
  --hk-border: #e3e6ec;
  --hk-muted: #6b7280;
  --hk-card: #ffffff;
  --hk-accent: #18a058;
}

[data-theme='dark'] .hk-laser {
  --hk-border: rgba(255, 255, 255, 0.12);
  --hk-muted: rgba(255, 255, 255, 0.55);
  --hk-card: #1c2029;
}

.log-toolbar {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.file-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: 1 1 160px;
  min-width: 0;
  max-width: 420px;
  height: 28px;
  padding: 0 8px;
  border-radius: 3px;
  border: 1px solid var(--hk-border);
  background: var(--hk-card);
  color: inherit;
  font-family: inherit;
  font-size: 12.5px;
  cursor: pointer;
  text-align: left;
}

.file-trigger:hover {
  border-color: var(--hk-accent);
}

.file-trigger-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-trigger-count {
  flex-shrink: 0;
  font-size: 11.5px;
  color: var(--hk-accent);
  background: rgba(24, 160, 88, 0.12);
  border-radius: 999px;
  padding: 0 7px;
  line-height: 18px;
}

.file-trigger-caret {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--hk-muted);
}

.log-toolbar :deep(.n-button) {
  flex-shrink: 0;
  padding: 0 8px;
  font-size: 12.5px;
}

.toolbar-hint {
  color: var(--hk-muted);
  font-size: 12px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}

.stage {
  position: relative;
  height: clamp(360px, calc(100vh - 190px), 840px);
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
  max-width: min(620px, calc(100% - 24px));
  padding: 9px 13px;
  border-radius: 10px;
  background: rgba(15, 17, 23, 0.78);
  color: #dfe3ea;
  font-size: 12.5px;
  line-height: 1.65;
  pointer-events: none;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.4);
}

.hud-time {
  color: #ffffff;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  margin-bottom: 2px;
}

.hud b {
  color: #7fd1ff;
  font-weight: 600;
}

.hud-row {
  display: flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  border-radius: 5px;
}

.hud-row.clickable {
  pointer-events: auto;
  cursor: pointer;
  padding: 0 4px;
  margin: 0 -4px;
}

.hud-row.clickable:hover {
  background: rgba(255, 255, 255, 0.1);
}

.hud-row.selected {
  background: rgba(255, 255, 255, 0.16);
}

.hud-row.dim {
  opacity: 0.45;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.hud-name {
  max-width: 210px;
  overflow: hidden;
  text-overflow: ellipsis;
  color: #ffffff;
  font-weight: 600;
  flex-shrink: 0;
}

.hud-hint {
  color: #9aa4b5;
}

.tag {
  margin-left: 4px;
  padding: 0 5px;
  border-radius: 4px;
  background: rgba(255, 255, 255, 0.12);
  color: #c3cbd8;
  font-size: 11px;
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

.overlay-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: center;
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

.btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.btn.primary {
  background: #1f4f8f;
  border-color: #2f6fc0;
}

.sel {
  background: #2a3140;
  color: #e8edf5;
  border: 1px solid #3a4356;
  border-radius: 6px;
  padding: 4px 6px;
}

.timeline {
  flex: 1 1 220px;
  min-width: 160px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.tl-bar {
  position: relative;
  height: 10px;
  border-radius: 999px;
  background: #1c212c;
  cursor: pointer;
  overflow: hidden;
}

.tl-bar.disabled {
  cursor: default;
  opacity: 0.5;
}

.tl-seg {
  position: absolute;
  top: 0;
  bottom: 0;
  min-width: 3px;
  border-radius: 3px;
  opacity: 0.42;
  transition: opacity 0.12s ease;
  cursor: pointer;
}

.tl-seg:hover {
  opacity: 0.8;
}

.tl-seg.current {
  opacity: 1;
}

.tl-seg.selected {
  opacity: 1;
  box-shadow: inset 0 0 0 2px #ffffff;
}

.tl-seg.dim {
  opacity: 0.16;
}

.tl-seg.dim:hover {
  opacity: 0.45;
}

.tl-cursor {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  margin-left: -1px;
  background: #ffffff;
  box-shadow: 0 0 5px rgba(255, 255, 255, 0.85);
  pointer-events: none;
}

.seek {
  width: 100%;
  margin: 0;
  accent-color: #4cc9f0;
}

.counter {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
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

.cloud-settings {
  display: flex;
  flex-direction: column;
  gap: 14px;
  font-size: 13px;
}

.cs-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px 18px;
}

.cs-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.cs-field > span {
  font-size: 12.5px;
  opacity: 0.75;
}

.cs-field input[type='range'] {
  width: 100%;
  accent-color: #18a058;
}

.cs-field b {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  font-size: 12px;
}

.cs-check {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  align-self: end;
  padding-bottom: 6px;
}

.cs-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.cs-note {
  font-size: 11.5px;
  opacity: 0.65;
}

.cs-help {
  border-top: 1px solid rgba(127, 127, 127, 0.25);
  padding-top: 10px;
  font-size: 12.5px;
  line-height: 1.7;
  opacity: 0.88;
}

.cs-help-title {
  font-weight: 600;
  margin-bottom: 4px;
}

.cs-help ol {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

@media (max-width: 560px) {
  .cs-grid {
    grid-template-columns: 1fr;
  }
}

.drop-mask {
  position: absolute;
  inset: 0;
  z-index: 6;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(24, 160, 88, 0.14);
  backdrop-filter: blur(2px);
  pointer-events: none;
}

.drop-mask-inner {
  padding: 24px 38px;
  border-radius: 14px;
  border: 2px dashed var(--hk-accent);
  background: var(--hk-card);
  color: var(--hk-accent);
  font-size: 17px;
  font-weight: 600;
}

@media (max-width: 720px) {
  .log-toolbar {
    flex-wrap: wrap;
  }
  .file-trigger {
    max-width: none;
  }
  .toolbar-hint {
    display: none;
  }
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
  .hud-name {
    max-width: 120px;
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