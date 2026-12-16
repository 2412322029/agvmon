<script setup>
/**
 * 连续扫码弹窗（微信式）：打开相机后持续取帧识别，识别到就自动结束，不需要按快门。
 *
 * 默认「自动」：先用 zxing-wasm（ZXing-C++ 的 WASM 版）在浏览器本地解码；
 * 只有前端引擎不可用（WebAssembly 缺失、wasm 加载失败等）时才自动改用后端
 * /api/agv/decode_dmdtx_file。设置页也可以强制只用前端或只用后端。
 */
import { AimOutlined, CloseOutlined, PictureOutlined, SyncOutlined, ThunderboltOutlined } from '@vicons/antd'
import { CameraReverseOutline } from '@vicons/ionicons5'
import { NIcon, NSpin } from 'naive-ui'
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { playScanBeep, unlockScanAudio } from '../composables/scanAudio'
import { scanEngine } from '../composables/scanEngine'
import { scanSoundEnabled, scanVibrateEnabled, vibrateScan } from '../composables/scanFeedback'
import { prepareZXingModule, readBarcodes } from 'zxing-wasm/reader'
import wasmUrl from 'zxing-wasm/reader/zxing_reader.wasm?url'

const props = defineProps({
  show: { type: Boolean, default: false },
  title: { type: String, default: '扫码识别' },
  formats: { type: Array, default: () => ['DATA_MATRIX', 'QR_CODE'] },
  autoClose: { type: Boolean, default: true },
})
const emit = defineEmits(['update:show', 'detected'])

const FORMAT_MAP = {
  DATA_MATRIX: 'DataMatrix',
  QR_CODE: 'QRCode',
  CODE_128: 'Code128',
  PDF_417: 'PDF417',
}

const MAX_FRAME = 1440
const MAX_ROI = 1600
const TICK_MS = 200
const BACKEND_INTERVAL_MS = 600
const ROTATE_KEY = 'dm_scan_rotation'

function loadManualRotation() {
  try {
    const value = Number(localStorage.getItem(ROTATE_KEY))
    return [0, 90, 180, 270].includes(value) ? value : null
  } catch {
    return null
  }
}

const READER_OPTIONS = {
  formats: props.formats.map((name) => FORMAT_MAP[name]).filter(Boolean),
  tryHarder: true,
  tryRotate: true,
  tryInvert: true,
  tryDownscale: true,
  maxNumberOfSymbols: 1,
  binarizer: 'LocalAverage',
}

const wantsQr = props.formats.includes('QR_CODE')
const HINT_TARGET = wantsQr ? '二维码或地码' : '地码'
const NOT_FOUND_TEXT = `未识别到${wantsQr ? '二维码或 DM 码' : ' DM 码'}，请靠近一些、对准后重试`

// wasm 文件随构建产物一起发布，避免依赖外网 CDN（现场通常是离线局域网）
prepareZXingModule({
  overrides: {
    locateFile: (path, prefix) => (path.endsWith('.wasm') ? wasmUrl : prefix + path),
  },
})

const videoRef = ref(null)
const fileRef = ref(null)
const streaming = ref(false)
const error = ref('')
const status = ref('正在打开相机…')
const hitFlash = ref(false)
const fileBusy = ref(false)
const torchSupported = ref(false)
const torchOn = ref(false)
const focusSupported = ref(false)
const zoomSupported = ref(false)
const zoomMin = ref(1)
const zoomMax = ref(1)
const zoomValue = ref(1)
const zoomBadgeVisible = ref(false)
const videoInfo = ref('')
const fitCover = ref(false)
const rotationDeg = ref(0)
const videoStyle = ref({})
const engineFailed = ref(false)
const engineMode = ref('frontend')
const facingMode = ref('environment')
const switching = ref(false)
const insecure = ref(!window.isSecureContext)
const httpsUrl = ref('')
const httpsEnabled = ref(false)
const httpsPort = ref(null)
const caExists = ref(true)
const webInfoLoaded = ref(false)
const CA_URL = '/ca.crt'

let stream = null
let videoTrack = null
let timer = null
let hitTimer = null
let focusTimer = null
let zoomBadgeTimer = null
let tapTimer = null
let lastTapAt = 0
let pinchStartDistance = 0
let pinchStartZoom = 1
let multiTouch = false
let manualRotation = loadManualRotation()
const gesturePointers = new Map()
let running = false
let frameBusy = false
let serverBusy = false
let controller = null
let lastServerAt = 0
let roiTick = 0
let hit = false
let decodeFailures = 0

const workCanvas = document.createElement('canvas')
const roiCanvas = document.createElement('canvas')
const snapCanvas = document.createElement('canvas')

function updateVideoInfo() {
  const video = videoRef.value
  const vw = video?.videoWidth || 0
  const vh = video?.videoHeight || 0
  if (!vw || !vh) {
    videoInfo.value = ''
    fitCover.value = false
    rotationDeg.value = 0
    videoStyle.value = {}
    return
  }
  videoInfo.value = `画面 ${vw}×${vh} · 屏幕 ${window.innerWidth}×${window.innerHeight}`

  const screenPortrait = window.innerHeight > window.innerWidth
  const streamPortrait = vh > vw
  // 浏览器没按手机方向旋转相机流时默认转 90°，用户可用「旋转画面」按钮覆盖
  const auto = screenPortrait !== streamPortrait ? 90 : 0
  const deg = manualRotation ?? auto
  rotationDeg.value = deg

  const swap = deg % 180 !== 0
  videoStyle.value = deg
    ? {
        inset: 'auto',
        left: '50%',
        top: '50%',
        width: `${swap ? window.innerHeight : window.innerWidth}px`,
        height: `${swap ? window.innerWidth : window.innerHeight}px`,
        transform: `translate(-50%, -50%) rotate(${deg}deg)`,
      }
    : {}

  const displayAspect = swap ? vh / vw : vw / vh
  const screenAspect = window.innerWidth / window.innerHeight
  // 比例接近屏幕时铺满（只需裁掉很少），差距大时完整显示，避免明显裁切
  fitCover.value = Math.abs(displayAspect - screenAspect) / screenAspect <= 0.15
}

function rotatePreview() {
  manualRotation = (rotationDeg.value + 90) % 360
  try {
    localStorage.setItem(ROTATE_KEY, String(manualRotation))
  } catch {}
  updateVideoInfo()
}

function stopMedia() {
  if (stream) {
    stream.getTracks().forEach((track) => track.stop())
    stream = null
  }
  videoInfo.value = ''
  if (videoRef.value) videoRef.value.srcObject = null
  videoTrack = null
  streaming.value = false
  torchSupported.value = false
  torchOn.value = false
  zoomSupported.value = false
  focusSupported.value = false
  zoomBadgeVisible.value = false
  clearTimeout(zoomBadgeTimer)
  zoomBadgeTimer = null
  clearTimeout(tapTimer)
  tapTimer = null
  lastTapAt = 0
  gesturePointers.clear()
  multiTouch = false
  pinchStartDistance = 0
  rotationDeg.value = 0
  videoStyle.value = {}
  stopFocusLoop()
}

function stop() {
  running = false
  clearTimeout(timer)
  timer = null
  try {
    controller?.abort()
  } catch {}
  controller = null
  serverBusy = false
}

function stopAll() {
  stop()
  clearTimeout(hitTimer)
  hitTimer = null
  hitFlash.value = false
  hit = false
  stopMedia()
}

function schedule(delay) {
  clearTimeout(timer)
  timer = setTimeout(tick, delay)
}

async function decodeCanvas(canvas) {
  if (engineMode.value === 'backend' || engineFailed.value) return null
  let image
  try {
    image = canvas.getContext('2d', { willReadFrequently: true }).getImageData(
      0,
      0,
      canvas.width,
      canvas.height,
    )
  } catch {
    return null
  }
  try {
    const results = await readBarcodes(image, READER_OPTIONS)
    decodeFailures = 0
    return results.find((result) => result?.isValid && result.text) || null
  } catch (e) {
    decodeFailures += 1
    if (decodeFailures >= 3) {
      engineFailed.value = true
      console.warn('[scan] 前端解码不可用，改用后端识别：', e)
      status.value = '前端识别不可用，正在使用后端识别…'
    }
    return null
  }
}

function rectFromResult(result, width, height) {
  const position = result?.position || {}
  const points = [position.topLeft, position.topRight, position.bottomRight, position.bottomLeft].filter(
    Boolean,
  )
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const point of points) {
    const x = Number(point?.x)
    const y = Number(point?.y)
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue
    minX = Math.min(minX, x)
    minY = Math.min(minY, y)
    maxX = Math.max(maxX, x)
    maxY = Math.max(maxY, y)
  }
  if (!Number.isFinite(minX)) return null
  const pad = 8
  const left = Math.max(0, Math.round(minX - pad))
  const top = Math.max(0, Math.round(minY - pad))
  return {
    left,
    top,
    width: Math.min(width - left, Math.round(maxX - minX + pad * 2)),
    height: Math.min(height - top, Math.round(maxY - minY + pad * 2)),
  }
}

function drawFrame() {
  const video = videoRef.value
  const vw = video?.videoWidth
  const vh = video?.videoHeight
  if (!vw || !vh) return null
  const scale = Math.min(1, MAX_FRAME / Math.max(vw, vh))
  workCanvas.width = Math.round(vw * scale)
  workCanvas.height = Math.round(vh * scale)
  workCanvas
    .getContext('2d', { willReadFrequently: true })
    .drawImage(video, 0, 0, vw, vh, 0, 0, workCanvas.width, workCanvas.height)
  return workCanvas
}

function drawRoi() {
  const video = videoRef.value
  const vw = video?.videoWidth
  const vh = video?.videoHeight
  if (!vw || !vh) return null
  const cw = Math.round(vw * 0.72)
  const ch = Math.round(vh * 0.72)
  const ox = Math.round((vw - cw) / 2)
  const oy = Math.round((vh - ch) / 2)
  const scale = Math.min(1, MAX_ROI / Math.max(cw, ch))
  roiCanvas.width = Math.round(cw * scale)
  roiCanvas.height = Math.round(ch * scale)
  roiCanvas
    .getContext('2d', { willReadFrequently: true })
    .drawImage(video, ox, oy, cw, ch, 0, 0, roiCanvas.width, roiCanvas.height)
  return roiCanvas
}

function finish(text, results, image, width, height, source) {
  if (!props.show) return
  if (hit || !text) return
  hit = true
  running = false
  clearTimeout(timer)
  timer = null
  try {
    controller?.abort()
  } catch {}
  controller = null

  const payload = { text, results, image, width, height, source }
  if (scanSoundEnabled.value) playScanBeep()
  if (scanVibrateEnabled.value) vibrateScan(50)
  status.value = '识别成功'
  hitFlash.value = true
  hitTimer = setTimeout(() => {
    hitTimer = null
    stopMedia()
    emit('detected', payload)
    if (props.autoClose) {
      emit('update:show', false)
    } else {
      error.value = ''
      status.value = '识别完成'
    }
  }, props.autoClose ? 260 : 160)
}

function finishFromCanvas(text, results, canvas, source) {
  finish(text, results, canvas.toDataURL('image/jpeg', 0.85), canvas.width, canvas.height, source)
}

function maybeServer(canvas) {
  const allowed =
    engineMode.value === 'backend' || (engineMode.value === 'auto' && engineFailed.value)
  if (!allowed || serverBusy || hit) return
  const now = Date.now()
  if (now - lastServerAt < BACKEND_INTERVAL_MS) return
  lastServerAt = now
  serverBusy = true
  const local = new AbortController()
  controller = local

  // 固定一份当帧快照：后端返回的 rect 是按这张图算的，预览也要用同一张
  snapCanvas.width = canvas.width
  snapCanvas.height = canvas.height
  snapCanvas.getContext('2d', { willReadFrequently: true }).drawImage(canvas, 0, 0)
  const image = snapCanvas.toDataURL('image/jpeg', 0.85)
  const width = snapCanvas.width
  const height = snapCanvas.height

  snapCanvas.toBlob(
    async (blob) => {
      if (!blob || hit || !running) {
        serverBusy = false
        return
      }
      try {
        const form = new FormData()
        form.append('file', blob, 'frame.jpg')
        const resp = await fetch('/api/agv/decode_dmdtx_file', {
          method: 'POST',
          body: form,
          signal: local.signal,
        })
        if (!resp.ok) return
        const data = await resp.json()
        if (hit || !running) return
        if (Array.isArray(data) && data.length) {
          const text = String(data[0]?.data || '').trim()
          if (!text) return
          const results = data
            .map((item) => ({ data: String(item?.data || ''), rect: item?.rect || null }))
            .filter((item) => item.data)
          finish(text, results, image, width, height, 'server')
        }
      } catch {
        // 网络抖动/取消很常见，继续下一轮即可
      } finally {
        if (controller === local) controller = null
        serverBusy = false
      }
    },
    'image/jpeg',
    0.82,
  )
}

async function tick() {
  if (!running || hit) return
  if (frameBusy) {
    schedule(100)
    return
  }
  const video = videoRef.value
  if (!video || video.readyState < 2 || !video.videoWidth) {
    schedule(150)
    return
  }

  frameBusy = true
  try {
    const canvas = drawFrame()
    if (!canvas) return

    if (engineMode.value === 'backend') {
      maybeServer(canvas)
      const prefix = facingMode.value === 'user' ? '前置摄像头 · ' : ''
      status.value = `${prefix}正在使用后端识别…请将地码放入取景框`
      return
    }

    let result = await decodeCanvas(canvas)
    let used = canvas
    roiTick += 1
    if (!result && !engineFailed.value && roiTick % 3 === 0) {
      const roi = drawRoi()
      if (roi) {
        result = await decodeCanvas(roi)
        if (result) used = roi
      }
    }

    if (result) {
      const text = result.text
      finishFromCanvas(
        text,
        [{ data: text, rect: rectFromResult(result, used.width, used.height) }],
        used,
        'local',
      )
      return
    }

    if (engineMode.value === 'auto' && engineFailed.value) {
      maybeServer(canvas)
      const prefix = facingMode.value === 'user' ? '前置摄像头 · ' : ''
      status.value = `${prefix}前端引擎不可用，已自动改用后端识别…`
      return
    }

    const prefix = facingMode.value === 'user' ? '前置摄像头 · ' : ''
    status.value = engineFailed.value
      ? '前端识别不可用，请在设置中改为「自动」或「后端」'
      : `${prefix}正在识别…请将${HINT_TARGET}放入取景框`
  } finally {
    frameBusy = false
    if (running && !hit) schedule(TICK_MS)
  }
}

async function loadWebInfo() {
  try {
    const resp = await fetch('/api/util/web_info')
    if (!resp.ok) return
    const data = await resp.json()
    webInfoLoaded.value = true
    caExists.value = data?.ca_exists !== false
    httpsEnabled.value = !!data?.https_enabled
    httpsPort.value = data?.https_port || null
    const port = data?.https_port
    const rawHost = location.hostname
    const host =
      rawHost.includes(':') && !rawHost.startsWith('[') ? `[${rawHost}]` : rawHost
    if (httpsEnabled.value && port && host) {
      httpsUrl.value = `https://${host}:${port}${location.pathname}${location.search}${location.hash}`
    } else {
      httpsUrl.value = ''
    }
  } catch {
    // 离线或旧后端没有这个接口时静默，仍显示通用引导
  }
}

async function openCamera() {
  if (stream) {
    stream.getTracks().forEach((track) => track.stop())
    stream = null
  }
  if (videoRef.value) videoRef.value.srcObject = null
  streaming.value = false
  videoTrack = null
  torchSupported.value = false
  torchOn.value = false

  const portrait = window.innerHeight > window.innerWidth
  const next = await navigator.mediaDevices.getUserMedia({
    video: {
      facingMode: { ideal: facingMode.value },
      // 9:16 最接近手机竖屏比例，铺满时只需裁掉很少两侧
      width: { ideal: portrait ? 1080 : 1920 },
      height: { ideal: portrait ? 1920 : 1080 },
    },
    audio: false,
  })
  stream = next
  await nextTick()
  const video = videoRef.value
  if (!video) {
    next.getTracks().forEach((track) => track.stop())
    stream = null
    return false
  }
  video.srcObject = next
  video.muted = true
  await video.play()
  streaming.value = true
  updateVideoInfo()

  videoTrack = next.getVideoTracks()[0] || null
  const capabilities = videoTrack?.getCapabilities?.() || {}
  torchSupported.value = !!capabilities.torch
  torchOn.value = false
  await initZoom(capabilities.zoom)
  await initFocus(capabilities.focusMode)
  return true
}

async function initZoom(capability) {
  zoomSupported.value = false
  if (!capability || !Number.isFinite(capability.max)) return
  const min = Number.isFinite(capability.min) ? capability.min : 1
  if (!(capability.max > min)) return
  zoomMin.value = min
  zoomMax.value = capability.max
  zoomSupported.value = true
  // 部分机型打开相机后默认处于裁切/放大状态，统一复位到最广视野
  await applyZoom(min)
}

async function applyZoom(value) {
  if (!videoTrack) return
  const next = Math.min(zoomMax.value, Math.max(zoomMin.value, Number(value) || zoomMin.value))
  zoomValue.value = next
  try {
    await videoTrack.applyConstraints({ advanced: [{ zoom: next }] })
  } catch {
    zoomSupported.value = false
  }
}

function showZoomBadge() {
  zoomBadgeVisible.value = true
  clearTimeout(zoomBadgeTimer)
  zoomBadgeTimer = setTimeout(() => {
    zoomBadgeTimer = null
    zoomBadgeVisible.value = false
  }, 1200)
}

function toggleZoom() {
  if (!zoomSupported.value) return
  const zoomedIn = zoomValue.value > zoomMin.value * 1.05
  const target = zoomedIn ? zoomMin.value : Math.min(zoomMax.value, zoomMin.value * 2)
  applyZoom(target)
  showZoomBadge()
}

function onPointerDown(event) {
  if (!streaming.value || hit) return
  try {
    event.currentTarget.setPointerCapture?.(event.pointerId)
  } catch {}
  gesturePointers.set(event.pointerId, {
    x: event.clientX,
    y: event.clientY,
    moved: 0,
  })
  if (gesturePointers.size >= 2) {
    multiTouch = true
    clearTimeout(tapTimer)
    tapTimer = null
    if (zoomSupported.value) {
      const [a, b] = [...gesturePointers.values()]
      pinchStartDistance = Math.hypot(a.x - b.x, a.y - b.y) || 1
      pinchStartZoom = zoomValue.value
    }
  }
}

function onPointerMove(event) {
  const point = gesturePointers.get(event.pointerId)
  if (!point) return
  point.moved += Math.hypot(event.clientX - point.x, event.clientY - point.y)
  point.x = event.clientX
  point.y = event.clientY
  if (gesturePointers.size >= 2 && zoomSupported.value && pinchStartDistance > 0) {
    const [a, b] = [...gesturePointers.values()]
    const distance = Math.hypot(a.x - b.x, a.y - b.y)
    if (distance > 0) {
      applyZoom(pinchStartZoom * (distance / pinchStartDistance))
      showZoomBadge()
    }
  }
}

function onPointerUp(event) {
  const point = gesturePointers.get(event.pointerId)
  if (!point) return
  gesturePointers.delete(event.pointerId)
  if (gesturePointers.size < 2) pinchStartDistance = 0
  if (gesturePointers.size > 0) return
  const wasMulti = multiTouch
  multiTouch = false
  if (wasMulti || point.moved >= 12) return
  const now = Date.now()
  if (now - lastTapAt < 320) {
    lastTapAt = 0
    clearTimeout(tapTimer)
    tapTimer = null
    toggleZoom()
  } else {
    lastTapAt = now
    clearTimeout(tapTimer)
    tapTimer = setTimeout(() => {
      tapTimer = null
      refocus()
    }, 320)
  }
}

function stopFocusLoop() {
  if (focusTimer) {
    clearInterval(focusTimer)
    focusTimer = null
  }
}

async function initFocus(capability) {
  stopFocusLoop()
  const modes = Array.isArray(capability) ? capability : capability ? [capability] : []
  focusSupported.value = modes.length > 0
  if (!modes.length || !videoTrack) return
  if (modes.includes('continuous')) {
    try {
      await videoTrack.applyConstraints({ advanced: [{ focusMode: 'continuous' }] })
      return
    } catch {
      // WebView 有时列了能力却拒绝应用，退到下面的单次对焦
    }
  }
  if (modes.includes('single-shot')) {
    // 没有连续对焦能力时定期触发单次对焦，否则凑近扫码容易糊
    const shoot = () => {
      const track = videoTrack
      if (!track) return
      track.applyConstraints({ advanced: [{ focusMode: 'single-shot' }] }).catch(() => {})
    }
    shoot()
    focusTimer = setInterval(shoot, 2000)
  }
}

async function refocus() {
  if (!videoTrack) return
  try {
    await videoTrack.applyConstraints({ advanced: [{ focusMode: 'single-shot' }] })
  } catch {
    try {
      await videoTrack.applyConstraints({ advanced: [{ focusMode: 'continuous' }] })
    } catch {}
  }
}

async function start() {
  stopAll()
  unlockScanAudio()
  engineMode.value = ['auto', 'frontend', 'backend'].includes(scanEngine.value)
    ? scanEngine.value
    : 'auto'
  facingMode.value = 'environment'
  error.value = ''
  engineFailed.value = false
  decodeFailures = 0
  if (engineMode.value !== 'backend' && typeof WebAssembly !== 'object') {
    engineFailed.value = true
  }
  status.value = '正在打开相机…'

  if (!window.isSecureContext) {
    loadWebInfo()
    return
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    error.value = '当前环境无法调用相机（需要 HTTPS 或 localhost），可以改用「从相册选择」。'
    return
  }

  try {
    const opened = await openCamera()
    if (!opened) return

    running = true
    lastServerAt = 0
    roiTick = 0
    const backendNow =
      engineMode.value === 'backend' || (engineMode.value === 'auto' && engineFailed.value)
    status.value = backendNow
      ? '正在使用后端识别…请将地码放入取景框'
      : `正在识别…请将${HINT_TARGET}放入取景框`
    schedule(200)
  } catch (e) {
    stopMedia()
    const name = e?.name || ''
    if (name === 'NotAllowedError') error.value = '相机权限被拒绝，请在客户端设置里允许使用相机。'
    else if (name === 'NotFoundError') error.value = '没有找到可用的摄像头。'
    else if (name === 'NotReadableError') error.value = '相机被其他程序占用，请关闭后重试。'
    else error.value = `无法打开相机：${e?.message || name || e}`
  }
}

async function switchCamera() {
  if (switching.value || !running) return
  switching.value = true
  const previous = facingMode.value
  facingMode.value = previous === 'environment' ? 'user' : 'environment'
  try {
    await openCamera()
    const front = facingMode.value === 'user'
    const backendNow =
      engineMode.value === 'backend' || (engineMode.value === 'auto' && engineFailed.value)
    status.value = backendNow
      ? `${front ? '前置摄像头 · ' : ''}正在使用后端识别…请将地码放入取景框`
      : `${front ? '前置摄像头 · ' : ''}正在识别…请将${HINT_TARGET}放入取景框`
  } catch (e) {
    facingMode.value = previous
    try {
      await openCamera()
      status.value = '切换摄像头失败，已恢复原摄像头'
    } catch (restoreError) {
      stop()
      error.value = `切换摄像头失败：${restoreError?.message || restoreError}`
    }
  } finally {
    switching.value = false
  }
}

async function toggleTorch() {
  if (!videoTrack) return
  try {
    await videoTrack.applyConstraints({ advanced: [{ torch: !torchOn.value }] })
    torchOn.value = !torchOn.value
  } catch {
    torchSupported.value = false
  }
}

function close() {
  emit('update:show', false)
}

function pickFile() {
  fileRef.value?.click()
}

function onFile(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  decodeFile(file)
}

function fileToDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(reader.error || new Error('读取图片失败'))
    reader.readAsDataURL(file)
  })
}

function loadImage(url) {
  return new Promise((resolve, reject) => {
    const image = new Image()
    image.onload = () => resolve(image)
    image.onerror = () => reject(new Error('无法解析图片'))
    image.src = url
  })
}

async function decodeFile(file) {
  fileBusy.value = true
  error.value = ''
  stopAll()
  status.value = '正在识别图片…'
  try {
    if (engineMode.value !== 'backend' && !engineFailed.value) {
      try {
        const found = await readBarcodes(file, READER_OPTIONS)
        const matches = found.filter((result) => result?.isValid && result.text)
        if (!matches.length) {
          error.value = NOT_FOUND_TEXT
          return
        }
        const dataUrl = await fileToDataUrl(file)
        const image = await loadImage(dataUrl)
        const width = image.naturalWidth || 0
        const height = image.naturalHeight || 0
        const results = matches.map((result) => ({
          data: result.text,
          rect: rectFromResult(result, width, height),
        }))
        finish(results[0].data, results, dataUrl, width, height, 'local')
        return
      } catch (e) {
        engineFailed.value = true
        console.warn('[scan] 前端解码不可用：', e)
        if (engineMode.value !== 'auto') {
          error.value = '前端识别不可用，请在设置中改为「自动」或「后端」后重试'
          return
        }
        // 自动模式：继续走下面的后端识别
      }
    }

    if (engineMode.value === 'frontend') {
      error.value = '前端识别不可用，请在设置中改为「自动」或「后端」后重试'
      return
    }

    const form = new FormData()
    form.append('file', file, file.name || 'photo.png')
    const resp = await fetch('/api/agv/decode_dmdtx_file', { method: 'POST', body: form })
    const data = await resp.json()
    if (!Array.isArray(data) || !data.length) {
      error.value = data?.error || '未识别到 DM 码，请靠近一些、对准后重试'
      return
    }
    const results = data
      .map((item) => ({ data: String(item?.data || ''), rect: item?.rect || null }))
      .filter((item) => item.data)
    if (!results.length) {
      error.value = NOT_FOUND_TEXT
      return
    }
    const dataUrl = await fileToDataUrl(file)
    const image = await loadImage(dataUrl).catch(() => null)
    finish(
      results[0].data,
      results,
      dataUrl,
      image?.naturalWidth || 0,
      image?.naturalHeight || 0,
      'server',
    )
  } catch (e) {
    error.value = `识别失败：${e.message}`
  } finally {
    fileBusy.value = false
  }
}

function onKeydown(event) {
  if (event.key === 'Escape') close()
}

let prevBodyOverflow = ''

function lockBody() {
  prevBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
}

function unlockBody() {
  document.body.style.overflow = prevBodyOverflow
}

watch(
  () => props.show,
  (shown) => {
    if (shown) {
      lockBody()
      window.addEventListener('keydown', onKeydown)
      start()
    } else {
      window.removeEventListener('keydown', onKeydown)
      unlockBody()
      stopAll()
    }
  },
  { immediate: true },
)

// 组件在打开弹窗之前就挂载着，用捕获阶段监听任何一次触控来解锁音频，
// 这样「点击扫码按钮」这一下手势就能把音频通道打开
onMounted(() => {
  window.addEventListener('pointerdown', unlockScanAudio, true)
  window.addEventListener('touchstart', unlockScanAudio, { capture: true, passive: true })
  window.addEventListener('resize', updateVideoInfo)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('pointerdown', unlockScanAudio, true)
  window.removeEventListener('touchstart', unlockScanAudio, { capture: true })
  window.removeEventListener('resize', updateVideoInfo)
  unlockBody()
  stopAll()
})
</script>

<template>
  <Teleport to="body">
    <div v-if="show" class="scanner-body">
      <video
        v-show="streaming"
        ref="videoRef"
        class="scanner-video"
        :class="{ 'is-cover': fitCover }"
        :style="videoStyle"
        playsinline
        muted
        autoplay
        @loadedmetadata="updateVideoInfo"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
      />

      <div class="scanner-top">
        <button class="float-btn icon-btn" type="button" aria-label="关闭" @click="close">
          <NIcon :component="CloseOutlined" :size="22" />
        </button>
        <span class="scanner-title">{{ title }}</span>
      </div>

      <div v-if="streaming" class="scan-frame" :class="{ 'is-hit': hitFlash }">
        <span class="corner tl" />
        <span class="corner tr" />
        <span class="corner bl" />
        <span class="corner br" />
        <span v-if="!hitFlash" class="scan-line" />
        <span v-else class="scan-ok">✓ 已识别</span>
      </div>

      <div v-if="streaming && zoomSupported && zoomBadgeVisible" class="scan-zoom-badge">
        {{ zoomValue.toFixed(1) }}×
      </div>

      <div v-if="!streaming && insecure" class="scanner-https">
        <div class="https-card">
          <h3>需要 HTTPS 才能使用相机</h3>

          <template v-if="webInfoLoaded && !httpsEnabled">
            <p>
              当前服务器没有开启 HTTPS，所以还不能使用相机。请在服务器上完成下面的配置后，
              刷新本页重试。
            </p>
            <ol class="https-steps">
              <li>
                生成证书（局域网 IP 会自动写入证书）：
                <pre class="https-code">agvmon cert</pre>
              </li>
              <li>
                在 <code>config.toml</code> 的 <code>[web]</code> 段开启 HTTPS：
                <pre class="https-code">https_port = 8443
ssl_certfile = "certs/agvmon-cert.pem"
ssl_keyfile = "certs/agvmon-key.pem"</pre>
              </li>
              <li>重启服务后刷新本页，再打开扫码。</li>
            </ol>
            <p class="https-hint">
              开启后手机先访问 <code>http://服务器IP:8000/ca.crt</code> 安装 CA，再用
              <code>https://服务器IP:{{ httpsPort || 8443 }}</code> 访问。
            </p>
          </template>

          <template v-else>
            <p>
              当前是 HTTP 访问，非 HTTPS 环境下客户端禁止调用摄像头。手机安装下面的 CA 证书并信任后，
              改用 HTTPS 地址打开即可扫码。
            </p>
            <div class="https-actions">
              <a v-if="caExists" class="float-btn https-primary" :href="CA_URL" download>
                下载 CA 证书
              </a>
              <a v-if="httpsUrl" class="float-btn" :href="httpsUrl">打开 HTTPS 版</a>
            </div>
            <p v-if="webInfoLoaded && !caExists" class="https-warn">
              服务器还没有生成 CA，请先在服务器执行：<code>agvmon cert</code>
            </p>
            <p v-if="!webInfoLoaded" class="https-warn">
              无法读取服务器 HTTPS 状态；如果尚未开启，请在服务器执行
              <code>agvmon cert</code>，并在 config.toml 的 [web] 段配置
              https_port / ssl_certfile / ssl_keyfile。
            </p>
            <ol class="https-steps">
              <li>下载并安装 CA 证书，按系统提示信任。</li>
              <li>
                返回本页，点「打开 HTTPS 版」。
                <template v-if="httpsUrl">当前地址：{{ httpsUrl }}</template>
              </li>
              <li>在 HTTPS 页面里再次打开扫码，就能调用相机。</li>
            </ol>
            <p class="https-hint">
              <strong>Android：</strong>设置 → 安全 → 加密与凭据 → 安装证书 → CA 证书<br />
              <strong>iOS：</strong>设置 → 通用 → VPN与设备管理 安装描述文件，再到「证书信任设置」打开完全信任
            </p>
          </template>

          <p class="https-hint">也可以先用下方「从相册选择」识别已有照片。</p>
        </div>
      </div>

      <div v-else-if="!streaming && error" class="scanner-error">{{ error }}</div>
      <div v-else-if="!streaming" class="scanner-wait">
        <NSpin size="small" />
        <span>{{ status }}</span>
      </div>

      <div class="scanner-bottom">
        <div v-if="streaming" class="scanner-status">{{ status }}</div>
        <div v-if="streaming && videoInfo" class="scanner-meta">{{ videoInfo }}</div>
        <div v-if="streaming" class="scanner-tools">
          <button
            v-if="focusSupported"
            class="float-btn icon-btn"
            type="button"
            aria-label="重新对焦"
            @click="refocus"
          >
            <NIcon :component="AimOutlined" :size="20" />
          </button>
          <button
            class="float-btn icon-btn"
            type="button"
            aria-label="旋转画面"
            @click="rotatePreview"
          >
            <NIcon :component="SyncOutlined" :size="20" />
          </button>
          <button
            v-if="torchSupported"
            class="float-btn icon-btn"
            type="button"
            :class="{ on: torchOn }"
            aria-label="手电筒"
            @click="toggleTorch"
          >
            <NIcon :component="ThunderboltOutlined" :size="20" />
          </button>
          <button
            class="float-btn icon-btn"
            type="button"
            aria-label="切换摄像头"
            :disabled="switching"
            @click="switchCamera"
          >
            <NIcon :component="CameraReverseOutline" :size="20" />
          </button>
        </div>
        <div class="scanner-actions">
          <button
            class="float-btn action-btn"
            type="button"
            :disabled="fileBusy"
            @click="pickFile"
          >
            <NSpin v-if="fileBusy" size="small" />
            <NIcon v-else :component="PictureOutlined" :size="18" />
            <span>{{ fileBusy ? '识别中…' : '从相册选择' }}</span>
          </button>
          <button class="float-btn action-btn" type="button" @click="close">取消</button>
        </div>
      </div>

      <input ref="fileRef" type="file" accept="image/*" hidden @change="onFile" />
    </div>
  </Teleport>
</template>

<style scoped>
.scanner-body {
  position: fixed;
  inset: 0;
  z-index: 3000;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #000;
  touch-action: none;
}

.scanner-video {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: contain;
  background: #000;
  touch-action: none;
  user-select: none;
  -webkit-user-select: none;
}

.scanner-video.is-cover {
  object-fit: cover;
}

.scanner-body::before,
.scanner-body::after {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  height: 130px;
  z-index: 1;
  pointer-events: none;
}

.scanner-body::before {
  top: 0;
  background: linear-gradient(rgba(0, 0, 0, 0.42), transparent);
}

.scanner-body::after {
  bottom: 0;
  background: linear-gradient(transparent, rgba(0, 0, 0, 0.52));
}

.scanner-top {
  position: relative;
  z-index: 3;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: calc(10px + env(safe-area-inset-top)) calc(12px + env(safe-area-inset-right)) 10px
    calc(12px + env(safe-area-inset-left));
}

.scanner-tools {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 24px;
}

.scanner-title {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  max-width: 56%;
  overflow: hidden;
  text-align: center;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #fff;
  font-size: 15px;
  font-weight: 600;
  text-shadow: 0 1px 6px rgba(0, 0, 0, 0.7);
  pointer-events: none;
}

.float-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 40px;
  padding: 0 14px;
  border: 1px solid rgba(255, 255, 255, 0.22);
  border-radius: 999px;
  color: #fff;
  background: rgba(20, 20, 20, 0.5);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  font-size: 13px;
  cursor: pointer;
  touch-action: manipulation;
  -webkit-tap-highlight-color: transparent;
  transition: background 0.15s ease, opacity 0.15s ease;
}

.float-btn:hover {
  background: rgba(40, 40, 40, 0.7);
}

.float-btn:active {
  background: rgba(0, 0, 0, 0.78);
}

.float-btn:disabled {
  opacity: 0.6;
  cursor: default;
}

.float-btn.on {
  color: #ffd66b;
  border-color: rgba(255, 214, 107, 0.5);
}

.icon-btn {
  width: 40px;
  height: 40px;
  padding: 0;
  flex-shrink: 0;
}

.scan-frame {
  position: absolute;
  inset: 0;
  z-index: 2;
  width: min(78%, 400px);
  height: auto;
  aspect-ratio: 1;
  margin: auto;
  pointer-events: none;
  box-shadow: 0 0 0 9999px rgba(0, 0, 0, 0.16);
  transition: box-shadow 0.18s ease;
}

.scan-frame.is-hit {
  box-shadow: 0 0 0 9999px rgba(0, 0, 0, 0.1), 0 0 26px rgba(24, 160, 88, 0.85);
}

.corner {
  position: absolute;
  width: 26px;
  height: 26px;
  border: 0 solid #fff;
  opacity: 0.95;
}

.corner.tl {
  top: 0;
  left: 0;
  border-top-width: 3px;
  border-left-width: 3px;
  border-top-left-radius: 8px;
}

.corner.tr {
  top: 0;
  right: 0;
  border-top-width: 3px;
  border-right-width: 3px;
  border-top-right-radius: 8px;
}

.corner.bl {
  bottom: 0;
  left: 0;
  border-bottom-width: 3px;
  border-left-width: 3px;
  border-bottom-left-radius: 8px;
}

.corner.br {
  bottom: 0;
  right: 0;
  border-bottom-width: 3px;
  border-right-width: 3px;
  border-bottom-right-radius: 8px;
}

.is-hit .corner {
  border-color: #18a058;
}

.scan-line {
  position: absolute;
  left: 6%;
  right: 6%;
  height: 2px;
  border-radius: 2px;
  background: linear-gradient(90deg, transparent, #18a058, transparent);
  box-shadow: 0 0 10px 2px rgba(24, 160, 88, 0.65);
  animation: scan-move 1.9s ease-in-out infinite;
}

@keyframes scan-move {
  0% {
    top: 6%;
  }
  50% {
    top: 94%;
  }
  100% {
    top: 6%;
  }
}

.scan-ok {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #2fd07f;
  font-size: 20px;
  font-weight: 700;
  text-shadow: 0 2px 10px rgba(0, 0, 0, 0.6);
}

.scanner-bottom {
  position: relative;
  z-index: 3;
  margin-top: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 10px calc(12px + env(safe-area-inset-right))
    calc(14px + env(safe-area-inset-bottom)) calc(12px + env(safe-area-inset-left));
}

.scanner-status {
  padding: 0 8px;
  text-align: center;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.9);
  text-shadow: 0 1px 4px rgba(0, 0, 0, 0.8);
  pointer-events: none;
}

.scanner-meta {
  padding: 0 8px;
  text-align: center;
  font-size: 11px;
  color: rgba(255, 255, 255, 0.55);
  text-shadow: 0 1px 4px rgba(0, 0, 0, 0.8);
  pointer-events: none;
}

.scan-zoom-badge {
  position: absolute;
  left: 50%;
  bottom: calc(160px + env(safe-area-inset-bottom));
  z-index: 4;
  transform: translateX(-50%);
  padding: 4px 12px;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
  pointer-events: none;
}

.scanner-actions {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
}

.action-btn {
  flex: 1;
  max-width: 220px;
}

.scanner-wait {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: rgba(255, 255, 255, 0.75);
  font-size: 13px;
}

.scanner-error {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: calc(76px + env(safe-area-inset-top)) 24px
    calc(110px + env(safe-area-inset-bottom));
  color: #ffb4b8;
  font-size: 13px;
  line-height: 1.7;
  text-align: center;
}

.scanner-https {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: calc(76px + env(safe-area-inset-top)) 18px
    calc(120px + env(safe-area-inset-bottom));
  overflow-y: auto;
}

.https-card {
  width: 100%;
  max-width: 460px;
  padding: 18px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  border-radius: 14px;
  background: rgba(22, 22, 26, 0.86);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  color: rgba(255, 255, 255, 0.88);
  font-size: 13px;
  line-height: 1.7;
}

.https-card h3 {
  margin: 0 0 8px;
  color: #fff;
  font-size: 16px;
}

.https-card p {
  margin: 6px 0;
}

.https-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin: 12px 0;
}

.https-actions .float-btn {
  text-decoration: none;
}

.https-primary {
  border-color: #18a058;
  background: #18a058;
}

.https-primary:hover {
  background: #1ea968;
}

.https-warn {
  color: #ffd66b;
}

.https-warn code {
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(255, 255, 255, 0.12);
  font-family: Consolas, monospace;
}

.https-card code {
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(255, 255, 255, 0.1);
  font-family: Consolas, monospace;
  font-size: 11.5px;
}

.https-code {
  margin: 6px 0;
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.08);
  color: #d7e3ff;
  font-family: Consolas, monospace;
  font-size: 11.5px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-all;
}

.https-steps {
  margin: 10px 0 8px;
  padding-left: 18px;
}

.https-steps li {
  margin: 4px 0;
  word-break: break-word;
}

.https-hint {
  color: rgba(255, 255, 255, 0.58);
  font-size: 11.5px;
}

.https-hint strong {
  color: rgba(255, 255, 255, 0.78);
  font-weight: 600;
}

@media (min-width: 768px) {
  .scan-frame {
    width: min(46%, 420px);
  }
}
</style>