/**
 * 机器人类型判断工具。
 *
 * RCS 4.x / EXMQ 的实时状态里，amr_category 通常是 LMR / CTU / FORK /
 * TRACTOR / AMR；少数数据源只给 amr_type（类型代码），此时用
 * /api/json_topology/amr_types 里的 category 兜底。
 */

export function isLmrCategory(value) {
  return String(value ?? '').trim().toUpperCase() === 'LMR'
}

/** 电池温度原始值单位为 0.1℃（如 180 → 18.0℃）。 */
export function formatBatteryTemp(value) {
  if (value === undefined || value === null || value === '') return ''
  const number = Number(value)
  if (!Number.isFinite(number)) return String(value)
  return (number / 10).toFixed(1)
}

const LMR_TYPE_CATEGORY = '10'

/** RCS 机型类别代码 → 名称（amrType/page 的 category 字段）。 */
export const ROBOT_CATEGORY_LABELS = {
  10: 'LMR',
  20: 'TRACTOR',
  30: 'FORK',
  40: 'CTU',
  60: 'AMR',
}

/**
 * 机器人类别：优先用实时状态里的 amr_category，缺失时按机型类别兜底。
 * RCS amr/page 对部分车不返回 amrCategory，只能用 amrType 查车型表。
 */
export function robotCategoryLabel(robot, amrTypes = {}) {
  if (!robot) return ''
  const explicit = String(robot.amrCategory ?? robot.amr_category ?? '').trim()
  if (explicit) {
    return ROBOT_CATEGORY_LABELS[explicit] || explicit.toUpperCase()
  }
  const typeCode = String(robot.amrType ?? robot.amr_type ?? '').trim()
  if (!typeCode) return ''
  const category = String(amrTypes?.[typeCode]?.category ?? '').trim()
  if (!category) return ''
  return ROBOT_CATEGORY_LABELS[category] || category
}

export function isLmrRobot(robot, amrTypes = {}) {
  if (!robot) return false
  const category = robot.amrCategory ?? robot.amr_category
  if (category !== undefined && category !== null && String(category).trim() !== '') {
    return isLmrCategory(category)
  }
  const typeCode = String(robot.amrType ?? robot.amr_type ?? '').trim()
  if (!typeCode) return false
  const info = amrTypes?.[typeCode]
  if (!info || info.category === undefined || info.category === null) return false
  return String(info.category).trim() === LMR_TYPE_CATEGORY
}
