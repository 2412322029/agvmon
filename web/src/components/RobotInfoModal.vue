<script setup>
/**
 * AMR 信息 / 暂停继续弹窗
 *
 * 首页和地图监控共用：
 * - 静态信息：/api/rcs_web/robot_detail -> RCS 4.x amr/page
 * - 实时信息：同一个接口里的 robot/query，页面上的 WebSocket 数据优先
 * - 控制：/api/rcs_web/stopagv -> RCS 4.x amrMeddle/pauseAmr
 *         /api/rcs_web/lift_amr -> RCS 4.x clientService/amrControlBS
 *         （DIRECT_CONTROL_AMR_REQ，举起/放下）
 */
import {
  NAlert, NButton, NModal, NScrollbar, NSpin, NTag, NText, useDialog, useMessage,
} from 'naive-ui'
import { computed, ref, watch } from 'vue'
import { formatBatteryTemp, isLmrCategory, robotCategoryLabel } from '../composables/robotType.js'

const props = defineProps({
  show: { type: Boolean, default: false },
  // 首页行数据或地图监控 normalizeRobot 后的机器人对象
  robot: { type: Object, default: null },
})
const emit = defineEmits(['update:show', 'changed'])

const message = useMessage()
const dialog = useDialog()
const loading = ref(false)
const acting = ref('')
const detail = ref(null)
const loadError = ref('')
const amrTypes = ref({})

const visible = computed({
  get: () => props.show,
  set: (value) => emit('update:show', value),
})

const robotId = computed(() => String(props.robot?.id ?? props.robot?.RobotId ?? ''))
const fallbackMapCode = computed(
  () => String(props.robot?.mapCode ?? props.robot?.map_code ?? ''),
)
const raw = computed(() => props.robot?.raw || {})
const alarmText = computed(() => {
  const alarm = props.robot?.alarm || {}
  const main = String(alarm.main_name || '').trim()
  const sub = String(alarm.sub_name || '').trim()
  if (!main && !sub) return ''
  return sub ? `${main} / ${sub}` : main
})
const currentTaskUid = computed(() => {
  const info = props.robot?.taskinfo || {}
  return String(
    info.TaskId ??
      info.TaskUuid ??
      props.robot?.taskUuid ??
      props.robot?.task_uuid ??
      raw.value.task_uuid ??
      '',
  ).trim()
})
const currentTaskText = computed(() => {
  const info = props.robot?.taskinfo || {}
  const action = String(info.ActionTypeText || '').trim()
  const status = String(info.TaskStatusText || info.TaskStatus || '').trim()
  if (!currentTaskUid.value && !action) return ''
  return [action, currentTaskUid.value, status].filter(Boolean).join(' · ')
})
// 仅 _CLS 结尾的监控客户端任务可以在监控客户端取消
const canCancelTask = computed(() =>
  currentTaskUid.value.toUpperCase().endsWith('_CLS'),
)
const extraRows = computed(() => {
  const r = raw.value
  const rows = []
  const add = (label, value, suffix = '') => {
    if (value === undefined || value === null || value === '') return
    rows.push({ label, value: `${value}${suffix}` })
  }
  add('电池电压', r.battery_voltage, ' mV')
  const batteryTemp = formatBatteryTemp(r.battery_temp)
  if (batteryTemp !== '') add('电池温度', batteryTemp, ' ℃')
  add('电池容量', r.battery_capacity)
  if (r.tgt_x !== undefined && r.tgt_y !== undefined) {
    add(
      '目标位置',
      `X ${(Number(r.tgt_x) / 1000).toFixed(3)} / Y ${(Number(r.tgt_y) / 1000).toFixed(3)} / H ${Math.round(Number(r.tgt_height) || 0)}`,
    )
  }
  if (r.tgt_distance !== undefined) {
    add('距目标距离', (Number(r.tgt_distance) / 1000).toFixed(2), ' m')
  }
  add('车体高度', r.height, ' mm')
  add('载重', r.weight)
  add('执行机构', r.actuator_index)
  if (Number(r.congestion_leaf_amr_count) > 0) {
    add(
      '拥堵情况',
      `根车 ${r.congestion_root_amr_id ?? '-'}，被堵 ${r.congestion_leaf_amr_count} 台`,
    )
  }
  if (r.union_bind_robot_id && String(r.union_bind_robot_id) !== '-1') {
    add('协同绑定车', `${r.union_bind_robot_id}（状态 ${r.union_bind_robot_status ?? '-'}）`)
  }
  if (r.stay !== undefined) add('Stay', r.stay ? '是' : '否')
  if (r.shutdown_status !== undefined) add('关机状态', r.shutdown_status)
  return rows
})
const amr = computed(() => detail.value?.data?.amr || {})
const live = computed(() => detail.value?.data?.live || {})
const liveMapCode = computed(() => String(live.value.mapCode || fallbackMapCode.value || ''))

function parseList(raw) {
  if (!raw) return []
  if (Array.isArray(raw)) return raw
  try {
    const data = JSON.parse(raw)
    return Array.isArray(data) ? data : []
  } catch {
    return []
  }
}

function showValue(value, suffix = '') {
  if (value === undefined || value === null || value === '') return '-'
  return `${value}${suffix}`
}

const capabilityList = computed(() => parseList(amr.value.capabilitySet))
const capabilityMap = computed(() => {
  const map = {}
  for (const item of capabilityList.value) {
    if (item?.key) map[item.key] = item
  }
  return map
})
const versionList = computed(() => parseList(amr.value.amrRealVersion))
const upgradeList = computed(() => parseList(amr.value.amrUpgradeInfo))
const mainVersion = computed(() => {
  const item = upgradeList.value.find((entry) => entry?.key === 'main_version')
  return item?.value || amr.value.amrMainVersion || '-'
})

const robotName = computed(
  () =>
    props.robot?.amr_name ||
    props.robot?.raw?.amr_name ||
    amr.value.amrName ||
    robotId.value ||
    '-',
)
const typeName = computed(
  () =>
    props.robot?.amrTypeName ||
    amr.value.typeName ||
    props.robot?.amr_type ||
    props.robot?.amrType ||
    '-',
)
const category = computed(() => {
  const robot = props.robot || {}
  const label = robotCategoryLabel(
    {
      amrCategory: robot.amrCategory ?? amr.value.amrCategory,
      amr_category: robot.amr_category,
      amrType: robot.amrType ?? robot.amr_type ?? amr.value.typeCode,
    },
    amrTypes.value,
  )
  return label || '-'
})
// 只有 LMR 潜伏机器人支持举升/下降
const isLmr = computed(() => isLmrCategory(category.value))
const mapLabel = computed(() => {
  const code = liveMapCode.value || '-'
  const name = amr.value.currentMapName || amr.value.mapName || ''
  return name ? `${code} · ${name}` : code
})
const robotIp = computed(
  () =>
    live.value.robotIp ||
    amr.value.ip ||
    props.robot?.ip ||
    props.robot?.raw?.ip ||
    '-',
)
const serialNo = computed(
  () => amr.value.serialNo || capabilityMap.value.DeviceSerialNo?.value || '-',
)
const deviceModel = computed(
  () => capabilityMap.value.DeviceTypeName?.value || amr.value.typeName || '-',
)
const dimensions = computed(() => {
  const length = capabilityMap.value.Lenght?.value
  const width = capabilityMap.value.Width?.value
  const height = capabilityMap.value.Heigh?.value
  if (!length && !width && !height) return '-'
  return [length, width, height].map((part) => part || '-').join(' × ') + ' mm'
})
const navType = computed(() => amr.value.navTypeText || amr.value.navType || '-')

const robotStatus = computed(() => live.value.robotStatus || {})
const isOnline = computed(() => {
  const value = props.robot?.online
  if (value !== undefined && value !== null && value !== '') {
    return !(value === 0 || value === '0' || value === false)
  }
  const network = robotStatus.value.network
  if (network) return String(network).toUpperCase() === 'ONLINE'
  return true
})
const statusText = computed(() => {
  if (props.robot?.status) return props.robot.status
  if (amr.value.statusText) return amr.value.statusText
  if (!isOnline.value) return '离线'
  return '-'
})
const isPaused = computed(() => {
  const robot = props.robot
  if (!robot) return false
  if (Number(robot.statusCode ?? robot.status_code) === 5) return true
  if (robot.stop !== undefined && robot.stop !== null) return Boolean(robot.stop)
  return String(robot.status || '').includes('暂停')
})
const battery = computed(() => props.robot?.battery ?? live.value.battery ?? '-')
const speed = computed(() => props.robot?.speed ?? live.value.speed ?? '-')
const positionText = computed(() => {
  const pos = props.robot?.position
  if (pos && Number.isFinite(Number(pos.x)) && Number.isFinite(Number(pos.y))) {
    return `X ${pos.x} / Y ${pos.y} / H ${pos.h ?? 0} mm`
  }
  if (props.robot?.x !== undefined && Number.isFinite(Number(props.robot.x))) {
    const x = Number(props.robot.x)
    const y = Number(props.robot.y)
    return `X ${x.toFixed(3)} / Y ${y.toFixed(3)} m / H ${Math.round(Number(props.robot.h) || 0)}°`
  }
  if (live.value.x !== undefined) {
    return `X ${live.value.x} / Y ${live.value.y} / H ${live.value.robotDir ?? 0} mm`
  }
  return '-'
})

const pod = computed(
  () => props.robot?.pod || props.robot?.raw?.pod || {},
)
const lmrInfo = computed(
  () =>
    props.robot?.lmr_info ||
    props.robot?.lmrInfo ||
    props.robot?.raw?.lmr_info ||
    {},
)
const loadStatus = computed(() =>
  Array.isArray(live.value.loadStatus) ? live.value.loadStatus : [],
)
const loadRows = computed(() =>
  loadStatus.value
    .map((item) => ({
      storageId: item?.storageId ?? '0',
      status: item?.status ?? '0',
    }))
    .filter(
      (item) =>
        String(item.storageId) !== '0' ||
        String(item.status) !== '0',
    ),
)
// CTU 的载格信息来自 robot/query 的 extra.binList
const ctuBins = computed(() => {
  const binList = live.value.extra?.binList || {}
  const bins = Array.isArray(binList.bin) ? binList.bin : []
  return {
    total: binList.row || bins.length || '',
    rows: bins.map((item, index) => ({
      index: index + 1,
      rowCount: item?.rowCount ?? '',
    })),
  }
})
const hasCtuBins = computed(() => ctuBins.value.rows.length > 0)
const shelfRows = computed(() => {
  const rows = []
  if (pod.value?.id) rows.push({ label: '货架 ID', value: pod.value.id })
  if (pod.value?.id || pod.value?.bind) {
    rows.push({
      label: '绑定状态',
      value: pod.value?.bind ? '已绑定' : '未绑定',
    })
  }
  const liftStatus = lmrInfo.value.liftPodStatus
  if (liftStatus !== undefined && liftStatus !== null && liftStatus !== '') {
    rows.push({ label: '举升状态', value: liftStatus })
  }
  const currentLiftHeight = lmrInfo.value.height
  if (
    currentLiftHeight !== undefined &&
    currentLiftHeight !== null &&
    currentLiftHeight !== ''
  ) {
    rows.push({ label: '举升高度', value: `${currentLiftHeight} mm` })
  }
  const ratedLiftHeight = capabilityMap.value.LiftHeight?.value
  if (ratedLiftHeight !== undefined) {
    rows.push({ label: '额定举升高度', value: `${ratedLiftHeight} mm` })
  }
  const carrierDir = lmrInfo.value.carrierDir
  if (carrierDir !== undefined && carrierDir !== null && carrierDir !== '') {
    rows.push({ label: '载具方向', value: `${carrierDir}°` })
  }
  const weight = lmrInfo.value.weight ?? live.value.weight
  if (weight !== undefined && weight !== null && weight !== '') {
    rows.push({ label: '载重', value: weight })
  }
  return rows
})
const hasShelfInfo = computed(
  () =>
    Boolean(pod.value?.id) ||
    shelfRows.value.length > 0 ||
    loadRows.value.length > 0 ||
    hasCtuBins.value,
)

const STATUS_VALUE_LABELS = {
  network: { ONLINE: '在线', OFFLINE: '离线' },
  taskable: { IDLE: '空闲', WORKING: '作业中' },
  charging: { YES: '是', NO: '否' },
  manual: { AUTO: '自动', MANUAL: '手动' },
  emergency: { NORMAL: '正常', ESTOP: '急停' },
  abnormal: { YES: '是', NO: '否' },
}
const statusTags = computed(() => {
  const status = robotStatus.value
  if (!status || !Object.keys(status).length) return []
  const mapping = [
    ['network', '网络'],
    ['taskable', '任务'],
    ['charging', '充电'],
    ['manual', '模式'],
    ['emergency', '急停'],
    ['abnormal', '异常'],
  ]
  return mapping
    .filter(([key]) => status[key] !== undefined && status[key] !== null && status[key] !== '')
    .map(([key, label]) => ({
      label,
      value: STATUS_VALUE_LABELS[key]?.[String(status[key]).toUpperCase()] || String(status[key]),
    }))
})

async function loadDetail() {
  const id = robotId.value
  if (!id) return
  loading.value = true
  loadError.value = ''
  try {
    const resp = await fetch(`/api/rcs_web/robot_detail?amr_code=${encodeURIComponent(id)}`)
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    const data = await resp.json()
    if (data?.success) {
      detail.value = data
    } else {
      detail.value = null
      loadError.value = data?.message || '获取 AMR 详情失败'
    }
  } catch (error) {
    detail.value = null
    loadError.value = error.message
  } finally {
    loading.value = false
  }
}

async function loadAmrTypes() {
  try {
    const resp = await fetch('/api/json_topology/amr_types')
    if (!resp.ok) return
    const data = await resp.json()
    if (data?.types && typeof data.types === 'object') {
      amrTypes.value = data.types
    }
  } catch {
    /* 类别只是展示信息，接口不可用时退化为 '-' */
  }
}

async function sendPause(stop) {
  if (!robotId.value || acting.value) return
  acting.value = stop ? 'pause' : 'resume'
  try {
    const resp = await fetch('/api/rcs_web/stopagv', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        agvcode: robotId.value,
        stop,
        map_code: fallbackMapCode.value || liveMapCode.value,
      }),
    })
    const data = await resp.json()
    if (data?.code === 0 || data?.success) {
      message.success(data.message || (stop ? '已暂停' : '已继续'))
      emit('changed', { amrCode: robotId.value, stop })
      await loadDetail()
    } else {
      message.error(data?.message || '操作失败')
    }
  } catch (error) {
    message.error(`操作失败：${error.message}`)
  } finally {
    acting.value = ''
  }
}

async function sendLift(action) {
  if (!robotId.value || acting.value) return
  if (!isLmr.value) {
    message.warning('仅 LMR 潜伏机器人支持举起/放下')
    return
  }
  const label = action === 'lift' ? '举起' : '放下'
  acting.value = action
  try {
    const resp = await fetch('/api/rcs_web/lift_amr', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        amr_code: robotId.value,
        action,
        map_code: fallbackMapCode.value || liveMapCode.value,
      }),
    })
    const data = await resp.json()
    if (data?.code === 0 || data?.success) {
      message.success(data.message || `已下发${label}指令`)
      emit('changed', { amrCode: robotId.value, action })
      await loadDetail()
    } else {
      message.error(data?.message || `${label}失败`)
    }
  } catch (error) {
    message.error(`${label}失败：${error.message}`)
  } finally {
    acting.value = ''
  }
}

async function sendFree() {
  if (!robotId.value || acting.value) return
  acting.value = 'free'
  try {
    const resp = await fetch('/api/rcs_web/freeagv', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        agvcode: robotId.value,
        map_code: fallbackMapCode.value || liveMapCode.value,
      }),
    })
    const data = await resp.json()
    if (data?.success || data?.code === 0) {
      message.success(data.message || `已下发释放 AMR ${robotId.value}`)
      emit('changed', { amrCode: robotId.value, action: 'free' })
    } else {
      message.error(data?.message || '释放失败')
    }
  } catch (error) {
    message.error(`释放失败：${error.message}`)
  } finally {
    acting.value = ''
  }
}

async function sendCancelTask() {
  if (!robotId.value || acting.value) return
  acting.value = 'cancel'
  try {
    const resp = await fetch('/api/rcs_web/cancel_robot_task', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        amr_code: robotId.value,
        task_uid: currentTaskUid.value || '',
        map_code: fallbackMapCode.value || liveMapCode.value || '',
      }),
    })
    const data = await resp.json()
    if (data?.success || data?.taskGone) {
      if (data.taskGone) message.info(data.message || '任务已不存在')
      else message.success(data.message || '当前任务已取消')
      emit('changed', { amrCode: robotId.value, action: 'cancel_task' })
      await loadDetail()
    } else {
      message.error(data?.message || '取消任务失败')
    }
  } catch (error) {
    message.error(`取消任务失败：${error.message}`)
  } finally {
    acting.value = ''
  }
}

function confirmCancelTask() {
  if (!robotId.value || acting.value) return
  dialog.warning({
    title: '取消当前任务',
    content: `确认取消机器人 ${robotId.value} 的当前 RCS 任务？任务号 ${currentTaskUid.value || '-'}，取消后机器人会停止当前动作。`,
    positiveText: '确认取消',
    negativeText: '返回',
    onPositiveClick: () => sendCancelTask(),
  })
}

function confirmFree() {
  if (!robotId.value || acting.value) return
  dialog.warning({
    title: '释放 AMR',
    content: `确认释放机器人 ${robotId.value}？释放会清除 RCS 对该 AMR 的任务与资源占用，请确认现场安全。`,
    positiveText: '确认释放',
    negativeText: '取消',
    onPositiveClick: () => sendFree(),
  })
}

function confirmPause(stop) {
  if (!robotId.value || acting.value) return
  dialog.warning({
    title: stop ? '暂停 AMR' : '继续 AMR',
    content: stop
      ? `确认暂停机器人 ${robotId.value}？暂停后当前任务会停止执行。`
      : `确认让机器人 ${robotId.value} 继续执行任务？`,
    positiveText: stop ? '确认暂停' : '确认继续',
    negativeText: '取消',
    onPositiveClick: () => sendPause(stop),
  })
}

function confirmLift(action) {
  if (!robotId.value || acting.value) return
  if (!isLmr.value) {
    message.warning('仅 LMR 潜伏机器人支持举起/放下')
    return
  }
  const label = action === 'lift' ? '举起' : '放下'
  dialog.warning({
    title: `${label} AMR`,
    content: action === 'lift'
      ? `确认对机器人 ${robotId.value} 执行「举起」？该指令会直接控制现场设备，请确认机器人周围安全。`
      : `确认对机器人 ${robotId.value} 执行「放下」？请确认货架/载具已放稳，周围无人。`,
    positiveText: `确认${label}`,
    negativeText: '取消',
    onPositiveClick: () => sendLift(action),
  })
}

watch(
  [() => props.show, robotId],
  ([show]) => {
    if (show) {
      loadDetail()
      if (!Object.keys(amrTypes.value).length) loadAmrTypes()
    }
  },
  { immediate: true },
)
</script>

<template>
  <NModal
    v-model:show="visible"
    preset="card"
    :title="`AMR ${robotId || '-'} · ${typeName}`"
    :bordered="false"
    style="width: 720px; max-width: 94vw;"
  >
    <NSpin :show="loading">
      <NAlert
        v-if="loadError"
        type="warning"
        :bordered="false"
        style="margin-bottom: 10px;"
      >
        {{ loadError }}
      </NAlert>

      <NScrollbar style="max-height: 68vh;" trigger="none">
        <div class="robot-info">
          <div class="tag-row">
            <NTag size="small" :bordered="false" :type="isOnline ? 'success' : 'default'">
              {{ isOnline ? '在线' : '离线' }}
            </NTag>
            <NTag size="small" :bordered="false" :type="isPaused ? 'warning' : 'info'">
              {{ isPaused ? '已暂停' : statusText }}
            </NTag>
            <NTag size="small" :bordered="false">电量 {{ showValue(battery, '%') }}</NTag>
            <NTag size="small" :bordered="false">速度 {{ showValue(speed, 'mm/s') }}</NTag>
            <NTag size="small" :bordered="false">{{ mapLabel }}</NTag>
          </div>

          <section class="info-section">
            <h4>AMR 基本信息</h4>
            <div class="info-grid">
              <div class="info-item"><span class="label">机器人名称</span><span class="value">{{ robotName }}</span></div>
              <div class="info-item"><span class="label">机器人编号</span><span class="value mono">{{ robotId || '-' }}</span></div>
              <div class="info-item"><span class="label">机型</span><span class="value">{{ typeName }}</span></div>
              <div class="info-item"><span class="label">类别</span><span class="value">{{ category }}</span></div>
              <div class="info-item"><span class="label">地图</span><span class="value">{{ mapLabel }}</span></div>
              <div class="info-item"><span class="label">导航方式</span><span class="value">{{ navType }}</span></div>
              <div class="info-item"><span class="label">IP 地址</span><span class="value mono">{{ robotIp }}</span></div>
              <div class="info-item"><span class="label">序列号</span><span class="value mono">{{ serialNo }}</span></div>
              <div class="info-item"><span class="label">设备型号</span><span class="value">{{ deviceModel }}</span></div>
              <div class="info-item"><span class="label">设备尺寸</span><span class="value mono">{{ dimensions }}</span></div>
              <div class="info-item"><span class="label">主控版本</span><span class="value mono">{{ mainVersion }}</span></div>
              <div class="info-item"><span class="label">任务状态</span><span class="value">{{ robotStatus.taskable || statusText }}</span></div>
            </div>
          </section>

          <section class="info-section">
            <h4>实时状态</h4>
            <div class="info-grid">
              <div class="info-item"><span class="label">在线状态</span><span class="value">{{ isOnline ? '在线' : '离线' }}</span></div>
              <div class="info-item"><span class="label">运行状态</span><span class="value">{{ statusText }}</span></div>
              <div class="info-item"><span class="label">告警</span><span class="value" :class="{ 'alarm-text': Boolean(alarmText) }">{{ alarmText || '-' }}</span></div>
              <div class="info-item"><span class="label">当前任务</span><span class="value mono">{{ currentTaskText || '-' }}</span></div>
              <div class="info-item"><span class="label">位置</span><span class="value mono">{{ positionText }}</span></div>
              <div class="info-item"><span class="label">电量</span><span class="value">{{ showValue(battery, '%') }}</span></div>
              <div class="info-item"><span class="label">速度</span><span class="value">{{ showValue(speed, ' mm/s') }}</span></div>
              <div class="info-item"><span class="label">暂停状态</span><span class="value">{{ isPaused ? '已暂停' : '运行中' }}</span></div>
              <div v-for="row in extraRows" :key="row.label" class="info-item">
                <span class="label">{{ row.label }}</span>
                <span class="value mono">{{ row.value }}</span>
              </div>
            </div>
            <div v-if="statusTags.length" class="status-tags">
              <NTag
                v-for="tag in statusTags"
                :key="tag.label"
                size="small"
                :bordered="false"
                type="info"
              >
                {{ tag.label }}：{{ tag.value }}
              </NTag>
            </div>
          </section>

          <section class="info-section">
            <h4>货架 / 载具 / 载格</h4>
            <div class="info-grid">
              <div v-for="row in shelfRows" :key="row.label" class="info-item">
                <span class="label">{{ row.label }}</span>
                <span class="value">{{ showValue(row.value) }}</span>
              </div>
              <div v-for="(row, index) in loadRows" :key="`load-${index}`" class="info-item">
                <span class="label">载货位 {{ index + 1 }}</span>
                <span class="value mono">ID {{ row.storageId }} / 状态 {{ row.status }}</span>
              </div>
              <div v-if="hasCtuBins" class="info-item">
                <span class="label">载格数</span>
                <span class="value">{{ ctuBins.total }}</span>
              </div>
              <div v-if="hasCtuBins" class="info-item">
                <span class="label">载格排号</span>
                <span class="value mono">{{ ctuBins.rows.map((bin) => bin.rowCount || bin.index).join(' / ') }}</span>
              </div>
            </div>
            <NText v-if="!hasShelfInfo" depth="3" style="font-size: 12px;">
              暂无货架 / 载具信息（可能为空载，或车辆未上报货架状态）。
            </NText>
          </section>

          <section v-if="versionList.length" class="info-section">
            <h4>版本信息</h4>
            <div class="info-grid">
              <div v-for="item in versionList" :key="item.key || item.label" class="info-item">
                <span class="label">{{ item.label || item.key }}</span>
                <span class="value mono">{{ item.value || '-' }}</span>
              </div>
            </div>
          </section>
        </div>
      </NScrollbar>
    </NSpin>

    <template #footer>
      <div class="footer-actions">
        <NButton size="small" secondary :loading="loading" @click="loadDetail">刷新</NButton>
        <NButton
          size="small"
          type="warning"
          :disabled="!isOnline || isPaused || Boolean(acting)"
          :loading="acting === 'pause'"
          @click="confirmPause(true)"
        >
          暂停
        </NButton>
        <NButton
          size="small"
          type="primary"
          :disabled="!isOnline || !isPaused || Boolean(acting)"
          :loading="acting === 'resume'"
          @click="confirmPause(false)"
        >
          继续
        </NButton>
        <NButton
          v-if="isLmr"
          size="small"
          type="warning"
          secondary
          :disabled="!isOnline || Boolean(acting)"
          :loading="acting === 'lift'"
          @click="confirmLift('lift')"
        >
          举起
        </NButton>
        <NButton
          v-if="isLmr"
          size="small"
          type="warning"
          secondary
          :disabled="!isOnline || Boolean(acting)"
          :loading="acting === 'lower'"
          @click="confirmLift('lower')"
        >
          放下
        </NButton>
        <NButton
          v-if="canCancelTask"
          size="small"
          type="error"
          secondary
          :disabled="Boolean(acting)"
          :loading="acting === 'cancel'"
          @click="confirmCancelTask"
        >
          取消任务
        </NButton>
        <NButton
          size="small"
          type="error"
          secondary
          :disabled="Boolean(acting)"
          :loading="acting === 'free'"
          @click="confirmFree"
        >
          释放
        </NButton>
        <NButton size="small" @click="visible = false">关闭</NButton>
      </div>
    </template>
  </NModal>
</template>

<style scoped>
.robot-info {
  padding: 2px 2px 6px;
}

.tag-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 12px;
}

.info-section {
  margin-bottom: 16px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--n-border-color, #eee);
}

.info-section:last-child {
  margin-bottom: 0;
  padding-bottom: 0;
  border-bottom: none;
}

.info-section h4 {
  margin: 0 0 8px;
  font-size: 14px;
  font-weight: 600;
}

.info-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 5px 16px;
}

.info-item {
  display: flex;
  gap: 8px;
  min-width: 0;
  font-size: 13px;
  line-height: 1.5;
}

.info-item .label {
  flex: 0 0 82px;
  color: var(--n-text-color-3, #666);
}

.info-item .value {
  flex: 1;
  min-width: 0;
  word-break: break-all;
}

.alarm-text {
  color: #ef4444;
  font-weight: 600;
}

.status-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}

.footer-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

:deep(.mono),
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

@media (max-width: 520px) {
  .info-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .info-item .label {
    flex-basis: 76px;
  }

  .footer-actions {
    justify-content: space-between;
  }
}
</style>
