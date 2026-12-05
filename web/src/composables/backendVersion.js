import { ref } from 'vue'

const versionInfo = ref({ version: '', build_time: '', git_hash: '' })
let loadedAt = 0
let inflight = null

export function useBackendVersion() {
  return { versionInfo, loadBackendVersion }
}

export async function loadBackendVersion({ force = false, ttl = 60000 } = {}) {
  if (!force && loadedAt && Date.now() - loadedAt < ttl) {
    return versionInfo.value
  }
  if (inflight) return inflight

  inflight = (async () => {
    const res = await fetch('/api/util/version')
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    if (data && !data.error) {
      versionInfo.value = {
        version: data.version || '',
        build_time: data.build_time || '',
        git_hash: data.git_hash || '',
      }
      loadedAt = Date.now()
    }
    return versionInfo.value
  })()

  try {
    return await inflight
  } finally {
    inflight = null
  }
}