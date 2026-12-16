import { ref } from 'vue'

const SOUND_KEY = 'dm_scan_sound'
const VIBRATE_KEY = 'dm_scan_vibrate'

function readFlag(key) {
  try {
    const value = localStorage.getItem(key)
    return value === null ? true : value === '1'
  } catch {
    return true
  }
}

function writeFlag(key, value) {
  try {
    localStorage.setItem(key, value ? '1' : '0')
  } catch {}
}

export const scanSoundEnabled = ref(readFlag(SOUND_KEY))
export const scanVibrateEnabled = ref(readFlag(VIBRATE_KEY))

export function setScanSoundEnabled(value) {
  scanSoundEnabled.value = !!value
  writeFlag(SOUND_KEY, scanSoundEnabled.value)
}

export function setScanVibrateEnabled(value) {
  scanVibrateEnabled.value = !!value
  writeFlag(VIBRATE_KEY, scanVibrateEnabled.value)
}

// WebView 里 navigator.vibrate 受 VIBRATE 权限和用户激活限制，
// 优先走原生桥，普通浏览器再退回 Vibration API
export function vibrateScan(duration = 50) {
  const bridge = window.AndroidShell
  if (bridge?.vibrate) {
    try {
      bridge.vibrate(duration)
      return
    } catch {}
  }
  try {
    navigator.vibrate?.(duration)
  } catch {}
}