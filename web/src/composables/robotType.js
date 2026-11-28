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

const LMR_TYPE_CATEGORY = '10'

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
