<script setup>
/**
 * 任务派发：对应 RCS Portal /portal/subSystem/rcs/control/taskDispatch。
 *
 * - 存储对象与搬运对象绑定解绑：/api/rcs_web/bind_storage_carrier
 * - 生成任务：/api/rcs_web/generate_task
 * - 任务类型来自 process 页面「项目关注」流程（value=英文 key，显示中文 name）
 * - 站点编号可从拓扑地图点选生成地码
 */
import {
  NButton, NCard, NIcon, NInput, NInputNumber, NSelect, NSpace, NTag, NText,
  useDialog, useMessage
} from 'naive-ui'
import { DownOutlined, UpOutlined } from '@vicons/antd'
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import SitePickerModal from '../components/SitePickerModal.vue'
import { normalizeGroundCode, parseGroundCode } from '../composables/agvTopology'
import { unlockScanAudio } from '../composables/scanAudio'

const DmCameraScanner = defineAsyncComponent(() => import('../components/DmCameraScanner.vue'))

const message = useMessage()
const dialog = useDialog()

// 手机端下拉不再启用输入过滤，避免点开就弹出键盘挡住选项
const mobileQuery = typeof window !== 'undefined'
  ? window.matchMedia('(max-width: 768px)')
  : null
const isMobileLayout = ref(mobileQuery?.matches ?? false)
function syncMobileLayout() {
  isMobileLayout.value = mobileQuery?.matches ?? false
}

const SLOT_CATEGORY_OPTIONS = [
  { label: '站点', value: 'SITE' },
  { label: '仓位', value: 'BIN' },
]
const CARRIER_CATEGORY_OPTIONS = [
  { label: '货架', value: 'POD' },
  { label: '托盘', value: 'PALLET' },
  { label: '料箱', value: 'BOX' },
  { label: '物料', value: 'MAT' },
]
const INVOKE_OPTIONS = [
  { label: '绑定', value: 'BIND' },
  { label: '解绑', value: 'UNBIND' },
  { label: '协同绑定', value: 'UNION_BIND' },
  { label: '协同解绑', value: 'UNION_UNBIND' },
]
const ROUTE_TYPE_OPTIONS = [
  { label: '站点编号', value: 'SITE' },
  { label: '仓位编号', value: 'STORAGE' },
  { label: '区域编号', value: 'ZONE' },
  { label: '载具编号', value: 'CARRIER' },
]
const DIR_OPTIONS = [
  { label: '0°', value: 0 },
  { label: '90°', value: 90 },
  { label: '180°', value: 180 },
  { label: '-90°', value: -90 },
  { label: '360°（自动）', value: 360 },
]

const bindForm = reactive({
  slotCategory: 'SITE',
  slotCode: '',
  carrierCategory: 'POD',
  carrierCode: '',
  carrierType: '',
  carrierDir: null,
  invoke: 'BIND',
})
const taskForm = reactive({
  taskType: '',
  routes: [{ type: 'SITE', code: '' }],
  robotCode: '',
  initPriority: null,
  extra: '',
})

const processes = ref([])
const loadingProcesses = ref(false)
const bindLoading = ref(false)
const taskLoading = ref(false)
const defaultMapCode = ref('')

const processOptions = computed(() =>
  processes.value.map((item) => ({ label: item.name || item.key, value: item.key })),
)
const selectedProcess = computed(
  () => processes.value.find((item) => item.key === taskForm.taskType) || null,
)
const slotHint = computed(() =>
  bindForm.slotCategory === 'SITE'
    ? '站点编号为地码，可从拓扑地图点选'
    : '仓位编号按现场仓位编码填写',
)

const pickerShow = ref(false)
const pickerTarget = ref('bind')
const pickerMapCode = ref('')
const pickerCode = ref('')

function openPicker(target) {
  pickerTarget.value = target
  pickerMapCode.value = defaultMapCode.value
  const index = Number(target)
  pickerCode.value = target === 'bind'
    ? bindForm.slotCode
    : (taskForm.routes[index]?.code || '')
  pickerShow.value = true
}

function onSiteSelected(payload) {
  if (pickerTarget.value === 'bind') {
    bindForm.slotCode = payload.code
    return
  }
  const index = Number(pickerTarget.value)
  if (Number.isInteger(index) && taskForm.routes[index]) {
    taskForm.routes[index].code = payload.code
  }
}

// 扫码获取地码：与地图选点共用同一套回填目标
const scanShow = ref(false)
const scanTarget = ref(null)
const bindAdvancedOpen = ref(false)
const taskAdvancedOpen = ref(false)

function openScan(target) {
  // 在点击（用户手势）里解锁提示音，弹窗是异步组件，等它挂载就来不及了
  unlockScanAudio()
  scanTarget.value = target
  scanShow.value = true
}

function onScanPicked(code) {
  const value = String(code || '').trim()
  if (!value) return
  if (scanTarget.value === 'bind') {
    bindForm.slotCode = bindForm.slotCategory === 'SITE'
      ? normalizeGroundCode(value)
      : value
    return
  }
  if (scanTarget.value === 'carrier') {
    bindForm.carrierCode = value
    return
  }
  const index = Number(scanTarget.value)
  if (Number.isInteger(index) && taskForm.routes[index]) {
    const route = taskForm.routes[index]
    route.code = route.type === 'SITE' ? normalizeGroundCode(value) : value
  }
}

function onScanDetected(payload) {
  const results = (payload.results || []).filter((item) => item?.data)
  const index = Number(scanTarget.value)
  const route = Number.isInteger(index) ? taskForm.routes[index] : null
  // 站点/绑定对象优先取能解析的地码；载具、搬运对象取扫码结果本身
  const preferGround = scanTarget.value === 'bind' || route?.type === 'SITE'
  const ground = preferGround ? results.find((item) => parseGroundCode(item.data).ok) : null
  const code = ground?.data || payload.text || results[0]?.data || ''
  onScanPicked(code)
  scanShow.value = false
}

async function loadProcesses(refresh = false) {
  loadingProcesses.value = true
  try {
    const suffix = refresh ? '?refresh=1' : ''
    const resp = await fetch(`/api/rcs_web/task_processes${suffix}`)
    const data = await resp.json()
    if (data?.success) {
      processes.value = Array.isArray(data.data) ? data.data : []
    } else {
      processes.value = []
      message.error(data?.message || '获取任务类型失败')
    }
  } catch (error) {
    processes.value = []
    message.error(`获取任务类型失败：${error.message}`)
  } finally {
    loadingProcesses.value = false
  }
}

async function loadDefaultMap() {
  try {
    const resp = await fetch('/api/rcms/get_config?keys=rcms.map_code')
    const data = await resp.json()
    defaultMapCode.value = String(data?.data?.['rcms.map_code'] ?? '').trim()
  } catch {
    defaultMapCode.value = ''
  }
}

onMounted(() => {
  loadProcesses()
  loadDefaultMap()
  mobileQuery?.addEventListener?.('change', syncMobileLayout)
})

onBeforeUnmount(() => {
  mobileQuery?.removeEventListener?.('change', syncMobileLayout)
})

function invokeLabel(value) {
  return INVOKE_OPTIONS.find((item) => item.value === value)?.label || value
}

function slotCategoryLabel(value) {
  return SLOT_CATEGORY_OPTIONS.find((item) => item.value === value)?.label || value
}

function carrierCategoryLabel(value) {
  return CARRIER_CATEGORY_OPTIONS.find((item) => item.value === value)?.label || value
}

function confirmBind() {
  if (!bindForm.slotCode.trim()) {
    message.warning('请填写存储对象编号')
    return
  }
  // 扫码/手填的 6 位地码补零到 RCS 4.x 的 7 位
  if (bindForm.slotCategory === 'SITE') {
    bindForm.slotCode = normalizeGroundCode(bindForm.slotCode.trim())
  }
  if (['BIND', 'UNION_BIND'].includes(bindForm.invoke) && !bindForm.carrierCode.trim()) {
    message.warning('绑定操作请填写搬运对象编号')
    return
  }
  const target = `${slotCategoryLabel(bindForm.slotCategory)} ${bindForm.slotCode}`
  const carrier = `${carrierCategoryLabel(bindForm.carrierCategory)} ${bindForm.carrierCode || '(空)'}`
  dialog.warning({
    title: `${invokeLabel(bindForm.invoke)}确认`,
    content: `确认对${target}执行「${invokeLabel(bindForm.invoke)}」，关联${carrier}？该操作会直接修改 RCS 的绑定关系。`,
    positiveText: '确认执行',
    negativeText: '取消',
    onPositiveClick: () => submitBind(),
  })
}

async function submitBind() {
  if (bindLoading.value) return
  bindLoading.value = true
  try {
    const body = {
      slot_category: bindForm.slotCategory,
      slot_code: bindForm.slotCategory === 'SITE'
        ? normalizeGroundCode(bindForm.slotCode.trim())
        : bindForm.slotCode.trim(),
      carrier_category: bindForm.carrierCategory,
      carrier_code: bindForm.carrierCode.trim(),
      carrier_type: bindForm.carrierType.trim(),
      carrier_dir: bindForm.carrierDir,
      invoke: bindForm.invoke,
    }
    const resp = await fetch('/api/rcs_web/bind_storage_carrier', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    const data = await resp.json()
    if (data?.success) {
      message.success(data.message || '已提交绑定解绑操作')
    } else {
      message.error(data?.message || '绑定解绑失败')
    }
  } catch (error) {
    message.error(`绑定解绑失败：${error.message}`)
  } finally {
    bindLoading.value = false
  }
}

function addRoute() {
  taskForm.routes.push({ type: 'SITE', code: '' })
}

function removeRoute(index) {
  if (taskForm.routes.length <= 1) return
  taskForm.routes.splice(index, 1)
}

function routeTypeLabel(value) {
  return ROUTE_TYPE_OPTIONS.find((item) => item.value === value)?.label || value
}

function parseExtra() {
  const text = taskForm.extra.trim()
  if (!text) return { ok: true, value: {} }
  try {
    const value = JSON.parse(text)
    if (!value || Array.isArray(value) || typeof value !== 'object') {
      return { ok: false, value: {} }
    }
    return { ok: true, value }
  } catch {
    return { ok: false, value: {} }
  }
}

function confirmGenerate() {
  if (!taskForm.taskType) {
    message.warning('请选择任务类型')
    return
  }
  for (let i = 0; i < taskForm.routes.length; i += 1) {
    const route = taskForm.routes[i]
    if (!route.type) {
      message.warning(`请选择第 ${i + 1} 条目标路线的类型`)
      return
    }
    if (!String(route.code || '').trim()) {
      message.warning(`请填写第 ${i + 1} 条目标路线的${routeTypeLabel(route.type)}`)
      return
    }
  }
  const extra = parseExtra()
  if (!extra.ok) {
    message.warning('自定义参数必须是 JSON 对象')
    return
  }
  const routes = taskForm.routes.map((route) => {
    const code = String(route.code).trim()
    return {
      type: route.type,
      code: route.type === 'SITE' ? normalizeGroundCode(code) : code,
    }
  })
  const name = selectedProcess.value?.name || taskForm.taskType
  const routeText = routes
    .map((route) => `${routeTypeLabel(route.type)} ${route.code}`)
    .join(' → ')
  dialog.warning({
    title: '确认生成任务',
    content: `任务类型：${name}（${taskForm.taskType}）\n目标路线：${routeText}${
      taskForm.robotCode.trim() ? `\n指定 AMR：${taskForm.robotCode.trim()}` : ''
    }${taskForm.extra.trim() ? `\n自定义：${taskForm.extra.trim()}` : ''}`,
    positiveText: '确认生成',
    negativeText: '取消',
    onPositiveClick: () => submitTask(routes, extra.value),
  })
}

async function submitTask(routes, extra) {
  if (taskLoading.value) return
  taskLoading.value = true
  try {
    const body = {
      task_type: taskForm.taskType,
      target_routes: routes,
      robot_code: taskForm.robotCode
        .split(/[,，\s]+/)
        .map((item) => item.trim())
        .filter(Boolean),
      init_priority: taskForm.initPriority,
      extra,
    }
    const resp = await fetch('/api/rcs_web/generate_task', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    const data = await resp.json()
    if (data?.success) {
      message.success(data.message || '任务已提交')
    } else {
      message.error(data?.message || '生成任务失败')
    }
  } catch (error) {
    message.error(`生成任务失败：${error.message}`)
  } finally {
    taskLoading.value = false
  }
}
</script>

<template>
  <div class="dispatch-page">
    <NCard :bordered="false" title="任务派发" size="small">
      <template #header-extra>
        <NTag size="small" :bordered="false" type="info">RCS 4.x</NTag>
      </template>

      <div class="dispatch-grid">
        <NCard size="small" class="dispatch-card">
          <template #header>
            <span class="card-title">存储对象与搬运对象绑定解绑</span>
          </template>

          <div class="form-grid">
            <div class="field">
              <NText depth="3" class="field-label">存储对象种类</NText>
              <NSelect v-model:value="bindForm.slotCategory" :options="SLOT_CATEGORY_OPTIONS" />
            </div>
            <div class="field">
              <NText depth="3" class="field-label">存储对象编号</NText>
              <div class="field-inline">
                <NInput
                  v-model:value="bindForm.slotCode"
                  placeholder="站点地码 / 仓位编号"
                  clearable
                />
                <NButton
                  v-if="bindForm.slotCategory === 'SITE'"
                  secondary
                  @click="openPicker('bind')"
                >
                  地图选点
                </NButton>
                <NButton
                  v-if="bindForm.slotCategory === 'SITE'"
                  secondary
                  @click="openScan('bind')"
                >
                  扫码
                </NButton>
              </div>
              <NText depth="3" class="field-hint">{{ slotHint }}</NText>
            </div>
            <div class="field">
              <NText depth="3" class="field-label">搬运对象种类</NText>
              <NSelect
                v-model:value="bindForm.carrierCategory"
                :options="CARRIER_CATEGORY_OPTIONS"
              />
            </div>
            <div class="field">
              <NText depth="3" class="field-label">搬运对象编号</NText>
              <div class="field-inline">
                <NInput
                  v-model:value="bindForm.carrierCode"
                  placeholder="货架 / 托盘 / 料箱 / 物料编号"
                  clearable
                />
                <NButton secondary @click="openScan('carrier')">扫码</NButton>
              </div>
            </div>
            <div class="field">
              <NText depth="3" class="field-label">绑定类型</NText>
              <NSelect v-model:value="bindForm.invoke" :options="INVOKE_OPTIONS" />
            </div>
            <div class="field field-full">
              <NButton
                quaternary
                size="small"
                class="advanced-toggle"
                @click="bindAdvancedOpen = !bindAdvancedOpen"
              >
                <template #icon>
                  <NIcon :component="bindAdvancedOpen ? UpOutlined : DownOutlined" />
                </template>
                {{ bindAdvancedOpen ? '收起高级选项' : '更多选项（搬运对象类型 / 角度）' }}
              </NButton>
            </div>
            <template v-if="bindAdvancedOpen">
              <div class="field">
                <NText depth="3" class="field-label">搬运对象类型</NText>
                <NInput v-model:value="bindForm.carrierType" placeholder="可选" clearable />
              </div>
              <div class="field">
                <NText depth="3" class="field-label">角度</NText>
                <NSelect
                  v-model:value="bindForm.carrierDir"
                  :options="DIR_OPTIONS"
                  placeholder="可选"
                  clearable
                />
              </div>
            </template>
          </div>

          <NText depth="3" class="form-hint">
            站点(SITE)通常绑定货架(POD)，仓位(BIN)通常绑定料箱(BOX)；解绑时搬运对象编号可留空。
          </NText>

          <NSpace justify="end" class="card-actions">
            <NButton type="primary" :loading="bindLoading" @click="confirmBind">
              执行{{ invokeLabel(bindForm.invoke) }}
            </NButton>
          </NSpace>
        </NCard>

        <NCard size="small" class="dispatch-card">
          <template #header>
            <span class="card-title">生成任务</span>
          </template>

          <div class="form-grid">
            <div class="field field-full">
              <div class="field-label-row">
                <NText depth="3" class="field-label required">任务类型（项目关注）</NText>
                <NButton
                  size="tiny"
                  quaternary
                  :loading="loadingProcesses"
                  @click="loadProcesses(true)"
                >
                  刷新缓存
                </NButton>
              </div>
              <NSelect
                v-model:value="taskForm.taskType"
                :options="processOptions"
                :loading="loadingProcesses"
                :filterable="!isMobileLayout"
                clearable
                placeholder="选择流程"
              />
              <NText depth="3" class="field-hint">
                <template v-if="selectedProcess">
                  显示：{{ selectedProcess.name }} · 提交值：{{ selectedProcess.key }}
                </template>
                <template v-else>任务类型取自 process 页面「项目关注」流程</template>
              </NText>
              <NText
                v-if="selectedProcess?.remarks"
                depth="3"
                class="field-hint process-remark"
              >{{ selectedProcess.remarks }}</NText>
            </div>

            <div class="field field-full">
              <NText depth="3" class="field-label required">目标路线</NText>
              <div
                v-for="(route, index) in taskForm.routes"
                :key="index"
                class="route-row"
              >
                <NSelect
                  v-model:value="route.type"
                  :options="ROUTE_TYPE_OPTIONS"
                  class="route-type"
                />
                <NInput
                  v-model:value="route.code"
                  class="route-code"
                  :placeholder="route.type === 'SITE' ? '站点编号（地码）' : '目标编号'"
                  clearable
                />
                <NButton
                  v-if="route.type === 'SITE'"
                  secondary
                  class="route-map"
                  @click="openPicker(index)"
                >
                  地图选点
                </NButton>
                <NButton
                  v-if="route.type === 'SITE' || route.type === 'CARRIER'"
                  secondary
                  class="route-map"
                  @click="openScan(index)"
                >
                  扫码
                </NButton>
                <NButton
                  quaternary
                  type="error"
                  class="route-remove"
                  :disabled="taskForm.routes.length <= 1"
                  @click="removeRoute(index)"
                >
                  删除
                </NButton>
              </div>
              <NButton dashed class="add-route" @click="addRoute">添加目标路线</NButton>
            </div>

            <div class="field field-full">
              <NButton
                quaternary
                size="small"
                class="advanced-toggle"
                @click="taskAdvancedOpen = !taskAdvancedOpen"
              >
                <template #icon>
                  <NIcon :component="taskAdvancedOpen ? UpOutlined : DownOutlined" />
                </template>
                {{ taskAdvancedOpen ? '收起高级选项' : '更多选项（指定 AMR / 优先级 / 自定义）' }}
              </NButton>
            </div>

            <template v-if="taskAdvancedOpen">
              <div class="field">
                <NText depth="3" class="field-label">指定 AMR（可选）</NText>
                <NInput
                  v-model:value="taskForm.robotCode"
                  placeholder="多个用逗号分隔（最多 4 个），留空由系统分配"
                  clearable
                />
              </div>
              <div class="field">
                <NText depth="3" class="field-label">初始优先级</NText>
                <NInputNumber
                  v-model:value="taskForm.initPriority"
                  placeholder="可选"
                  :min="0"
                  style="width: 100%"
                />
              </div>
              <div class="field field-full">
                <NText depth="3" class="field-label">自定义</NText>
                <NInput
                  v-model:value="taskForm.extra"
                  type="textarea"
                  :autosize="{ minRows: 2, maxRows: 6 }"
                  placeholder='可选，JSON 对象，如 {"angleInfo":{"type":"ABSOLUTE","code":"90"}}'
                />
              </div>
            </template>
          </div>

          <NSpace justify="end" class="card-actions">
            <NButton type="primary" :loading="taskLoading" @click="confirmGenerate">
              生成任务
            </NButton>
          </NSpace>
        </NCard>
      </div>
    </NCard>

    <SitePickerModal
      v-model:show="pickerShow"
      :map-code="pickerMapCode"
      :initial-code="pickerCode"
      @select="onSiteSelected"
    />

    <DmCameraScanner
      v-if="scanShow"
      v-model:show="scanShow"
      title="扫码获取编号"
      :formats="['DATA_MATRIX', 'QR_CODE']"
      @detected="onScanDetected"
    />
  </div>
</template>

<style scoped>
.dispatch-page {
  padding: 8px 12px 20px;
}

.advanced-toggle {
  justify-content: flex-start;
  padding-left: 0;
}

.dispatch-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr);
  gap: 14px;
  align-items: start;
}

.dispatch-card {
  background: rgba(125, 125, 125, 0.04);
}

.card-title {
  font-size: 14px;
  font-weight: 600;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.field-full {
  grid-column: 1 / -1;
}

.field-label-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.field-label {
  font-size: 12px;
}

.field-label.required::after {
  content: ' *';
  color: #d03050;
}

.field-hint {
  font-size: 11px;
  line-height: 1.4;
}

.process-remark {
  white-space: pre-line;
  opacity: 0.9;
}

.field-inline {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.field-inline :deep(.n-input) {
  flex: 1 1 auto;
  min-width: 0;
}

.field-inline :deep(.n-button) {
  flex: 0 0 auto;
}

.form-hint {
  display: block;
  margin-top: 10px;
  font-size: 11px;
  line-height: 1.5;
}

.card-actions {
  margin-top: 14px;
}

.route-row {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}

.route-type {
  width: 120px;
  flex: 0 0 auto;
}

.route-code {
  flex: 1 1 auto;
  min-width: 0;
}

.route-map,
.route-remove {
  flex: 0 0 auto;
}

.add-route {
  width: 100%;
}

@media (max-width: 1100px) {
  .dispatch-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 768px) {
  .dispatch-page {
    padding: 4px 6px 16px;
  }

  .form-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .route-row {
    flex-wrap: wrap;
  }

  .route-type {
    width: 100%;
  }

  .route-code {
    flex: 1 1 100%;
  }

  .field-inline :deep(.n-input) {
    flex: 1 1 100%;
  }

  .route-map,
  .route-remove {
    flex: 1 1 auto;
  }

  .dispatch-page :deep(.n-button) {
    min-height: 40px;
  }

  .field-inline {
    flex-wrap: wrap;
  }

  .field-inline :deep(.n-button) {
    flex: 1 1 0;
    width: auto;
  }

  .card-actions :deep(.n-button) {
    width: 100%;
  }
}
</style>