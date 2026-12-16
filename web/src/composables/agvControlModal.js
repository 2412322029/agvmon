import { reactive } from 'vue'

/** 首页实时小车列表（供 App.vue 移动端侧边栏打开 AGV 控制弹窗时选择车辆） */
export const homeRobotRegistry = reactive({
  robots: [],
  selected: null,
})

/** 全局 AGV 控制弹窗状态 */
export const agvControlModalState = reactive({
  show: false,
  host: '',
  name: '',
  title: 'AGV 控制',
  autoConnect: false,
  vehicles: [],
})

export function openAgvControlModal(options = {}) {
  agvControlModalState.show = true
  agvControlModalState.host = String(options.host || '').trim()
  agvControlModalState.name = String(options.name || '').trim()
  agvControlModalState.title = options.title || (options.name ? `AGV 控制 · ${options.name}` : 'AGV 控制')
  agvControlModalState.autoConnect = Boolean(options.autoConnect)
  agvControlModalState.vehicles = Array.isArray(options.vehicles) ? options.vehicles : []
}

export function closeAgvControlModal() {
  agvControlModalState.show = false
  agvControlModalState.autoConnect = false
  agvControlModalState.vehicles = []
  agvControlModalState.host = ''
  agvControlModalState.name = ''
  agvControlModalState.title = 'AGV 控制'
}