/**
 * 扫码成功提示音（assets/scan-beep.mp3）。
 *
 * 移动端浏览器只允许在用户手势里启动音频，所以必须在「打开扫码」的那次点击里
 * 调用 unlockScanAudio() 先把音频通道解锁，识别成功时再调用 playScanBeep()。
 *
 * 播放优先走 Web Audio（解码成 AudioBuffer，延迟低、稳定），
 * 解码或音频上下文不可用时回退到 <audio> 元素。
 */
import beepUrl from '../assets/scan-beep.mp3?url'

let ctx = null
let el = null
let primed = false
let bufferPromise = null
let buffer = null

function ensureCtx() {
  if (ctx) return ctx
  const Ctx = window.AudioContext || window.webkitAudioContext
  if (!Ctx) return null
  try {
    ctx = new Ctx()
  } catch {
    ctx = null
  }
  return ctx
}

function ensureEl() {
  if (el) return el
  try {
    el = new Audio(beepUrl)
    el.preload = 'auto'
  } catch {
    el = null
  }
  return el
}

function loadBuffer(audio) {
  if (buffer) return Promise.resolve(buffer)
  if (bufferPromise) return bufferPromise
  bufferPromise = fetch(beepUrl)
    .then((resp) => {
      if (!resp.ok) throw new Error(`音频加载失败：${resp.status}`)
      return resp.arrayBuffer()
    })
    .then(
      (data) =>
        new Promise((resolve, reject) => {
          const decoded = audio.decodeAudioData(data, resolve, reject)
          if (decoded?.then) decoded.then(resolve, reject)
        }),
    )
    .then((decoded) => {
      buffer = decoded
      return decoded
    })
    .catch(() => {
      bufferPromise = null
      return null
    })
  return bufferPromise
}

export function unlockScanAudio() {
  const audio = ensureCtx()
  if (audio) {
    if (audio.state === 'suspended') audio.resume().catch(() => {})
    loadBuffer(audio)
  }

  if (primed) return
  const node = ensureEl()
  if (!node || !node.paused) return
  // 静音播放一次再暂停，预热 <audio> 兜底通道（不会发声）
  node.muted = true
  const started = node.play()
  if (started?.then) {
    started
      .then(() => {
        node.pause()
        node.currentTime = 0
        node.muted = false
        primed = true
      })
      .catch(() => {
        node.muted = false
      })
  } else {
    node.muted = false
    primed = true
  }
}

function playBuffer(audio) {
  if (!buffer) return false
  try {
    const source = audio.createBufferSource()
    source.buffer = buffer
    source.connect(audio.destination)
    source.start(0)
    return true
  } catch {
    return false
  }
}

function playElement() {
  const node = ensureEl()
  if (!node) return
  try {
    node.muted = false
    node.currentTime = 0
    const started = node.play()
    if (started?.catch) started.catch(() => {})
  } catch {}
}

export function playScanBeep() {
  const audio = ensureCtx()
  if (audio) {
    loadBuffer(audio)
    if (audio.state === 'running') {
      if (!playBuffer(audio)) playElement()
      return
    }
    // 不在手势里时 resume 可能被拒，失败就走 <audio> 通道
    audio.resume().then(
      () => {
        if (!playBuffer(audio)) playElement()
      },
      () => playElement(),
    )
    return
  }
  playElement()
}