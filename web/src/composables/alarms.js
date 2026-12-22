export const ALARM_MODULES = [
  { value: 0, label: '全部类型' },
  { value: 1, label: '设备告警' },
  { value: 2, label: '服务告警' },
  { value: 4, label: '电梯告警' },
  { value: 11, label: '充电桩告警' },
]

export const ALARM_MODULE_LABELS = {
  1: '设备告警',
  2: '服务告警',
  4: '电梯告警',
  11: '充电桩告警',
}

export const ALARM_LEVEL_LABELS = { 1: '严重', 2: '一般' }

export function alarmModuleLabel(module) {
  return ALARM_MODULE_LABELS[Number(module)] || (module ? `模块 ${module}` : '-')
}

export function alarmLevelLabel(level) {
  return ALARM_LEVEL_LABELS[Number(level)] || '一般'
}

export function isSeriousAlarm(alarm) {
  return Number(alarm?.level) === 1
}

export function alarmText(alarm) {
  if (!alarm) return ''
  const main = String(alarm.main_type || '').trim()
  const sub = String(alarm.sub_type || '').trim()
  const base = main && sub ? `${main} / ${sub}` : main || sub || '告警'
  const param = String(alarm.param1 || '').trim()
  return param ? `${base} · ${param}` : base
}

export function alarmSourceText(alarm) {
  if (!alarm) return '-'
  return String(alarm.source || alarm.device_id || '-').trim() || '-'
}

export function alarmDeviceId(alarm) {
  if (!alarm) return ''
  if (Number(alarm.module) === 1 && alarm.device_id) return String(alarm.device_id)
  if (alarm.source_type === 'robot') return String(alarm.device_id || alarm.source || '')
  return ''
}

export function alarmMatchesMap(alarm, mapCode) {
  const target = String(mapCode || '').trim().toUpperCase()
  if (!target) return true
  return String(alarm?.map_code || '').trim().toUpperCase() === target
}

export function alarmMatchesRobot(alarm, robotId) {
  if (!alarm || Number(alarm.module) !== 1) return false
  const id = String(robotId ?? '')
  return alarmDeviceId(alarm) === id || String(alarm.source || '') === id
}

export function filterAlarmsByTip(alarms, alarmTip) {
  const tip = Number(alarmTip ?? 1)
  if (!Array.isArray(alarms)) return []
  if (tip === 0) return []
  if (tip === 2) return alarms.filter((item) => isSeriousAlarm(item))
  return alarms
}

export function formatAlarmTime(value) {
  if (!value) return '-'
  const text = String(value).trim()
  if (!text) return '-'
  if (text.toLowerCase() === 'autoclear') return 'AutoClear（超时清理）'
  return text.replace(/\.\d+$/, '')
}

export function parseAlarmTs(value) {
  if (!value) return 0
  if (typeof value === 'number') return value > 1e12 ? value / 1000 : value
  const text = String(value).trim().replace('T', ' ')
  if (!text || text.toLowerCase() === 'autoclear') return 0
  const normalized = text.replace(/\//g, '-').replace(/\.\d+$/, '')
  const ms = Date.parse(normalized.replace(' ', 'T'))
  if (Number.isFinite(ms)) return ms / 1000
  const alt = Date.parse(normalized)
  return Number.isFinite(alt) ? alt / 1000 : 0
}

export function alarmDurationSeconds(alarm, nowSec) {
  if (!alarm) return 0
  const start = Number(alarm.start_ts) || parseAlarmTs(alarm.start_time)
  if (!start) return 0
  if (Number(alarm.status) === 1) {
    const now = Number(nowSec) || Date.now() / 1000
    return Math.max(0, Math.floor(now - start))
  }
  const end = Number(alarm.end_ts) || parseAlarmTs(alarm.end_time) || start
  return Math.max(0, Math.floor(end - start))
}

export function formatDuration(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  if (hours > 0) return `${hours}时${minutes}分${secs}秒`
  if (minutes > 0) return `${minutes}分${secs}秒`
  return `${secs}秒`
}

export function formatBadgeCount(count) {
  const value = Number(count) || 0
  if (value > 99) return '99+'
  return String(value)
}

/** 告警等级配色：严重 (234,31,31)，其余 (100,100,100) */
export function alarmRowColor(alarm) {
  return isSeriousAlarm(alarm) ? 'rgb(234, 31, 31)' : 'rgb(100, 100, 100)'
}
