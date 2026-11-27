import { ref } from 'vue'

// 客户端本地时间偏移（秒）：服务器时间 - 本地时间。
// 服务器比本地快填正数，慢填负数；用于修正前端判断“掉线时间”时的时钟差。
const STORAGE_KEY = 'time_offset_seconds'

function readOffset() {
  try {
    const value = Number.parseFloat(localStorage.getItem(STORAGE_KEY))
    return Number.isFinite(value) ? value : 0
  } catch {
    return 0
  }
}

export const timeOffsetSeconds = ref(readOffset())

export function setTimeOffset(value) {
  const num = Number(value)
  const safe = Number.isFinite(num) ? num : 0
  timeOffsetSeconds.value = safe
  try {
    localStorage.setItem(STORAGE_KEY, String(safe))
  } catch {
    /* localStorage 不可用时仅当前会话生效 */
  }
}

// 多标签页同步
if (typeof window !== 'undefined') {
  window.addEventListener('storage', (event) => {
    if (event.key === STORAGE_KEY) {
      timeOffsetSeconds.value = readOffset()
    }
  })
}

export function useTimeOffset() {
  return { timeOffsetSeconds, setTimeOffset }
}
