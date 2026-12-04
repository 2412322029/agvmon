<template>
  <n-card title="DM码图片处理" :bordered="false" size="small" segmented>
    <n-tabs type="line" animated>
      <n-tab-pane name="decode" tab="图片识别">
        <div class="scan-actions">
          <n-button type="primary" :loading="uploading" @click="openCameraScan">
            <template #icon>
              <n-icon><camera-outlined /></n-icon>
            </template>
            调用相机扫码
          </n-button>
          <n-button @click="triggerFileInput">
            <template #icon>
              <n-icon><upload-outlined /></n-icon>
            </template>
            拍照 / 选择图片
          </n-button>
          <n-button v-if="uploadedImageUrl" quaternary @click="clearImage">清空</n-button>
          <n-spin v-if="uploading" size="small" />
          <input type="file" ref="fileInput" style="display: none" :accept="acceptTypes" @change="handleFileChange" />
        </div>

        <div v-if="uploadedImageUrl" class="preview-wrap">
          <div class="preview-box">
            <img :src="uploadedImageUrl" alt="识别图片" class="preview-img" ref="imageRef" @load="handleImageLoad" />
            <canvas ref="canvasRef" class="preview-canvas"></canvas>
          </div>
        </div>

        <div v-if="decodeResult" class="result-block">
          <n-alert type="success" title="识别成功" :show-icon="true">
            共识别到 {{ decodeResult.length }} 个DM码，可点击复制；地码已自动加入「地码差值」。
          </n-alert>

          <div v-for="(result, index) in decodeResult" :key="index" class="result-item">
            <div class="result-item-head">
              <n-tag type="success" size="medium">{{ result.data }}</n-tag>
              <span class="result-item-actions">
                <n-button size="small" secondary @click="copyResult(result.data)">复制</n-button>
              </span>
            </div>
            <div v-if="groundInfo(result.data)" class="result-ground">
              X {{ groundInfo(result.data).x.toFixed(3) }} m · Y
              {{ groundInfo(result.data).y.toFixed(3) }} m
              <template v-if="groundInfo(result.data).mapCode">
                · 地图 {{ groundInfo(result.data).mapCode }}
              </template>
            </div>
          </div>
        </div>

        <div v-if="error" style="margin-top: 20px;">
          <n-alert type="error" :title="error" :show-icon="true" />
        </div>
      </n-tab-pane>

      <n-tab-pane name="diff" tab="地码差值">
        <div class="code-toolbar">
          <n-input
            v-model:value="manualCode"
            placeholder="手动输入/编辑地码，如 298777BB408628"
            clearable
            @keyup.enter="addManual"
          />
          <n-button type="primary" secondary @click="addManual">添加</n-button>
          <n-button :disabled="!codes.length" @click="clearCodes">清空</n-button>
        </div>

        <n-alert v-if="!codes.length" type="info" :bordered="false" style="margin-top: 12px;">
          扫码识别地码后会自动出现在这里，也可以手动输入。选一条作为基准，就能看到其它地码相对它的
          X/Y 差值。
        </n-alert>

        <template v-else>
          <div class="base-row">
            <span class="base-label">基准</span>
            <n-select
              v-model:value="baseId"
              :options="baseOptions"
              size="small"
              placeholder="选择基准地码"
              class="base-select"
            />
            <n-button size="small" secondary :disabled="!baseOptions.length" @click="copyAllDiffs">
              复制全部差值
            </n-button>
          </div>

          <div class="code-list">
            <div v-for="row in rows" :key="row.item.id" class="code-card">
              <div class="code-card-head">
                <n-tag v-if="row.delta?.isBase" size="small" type="success">基准</n-tag>
                <n-input v-model:value="row.item.code" size="small" class="code-input" />
                <n-button size="tiny" quaternary @click="copyResult(row.item.code)">复制</n-button>
                <n-button size="tiny" quaternary type="error" @click="removeCode(row.item.id)">删除</n-button>
              </div>

              <div v-if="row.parsed.ok" class="code-coord">
                X {{ row.parsed.x.toFixed(3) }} m · Y {{ row.parsed.y.toFixed(3) }} m
                <template v-if="row.parsed.mapCode"> · 地图 {{ row.parsed.mapCode }}</template>
              </div>
              <div v-else class="code-coord bad">不是有效的地码格式</div>

              <div v-if="row.delta && !row.delta.isBase" class="code-delta">
                <span>ΔX {{ signed(row.delta.dx) }} mm</span>
                <span>ΔY {{ signed(row.delta.dy) }} mm</span>
                <span>距离 {{ row.delta.dist }} mm</span>
                <n-tag v-if="row.delta.mapMismatch" size="tiny" type="warning">地图不同</n-tag>
                <n-button size="tiny" quaternary @click="copyResult(deltaText(row))">复制差值</n-button>
              </div>
            </div>
          </div>
        </template>
      </n-tab-pane>

      <n-tab-pane name="encode" tab="生成DM码">
        <n-space vertical :size="16">
          <n-form-item label="要编码的内容" required>
            <n-input v-model:value="encodeData" type="textarea" placeholder="请输入要编码的内容" :rows="3" />
          </n-form-item>

          <n-space>
            <n-form-item label="尺寸">
              <n-select v-model:value="encodeSize" :options="sizeOptions" style="width: 150px" />
            </n-form-item>
            <n-form-item label="类型">
              <n-select v-model:value="encodeType" :options="typeOptions" style="width: 120px" />
            </n-form-item>
            <n-form-item label="缩放" v-if="encodeType === 'png'">
              <n-select v-model:value="encodeScale" :options="scaleOptions" style="width: 100px" />
            </n-form-item>
          </n-space>

          <n-button type="primary" @click="handleEncode" :loading="encoding" :disabled="!encodeData">
            <template #icon>
              <n-icon><upload-outlined /></n-icon>
            </template>
            生成DM码
          </n-button>

          <div v-if="encodedImageUrl" style="margin-top: 20px;">
            <n-alert type="success" title="生成成功" :show-icon="true" />

            <div style="margin-top: 15px; text-align: center;">
              <img :src="encodedImageUrl" alt="生成的DM码" class="encoded-img" />
            </div>

            <div style="margin-top: 15px;">
              <n-button type="primary" @click="downloadEncodedImage">
                <template #icon>
                  <n-icon><upload-outlined /></n-icon>
                </template>
                下载DM码图片
              </n-button>
            </div>
          </div>

          <div v-if="encodeError" style="margin-top: 20px;">
            <n-alert type="error" :title="encodeError" :show-icon="true" />
          </div>
        </n-space>
      </n-tab-pane>
    </n-tabs>

    <DmCameraScanner
      v-if="cameraOpen"
      v-model:show="cameraOpen"
      title="扫码识别"
      @detected="onScannerDetected"
    />
  </n-card>
</template>

<script setup>
import { CameraOutlined, UploadOutlined } from '@vicons/antd'
import {
  NAlert, NButton, NCard, NFormItem, NIcon, NInput, NSelect, NSpace, NSpin,
  NTabPane, NTabs, NTag, useMessage,
} from 'naive-ui'
import { computed, nextTick, ref, defineAsyncComponent } from 'vue'
import { copyText } from '../composables/clipboard'
import { parseGroundCode } from '../composables/agvTopology'
import { unlockScanAudio } from '../composables/scanAudio'

const DmCameraScanner = defineAsyncComponent(() => import('./DmCameraScanner.vue'))

const message = useMessage()

const uploadUrl = '/api/agv/decode_dmdtx_file'
const encodeUrl = '/api/agv/encode_dmdtx_file'
const sizeUrl = '/api/agv/get_dmdtx_all_size'
const acceptTypes = 'image/*'

// ── 图片识别 ────────────────────────────────────────────────
const fileInput = ref(null)
const uploading = ref(false)
const decodeResult = ref(null)
const error = ref('')
const uploadedImageUrl = ref('')
const imageRef = ref(null)
const canvasRef = ref(null)
const cameraOpen = ref(false)

// 在点击（用户手势）里解锁提示音，扫码弹窗是异步组件，等它挂载就来不及了
function openCameraScan() {
  unlockScanAudio()
  cameraOpen.value = true
}

// ── 地码差值 ────────────────────────────────────────────────
const codes = ref([])
const manualCode = ref('')
const baseId = ref(null)
let nextId = 1

const baseParsed = computed(() => {
  const picked = codes.value.find((item) => item.id === baseId.value)
  if (picked) {
    const parsed = parseGroundCode(picked.code)
    if (parsed.ok) return { item: picked, ...parsed }
  }
  for (const item of codes.value) {
    const parsed = parseGroundCode(item.code)
    if (parsed.ok) return { item, ...parsed }
  }
  return null
})

const baseOptions = computed(() =>
  codes.value
    .filter((item) => parseGroundCode(item.code).ok)
    .map((item) => ({ label: item.code, value: item.id })),
)

const rows = computed(() =>
  codes.value.map((item) => {
    const parsed = parseGroundCode(item.code)
    let delta = null
    if (parsed.ok && baseParsed.value) {
      const dx = Math.round((parsed.x - baseParsed.value.x) * 1000)
      const dy = Math.round((parsed.y - baseParsed.value.y) * 1000)
      delta = {
        dx,
        dy,
        dist: Math.round(Math.hypot(dx, dy)),
        isBase: item.id === baseParsed.value.item.id,
        mapMismatch: !!(
          parsed.mapCode &&
          baseParsed.value.mapCode &&
          parsed.mapCode !== baseParsed.value.mapCode
        ),
      }
    }
    return { item, parsed, delta }
  }),
)

function groundInfo(code) {
  const parsed = parseGroundCode(code)
  return parsed.ok ? parsed : null
}

function signed(value) {
  return value > 0 ? `+${value}` : `${value}`
}

function addCode(code, notify = true) {
  const value = String(code || '').trim()
  if (!value) return false
  if (codes.value.some((item) => item.code === value)) return false
  codes.value.push({ id: nextId++, code: value })
  if (!baseId.value) baseId.value = codes.value[0].id
  if (notify) message.success('已添加')
  return true
}

function addManual() {
  const value = manualCode.value.trim()
  if (!value) return
  const parsed = parseGroundCode(value)
  if (!parsed.ok) {
    message.warning('地码格式无法解析，示例：298777BB408628')
    return
  }
  if (!addCode(value)) {
    message.info('这个地码已经在列表里了')
  } else {
    manualCode.value = ''
  }
}

function removeCode(id) {
  codes.value = codes.value.filter((item) => item.id !== id)
  if (baseId.value === id) baseId.value = null
}

function clearCodes() {
  codes.value = []
  baseId.value = null
}

function deltaText(row) {
  if (!row?.delta || !baseParsed.value) return ''
  return `${baseParsed.value.item.code} → ${row.item.code}：ΔX=${signed(row.delta.dx)}mm，ΔY=${signed(row.delta.dy)}mm，距离=${row.delta.dist}mm`
}

async function copyAllDiffs() {
  const lines = rows.value
    .filter((row) => row.delta && !row.delta.isBase)
    .map((row) => deltaText(row))
  if (!lines.length) {
    message.info('还没有可复制的差值')
    return
  }
  await copyResult(lines.join('\n'))
}

async function copyResult(text) {
  const ok = await copyText(text)
  if (ok) message.success('已复制')
  else message.error('复制失败，请长按选择复制')
}

// ── 识别流程 ────────────────────────────────────────────────
function triggerFileInput() {
  fileInput.value?.click()
}

function handleFileChange(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  const reader = new FileReader()
  reader.onload = (e) => decodeBlob(file, String(e.target?.result || ''))
  reader.readAsDataURL(file)
}

function onScannerDetected(payload) {
  cameraOpen.value = false
  const items = (payload.results?.length ? payload.results : [{ data: payload.text }])
    .filter((item) => item?.data)
    .map((item) => ({ data: item.data, rect: item.rect || null }))
  if (!items.length) {
    error.value = '未识别到 DM 码，请靠近一些、对准后重试'
    message.warning(error.value)
    return
  }
  uploadedImageUrl.value = payload.image || ''
  decodeResult.value = items
  let added = 0
  for (const item of items) {
    if (parseGroundCode(item.data).ok && addCode(item.data, false)) added += 1
  }
  message.success(`识别完成，共找到 ${items.length} 个DM码`)
  if (added) message.info(`已加入 ${added} 个地码到「地码差值」`)
  nextTick(() => drawRectangles())
}

async function decodeBlob(blob, previewUrl) {
  if (!blob) return
  uploading.value = true
  decodeResult.value = null
  error.value = ''
  uploadedImageUrl.value = previewUrl || URL.createObjectURL(blob)

  try {
    const formData = new FormData()
    formData.append('file', blob, blob.name || 'capture.png')

    const response = await fetch(uploadUrl, { method: 'POST', body: formData })
    const data = await response.json()

    if (Array.isArray(data)) {
      if (!data.length) {
        error.value = '未识别到 DM 码，请靠近一些、对准后重试'
        message.warning(error.value)
        return
      }
      decodeResult.value = data
      let added = 0
      for (const item of data) {
        // 只把能解析成地码的结果加入差值列表，普通 DM 内容不参与坐标计算
        if (parseGroundCode(item.data).ok && addCode(item.data, false)) added += 1
      }
      message.success(`识别完成，共找到 ${data.length} 个DM码`)
      if (added) message.info(`已加入 ${added} 个地码到「地码差值」`)
      setTimeout(() => drawRectangles(), 300)
    } else if (data && data.error) {
      error.value = data.error
      message.warning(data.error)
    } else {
      error.value = '未知的响应格式'
      message.error(error.value)
    }
  } catch (e) {
    console.error('解析响应失败:', e)
    error.value = '解析识别结果失败: ' + e.message
    message.error('解析识别结果失败')
  } finally {
    uploading.value = false
  }
}

function clearImage() {
  uploadedImageUrl.value = ''
  decodeResult.value = null
  error.value = ''
  const canvas = canvasRef.value
  if (canvas) {
    const ctx = canvas.getContext('2d')
    ctx.clearRect(0, 0, canvas.width, canvas.height)
  }
}

function handleImageLoad() {
  if (decodeResult.value?.length) {
    nextTick(() => drawRectangles())
  }
}

function drawRectangles() {
  const image = imageRef.value
  const canvas = canvasRef.value
  if (!image || !canvas || !decodeResult.value) return

  canvas.width = image.naturalWidth || image.width
  canvas.height = image.naturalHeight || image.height
  const ctx = canvas.getContext('2d')
  ctx.clearRect(0, 0, canvas.width, canvas.height)

  decodeResult.value.forEach((result, index) => {
    const rect = result.rect || {}
    const { left = 0, top = 0, width = 0, height = 0 } = rect
    if (!width || !height) return

    ctx.strokeStyle = '#ff4d4f'
    ctx.lineWidth = Math.max(2, Math.round(canvas.width / 300))
    ctx.strokeRect(left, top, width, height)

    ctx.fillStyle = 'rgba(255, 77, 79, 0.3)'
    ctx.fillRect(left, top, width, height)

    ctx.fillStyle = '#ff4d4f'
    ctx.font = `bold ${Math.max(14, Math.round(canvas.width / 40))}px Arial`
    ctx.fillText(`DM-${index + 1}`, left + 5, top + 20)
  })
}

// ── 生成 DM 码 ──────────────────────────────────────────────
const encodeData = ref('')
const encodeSize = ref('14x14')
const encodeScale = ref(3)
const encodeType = ref('png')
const encoding = ref(false)
const encodedImageUrl = ref('')
const encodeError = ref('')
const availableSizes = ref([])

const sizeOptions = ref([
  { label: '14x14', value: '14x14' },
  { label: '18x18', value: '18x18' },
  { label: '22x22', value: '22x22' },
  { label: '26x26', value: '26x26' },
  { label: '32x32', value: '32x32' },
])
const scaleOptions = ref([
  { label: '1', value: 1 },
  { label: '2', value: 2 },
  { label: '3', value: 3 },
  { label: '4', value: 4 },
])
const typeOptions = ref([
  { label: 'PNG', value: 'png' },
  { label: 'SVG', value: 'svg' },
])

async function handleEncode() {
  if (!encodeData.value) {
    message.warning('请输入要编码的内容')
    return
  }

  encoding.value = true
  encodeError.value = ''
  encodedImageUrl.value = ''

  try {
    const params = new URLSearchParams({
      data: encodeData.value,
      size: encodeSize.value,
      scale: encodeScale.value,
      types: encodeType.value,
    })

    const response = await fetch(`${encodeUrl}?${params}`, { method: 'GET' })
    if (!response.ok) throw new Error(`请求失败: ${response.status}`)

    const contentType = response.headers.get('content-type')
    if (contentType && contentType.includes('application/json')) {
      const data = await response.json()
      encodeError.value = data.error || '未知的响应格式'
      message.error(encodeError.value)
    } else {
      if (encodeType.value === 'svg') {
        const svgText = await response.text()
        encodedImageUrl.value = `data:image/svg+xml;base64,${btoa(unescape(encodeURIComponent(svgText)))}`
      } else {
        const blob = await response.blob()
        encodedImageUrl.value = URL.createObjectURL(blob)
      }
      message.success('DM码生成成功')
    }
  } catch (e) {
    console.error('编码失败:', e)
    encodeError.value = '编码失败: ' + e.message
    message.error('编码失败')
  } finally {
    encoding.value = false
  }
}

function downloadEncodedImage() {
  if (!encodedImageUrl.value) return
  const link = document.createElement('a')
  link.href = encodedImageUrl.value
  link.download = `dmcode_${encodeType.value}`
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  message.success('开始下载')
}

async function fetchSizes() {
  try {
    const response = await fetch(sizeUrl)
    const data = await response.json()
    if (Array.isArray(data)) {
      availableSizes.value = data
      sizeOptions.value = data.map((size) => ({ label: size, value: size }))
    }
  } catch (e) {
    console.error('获取尺寸列表失败:', e)
  }
}

fetchSizes()
</script>

<style scoped>
.scan-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.preview-wrap {
  margin-top: 16px;
}

.preview-box {
  position: relative;
  display: inline-block;
  max-width: 100%;
}

.preview-img {
  display: block;
  max-width: 100%;
  max-height: 600px;
  border-radius: 8px;
  border: 1px solid #e0e0e0;
}

.preview-canvas {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}

.result-block {
  margin-top: 16px;
}

.result-item {
  margin-top: 12px;
  padding: 12px;
  border-radius: 8px;
  border: 1px solid #e0e0e0;
}

.result-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.result-item-head :deep(.n-tag) {
  max-width: 100%;
  height: auto;
  white-space: normal;
  word-break: break-all;
  padding: 2px 8px;
}

.result-ground {
  margin-top: 8px;
  font-size: 12px;
  color: var(--n-text-color-3, #888);
}

/* ── 地码差值 ── */
.code-toolbar {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.code-toolbar :deep(.n-input) {
  flex: 1 1 240px;
  min-width: 0;
}

.base-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: 14px 0 10px;
}

.base-label {
  font-size: 13px;
  color: var(--n-text-color-3, #888);
}

.base-select {
  width: min(320px, 100%);
}

.code-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.code-card {
  padding: 10px 12px;
  border: 1px solid var(--n-border-color, #e0e0e0);
  border-radius: 8px;
}

.code-card-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.code-input {
  flex: 1;
  min-width: 0;
}

.code-coord {
  margin-top: 6px;
  font-size: 12px;
  color: var(--n-text-color-3, #888);
}

.code-coord.bad {
  color: #d03050;
}

.code-delta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 6px;
  font-size: 12px;
  font-family: 'Consolas', 'Courier New', monospace;
}

.encoded-img {
  max-width: 100%;
  border-radius: 8px;
  border: 1px solid #e0e0e0;
}

@media (max-width: 480px) {
  .scan-actions :deep(.n-button) {
    flex: 1 1 auto;
  }

  .code-card-head {
    flex-wrap: wrap;
  }

  .code-input {
    flex: 1 1 100%;
    order: -1;
  }
}
</style>