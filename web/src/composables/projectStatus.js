import { ref } from 'vue'

import { currentProjectName } from './projectSetup'

const EMPTY = { current: null, projects: [], needs_setup: false, can_manage: false }

const projectStatus = ref({ ...EMPTY })
const loadedAt = ref(0)
let inflight = null

export function useProjectStatus() {
  return { projectStatus, loadProjectStatus }
}

export function applyProjectStatus(data) {
  projectStatus.value = {
    current: data.current || null,
    projects: data.projects || [],
    needs_setup: !!data.needs_setup,
    can_manage: data.can_manage === true,
  }
  loadedAt.value = Date.now()
  currentProjectName.value = projectStatus.value.current?.name || ''
}

export function resetProjectStatus() {
  projectStatus.value = { ...EMPTY }
  loadedAt.value = 0
  currentProjectName.value = ''
}

/**
 * 项目列表在 App 启动和项目页都会用到：短 TTL 内复用同一份结果，
 * 并发调用共享同一个请求，避免每个页面各发一遍。
 */
export async function loadProjectStatus({ force = false, ttl = 5000 } = {}) {
  if (!force && loadedAt.value && Date.now() - loadedAt.value < ttl) {
    return projectStatus.value
  }
  if (inflight) return inflight

  inflight = (async () => {
    const res = await fetch('/api/projects', { cache: 'no-store' })
    if (!res.ok) {
      const error = new Error(`HTTP ${res.status}`)
      error.status = res.status
      throw error
    }
    const data = await res.json()
    if (data.message !== 'success') {
      const error = new Error(data.errors?.[0] || '加载项目列表失败')
      error.data = data
      throw error
    }
    applyProjectStatus(data)
    return projectStatus.value
  })()

  try {
    return await inflight
  } finally {
    inflight = null
  }
}