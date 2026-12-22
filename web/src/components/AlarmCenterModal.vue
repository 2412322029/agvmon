<script setup>
/**
 * 告警中心（对应 MonitorClient 告警中心窗口）
 *
 * - 默认筛选当前地图 + 持续（Start）告警
 * - 支持地图 / 类型（模块）/ 等级 / 状态过滤与关键字搜索
 * - 确认：按当前条件重新过滤并按持续时长降序排列
 * - 重置：恢复默认筛选
 * - 清空：仅清本地告警表（不回写服务端）
 * - 时长每秒刷新；单击行选中并联动页面，双击行定位
 */
import {
  NButton, NDataTable, NInput, NModal, NPagination, NSelect, NSpace, NTag, NText,
  useDialog, useMessage,
} from 'naive-ui'
import { computed, h, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import {
  ALARM_MODULES,
  alarmDurationSeconds,
  alarmLevelLabel,
  alarmMatchesMap,
  alarmModuleLabel,
  alarmRowColor,
  alarmSourceText,
  alarmText,
  formatAlarmTime,
  formatDuration,
  isSeriousAlarm,
} from '@/composables/alarms.js'

const props = defineProps({
  show: { type: Boolean, default: false },
  mapCode: { type: String, default: '' },
  mapOptions: { type: Array, default: () => [] },
  selectedGuid: { type: String, default: '' },
})

const emit = defineEmits(['update:show', 'select', 'locate', 'cleared'])

const dialog = useDialog()
const message = useMessage()

const alarms = ref([])
const loading = ref(false)
const refreshing = ref(false)
const config = ref({ alarm_tip: 1, alarm_clear_time: 30 })
const nowSec = ref(Date.now() / 1000)
const lastUpdatedAt = ref('')
const sortByDuration = ref(false)
const requestSeq = ref(0)
const MOBILE_PAGE_SIZE = 20
const mobileFiltersExpanded = ref(false)
const currentPage = ref(1)
const mobileQuery = typeof window !== 'undefined'
  ? window.matchMedia('(max-width: 768px)')
  : null
const isMobile = ref(mobileQuery?.matches ?? false)
function syncMobileLayout() {
  isMobile.value = mobileQuery?.matches ?? false
  if (!isMobile.value) mobileFiltersExpanded.value = false
}

const filters = reactive({
  map: '',
  module: 0,
  status: 1,
  level: 0,
  keyword: '',
})

const STATUS_OPTIONS = [
  { value: 1, label: '持续' },
  { value: 0, label: '解除' },
  { value: -1, label: '全部状态' },
]
const LEVEL_OPTIONS = [
  { value: 0, label: '全部等级' },
  { value: 1, label: '严重' },
  { value: 2, label: '一般' },
]

const mapSelectOptions = computed(() => {
  const options = [{ label: '全部地图', value: '' }]
  const seen = new Set([''])
  for (const item of props.mapOptions || []) {
    const value = String(item?.value ?? '').toUpperCase()
    if (!value || seen.has(value)) continue
    seen.add(value)
    options.push({ label: item.label || value, value })
  }
  const current = String(props.mapCode || '').toUpperCase()
  if (current && !seen.has(current)) {
    options.push({ label: current, value: current })
  }
  for (const alarm of alarms.value) {
    const value = String(alarm?.map_code || '').toUpperCase()
    if (value && !seen.has(value)) {
      seen.add(value)
      options.push({ label: value, value })
    }
  }
  return options
})

const filteredAlarms = computed(() => {
  const mapFilter = String(filters.map || '').toUpperCase()
  const keyword = String(filters.keyword || '').trim().toLowerCase()
  const moduleFilter = Number(filters.module || 0)
  const levelFilter = Number(filters.level || 0)
  const statusFilter = Number(filters.status)
  const list = alarms.value.filter((alarm) => {
    if (mapFilter && String(alarm.map_code || '').toUpperCase() !== mapFilter) return false
    if (moduleFilter && Number(alarm.module || 0) !== moduleFilter) return false
    if (levelFilter && Number(alarm.level || 2) !== levelFilter) return false
    if (statusFilter !== -1 && Number(alarm.status) !== statusFilter) return false
    if (keyword) {
      const haystack = [
        alarm.map_code, alarm.source, alarm.device_id, alarm.carrier_id,
        alarm.main_type, alarm.sub_type, alarm.detail, alarm.param1, alarm.param2,
        alarm.tips, alarm.classification, alarm.guid,
      ].join(' ').toLowerCase()
      if (!haystack.includes(keyword)) return false
    }
    return true
  })
  if (sortByDuration.value) {
    list.sort(
      (a, b) =>
        alarmDurationSeconds(b, nowSec.value) - alarmDurationSeconds(a, nowSec.value),
    )
  }
  return list
})

const activeCount = computed(
  () => filteredAlarms.value.filter((item) => Number(item.status) === 1).length,
)

const advancedFilterCount = computed(
  () =>
    (Number(filters.module || 0) ? 1 : 0) +
    (Number(filters.level || 0) ? 1 : 0) +
    (String(filters.keyword || '').trim() ? 1 : 0),
)
const pageCount = computed(() =>
  Math.max(1, Math.ceil(filteredAlarms.value.length / MOBILE_PAGE_SIZE)),
)
const pagedAlarms = computed(() => {
  if (!isMobile.value) return filteredAlarms.value
  const start = (currentPage.value - 1) * MOBILE_PAGE_SIZE
  return filteredAlarms.value.slice(start, start + MOBILE_PAGE_SIZE)
})
const modalStyle = computed(() =>
  isMobile.value
    ? 'width: 96vw; max-width: 96vw; max-height: 92dvh; overflow: auto'
    : 'width: min(1240px, 96vw); max-width: 96vw',
)

watch(filteredAlarms, (list) => {
  const maxPage = Math.max(1, Math.ceil(list.length / MOBILE_PAGE_SIZE))
  if (currentPage.value > maxPage) currentPage.value = maxPage
})
watch(
  () => [filters.map, filters.module, filters.status, filters.level, filters.keyword, sortByDuration.value],
  () => {
    currentPage.value = 1
  },
)

function stopTimers() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = 0
  }
  if (tickTimer) {
    clearInterval(tickTimer)
    tickTimer = 0
  }
}

let pollTimer = 0
let tickTimer = 0

async function loadAlarms(options = {}) {
  const seq = ++requestSeq.value
  if (!options.silent) loading.value = true
  try {
    const resp = await fetch('/api/alarms/list?limit=1000')
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    const data = await resp.json()
    if (seq !== requestSeq.value) return
    if (Array.isArray(data?.alarms)) alarms.value = data.alarms
    if (data?.config && typeof data.config === 'object') config.value = data.config
    if (data?.server_time) nowSec.value = Number(data.server_time) || nowSec.value
    lastUpdatedAt.value = new Date().toLocaleTimeString('zh-CN')
  } catch (error) {
    if (!options.silent) message.error(`加载告警失败：${error.message}`)
  } finally {
    if (seq === requestSeq.value) loading.value = false
  }
}

async function refreshNow() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    const resp = await fetch('/api/alarms/refresh', { method: 'POST' })
    const data = await resp.json()
    if (Array.isArray(data?.alarms)) alarms.value = data.alarms
    if (data?.config && typeof data.config === 'object') config.value = data.config
    if (data?.server_time) nowSec.value = Number(data.server_time) || nowSec.value
    lastUpdatedAt.value = new Date().toLocaleTimeString('zh-CN')
  } catch (error) {
    message.error(`刷新告警失败：${error.message}`)
  } finally {
    refreshing.value = false
  }
}

function resetFilters() {
  filters.map = String(props.mapCode || '').toUpperCase()
  filters.module = 0
  filters.status = 1
  filters.level = 0
  filters.keyword = ''
  sortByDuration.value = false
  currentPage.value = 1
  mobileFiltersExpanded.value = false
  loadAlarms({ silent: true })
}

function confirmFilter() {
  sortByDuration.value = true
}

function clearAll() {
  dialog.warning({
    title: '清空告警',
    content: '仅清空本地告警列表，不会回写服务端告警状态。确认清空？',
    positiveText: '确认清空',
    negativeText: '取消',
    onPositiveClick: async () => {
      try {
        await fetch('/api/alarms/clear', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({}),
        })
        alarms.value = []
        emit('cleared')
        await loadAlarms({ silent: true })
      } catch (error) {
        message.error(`清空失败：${error.message}`)
      }
    },
  })
}

function showTips(row) {
  const tips = String(row.tips || '').trim()
  dialog.info({
    title: `处理建议 · ${alarmText(row)}`,
    content: tips || '平台未返回该告警的处理建议',
    positiveText: '知道了',
  })
}

function formatEnd(row) {
  if (Number(row.status) === 1) return '-'
  return formatAlarmTime(row.end_time) || '-'
}

const columns = computed(() => [
  {
    title: '地图',
    key: 'map_code',
    width: 76,
    render: (row) => row.map_code || '-',
  },
  {
    title: '类型',
    key: 'module_name',
    width: 92,
    render: (row) =>
      h(NTag, { size: 'tiny', bordered: false, type: 'info' }, {
        default: () => alarmModuleLabel(row.module),
      }),
  },
  {
    title: '状态',
    key: 'status',
    width: 78,
    render: (row) =>
      h(
        NTag,
        {
          size: 'tiny',
          bordered: false,
          type: Number(row.status) === 1 ? 'error' : 'default',
        },
        { default: () => row.status_text || (Number(row.status) === 1 ? '持续' : '解除') },
      ),
  },
  {
    title: '开始时间',
    key: 'start_time',
    width: 148,
    render: (row) => formatAlarmTime(row.start_time),
  },
  {
    title: '结束时间',
    key: 'end_time',
    width: 148,
    render: (row) => formatEnd(row),
  },
  {
    title: '持续时长',
    key: 'duration',
    width: 104,
    render: (row) => formatDuration(alarmDurationSeconds(row, nowSec.value)),
  },
  {
    title: '来源',
    key: 'source',
    width: 96,
    render: (row) => alarmSourceText(row),
  },
  {
    title: '载具',
    key: 'carrier_id',
    width: 82,
    render: (row) => row.carrier_id || '-',
  },
  {
    title: '主类型',
    key: 'main_type',
    width: 108,
    ellipsis: { tooltip: true },
    render: (row) => row.main_type || '-',
  },
  {
    title: '子类型',
    key: 'sub_type',
    width: 136,
    ellipsis: { tooltip: true },
    render: (row) => row.sub_type || '-',
  },
  {
    title: '描述',
    key: 'detail',
    width: 200,
    ellipsis: { tooltip: true },
    render: (row) => row.detail || '-',
  },
  {
    title: '参数',
    key: 'params',
    width: 140,
    ellipsis: { tooltip: true },
    render: (row) => {
      const parts = [row.param1, row.param2].filter(Boolean)
      return parts.length ? parts.join(' / ') : '-'
    },
  },
  {
    title: '处理建议',
    key: 'tips',
    width: 86,
    render: (row) => {
      if (!String(row.tips || '').trim()) return '-'
      return h(
        NButton,
        {
          size: 'tiny',
          secondary: true,
          type: 'primary',
          onClick: (event) => {
            event?.stopPropagation?.()
            showTips(row)
          },
        },
        { default: () => 'Tips' },
      )
    },
  },
])

function rowProps(row) {
  const selected = props.selectedGuid && row.guid === props.selectedGuid
  return {
    style: {
      cursor: 'pointer',
      color: alarmRowColor(row),
      background: selected
        ? 'rgba(56, 189, 248, 0.16)'
        : isSeriousAlarm(row)
          ? 'rgba(234, 31, 31, 0.05)'
          : undefined,
    },
    onClick: () => emit('select', row),
    onDblclick: () => {
      emit('locate', row)
      emit('update:show', false)
    },
  }
}

function startTimers() {
  stopTimers()
  tickTimer = setInterval(() => {
    nowSec.value += 1
  }, 1000)
  pollTimer = setInterval(() => {
    if (document.visibilityState === 'hidden') return
    loadAlarms({ silent: true })
  }, 1500)
}

function openModal() {
  filters.map = String(props.mapCode || '').toUpperCase()
  filters.module = 0
  filters.status = 1
  filters.level = 0
  filters.keyword = ''
  sortByDuration.value = false
  currentPage.value = 1
  mobileFiltersExpanded.value = false
  nowSec.value = Date.now() / 1000
  loadAlarms()
  startTimers()
}

watch(
  () => props.show,
  (visible) => {
    if (visible) openModal()
    else stopTimers()
  },
  { immediate: true },
)

onMounted(() => {
  mobileQuery?.addEventListener?.('change', syncMobileLayout)
})

onBeforeUnmount(() => {
  stopTimers()
  mobileQuery?.removeEventListener?.('change', syncMobileLayout)
})
</script>

<template>
  <NModal
    :show="show"
    preset="card"
    title="告警中心"
    :mask-closable="true"
    :style="modalStyle"
    class="alarm-center-modal"
    @update:show="(value) => emit('update:show', value)"
  >
    <template #header-extra>
      <NSpace align="center" size="small" :wrap="!isMobile">
        <NText depth="3" style="font-size: 12px">
          {{
            isMobile
              ? (config.mqtt_connected ? '已连接' : '轮询')
              : (config.mqtt_connected ? 'AMS 实时推送已连接' : 'AMS 实时推送未连接（平台轮询）')
          }}
        </NText>
        <NText v-if="!isMobile && lastUpdatedAt" depth="3" style="font-size: 12px">
          更新 {{ lastUpdatedAt }}
        </NText>
      </NSpace>
    </template>

    <div class="alarm-center-toolbar" :class="{ 'is-mobile': isMobile }">
      <NSelect
        v-model:value="filters.map"
        size="small"
        :options="mapSelectOptions"
        class="filter-map"
        style="width: 130px"
      />
      <NSelect
        v-model:value="filters.status"
        size="small"
        :options="STATUS_OPTIONS"
        class="filter-status"
        style="width: 138px"
      />
      <template v-if="!isMobile || mobileFiltersExpanded">
        <NSelect
          v-model:value="filters.module"
          size="small"
          :options="ALARM_MODULES"
          class="filter-module"
          style="width: 128px"
        />
        <NSelect
          v-model:value="filters.level"
          size="small"
          :options="LEVEL_OPTIONS"
          class="filter-level"
          style="width: 112px"
        />
        <NInput
          v-model:value="filters.keyword"
          size="small"
          clearable
          placeholder="搜索来源/类型/描述"
          class="filter-keyword"
          style="width: 190px"
        />
      </template>
      <NButton
        v-if="isMobile"
        size="small"
        secondary
        class="filter-toggle"
        @click="mobileFiltersExpanded = !mobileFiltersExpanded"
      >
        {{ mobileFiltersExpanded ? '收起筛选' : '显示更多' }}
        <template v-if="!mobileFiltersExpanded && advancedFilterCount">
          ({{ advancedFilterCount }})
        </template>
      </NButton>
      <NSpace size="small" class="toolbar-actions">
        <NButton size="small" type="primary" @click="confirmFilter">确认</NButton>
        <NButton size="small" @click="resetFilters">重置</NButton>
        <NButton size="small" type="error" secondary @click="clearAll">清空</NButton>
        <NButton size="small" :loading="refreshing" @click="refreshNow">刷新</NButton>
      </NSpace>
    </div>

    <div class="alarm-center-summary">
      <NSpace size="small" align="center" wrap>
        <NTag size="small" type="error" :bordered="false">持续 {{ activeCount }}</NTag>
        <NTag size="small" :bordered="false">当前筛选 {{ filteredAlarms.length }} 条</NTag>
        <NText v-if="!isMobile" depth="3" style="font-size: 12px">
          共缓存 {{ alarms.length }} 条（上限 1000）· 本地清理时长 {{ config.alarm_clear_time || 30 }} 分钟
        </NText>
      </NSpace>
    </div>

    <NDataTable
      :columns="columns"
      :data="pagedAlarms"
      :row-props="rowProps"
      :row-key="(row) => row.guid"
      :loading="loading"
      :pagination="false"
      size="small"
      :max-height="isMobile ? '46dvh' : 540"
      :scroll-x="1500"
      empty-text="当前筛选条件下没有告警"
    />

    <div v-if="isMobile" class="alarm-pager">
      <NText depth="3" style="font-size: 12px">
        第 {{ currentPage }} / {{ pageCount }} 页 · 共 {{ filteredAlarms.length }} 条
      </NText>
      <NPagination
        v-model:page="currentPage"
        :page-count="pageCount"
        :page-slot="4"
        size="small"
      />
    </div>

    <div v-if="!isMobile" class="alarm-center-hint">
      <NText depth="3" style="font-size: 12px">
        单击行选中并联动地图/设备；双击行定位（设备告警定位到设备，其他地图告警会切换地图）。
        严重告警行文字为红色，一般告警为灰色。
      </NText>
    </div>
  </NModal>
</template>

<style scoped>
.alarm-center-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.alarm-center-summary {
  margin-bottom: 8px;
}

.alarm-center-hint {
  margin-top: 8px;
}

.alarm-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 8px;
}

@media (max-width: 768px) {
  .alarm-center-toolbar {
    gap: 5px;
    margin-bottom: 5px;
  }

  .alarm-center-toolbar.is-mobile :deep(.n-select) {
    flex: 1 1 106px;
    width: auto !important;
    min-width: 0;
  }

  .alarm-center-toolbar.is-mobile :deep(.filter-keyword) {
    flex: 1 1 120px;
    width: auto !important;
    min-width: 0;
  }

  .alarm-center-toolbar.is-mobile .filter-toggle {
    flex: 0 0 auto;
  }

  .alarm-center-toolbar.is-mobile .toolbar-actions {
    flex: 1 1 100%;
    justify-content: space-between;
  }

  .alarm-center-toolbar.is-mobile .toolbar-actions :deep(.n-button) {
    flex: 1 1 0;
    min-width: 0;
    padding: 0 6px;
  }

  .alarm-center-summary {
    margin-bottom: 5px;
  }

  .alarm-pager {
    margin-top: 5px;
  }

  .alarm-pager :deep(.n-pagination) {
    max-width: 100%;
  }

  /* 移动端表格横向滚动，单元格不折行，避免每行被时间等字段撑成两行 */
  :deep(.n-data-table-th),
  :deep(.n-data-table-td) {
    white-space: nowrap;
  }
}
</style>