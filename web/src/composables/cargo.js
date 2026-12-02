/**
 * 载货信息：首页表格和地图监控共用。
 *
 * 实时状态字段随协议不同：
 * - TCP / UDP：pod.id + pod.bind（货架/载具），load_status，roller_status_code
 * - EXMQ：lmr_info / ctu_info（字段不稳定，这里只做兜底展示）
 */

/** 滚筒状态码后 4 位：左下 / 左上 / 右下 / 右上，1 表示该货位有货。 */
export function rollerPositions(robot) {
  const code = robot?.roller_status_code ?? robot?.rollerStatusCode ?? 0
  const last4 = String(code ?? '').slice(-4).padStart(4, '0')
  return last4.split('').map((digit) => digit === '1')
}

export function robotCargoInfo(robot) {
  const pod = robot?.pod ?? robot?.raw?.pod ?? {}
  const rawPodId = String(pod?.id ?? '').trim()
  const podId = rawPodId && rawPodId !== '0' ? rawPodId : ''
  const roller = rollerPositions(robot)
  const hasRollerLoad = roller.some(Boolean)
  const loadStatus = Number(robot?.load_status ?? robot?.loadStatus ?? 0) || 0
  const hasPod = Boolean(podId) || Number(pod?.bind ?? 0) > 0
  const loaded = hasPod || hasRollerLoad || loadStatus > 0

  let text = '空载'
  if (podId) text = `货架 ${podId}`
  else if (loaded) text = '载货'

  return { podId, hasPod, roller, hasRollerLoad, loadStatus, loaded, text }
}

/** 离线车保留旧数据但不再可信，统一显示占位符。 */
export function robotCargoText(robot, offline = false) {
  if (!robot || offline) return '-'
  return robotCargoInfo(robot).text
}