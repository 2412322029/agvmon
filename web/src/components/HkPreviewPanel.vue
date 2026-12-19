<template>
  <div class="hk-panel">
    <div class="hk-toolbar">
      <div class="tool-group">
        <span class="tool-label">底图</span>
        <n-select v-model:value="baseLayer" :options="baseOptions" size="small" style="width: 112px" />
        <span class="tool-label">精度</span>
        <n-select v-model:value="scale" :options="scaleOptions" size="small" style="width: 100px" />
      </div>
      <div class="tool-group">
        <n-checkbox v-model:checked="show.hkaCost" size="small">HKA 代价图</n-checkbox>
        <n-slider
          v-model:value="costOpacity"
          :min="10"
          :max="100"
          :step="5"
          :disabled="!show.hkaCost"
          style="width: 88px"
        />
      </div>
      <div class="tool-group">
        <n-checkbox v-model:checked="show.reflectors" size="small">反光板</n-checkbox>
        <n-checkbox v-model:checked="show.tags" size="small">TAG</n-checkbox>
        <n-checkbox v-model:checked="show.invalidLines" size="small">无效区线</n-checkbox>
        <n-checkbox v-model:checked="show.stableRects" size="small">稳定区矩形</n-checkbox>
        <n-checkbox v-model:checked="show.updatableRects" size="small">可更新区矩形</n-checkbox>
      </div>
      <div class="tool-group tool-right">
        <n-button size="small" secondary @click="zoomBy(1 / 1.3)">－</n-button>
        <n-button size="small" secondary @click="zoomBy(1.3)">＋</n-button>
        <n-button size="small" secondary @click="fitAll">全图</n-button>
        <n-button
          size="small"
          :type="showInfo ? 'primary' : 'default'"
          secondary
          @click="showInfo = !showInfo"
        >
          文件信息
        </n-button>
      </div>
    </div>

    <div class="hk-body">
      <div
        ref="stage"
        class="hk-stage"
        :class="{ dragging }"
      >
        <canvas
          ref="cv"
          @wheel.prevent="onWheel"
          @mousedown="onDown"
          @mousemove="onMove"
          @mouseup="onUp"
        />
        <div class="hk-hud">
          <div class="hud-title">{{ info.name }}</div>
          <div>缩放: <b>{{ zoomText }}</b></div>
          <div class="hud-hint">拖拽平移 · 滚轮缩放</div>
        </div>

        <div class="hk-legend">
          <div><i class="dot free" /> 空闲</div>
          <div><i class="dot occupied" /> 占用</div>
          <div><i class="dot unknown" /> 未知</div>
          <template v-if="show.hkaCost">
            <div><i class="dot cost" /> 代价 低→高</div>
          </template>
          <div><i class="dot invalid" /> 无效区</div>
          <div><i class="dot stable" /> 稳定障碍</div>
          <div><i class="dot updatable" /> 可更新区</div>
          <template v-if="show.reflectors">
            <div><i class="dot reflector" /> 反光板</div>
          </template>
          <template v-if="show.tags">
            <div><i class="dot tag" /> TAG</div>
          </template>
        </div>

        <div v-if="loadingCount > 0" class="hk-loading">
          <n-spin size="small" />
          <span>正在解码图层（首次加载较慢）…</span>
        </div>
      </div>

      <aside v-if="showInfo" class="hk-side">
        <div class="side-section">
          <div class="side-title">文件</div>
          <div class="kv"><span>名称</span><b class="break">{{ info.name }}</b></div>
          <div class="kv"><span>大小</span><b>{{ formatBytes(info.size) }}</b></div>
          <div class="kv"><span>成员</span><b>{{ info.members.join(' ') }}</b></div>
        </div>

        <div class="side-section">
          <div class="side-title">栅格 / 坐标</div>
          <div class="kv"><span>栅格尺寸</span><b>{{ world.raster_w }} × {{ world.raster_h }}</b></div>
          <div class="kv"><span>分辨率</span><b>{{ world.cell_mm }} mm/格</b></div>
          <div class="kv"><span>世界原点</span><b>({{ world.x0 }}, {{ world.y0 }}) mm</b></div>
          <div class="kv"><span>hka 列偏移</span><b>{{ world.hka_x_shift }}</b></div>
        </div>

        <div v-if="info.hkb" class="side-section">
          <div class="side-title">hkb（栅格地图）</div>
          <div class="kv"><span>map_id</span><b class="break">{{ info.hkb.map_id }}</b></div>
          <div v-if="info.hkb.overview" class="kv">
            <span>概览</span>
            <b class="break">{{ overviewText(info.hkb.overview) }}</b>
          </div>
          <div v-for="L in info.hkb.layers" :key="'hkb-' + L.layer_id" class="layer-row">
            <span class="layer-name">{{ L.name }}</span>
            <span class="layer-val">
              <template v-if="L.raster">{{ L.w }}×{{ L.h }}</template>
              <template v-else>{{ countsText(L.counts) || L.type }}</template>
            </span>
          </div>
        </div>

        <div v-if="info.lmap" class="side-section">
          <div class="side-title">lmap（基础地图）</div>
          <div class="kv"><span>map_id</span><b class="break">{{ info.lmap.map_id }}</b></div>
          <div v-for="L in info.lmap.layers" :key="'lmap-' + L.layer_id" class="layer-row">
            <span class="layer-name">{{ L.name }}</span>
            <span class="layer-val">
              <template v-if="L.raster">{{ L.w }}×{{ L.h }}（位压缩）</template>
              <template v-else>{{ countsText(L.counts) || L.type }}</template>
            </span>
          </div>
        </div>

        <div v-if="info.hka" class="side-section">
          <div class="side-title">hka（膨胀代价图）</div>
          <div class="kv"><span>版本</span><b>{{ info.hka.version }}</b></div>
          <div class="kv"><span>尺寸</span><b>{{ info.hka.w }} × {{ info.hka.h }}</b></div>
          <div class="kv"><span>分辨率</span><b>{{ info.hka.raster_size_mm }} mm</b></div>
          <div class="kv">
            <span>offset / org</span>
            <b>({{ info.hka.offset_x_mm }}, {{ info.hka.offset_y_mm }}) / ({{ info.hka.org_x_m }}, {{ info.hka.org_y_m }}) m</b>
          </div>
          <div class="kv"><span>计数</span><b>{{ hkaCountsText }}</b></div>
        </div>

        <div v-if="info.hkk" class="side-section">
          <div class="side-title">hkk（关键帧激光）</div>
          <div class="kv"><span>总帧数</span><b>{{ info.hkk.frames }}</b></div>
          <div class="kv"><span>有效位姿帧</span><b>{{ info.hkk.pose_frames }}</b></div>
          <div class="kv"><span>每帧波束</span><b>{{ info.hkk.beam_count }}</b></div>
          <div class="kv"><span>帧间隔中位数</span><b>{{ info.hkk.real_frame_sec }} s</b></div>
          <div class="kv"><span>尾部关系表</span><b>{{ info.hkk.tail_size }} B @ {{ info.hkk.tail_offset }}</b></div>
          <div v-for="(v, i) in info.hkk.variants" :key="'v' + i" class="layer-row">
            <span class="layer-name">kind {{ v.kind }}/{{ v.sub }}/{{ v.laser }}</span>
            <span class="layer-val">{{ v.count }} 帧</span>
          </div>
        </div>

        <div v-if="info.pic_info" class="side-section">
          <div class="side-title">pic_info.xml</div>
          <div class="kv"><span>中心</span><b>({{ info.pic_info.center.join(', ') }}) mm</b></div>
          <div class="kv"><span>尺寸</span><b>{{ info.pic_info.size.join(' × ') }} mm</b></div>
          <div class="kv"><span>反光板</span><b>{{ info.pic_info.fb_count }}</b></div>
          <div v-for="(val, key) in info.pic_info.scores" :key="'s-' + key" class="kv">
            <span>{{ key }}</span><b>{{ val }}</b>
          </div>
        </div>

        <div v-if="info.vectors" class="side-section">
          <div class="side-title">矢量层</div>
          <div class="kv"><span>反光板</span><b>{{ info.vectors.reflectors.length }}</b></div>
          <div class="kv"><span>TAG</span><b>{{ info.vectors.tags.length }}</b></div>
          <div class="kv"><span>无效区线</span><b>{{ info.vectors.invalid_lines.length }}</b></div>
          <div class="kv"><span>稳定区矩形</span><b>{{ info.vectors.stable_rects.length }}</b></div>
          <div class="kv"><span>可更新区矩形</span><b>{{ info.vectors.updatable_rects.length }}</b></div>
        </div>
      </aside>
    </div>
  </div>
</template>

<script setup>
import axios from 'axios'
import { NButton, NCheckbox, NSelect, NSlider, NSpin, useMessage } from 'naive-ui'
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowReactive, watch } from 'vue'
import {
  DEG,
  MapViewport,
  formatBytes,
  imageUrl,
  loadImageElement,
  resizeCanvasTo,
} from '@/composables/hkMapCanvas'

const props = defineProps({
  hkId: { type: String, required: true },
  info: { type: Object, required: true },
})

const message = useMessage()
const world = computed(() => props.info.world)

const baseOptions = [
  { label: 'hkb 栅格', value: 'base' },
  { label: 'lmap 栅格', value: 'lmap' },
  { label: '无底图', value: 'none' },
]
const scaleOptions = [
  { label: '1/16 概览', value: 16 },
  { label: '1/8 标准', value: 8 },
  { label: '1/4 高清', value: 4 },
]

const baseLayer = ref('base')
const scale = ref(8)
const costOpacity = ref(75)
const showInfo = ref(false)
const show = reactive({
  hkaCost: false,
  reflectors: true,
  tags: true,
  invalidLines: true,
  stableRects: true,
  updatableRects: true,
})

const vectors = ref(null)

const stage = ref(null)
const cv = ref(null)
const vp = new MapViewport()
let ctx = null
let W = 0
let H = 0
let dpr = 1
let renderQueued = false
let needsFit = true

const images = shallowReactive({})
const pendingKeys = reactive(new Set())
const loadingCount = computed(() => pendingKeys.size)
const zoomTick = ref(0)

const zoomText = computed(() => {
  // 依赖 zoomTick 以在视口变化时刷新
  void zoomTick.value
  return `${(vp.pxPerMm * 1000).toFixed(1)} px/m`
})

const hkaCountsText = computed(() => {
  const c = props.info.hka?.counts
  if (!c) return ''
  return `反光板 ${c.reflector?.[0] ?? 0} · 稳定区 ${c.stable?.[0] ?? 0} · 无效区 ${c.invalid?.[0] ?? 0} · 可更新区 ${c.updatable?.[0] ?? 0}`
})

function overviewText(o) {
  if (!o || typeof o !== 'object') return ''
  return Object.entries(o)
    .map(([k, v]) => `${k}=${v}`)
    .join(', ')
}
function countsText(counts) {
  if (!counts) return ''
  return Object.entries(counts)
    .filter(([, v]) => v > 0)
    .map(([k, v]) => `${k}: ${v}`)
    .join(', ')
}
function ensureImage(layer, sc) {
  if (!layer || layer === 'none') return
  const key = `${layer}@${sc}`
  if (images[key] || pendingKeys.has(key)) return
  pendingKeys.add(key)
  loadImageElement(imageUrl(props.hkId, layer, sc))
    .then((img) => {
      images[key] = img
      scheduleRender()
    })
    .catch((e) => {
      message.error(`${layer} 图层加载失败：${e.message}`)
    })
    .finally(() => {
      pendingKeys.delete(key)
    })
}

function ensureNeededImages() {
  ensureImage(baseLayer.value, scale.value)
  if (show.hkaCost) ensureImage('hka_cost', scale.value)
  ensureImage('hka_invalid', scale.value)
  ensureImage('hka_stable', scale.value)
  ensureImage('hka_updatable', scale.value)
}

function fitAll() {
  const w = props.info.world
  vp.fitBounds(
    w.x0,
    w.y0,
    w.x0 + w.raster_w * w.cell_mm,
    w.y0 + w.raster_h * w.cell_mm,
    0.02,
  )
  needsFit = false
  scheduleRender()
}

function zoomBy(factor) {
  vp.zoomAt(factor, W / 2, H / 2)
  scheduleRender()
}

function resize() {
  if (!cv.value || !stage.value) return
  const r = resizeCanvasTo(cv.value, stage.value)
  W = r.W
  H = r.H
  dpr = r.dpr
  vp.setSize(W, H)
  if (needsFit) fitAll()
  else scheduleRender()
}

function scheduleRender() {
  if (renderQueued) return
  renderQueued = true
  requestAnimationFrame(() => {
    renderQueued = false
    render()
  })
}

function drawRect(ctx2, x1, y1, x2, y2) {
  const minX = Math.min(x1, x2)
  const maxX = Math.max(x1, x2)
  const minY = Math.min(y1, y2)
  const maxY = Math.max(y1, y2)
  const [ax, ay] = vp.worldToScreen(minX, maxY)
  const [bx, by] = vp.worldToScreen(maxX, minY)
  return [ax, ay, bx - ax, by - ay]
}

function drawVectors(ctx2) {
  const v = vectors.value
  if (!v) return
  const k = vp.pxPerMm

  if (show.stableRects && v.stable_rects?.length) {
    ctx2.save()
    ctx2.fillStyle = 'rgba(255, 210, 70, 0.14)'
    ctx2.strokeStyle = 'rgba(255, 210, 70, 0.9)'
    ctx2.lineWidth = 1.2
    for (const r of v.stable_rects) {
      const [x, y, w, h] = drawRect(ctx2, r[0], r[1], r[2], r[3])
      if (w < 0.3 && h < 0.3) continue
      ctx2.fillRect(x, y, w, h)
      ctx2.strokeRect(x, y, w, h)
    }
    ctx2.restore()
  }

  if (show.updatableRects && v.updatable_rects?.length) {
    ctx2.save()
    ctx2.fillStyle = 'rgba(60, 220, 120, 0.14)'
    ctx2.strokeStyle = 'rgba(60, 220, 120, 0.9)'
    ctx2.lineWidth = 1.2
    for (const r of v.updatable_rects) {
      const [x, y, w, h] = drawRect(ctx2, r[0], r[1], r[2], r[3])
      if (w < 0.3 && h < 0.3) continue
      ctx2.fillRect(x, y, w, h)
      ctx2.strokeRect(x, y, w, h)
    }
    ctx2.restore()
  }

  if (show.invalidLines && v.invalid_lines?.length) {
    // 无效区线宽为 mm：按世界坐标展开成矩形（四角顶点），不要用圆头粗线
    ctx2.save()
    ctx2.fillStyle = 'rgba(255, 80, 80, 0.34)'
    ctx2.strokeStyle = 'rgba(255, 80, 80, 0.85)'
    ctx2.lineWidth = 1
    for (const l of v.invalid_lines) {
      const [x1, y1, x2, y2, width] = l
      const half = (width || 0) / 2
      const dx = x2 - x1
      const dy = y2 - y1
      const len = Math.hypot(dx, dy)
      const nx = len > 1e-6 ? -dy / len : 0
      const ny = len > 1e-6 ? dx / len : 0
      const p0 = vp.worldToScreen(x1 + nx * half, y1 + ny * half)
      const p1 = vp.worldToScreen(x2 + nx * half, y2 + ny * half)
      const p2 = vp.worldToScreen(x2 - nx * half, y2 - ny * half)
      const p3 = vp.worldToScreen(x1 - nx * half, y1 - ny * half)
      ctx2.beginPath()
      ctx2.moveTo(p0[0], p0[1])
      ctx2.lineTo(p1[0], p1[1])
      ctx2.lineTo(p2[0], p2[1])
      ctx2.lineTo(p3[0], p3[1])
      ctx2.closePath()
      ctx2.fill()
      ctx2.stroke()
    }
    ctx2.restore()
  }

  if (show.reflectors && v.reflectors?.length) {
    ctx2.save()
    // 随缩放变化但限制上限：缩小时跟着缩小（整体更克制），放大到上限后保持固定大小
    const rr = Math.min(7, Math.max(0.5, 1800 * k))
    const tick = Math.min(12, rr * 1.9)
    const edge = Math.min(1.6, Math.max(0.6, rr * 0.28))
    const dirWidth = Math.min(2.2, Math.max(0.8, rr * 0.35))
    for (const r of v.reflectors) {
      const [x, y] = vp.worldToScreen(r[0], r[1])
      const th = ((r[2] || 0) / 1000) * DEG
      ctx2.beginPath()
      ctx2.arc(x, y, rr, 0, Math.PI * 2)
      ctx2.fillStyle = '#ffd166'
      ctx2.fill()
      ctx2.lineWidth = edge
      ctx2.strokeStyle = 'rgba(0,0,0,0.65)'
      ctx2.stroke()
      ctx2.beginPath()
      ctx2.moveTo(x, y)
      ctx2.lineTo(x + Math.cos(th) * tick, y - Math.sin(th) * tick)
      ctx2.strokeStyle = 'rgba(255, 209, 102, 0.85)'
      ctx2.lineWidth = dirWidth
      ctx2.stroke()
    }
    ctx2.restore()
  }

  if (show.tags && v.tags?.length) {
    ctx2.save()
    for (const r of v.tags) {
      const [x, y] = vp.worldToScreen(r[0], r[1])
      ctx2.fillStyle = '#c084fc'
      ctx2.fillRect(x - 3, y - 3, 6, 6)
      ctx2.strokeStyle = 'rgba(0,0,0,0.7)'
      ctx2.lineWidth = 1
      ctx2.strokeRect(x - 3, y - 3, 6, 6)
    }
    ctx2.restore()
  }

}

function render() {
  if (!cv.value) return
  if (!ctx) ctx = cv.value.getContext('2d')
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.fillStyle = '#14161c'
  ctx.fillRect(0, 0, W, H)

  const w = props.info.world
  const sc = scale.value
  if (baseLayer.value !== 'none') {
    const img = images[`${baseLayer.value}@${sc}`]
    vp.drawMapImage(ctx, img, w, sc, 1)
  }
  if (show.hkaCost) {
    vp.drawMapImage(ctx, images[`hka_cost@${sc}`], w, sc, costOpacity.value / 100)
  }
  vp.drawMapImage(ctx, images[`hka_invalid@${sc}`], w, sc, 1)
  vp.drawMapImage(ctx, images[`hka_stable@${sc}`], w, sc, 1)
  vp.drawMapImage(ctx, images[`hka_updatable@${sc}`], w, sc, 1)

  drawVectors(ctx)
  zoomTick.value++
}

// ---- 交互 ----
let dragState = null
const dragging = ref(false)

function localPos(e) {
  const rect = cv.value.getBoundingClientRect()
  return [e.clientX - rect.left, e.clientY - rect.top]
}

function onWheel(e) {
  const [x, y] = localPos(e)
  vp.zoomAt(e.deltaY < 0 ? 1.18 : 1 / 1.18, x, y)
  scheduleRender()
}

function onDown(e) {
  if (e.button !== 0) return
  const [x, y] = localPos(e)
  dragState = { sx: x, sy: y, lastX: x, lastY: y, moved: false }
  dragging.value = true
}

function onMove(e) {
  if (!dragState) return
  const [x, y] = localPos(e)
  const dx = x - dragState.lastX
  const dy = y - dragState.lastY
  if (Math.hypot(x - dragState.sx, y - dragState.sy) > 4) dragState.moved = true
  dragState.lastX = x
  dragState.lastY = y
  vp.cx -= dx / vp.pxPerMm
  vp.cy += dy / vp.pxPerMm
  scheduleRender()
}

function onUp() {
  if (!dragState) return
  dragState = null
  dragging.value = false
}

async function loadVectors() {
  vectors.value = null
  try {
    const { data } = await axios.get(`/hk/${encodeURIComponent(props.hkId)}/vectors`)
    vectors.value = data
    scheduleRender()
  } catch (e) {
    message.error(`矢量层加载失败：${e.response?.data?.detail || e.message}`)
  }
}

function resetForFile() {
  for (const k of Object.keys(images)) delete images[k]
  pendingKeys.clear()
  vectors.value = null
  needsFit = true
  ensureNeededImages()
  loadVectors()
  requestAnimationFrame(() => {
    resize()
    scheduleRender()
  })
}

let ro = null

watch(
  () => props.hkId,
  () => resetForFile(),
)

watch(
  () => [baseLayer.value, scale.value, show.hkaCost],
  () => {
    ensureNeededImages()
    scheduleRender()
  },
)

watch(
  () => [
    show.reflectors,
    show.tags,
    show.invalidLines,
    show.stableRects,
    show.updatableRects,
    costOpacity.value,
  ],
  () => scheduleRender(),
)

watch(
  () => props.info,
  () => {
    needsFit = true
    resize()
  },
)

onMounted(() => {
  resize()
  ensureNeededImages()
  loadVectors()
  ro = new ResizeObserver(() => resize())
  if (stage.value) ro.observe(stage.value)
})

onBeforeUnmount(() => {
  if (ro) ro.disconnect()
})
</script>

<style scoped>
.hk-panel {
  --hk-border: #e3e6ec;
  --hk-muted: #6b7280;
  --hk-card: #ffffff;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

[data-theme='dark'] .hk-panel {
  --hk-border: rgba(255, 255, 255, 0.12);
  --hk-muted: rgba(255, 255, 255, 0.55);
  --hk-card: #1c2029;
}

.hk-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 18px;
  padding: 8px 12px;
  border: 1px solid var(--hk-border);
  border-radius: 10px;
  background: var(--hk-card);
  font-size: 13px;
}

.tool-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
}

.tool-group.tool-right {
  margin-left: auto;
}

.tool-label {
  color: var(--hk-muted);
  white-space: nowrap;
}

.hk-body {
  display: flex;
  gap: 12px;
  align-items: stretch;
}

.hk-stage {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  height: clamp(320px, calc(100vh - 215px), 820px);
  border-radius: 12px;
  overflow: hidden;
  border: 1px solid var(--hk-border);
  background: #14161c;
  cursor: grab;
  user-select: none;
  touch-action: none;
}

.hk-stage.dragging {
  cursor: grabbing;
}

.hk-stage canvas {
  display: block;
}

.hk-hud {
  position: absolute;
  left: 12px;
  top: 12px;
  max-width: min(620px, calc(100% - 24px));
  padding: 9px 12px;
  border-radius: 10px;
  background: rgba(15, 17, 23, 0.82);
  color: #dfe3ea;
  font-size: 12.5px;
  line-height: 1.65;
  pointer-events: none;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.4);
  word-break: break-all;
}

.hk-hud b {
  color: #7fd1ff;
  font-weight: 600;
}

.hud-title {
  color: #ffffff;
  font-weight: 600;
  margin-bottom: 2px;
}

.hud-sep {
  height: 1px;
  background: rgba(255, 255, 255, 0.14);
  margin: 5px 0;
}

.hud-hint {
  color: #9aa4b5;
}

.hud-warn {
  color: #ffb454;
}

.hk-legend {
  position: absolute;
  right: 12px;
  top: 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border-radius: 10px;
  background: rgba(15, 17, 23, 0.72);
  color: #cbd5e1;
  font-size: 12px;
  pointer-events: none;
}

.hk-legend > div {
  display: flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}

.dot {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 2px;
  border: 1px solid rgba(255, 255, 255, 0.25);
}
.dot.free { background: #eff0f2; }
.dot.occupied { background: #000000; }
.dot.unknown { background: #2c3140; }
.dot.cost { background: linear-gradient(90deg, #3c8cff, #3cd2be, #fad250, #ff6e46, #ff2828); width: 18px; }
.dot.invalid { background: rgba(255, 80, 80, 0.9); }
.dot.stable { background: rgba(255, 210, 70, 0.95); }
.dot.updatable { background: rgba(60, 220, 120, 0.9); }
.dot.reflector { background: #ffd166; border-radius: 50%; }
.dot.tag { background: #c084fc; }

.hk-loading {
  position: absolute;
  left: 50%;
  bottom: 14px;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 14px;
  border-radius: 999px;
  background: rgba(15, 17, 23, 0.88);
  color: #cbd5e1;
  font-size: 12px;
  white-space: nowrap;
  pointer-events: none;
}

.hk-side {
  flex: 0 0 290px;
  max-height: clamp(320px, calc(100vh - 215px), 820px);
  overflow-y: auto;
  padding: 10px 12px;
  border: 1px solid var(--hk-border);
  border-radius: 12px;
  background: var(--hk-card);
  font-size: 12.5px;
  line-height: 1.55;
}

.side-section + .side-section {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px dashed var(--hk-border);
}

.side-title {
  font-weight: 600;
  margin-bottom: 6px;
  font-size: 13px;
}

.kv {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 1.5px 0;
}

.kv > span {
  color: var(--hk-muted);
  flex-shrink: 0;
}

.kv > b {
  font-weight: 500;
  text-align: right;
  min-width: 0;
}

.break {
  word-break: break-all;
}

.layer-row {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 2px 0;
}

.layer-name {
  color: var(--hk-muted);
}

.layer-val {
  text-align: right;
  word-break: break-all;
}

@media (max-width: 900px) {
  .hk-body {
    flex-direction: column;
  }
  .hk-stage {
    height: clamp(360px, 62vh, 620px);
    flex: 0 0 auto;
  }
  .hk-side {
    flex: 0 0 auto;
    max-height: 320px;
  }
  .tool-group.tool-right {
    margin-left: 0;
  }
  .hk-legend {
    right: 8px;
    top: 8px;
    font-size: 11px;
    padding: 6px 8px;
  }
  .hk-hud {
    left: 8px;
    top: 8px;
    font-size: 11.5px;
    max-width: calc(100% - 100px);
  }
}
</style>