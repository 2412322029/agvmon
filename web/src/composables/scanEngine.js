import { ref } from 'vue'

const KEY = 'dm_scan_engine'
const VALID = new Set(['auto', 'frontend', 'backend'])

function readEngine() {
  try {
    const value = localStorage.getItem(KEY)
    return VALID.has(value) ? value : 'auto'
  } catch {
    return 'auto'
  }
}

export const scanEngine = ref(readEngine())

export function setScanEngine(value) {
  const next = VALID.has(value) ? value : 'auto'
  scanEngine.value = next
  try {
    localStorage.setItem(KEY, next)
  } catch {}
}