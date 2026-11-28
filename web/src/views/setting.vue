<template>
  <div class="setting-page">

    <!-- ── 客户端设置 ── -->
    <n-card size="small" title="客户端设置" :bordered="false">
      <div class="local-grid">
        <div class="local-item">
          <div class="local-info">
            <span class="local-label">主题</span>
            <span class="local-desc">深色 / 浅色主题</span>
          </div>
          <n-switch v-model:value="darkMode" @update:value="saveDarkMode" size="small">
            <template #checked>暗色</template>
            <template #unchecked>亮色</template>
          </n-switch>
        </div>
        <div class="local-item">
          <div class="local-info">
            <span class="local-label">背景图片</span>
            <span class="local-desc">关闭不影响其他客户端</span>
          </div>
          <n-switch v-model:value="hasCustomBg" size="small" />
        </div>
        <div class="local-item">
          <div class="local-info">
            <span class="local-label">时间偏移</span>
            <span class="local-desc">服务器时间 − 本地时间（秒）；服务器比本地快填正数。用于修正掉线时间判断</span>
          </div>
          <n-input-number v-model:value="timeOffsetSeconds" size="small" :step="1" style="width: 150px"
            @update:value="saveTimeOffset">
            <template #suffix>秒</template>
          </n-input-number>
        </div>
      </div>
    </n-card>

    <!-- ── 外观设置 ── -->
    <n-card size="small" title="外观设置" :bordered="false" style="margin-top:16px">
      <div class="bg-section">
        <div class="section-header">
          <span class="bg-label">自定义背景</span>
        </div>
        <div class="bg-body">
          <div class="bg-left">
            <div class="bg-preview-wrap" v-if="bgPreview || bgExists">
              <img :src="bgPreview || bgCurrentUrl" class="bg-preview" />
              <span class="bg-status" :class="{ 'is-new': bgPreview }">{{ bgPreview ? '待保存' : '已应用' }}</span>
            </div>
            <span v-if="!bgPreview && !bgExists" class="bg-hint">未设置</span>
            <n-button size="small" secondary @click="triggerFileInput">
              {{ bgExists ? '更换图片' : '选择图片' }}
            </n-button>
            <input ref="fileInputRef" type="file" accept="image/*" style="display:none" @change="onBgFileChange" />
          </div>
          <div class="bg-right" v-if="bgPreview || bgExists">
            <div class="slider-row">
              <span class="slider-label">前景透明度</span>
              <n-slider v-model:value="bgBodyOpacity" :min="0.5" :max="1" :step="0.05" class="slider-flex"
                @update:value="onBgSettingChange" />
              <span class="slider-val">{{ Math.round(bgBodyOpacity * 100) }}%</span>
            </div>
            <div class="slider-row">
              <span class="slider-label">滤镜效果</span>
              <n-select v-model:value="bgFilter" :options="filterOptions" size="small" style="width:85px;flex-shrink:0"
                @update:value="onBgSettingChange" />
              <template v-if="bgFilter !== 'none'">
                <n-slider v-model:value="bgFilterStrength" :min="filterStrengthMin" :max="filterStrengthMax"
                  :step="filterStrengthStep" class="slider-flex" @update:value="onBgSettingChange" />
                <span class="slider-val">{{ Math.round(bgFilterStrength) }}{{ filterStrengthUnit }}</span>
              </template>
            </div>
            <div class="bg-actions">
              <n-button v-if="bgExists" size="small" @click="resetBg" secondary>恢复默认</n-button>
              <n-button v-show="bgHasChanges()" size="small" @click="saveBg" type="primary"
                :loading="bgSaving">保存</n-button>
            </div>
          </div>
        </div>
      </div>

      <n-divider />
      <div class="accent-section">
        <div class="section-header">
          <span class="bg-label">强调色</span>
        </div>
        <n-space align="center" size="small" style="margin-top:8px" wrap>
          <button v-for="c in accentPresets" :key="c" class="accent-swatch" :class="{ active: accentColor === c }"
            :style="{ background: c }" @click="onAccentPick(c)" />
          <div class="accent-picker"> <n-color-picker :value="accentColor || undefined" @update:value="onAccentChange"
              size="small" /></div>

          <n-button v-if="accentColor !== accentSaved" size="small" type="primary" @click="saveAccent">保存</n-button>
          <n-button v-if="accentColor" size="small" secondary @click="resetAccent">重置</n-button>
        </n-space>
      </div>
    </n-card>

    <!-- ── 系统设置 ── -->
    <n-card size="small" title="系统设置" :bordered="false" style="margin-top:16px">
      <UpdateNotification />
      <template #header-extra>
        <n-space align="center" wrap>
          <n-text depth="3" style="font-size:12px;">v{{ currentVersion }}</n-text>
          <n-button size="small" @click="handleCheckUpdate" :loading="checkingUpdate" secondary>
            {{ checkingUpdate ? '检查中...' : '检查更新' }}
          </n-button>
          <n-button size="small" @click="reloadConfig" :loading="loading" secondary>重新加载</n-button>
          <span v-if="changedCount" class="pending-count">未保存 {{ changedCount }} 项</span>
          <n-tooltip v-if="!isLocalhost" trigger="hover">
            <template #trigger><n-button size="small" type="primary" disabled>保存全部</n-button></template>
            非本机不可修改配置
          </n-tooltip>
          <n-button v-else size="small" @click="saveAllConfig" type="primary" :loading="saving">保存全部</n-button>
        </n-space>
      </template>

      <n-collapse v-model:expanded-names="expandedNames">
        <n-collapse-item v-for="group in configGroups" :key="group.name" :name="group.name">
          <template #header>
            <div class="category-head">
              <span class="category-dot" :style="{ background: categoryColor(group.name) }" />
              <span class="section-title">{{ group.name }}</span>
              <span class="section-count">{{ group.subgroups.length }} 组 · {{ group.count }} 项</span>
            </div>
          </template>

          <n-collapse
            class="sub-collapse"
            :expanded-names="expandedSubNames[group.name] || []"
            @update:expanded-names="(names) => (expandedSubNames[group.name] = names)"
          >
            <n-collapse-item
              v-for="sub in group.subgroups"
              :key="sub.name"
              :name="sub.name"
              class="sub-section"
              :style="{ '--sub-title-color': categoryColor(group.name) }"
            >
              <template #header>
                <div class="sub-header">
                  <div class="sub-heading">
                    <span class="sub-title">{{ sub.name }}</span>
                    <span class="sub-count">{{ sub.fields.length }}</span>
                  </div>
                  <span v-if="sub.desc" class="sub-desc">{{ sub.desc }}</span>
                </div>
              </template>

              <div class="sub-fields">
                <div v-for="field in sub.fields" :key="field.key" class="field-block"
                  :class="{ 'is-modified': isFieldModified(field.key) }">
                  <div class="field-head">
                    <div class="field-title">
                      <span class="field-label">{{ metaOf(field.key).label }}</span>
                      <span v-if="isFieldModified(field.key)" class="modified-badge">未保存</span>
                      <code class="field-key">{{ field.key }}</code>
                    </div>
                    <div class="field-help">
                      <div class="field-desc" v-if="metaOf(field.key).desc">{{ metaOf(field.key).desc }}</div>
                      <div class="field-hint" v-if="metaOf(field.key).hint">{{ metaOf(field.key).hint }}</div>
                    </div>
                  </div>

                  <div class="field-control">
                    <!-- 布尔 -->
                    <n-switch v-if="field.type === 'bool'" v-model:value="editData[field.key]" size="small"
                      :disabled="!isLocalhost">
                      <template #checked>on</template>
                      <template #unchecked>off</template>
                    </n-switch>

                    <!-- 整数 -->
                    <n-input-number v-else-if="field.type === 'int'" v-model:value="editData[field.key]" size="small"
                      style="width:100%" :disabled="!isLocalhost" />

                    <!-- 浮点数 -->
                    <n-input-number v-else-if="field.type === 'float'" v-model:value="editData[field.key]" size="small"
                      :step="0.1" style="width:100%" :disabled="!isLocalhost" />

                    <!-- 列表 -->
                    <div v-else-if="field.type === 'list'" class="list-editor">
                      <div v-for="(item, idx) in editData[field.key]" :key="idx" class="list-row">
                        <n-input v-if="field.itemType === 'str'" v-model:value="editData[field.key][idx]" size="small"
                          style="flex:1" :disabled="!isLocalhost" />
                        <n-input-number v-else-if="field.itemType === 'number'" v-model:value="editData[field.key][idx]"
                          size="small" style="flex:1" :disabled="!isLocalhost" />
                        <n-input v-else v-model:value="editData[field.key][idx]" size="small" style="flex:1"
                          :disabled="!isLocalhost" />
                        <n-button v-if="isLocalhost" size="tiny" circle secondary
                          @click="removeListItem(field.key, idx)" :disabled="editData[field.key].length <= 1">
                          <template #icon><n-icon>
                              <RemoveOutline />
                            </n-icon></template>
                        </n-button>
                      </div>
                      <n-button v-if="isLocalhost" size="tiny" dashed @click="addListItem(field.key, field.itemType)">
                        <template #icon><n-icon>
                            <AddOutline />
                          </n-icon></template>
                        添加
                      </n-button>
                    </div>

                    <!-- 实时数据源 -->
                    <n-select v-else-if="field.key === 'realtime.source'" v-model:value="editData[field.key]"
                      :options="realtimeSourceOptions" size="small" style="width:100%" :disabled="!isLocalhost" />

                    <!-- 字符串 -->
                    <n-input v-else-if="field.type === 'str'" v-model:value="editData[field.key]" size="small"
                      :disabled="!isLocalhost" />

                    <!-- 对象 / 其他 → JSON textarea -->
                    <n-input v-else v-model:value="editData[field.key]" type="textarea" size="small"
                      :autosize="{ minRows: 2, maxRows: 4 }" style="font-family: monospace;" :disabled="!isLocalhost" />
                  </div>
                </div>
              </div>
            </n-collapse-item>
          </n-collapse>
        </n-collapse-item>
      </n-collapse>

      <div class="restart-row">
        <n-alert type="info" size="small" class="restart-alert">修改需重启服务后生效</n-alert>
        <n-button size="small" type="warning" secondary :loading="restartPending" @click="confirmRestart">
          {{ restartPending ? '重启中…' : '重启服务' }}
        </n-button>
      </div>
      <div v-if="restartHint" class="restart-hint">{{ restartHint }}</div>
    </n-card>

    <!-- 确认变更模态框 -->
    <n-modal v-model:show="showChangesModal" preset="card" title="确认保存" style="max-width:520px">
      <n-descriptions label-placement="left" :column="1" size="small" class="diff-desc">
        <n-descriptions-item v-for="change in changesData" :key="change.key"
          :label="metaOf(change.key).label || change.key">
          <span class="old-val">{{ formatValue(change.old) }}</span>
          <n-icon size="14" name="arrow-right" />
          <span class="new-val">{{ formatValue(change.new) }}</span>
        </n-descriptions-item>
      </n-descriptions>
      <template #footer>
        <n-space justify="end">
          <n-button size="small" @click="cancelSave">取消</n-button>
          <n-button size="small" @click="confirmSave" type="primary">确认</n-button>
        </n-space>
      </template>
    </n-modal>
  </div>
</template>

<script setup>
import { AddOutline, RemoveOutline } from '@vicons/ionicons5'
import {
  NAlert, NButton, NCard, NCollapse, NCollapseItem, NColorPicker,
  NDescriptions, NDescriptionsItem, NDivider,
  NIcon,
  NInput, NInputNumber, NModal, NSelect, NSlider, NSpace, NSwitch, NText, NTooltip,
  useDialog, useMessage
} from 'naive-ui'
import { computed, inject, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import UpdateNotification from '../components/UpdateNotification.vue'
import { applyBodyBg, resetBodyBg } from '../composables/bg'
import { useAccentColor } from '../composables/theme'
import { useTimeOffset } from '../composables/timeOffset'
import { useUpdate } from '../composables/useUpdate'

const { currentVersion, checkForUpdates } = useUpdate()

const checkingUpdate = ref(false)

async function handleCheckUpdate() {
  checkingUpdate.value = true
  try {
    await checkForUpdates()
  } finally {
    checkingUpdate.value = false
  }
}

const { accentColor, setAccent, resetAccent: resetAccentColor } = useAccentColor()
const accentSaved = ref('')

const accentPresets = [
  '#18a058', '#2080f0', '#e04040', '#f0a020', '#8b5cf6',
  '#ec4899', '#14b8a6', '#6366f1', '#d946ef', '#0ea5e9',
]

const isCustomAccent = computed(() => accentColor.value && !accentPresets.includes(accentColor.value))

function onAccentPick(v) { setAccent(v) }
function onAccentChange(v) { setAccent(v) }
function resetAccent() { resetAccentColor() }

async function saveAccent() {
  try {
    await fetch('/api/util/background/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ accent_color: accentColor.value }),
    })
    accentSaved.value = accentColor.value
    message.success('强调色已保存')
  } catch { message.error('保存失败') }
}

const message = useMessage()
const dialog = useDialog()

// ── 远程重启服务（/api/util/restart） ──
const restartPending = ref(false)
const restartHint = ref('')
let restartPollTimer = null

function confirmRestart() {
  dialog.warning({
    title: '重启服务',
    content: '确定要重启 AGVmon 服务吗？重启期间页面将短暂无法访问（约 10 秒左右），恢复后自动重新加载配置。',
    positiveText: '确认重启',
    negativeText: '取消',
    onPositiveClick: () => doRestart(),
  })
}

async function doRestart() {
  if (restartPending.value) return
  restartPending.value = true
  restartHint.value = '正在发送重启指令…'
  try {
    const resp = await fetch('/api/util/restart', { method: 'POST' })
    const data = await resp.json()
    if (data.status !== 'restarting') {
      restartPending.value = false
      restartHint.value = ''
      message.error(data.message || data.detail || '重启失败')
      return
    }
  } catch {
    // 服务可能已立即退出，视为重启已开始，继续等待恢复
  }
  restartHint.value = '服务重启中，等待恢复…'
  const startedAt = Date.now()
  restartPollTimer = setInterval(async () => {
    if (Date.now() - startedAt > 90000) {
      clearInterval(restartPollTimer)
      restartPending.value = false
      restartHint.value = ''
      message.error('等待超时：服务未在 90 秒内恢复，请检查服务端日志')
      return
    }
    try {
      const r = await fetch('/api/util/system', { cache: 'no-store' })
      if (r.ok) {
        clearInterval(restartPollTimer)
        restartPending.value = false
        restartHint.value = ''
        message.success('服务已重启')
        loadConfig() // 重启后重新拉取配置（展示文件中的持久值）
      }
    } catch { /* 重启中，继续等待 */ }
  }, 2000)
}

onUnmounted(() => clearInterval(restartPollTimer))

const loading = ref(false)
const saving = ref(false)
const showChangesModal = ref(false)
const changesData = ref([])
const editData = reactive({})
const originalData = ref({})
const expandedNames = ref([])
// 二级分类折叠状态：{ 一级分类名: [二级分类名, ...] }
const expandedSubNames = reactive({})

// ── 本机检测 ──
const isLocalhost = ['localhost', '127.0.0.1', '::1'].includes(window.location.hostname)

// ── 主题 ──
const darkMode = inject('darkMode', ref(localStorage.getItem('dark_mode') === 'true'))
function saveDarkMode(v) { localStorage.setItem('dark_mode', v) }

// ── 客户端时间偏移（服务器时间 - 本地时间，秒） ──
const { timeOffsetSeconds, setTimeOffset } = useTimeOffset()
function saveTimeOffset(value) { setTimeOffset(value) }

// ── 自定义背景 ──
const bgPreview = ref('')
const bgFile = ref(null)
const fileInputRef = ref(null)
const hasCustomBg = ref(localStorage.getItem('has_custom_bg') === '1')
const bgExists = ref(false)  // whether server has a custom background image
const bgCacheKey = ref(Date.now())
const bgCurrentUrl = computed(() => '/api/util/background?' + bgCacheKey.value)
function refreshBgPreview() { bgCacheKey.value = Date.now() }
const bgBodyOpacity = ref(1)
const bgFilter = ref('none')
const bgFilterStrength = ref(0)
const bgSaving = ref(false)
const bgSettingsSaved = ref({ body_opacity: 1, filter: 'none', strength: 0 })

const FILTER_META = {
  blur: { min: 1, max: 20, step: 1, unit: 'px' },
  grayscale: { min: 10, max: 100, step: 5, unit: '%' },
  sepia: { min: 10, max: 100, step: 5, unit: '%' },
  brightness: { min: 10, max: 100, step: 5, unit: '%' },
  contrast: { min: 50, max: 200, step: 5, unit: '%' },
  saturate: { min: 0, max: 100, step: 5, unit: '%' },
}

const filterStrengthMin = computed(() => FILTER_META[bgFilter.value]?.min ?? 0)
const filterStrengthMax = computed(() => FILTER_META[bgFilter.value]?.max ?? 100)
const filterStrengthStep = computed(() => FILTER_META[bgFilter.value]?.step ?? 5)
const filterStrengthUnit = computed(() => FILTER_META[bgFilter.value]?.unit ?? '%')

function bgHasChanges() {
  return bgPreview.value
    || bgBodyOpacity.value !== bgSettingsSaved.value.body_opacity
    || bgFilter.value !== bgSettingsSaved.value.filter
    || bgFilterStrength.value !== bgSettingsSaved.value.strength
    || accentColor.value !== accentSaved.value
}

function triggerFileInput() { fileInputRef.value?.click() }

const realtimeSourceOptions = [
  { label: 'EXMQ（RCS 4.x MQTT）', value: 'exmq' },
  { label: 'ZeroMQ（仅兼容旧 RCS 3.x）', value: 'zeromq' },
]

const filterOptions = [
  { label: '无', value: 'none' },
  { label: '模糊', value: 'blur' },
  { label: '灰度', value: 'grayscale' },
  { label: '复古', value: 'sepia' },
  { label: '暗调', value: 'brightness' },
  { label: '高对比', value: 'contrast' },
  { label: '饱和', value: 'saturate' },
]

function onBgSettingChange() {
  if (hasCustomBg.value) applyBodyBg({ body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value })
}

function onBgFileChange(e) {
  const file = e.target.files?.[0]
  if (!file) return
  bgFile.value = file
  const reader = new FileReader()
  reader.onload = () => { bgPreview.value = reader.result }
  reader.readAsDataURL(file)
}

async function saveBg() {
  bgSaving.value = true
  try {
    // 有新图片则上传
    if (bgFile.value) {
      const form = new FormData()
      form.append('file', bgFile.value)
      const res = await fetch('/api/util/background', { method: 'POST', body: form })
      if (!res.ok) { message.error('上传失败'); return }
      bgFile.value = null
    }
    // 保存设置
    await fetch('/api/util/background/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value, accent_color: accentColor.value }),
    })
    localStorage.setItem('has_custom_bg', '1')
    hasCustomBg.value = true
    bgExists.value = true
    bgPreview.value = ''
    bgFile.value = null
    refreshBgPreview()
    bgSettingsSaved.value = { body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value }
    accentSaved.value = accentColor.value
    applyBodyBg({ body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value }, { bustCache: true })
    message.success('背景已保存')
  } catch (e) {
    message.error('保存失败: ' + e.message)
  } finally {
    bgSaving.value = false
  }
}
watch(hasCustomBg, (v) => {
  localStorage.setItem('has_custom_bg', v ? '1' : '0')
  if (v) {
    applyBodyBg({ body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value })
  } else {
    resetBodyBg()
  }
})
async function resetBg() {
  try {
    await fetch('/api/util/background', { method: 'DELETE' })
    // 同时重置服务器端背景设置（保留强调色）
    await fetch('/api/util/background/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ body_opacity: 1, filter: 'none', strength: 0 }),
    })
    resetBodyBg()
    hasCustomBg.value = false
    bgExists.value = false
    bgPreview.value = ''
    bgFile.value = null
    bgBodyOpacity.value = 1
    bgFilter.value = 'none'
    bgFilterStrength.value = 0
    bgSettingsSaved.value = { body_opacity: 1, filter: 'none', strength: 0 }
    message.success('已恢复默认背景')
  } catch (e) {
    message.error('操作失败')
  }
}

// ── 字段元数据 ──────────────────────────────────────────────
const FIELD_META = {
  'log_level': { label: '日志级别', desc: 'Python logging 输出等级', hint: 'DEBUG / INFO / WARNING / ERROR' },
  'zmq_auto': { label: '实时数据自动启停', desc: '有 WebSocket 连接时自动启动实时数据源（EXMQ），无连接超时后自动停止' },
  'zmq_auto_kill_timedelta': { label: '自动停止延迟', desc: '所有 WebSocket 断开后等待此分钟数，再终止实时数据进程' },
  'realtime.source': { label: '实时数据源', desc: 'RCS 4.x 使用 EXMQ；ZeroMQ 仅用于兼容旧 3.x 系统', hint: 'exmq / zeromq' },
  'EXMQ.host': { label: 'EXMQ 地址', desc: 'EXMQ MQTT broker 的主机名或 IP' },
  'EXMQ.port': { label: 'EXMQ 端口', desc: 'EXMQ MQTT broker 端口', hint: '默认 32106' },
  'EXMQ.username': { label: 'EXMQ 用户名', desc: 'MQTT 登录用户名' },
  'EXMQ.password': { label: 'EXMQ 密码', desc: 'MQTT 登录密码，非本机访问时隐藏' },
  'EXMQ.topic': { label: 'EXMQ 订阅主题', desc: '机器人状态 topic 通配符', hint: 'pubmsg/amr/#' },

  'rcms.host': { label: 'RCS 4.x Portal 地址', desc: 'RCS 4.x 统一登录地址，如 https://host/portal/', hint: 'http(s)://host[:port]' },
  'rcms.wcs_rest_api': { label: 'WCS REST API', desc: '旧 WCS 仓储控制系统接口地址（扩展工具使用）', hint: 'http(s)://host:port' },
  'rcms.wcs_log_base': { label: 'WCS 日志服务', desc: '旧 WCS 日志查询服务地址（扩展工具使用）', hint: 'http(s)://host:port' },
  'rcms.map_code': { label: '默认地图代码', desc: '首页/地图监控默认加载的地图，如 BB' },
  'rcms.monitor_udp_enabled': { label: '封锁区 UDP 采样', desc: 'EXMQ 实时数据不含封锁区；启用后由实时进程周期性通过 UDP 采集封锁区，用于地图监控显示红色封锁区域' },
  'rcms.monitor_udp_host': { label: '封锁区 UDP 地址', desc: 'RCS 监控服务地址（UDP RCS$ 报文的来源），通常是 RCS 服务器 IP', hint: '如 192.168.6.24' },
  'rcms.monitor_udp_port': { label: '封锁区 UDP 端口', desc: 'RCS 监控服务注册端口', hint: '默认 8990' },
  'rcms.monitor_udp_interval': { label: '封锁区采样间隔', desc: '使用 EXMQ 实时数据时，每隔多少秒通过 UDP 采样一次封锁区；连续收不到报文时按指数退避，最长 120 秒；其余时间不再常驻监听', hint: '单位：秒，默认 15' },
  'rcms.username': { label: 'RCS 4.x 用户名', desc: '登录 RCS Portal 的账号' },
  'rcms.password': { label: 'RCS 4.x 密码', desc: '登录 RCS Portal 的密码，非本机访问时隐藏' },

  'redis.host': { label: 'Redis 地址', desc: 'Redis 服务器 IP 或主机名' },
  'redis.port': { label: 'Redis 端口', desc: 'Redis 服务器端口号', hint: '1-65535' },
  'redis.db': { label: 'Redis 数据库', desc: 'Redis 逻辑数据库编号', hint: '0-15' },

  'web.host': { label: '监听地址', desc: 'uvicorn 绑定的 IP 地址', hint: '0.0.0.0 所有网卡 / 127.0.0.1 仅本机' },
  'web.port': { label: 'Web 端口', desc: 'FastAPI 服务端口', hint: '1-65535' },
  'web.workers': { label: '工作进程数', desc: 'uvicorn worker 数量，超过一个会有多进程数据不一致问题', hint: '建议 1-4' },

  'agv.usernames': { label: 'AGV SSH 用户名', desc: 'SSH 连接 AGV 小车时依次尝试的用户名列表' },
  'agv.passwords': { label: 'AGV SSH 密码', desc: 'SSH 连接 AGV 小车时依次尝试的密码列表，非本机隐藏' },

  'agvlog.parser': { label: 'AGV 日志解析器', desc: '默认Python的解析实现、跨平台；exe: 备选实现，调用原 parsezlib_2_7_8.exe（仅 Windows 携带，Linux 包不含该文件且自动回退 Python 实现）', hint: 'python / exe' },

  'restart.allowed_hosts': { label: '重启白名单 IP', desc: '允许远程重启服务的来源 IP 列表；为空时仅本机可重启，本机始终允许。反向代理场景来源是代理 IP，需把代理 IP 加入白名单', hint: '如 192.168.1.100' },

  'webshell.enabled': { label: '启用 Web Shell', desc: '关闭后隐藏前端菜单并拒绝所有连接' },
  'webshell.allowed_hosts': { label: '允许访问的 IP', desc: 'Web Shell 访问白名单' },
  'webshell.max_sessions': { label: '最大并发会话', desc: '同一时间允许的最大 Web Shell 会话数' },
  'webshell.buffer_size_kb': { label: '缓冲区大小(KB)', desc: '终端输出历史缓冲区，刷新页面时回放' },
  'webshell.disconnect_timeout': { label: '断连超时(秒)', desc: '断开后保留进程的时间，期间刷新页面可恢复' },
  'webshell.cols': { label: '终端列宽', desc: '默认 PTY 列数' },
  'webshell.rows': { label: '终端行高', desc: '默认 PTY 行数' },

  'tcp_client.max_sessions': { label: '最大会话数', desc: '同时保留的 TCP 调试会话数上限，超出后需先删除不用的会话' },
  'tcp_client.max_log_entries': { label: '收发记录上限', desc: '每个会话保留的收发记录条数，超出后丢弃最旧的记录' },
  'tcp_client.max_preview_bytes': { label: '单条预览字节数', desc: '每条记录最多展示/解码的字节数，超出部分不显示' },
  'tcp_client.connect_timeout': { label: '连接超时(秒)', desc: '建立 TCP 连接的最长等待时间' },
  'tcp_client.reconnect_delay': { label: '重连间隔(秒)', desc: '开启自动重连后，两次重连之间的等待时间' },
  'tcp_client.allow_hosts': { label: '允许连接的主机', desc: '白名单，留空表示不限制；非空时只能连接列表内主机' },

  'user_script.enabled': { label: '启用用户脚本', desc: '关闭后用户脚本接口一律返回 403' },
  'user_script.allow_remote': { label: '允许远程调用', desc: '默认仅允许本机调用；开启后非本机调用必须携带正确的 API Key' },
  'user_script.api_key': { label: 'API Key', desc: '远程调用时校验的请求头 X-API-Key，留空表示拒绝一切远程调用' },
  'user_script.timeout_ms': { label: '执行超时(ms)', desc: '单次脚本执行的墙钟超时，超时直接终止子进程', hint: '50 - 60000' },
  'user_script.max_memory_mb': { label: '内存上限(MB)', desc: 'Lua 解释器可分配的内存硬上限', hint: '8 - 1024' },
  'user_script.max_payload_kb': { label: '请求体上限(KB)', desc: '提交脚本时请求体（含源码）的体积上限', hint: '1 - 8192' },
  'user_script.max_script_kb': { label: '脚本大小上限(KB)', desc: '单个脚本源码的体积上限', hint: '1 - 2048' },
  'user_script.max_result_kb': { label: '结果大小上限(KB)', desc: '返回结果 JSON 的体积上限', hint: '1 - 8192' },
  'user_script.max_log_lines': { label: '日志行数上限', desc: '单次执行保留的 print / console 日志行数', hint: '1 - 2000' },
  'user_script.max_concurrency': { label: '最大并发执行数', desc: '同时运行的脚本数上限，超出直接拒绝请求', hint: '1 - 32' },
  'user_script.max_depth': { label: '结果嵌套深度上限', desc: '结果 JSON 的最大嵌套层级，防止爆栈', hint: '4 - 256' },
  'user_script.max_nodes': { label: '结果节点数上限', desc: '结果 JSON 的最大节点数，防止超大表', hint: '100 - 2000000' },

  'user_script.http.enabled': { label: '启用脚本 HTTP', desc: '关闭后脚本里的 http.get / http.post 一律失败' },
  'user_script.http.allowed_hosts': { label: 'HTTP 主机白名单', desc: '留空表示不限制；支持 *.example.com 通配（不含裸域）' },
  'user_script.http.blocked_hosts': { label: 'HTTP 主机黑名单', desc: '优先级高于白名单，命中的主机一律拒绝' },
  'user_script.http.allow_private_hosts': { label: '允许访问内网地址', desc: '默认禁止内网/回环/链路本地地址（防 SSRF），访问内网接口需开启' },
  'user_script.http.timeout_ms': { label: 'HTTP 超时(ms)', desc: '单次外部 HTTP 请求超时，整体仍受执行超时约束', hint: '100 - 60000' },
  'user_script.http.max_request_kb': { label: 'HTTP 请求体上限(KB)', desc: '单次脚本 HTTP 请求体大小上限', hint: '1 - 8192' },
  'user_script.http.max_response_kb': { label: 'HTTP 响应体上限(KB)', desc: '单次脚本 HTTP 响应体大小上限', hint: '1 - 8192' },
  'user_script.http.max_requests_per_run': { label: '单次执行请求数', desc: '一次脚本执行中最多发起的 HTTP 请求数', hint: '1 - 64' },
  'user_script.http.max_redirects': { label: '最大重定向次数', desc: '跟随 HTTP 重定向的最大跳数', hint: '0 - 10' },
  'user_script.http.user_agent': { label: 'User-Agent', desc: '脚本 HTTP 请求使用的 User-Agent 头' },

  'chat.expire_days': { label: '消息保留天数', desc: '聊天记录在 Redis 中的 TTL 天数' },

  'update.update_url': { label: '更新服务器地址', desc: 'AGVmon 更新服务器 URL', hint: 'http(s)://host:port' },
  'update.channel': { label: '更新通道', desc: 'stable 正式版 / beta 测试版', hint: 'stable / beta' },
  'update.auto_check': { label: '自动检查更新', desc: '启动时自动检查是否有新版本' },
  'update.check_interval_hours': { label: '检查间隔(小时)', desc: '自动检查更新的时间间隔' },
}

// 旧 RCS 3.x / 重复配置不在设置页展示（仍保留在 config.toml，避免误改）
const HIDDEN_CONFIG_KEYS = new Set([
  'fake',               // 旧 3.x 模拟数据开关
  'test',               // 旧 WCS 联调开关
  'rcms.hash',          // 4.x Portal 登录固定使用 SHA-256 / SHA-512
  'rcms.rcms_rest_api', // 与 rcms.host 重复，4.x 统一走 Portal 地址
])

// ── 分类 ──────────────────────────────────────────────────
// 一级分类：不再按 config.toml 每个 section 展开，归并为 3 个大类
const SECTION_CATEGORY = {
  rcms: 'RCS 4.x 连接',
  realtime: 'RCS 4.x 连接',
  EXMQ: 'RCS 4.x 连接',
  web: '服务与运行',
  redis: '服务与运行',
  restart: '服务与运行',
  update: '服务与运行',
  agvlog: '服务与运行',
  '': '服务与运行',
  agv: '工具与扩展',
  webshell: '工具与扩展',
  tcp_client: '工具与扩展',
  user_script: '工具与扩展',
  chat: '工具与扩展',
}
// 个别字段虽然位于 [rcms]，但属于独立扩展系统
const KEY_CATEGORY = {
  'rcms.wcs_rest_api': '工具与扩展',
  'rcms.wcs_log_base': '工具与扩展',
  'zmq_auto': 'RCS 4.x 连接',
  'zmq_auto_kill_timedelta': 'RCS 4.x 连接',
}
const CATEGORY_ORDER = ['RCS 4.x 连接', '服务与运行', '工具与扩展', '其他']
// 一级分类色用于圆点与二级分类标题，二级标题与一级标题形成明显区分
const CATEGORY_COLORS = {
  'RCS 4.x 连接': '#2080f0',
  '服务与运行': '#18a058',
  '工具与扩展': '#8b5cf6',
  '其他': '#f0a020',
}

function categoryColor(name) {
  return CATEGORY_COLORS[name] || '#18a058'
}

// 二级分类：显式字段优先，其余按 section 归组
const SECTION_SUBCATEGORY = {
  '': '服务运行',
  rcms: 'RCS Portal',
  realtime: '实时数据',
  EXMQ: 'EXMQ (MQTT)',
  web: 'Web 服务',
  redis: 'Redis',
  agv: 'AGV 连接',
  webshell: 'Web Shell',
  tcp_client: 'TCP 调试',
  user_script: 'Lua 用户脚本',
  update: '更新检查',
  agvlog: '日志与解析',
  restart: '服务重启',
  chat: '聊天记录',
}
const KEY_SUBCATEGORY = {
  'rcms.wcs_rest_api': 'WCS 扩展',
  'rcms.wcs_log_base': 'WCS 扩展',
  'zmq_auto': '实时数据',
  'zmq_auto_kill_timedelta': '实时数据',
}
const SUBCATEGORY_META = {
  'RCS Portal': { order: 0, desc: 'Portal 登录地址、账号与默认地图' },
  '实时数据': { order: 1, desc: '机器人实时状态源与自动启停策略' },
  'EXMQ (MQTT)': { order: 2, desc: 'RCS 4.x 机器人状态消息队列' },

  'Web 服务': { order: 10, desc: 'HTTP 监听地址、端口与进程数' },
  'Redis': { order: 11, desc: '聊天记录等缓存的存储位置' },
  '服务运行': { order: 12, desc: '日志级别等基础运行参数' },
  '日志与解析': { order: 13, desc: 'AGV 日志解析方式' },
  '更新检查': { order: 14, desc: '版本更新服务器与检查策略' },
  '服务重启': { order: 15, desc: '允许远程重启的来源白名单' },

  'AGV 连接': { order: 20, desc: 'SSH 登录 AGV 时依次尝试的账号密码' },
  'Web Shell': { order: 21, desc: '浏览器终端访问与会话限制' },
  'TCP 调试': { order: 22, desc: '通用 TCP 客户端会话与记录限制' },
  'Lua 用户脚本': { order: 23, desc: '脚本沙箱、资源与并发限制' },
  '脚本 HTTP': { order: 24, desc: '脚本访问外部 HTTP 的权限与限额' },
  'WCS 扩展': { order: 25, desc: '旧 WCS 仓储系统接口，仅扩展工具使用' },
  '聊天记录': { order: 26, desc: '聊天消息保留时长' },
  '其他': { order: 99, desc: '' },
}

function subcategoryOf(key) {
  if (key.startsWith('user_script.http.')) return '脚本 HTTP'
  if (KEY_SUBCATEGORY[key]) return KEY_SUBCATEGORY[key]
  const section = key.includes('.') ? key.split('.')[0] : ''
  return SECTION_SUBCATEGORY[section] || '其他'
}

// 常用字段优先展示，其余按 key 排序
const FIELD_ORDER = {
  'rcms.host': 0,
  'rcms.username': 1,
  'rcms.password': 2,
  'rcms.map_code': 3,
  'rcms.monitor_udp_enabled': 4,
  'rcms.monitor_udp_host': 5,
  'rcms.monitor_udp_port': 6,
  'rcms.monitor_udp_interval': 7,

  'realtime.source': 10,
  'zmq_auto': 11,
  'zmq_auto_kill_timedelta': 12,

  'EXMQ.host': 20,
  'EXMQ.port': 21,
  'EXMQ.username': 22,
  'EXMQ.password': 23,
  'EXMQ.topic': 24,

  'web.host': 30,
  'web.port': 31,
  'web.workers': 32,

  'redis.host': 40,
  'redis.port': 41,
  'redis.db': 42,

  'log_level': 50,
  'agvlog.parser': 60,

  'update.update_url': 70,
  'update.channel': 71,
  'update.auto_check': 72,
  'update.check_interval_hours': 73,

  'restart.allowed_hosts': 80,

  'agv.usernames': 90,
  'agv.passwords': 91,

  'webshell.enabled': 100,
  'webshell.allowed_hosts': 101,
  'webshell.max_sessions': 102,
  'webshell.buffer_size_kb': 103,
  'webshell.disconnect_timeout': 104,
  'webshell.cols': 105,
  'webshell.rows': 106,

  'tcp_client.max_sessions': 110,
  'tcp_client.max_log_entries': 111,
  'tcp_client.max_preview_bytes': 112,
  'tcp_client.connect_timeout': 113,
  'tcp_client.reconnect_delay': 114,
  'tcp_client.allow_hosts': 115,

  'user_script.enabled': 120,
  'user_script.allow_remote': 121,
  'user_script.api_key': 122,
  'user_script.timeout_ms': 123,
  'user_script.max_memory_mb': 124,
  'user_script.max_payload_kb': 125,
  'user_script.max_script_kb': 126,
  'user_script.max_result_kb': 127,
  'user_script.max_log_lines': 128,
  'user_script.max_concurrency': 129,
  'user_script.max_depth': 130,
  'user_script.max_nodes': 131,

  'user_script.http.enabled': 140,
  'user_script.http.allowed_hosts': 141,
  'user_script.http.blocked_hosts': 142,
  'user_script.http.allow_private_hosts': 143,
  'user_script.http.timeout_ms': 144,
  'user_script.http.max_request_kb': 145,
  'user_script.http.max_response_kb': 146,
  'user_script.http.max_requests_per_run': 147,
  'user_script.http.max_redirects': 148,
  'user_script.http.user_agent': 149,

  'rcms.wcs_rest_api': 150,
  'rcms.wcs_log_base': 151,

  'chat.expire_days': 160,
}

function metaOf(key) {
  return FIELD_META[key] || { label: key, desc: '', hint: '' }
}

// ── 扁平化 ──
function flattenConfig(obj, prefix = '') {
  const result = {}
  for (const [k, v] of Object.entries(obj)) {
    const full = prefix ? `${prefix}.${k}` : k
    if (v !== null && typeof v === 'object' && !Array.isArray(v)) {
      Object.assign(result, flattenConfig(v, full))
    } else {
      result[full] = v
    }
  }
  return result
}

// ── 类型 ──
function inferType(v) {
  if (typeof v === 'boolean') return 'bool'
  if (typeof v === 'number') return Number.isInteger(v) ? 'int' : 'float'
  if (typeof v === 'string') return 'str'
  if (Array.isArray(v)) return 'list'
  return 'object'
}

function inferItemType(arr) {
  if (!arr || !arr.length) return 'str'
  const t = typeof arr[0]
  if (t === 'boolean') return 'bool'
  if (t === 'number') return 'number'
  if (t === 'string') return 'str'
  return 'object'
}

// ── 分组（一级分类 → 二级分类 → 字段） ──
const configGroups = computed(() => {
  const map = {}
  for (const key of Object.keys(editData).sort()) {
    if (HIDDEN_CONFIG_KEYS.has(key)) continue
    const sec = key.includes('.') ? key.split('.')[0] : ''
    const category = KEY_CATEGORY[key] || SECTION_CATEGORY[sec] || '其他'
    const subName = subcategoryOf(key)
    if (!map[category]) map[category] = {}
    if (!map[category][subName]) map[category][subName] = []

    const val = editData[key]
    const type = inferType(val)
    const field = { key, type }
    if (type === 'list') field.itemType = inferItemType(val)
    map[category][subName].push(field)
  }

  return CATEGORY_ORDER.filter(name => map[name]).map((name) => {
    const subgroups = Object.entries(map[name])
      .map(([subName, fields]) => ({
        name: subName,
        desc: SUBCATEGORY_META[subName]?.desc || '',
        fields: fields.sort(
          (a, b) => (FIELD_ORDER[a.key] ?? 999) - (FIELD_ORDER[b.key] ?? 999)
            || a.key.localeCompare(b.key),
        ),
      }))
      .sort(
        (a, b) => (SUBCATEGORY_META[a.name]?.order ?? 99)
          - (SUBCATEGORY_META[b.name]?.order ?? 99),
      )

    return {
      name,
      subgroups,
      count: subgroups.reduce((total, sub) => total + sub.fields.length, 0),
    }
  })
})

// 二级分类默认折叠；用户展开后保留状态
watch(configGroups, (groups) => {
  for (const group of groups) {
    if (!Array.isArray(expandedSubNames[group.name])) {
      expandedSubNames[group.name] = []
    }
  }
}, { immediate: true })

// ── 列表操作 ──
function addListItem(key, itemType) {
  if (!Array.isArray(editData[key])) editData[key] = []
  const defaults = { str: '', number: 0, bool: false, object: '' }
  editData[key].push(defaults[itemType] ?? '')
}

function removeListItem(key, idx) {
  if (Array.isArray(editData[key]) && editData[key].length > 1) {
    editData[key].splice(idx, 1)
  }
}

// ── 加载 ──
async function loadConfig() {
  loading.value = true
  try {
    const res = await fetch('/api/rcms/get_config')
    const data = await res.json()
    if (data.message === 'success') {
      const flat = flattenConfig(data.data)
      for (const k of Object.keys(editData)) delete editData[k]
      Object.assign(editData, flat)
      originalData.value = JSON.parse(JSON.stringify(flat))
      // 一级分类默认全部展开；二级分类默认折叠，按需点开
      expandedNames.value = [...CATEGORY_ORDER]
    } else {
      message.error('加载配置失败')
    }
  } catch (e) {
    message.error('加载失败: ' + e.message)
  } finally {
    loading.value = false
  }
}

function reloadConfig() { loadConfig().then(() => message.success('已重新加载')) }

// ── 保存 ──
function saveAllConfig() {
  const changes = getChanges()
  if (!changes.length) { message.warning('没有修改'); return }
  changesData.value = changes
  showChangesModal.value = true
}

async function confirmSave() {
  showChangesModal.value = false
  saving.value = true
  try {
    const payload = {}
    for (const c of getChanges()) payload[c.key] = c.new
    const res = await fetch('/api/rcms/update_config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    const r = await res.json()
    if (r.message === 'success') {
      message.success('已保存')
      originalData.value = JSON.parse(JSON.stringify(editData))
    } else {
      message.error('保存失败: ' + (r.errors?.[0] || ''))
    }
  } catch (e) {
    message.error('保存失败: ' + e.message)
  } finally {
    saving.value = false
  }
}

function cancelSave() { showChangesModal.value = false }

// ── 变更 ──
function getChanges() {
  const changes = []
  const orig = originalData.value
  for (const k of Object.keys(editData)) {
    if (JSON.stringify(orig[k]) !== JSON.stringify(editData[k])) {
      changes.push({ key: k, old: orig[k], new: editData[k] })
    }
  }
  return changes
}

const changedKeys = computed(() => new Set(getChanges().map(change => change.key)))
const changedCount = computed(() => changedKeys.value.size)

function isFieldModified(key) {
  return changedKeys.value.has(key)
}

function formatValue(v) {
  if (typeof v === 'boolean') return v ? 'true' : 'false'
  if (v === null || v === undefined) return '-'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

onMounted(async () => {
  loadConfig()

  // Always check server background (independent of local toggle)
  try {
    const res = await fetch('/api/util/background/settings')
    if (res.ok) {
      const s = await res.json()
      bgExists.value = true
      bgBodyOpacity.value = s.body_opacity ?? 1
      bgFilter.value = s.filter ?? 'none'
      bgFilterStrength.value = s.strength ?? s.blur ?? 0
      bgSettingsSaved.value = { body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value }
    }
  } catch { /* no server bg */ }

  // Only apply background to body if locally enabled
  if (hasCustomBg.value) {
    applyBodyBg({ body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value })
  }

  accentSaved.value = accentColor.value
})
</script>

<style scoped>
.setting-page {
  max-width: 860px;
  margin: 24px auto;
  padding: 0 16px;
}

/* ── 重启服务行 ── */
.restart-row {
  margin-top: 16px;
  display: flex;
  align-items: center;
  gap: 10px;
}
.restart-alert {
  flex: 1;
}
.restart-hint {
  margin-top: 8px;
  font-size: 12px;
  color: var(--n-text-color-3);
}

.pending-count {
  font-size: 12px;
  color: #f0a020;
  white-space: nowrap;
}

.category-head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.category-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #18a058;
  flex-shrink: 0;
}

/* 二级分类折叠：标题使用一级分类色，与一级标题区分 */
.sub-collapse {
  margin-top: 2px;
}

.sub-collapse :deep(.n-collapse-item) {
  margin-bottom: 10px;
}

.sub-collapse :deep(.n-collapse-item__header) {
  padding: 6px 0;
}

.sub-collapse :deep(.n-collapse-item__header-main) {
  width: 100%;
}

.sub-collapse :deep(.n-collapse-item__content-inner) {
  padding-top: 6px;
}

.section-title {
  font-weight: 600;
  font-size: 14px;
  letter-spacing: 0.3px;
}

.section-count {
  font-size: 12px;
  color: var(--n-text-color-3);
}

/* ── 二级分类 ── */
.sub-section {
  margin-bottom: 0;
}

.sub-header {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin-bottom: 8px;
  padding-bottom: 6px;
  border-bottom: 1px dashed var(--n-border-color);
}

.sub-heading {
  display: flex;
  align-items: center;
  gap: 6px;
}

.sub-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--sub-title-color, var(--n-text-color-1));
}

.sub-count {
  min-width: 18px;
  padding: 0 6px;
  border-radius: 9px;
  font-size: 11px;
  line-height: 17px;
  text-align: center;
  color: var(--n-text-color-3);
  background: var(--n-color-embedded);
}

.sub-desc {
  margin-left: auto;
  font-size: 12px;
  color: var(--n-text-color-3);
  text-align: right;
}

.sub-fields {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

/* ── 字段卡片 ── */
.field-block {
  padding: 10px 12px;
  border: 1px solid var(--n-border-color);
  border-radius: 6px;
  background: var(--n-color-embedded);
  transition: border-color .15s, box-shadow .15s;
}

.field-block.is-modified {
  border-color: rgba(24, 160, 88, 0.45);
  box-shadow: inset 3px 0 0 #18a058;
}

.field-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 8px;
}

.field-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 6px;
  min-width: 0;
}

.field-label {
  font-size: 13px;
  font-weight: 600;
}

.modified-badge {
  padding: 0 5px;
  border-radius: 3px;
  font-size: 10px;
  line-height: 16px;
  color: #18a058;
  background: rgba(24, 160, 88, 0.12);
}

.field-key {
  font-size: 11px;
  font-family: monospace;
  color: var(--n-text-color-3);
}

.field-help {
  max-width: 62%;
  min-width: 0;
  text-align: right;
}

.field-desc {
  font-size: 12px;
  color: var(--n-text-color-2);
  line-height: 1.5;
}

.field-hint {
  margin-top: 2px;
  font-size: 11px;
  font-family: monospace;
  color: var(--n-text-color-3);
}

.field-control {
  width: 100%;
}

.list-editor {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.list-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.diff-desc .old-val {
  color: var(--n-text-color-3);
  text-decoration: line-through;
  word-break: break-all;
}

.diff-desc .new-val {
  color: #18a058;
  font-weight: 600;
  word-break: break-all;
}

.bg-section {
  padding: 4px 0;
}

.bg-label {
  font-size: 13px;
  font-weight: 600;
}

.bg-body {
  display: flex;
  gap: 24px;
  align-items: flex-start;
}

.bg-left {
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex-shrink: 0;
}

.bg-right {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.bg-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.bg-preview-wrap {
  position: relative;
  display: inline-block;
}

.bg-preview {
  width: 220px;
  height: 110px;
  border-radius: 6px;
  border: 1px solid var(--n-border-color);
  object-fit: cover;
  display: block;
}

.bg-status {
  position: absolute;
  top: 6px;
  right: 6px;
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 3px;
  background: rgba(0, 0, 0, .5);
  color: #fff;
}

.bg-status.is-new {
  background: #18a058;
}

.bg-hint {
  font-size: 12px;
  color: var(--n-text-color-3);
}

.slider-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.slider-label {
  font-size: 12px;
  color: var(--n-text-color-3);
  width: 60px;
  flex-shrink: 0;
}

/* ── 客户端设置 ── */
.local-grid {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.local-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  border-radius: 6px;
  background: var(--n-color-embedded);
}

.local-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.local-label {
  font-size: 13px;
  font-weight: 600;
}

.local-desc {
  font-size: 11px;
  color: var(--n-text-color-3);
}

/* ── 区块标题 ── */
.section-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.accent-section {
  display: flex;
  flex-direction: column;
  padding: 4px 0;
}

.accent-label {
  font-size: 13px;
  font-weight: 600;
}

.accent-hex {
  font-size: 12px;
  font-family: monospace;
  color: var(--n-text-color-2);
  background: var(--n-color-embedded);
  padding: 2px 6px;
  border-radius: 3px;
}

.accent-swatch {
  width: 22px;
  height: 22px;
  border-radius: 4px;
  border: 1px solid var(--n-border-color);
  cursor: pointer;
  transition: transform .15s, border-color .15s;
}

.accent-swatch:hover {
  transform: scale(1.1);
}

.accent-swatch.active {
  border-color: var(--n-text-color);
  border-width: 2px;
}

.accent-reset {
  position: relative;
  background: var(--n-color-embedded) !important;
}

.accent-reset::after {
  content: '';
  position: absolute;
  inset: 2px;
  border-radius: 2px;
  background: conic-gradient(#18a058 0deg 90deg, #2080f0 90deg 180deg, #f0a020 180deg 270deg, #e04040 270deg 360deg);
}

.slider-flex {
  flex: 1;
  min-width: 0;
}

.slider-val {
  font-size: 12px;
  font-family: monospace;
  color: var(--n-text-color-2);
  width: 40px;
  text-align: right;
  flex-shrink: 0;
}

.diff-desc .n-icon {
  margin: 0 6px;
  flex-shrink: 0;
}

.accent-picker {
  width: 200px;
}

@media (max-width: 640px) {
  .setting-page {
    margin: 12px auto;
    padding: 0 10px;
  }

  .setting-page :deep(.n-card__content) {
    padding-left: 12px;
    padding-right: 12px;
  }

  .setting-page :deep(.n-card-header) {
    flex-wrap: wrap;
  }

  .setting-page :deep(.n-card-header__extra) {
    width: 100%;
  }

  .setting-page :deep(.n-card-header__extra .n-space) {
    width: 100%;
    flex-wrap: wrap;
  }

  .bg-body {
    flex-direction: column;
    gap: 14px;
  }

  .bg-left,
  .bg-right {
    width: 100%;
  }

  .bg-preview {
    width: 100%;
    max-width: 320px;
    height: 130px;
  }

  .accent-picker {
    width: min(200px, 100%);
  }

  .field-head {
    flex-direction: column;
    gap: 4px;
  }

  .field-help {
    max-width: 100%;
    text-align: left;
  }

  .sub-desc {
    width: 100%;
    margin-left: 0;
    text-align: left;
  }
}
</style>
