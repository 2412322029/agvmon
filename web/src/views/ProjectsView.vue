<template>
  <div class="projects-page" :style="{ '--accent': accentColor || '#18a058' }">
    <div class="ambient" aria-hidden="true">
      <span class="ambient-blob blob-a" />
      <span class="ambient-blob blob-b" />
    </div>

    <header class="page-head">
      <div class="head-text">
        <span class="eyebrow">PROJECTS</span>
        <h1 class="page-title">项目配置</h1>
        <p class="page-subtitle">一个项目一份 config.toml，切换项目即替换当前运行配置</p>
      </div>
      <div class="head-actions">
        <n-button quaternary round :loading="loading" @click="load(true)">
          <template #icon><n-icon :component="RefreshOutline" /></template>
          刷新
        </n-button>
        <n-button type="primary" round :disabled="!canManage" @click="openCreate">
          <template #icon><n-icon :component="AddOutline" /></template>
          新建项目
        </n-button>
      </div>
    </header>

    <n-alert v-if="forbidden" type="warning" :bordered="false" class="page-alert">
      项目管理仅允许本机或白名单 IP 使用。请在本机打开本页，或把来源 IP 加入
      config.toml 的 <code>[admin] allowed_hosts</code> 后重启服务。
    </n-alert>
    <n-alert v-else-if="!loading && !canManage" type="info" :bordered="false" class="page-alert">
      当前来源仅可查看项目列表；新建或切换项目请在本机操作，或把来源 IP 加入
      config.toml 的 <code>[admin] allowed_hosts</code>。
    </n-alert>
    <n-alert v-if="error" type="error" :bordered="false" class="page-alert">{{ error }}</n-alert>

    <n-spin :show="loading">
      <section v-if="current" class="current-card">
        <div class="current-glow" aria-hidden="true" />
        <div class="current-main">
          <div class="current-avatar">{{ initialOf(current.name) }}</div>
          <div class="current-text">
            <div class="current-label">当前项目</div>
            <div class="current-name">
              {{ current.name }}
              <n-tag v-if="current.initialized" size="small" round type="success" :bordered="false">
                已初始化
              </n-tag>
              <n-tag v-else size="small" round type="warning" :bordered="false">待初始化</n-tag>
            </div>
            <div class="current-meta">
              <span class="meta-item">
                <n-icon :component="FingerPrintOutline" />
                <code>{{ current.id }}</code>
              </span>
              <span v-if="current.created_at" class="meta-item">
                <n-icon :component="TimeOutline" />
                {{ formatTime(current.created_at) }}
              </span>
              <span class="meta-item">
                <n-icon :component="LayersOutline" />
                活动配置 · config.toml
              </span>
            </div>
          </div>
        </div>
        <div class="current-actions">
          <n-button v-if="!current.initialized" type="primary" round :disabled="!canManage" @click="openSetupWizard">
            开始初始化
          </n-button>
          <n-button v-else secondary round :disabled="!canManage" @click="openSetupWizard">重新引导</n-button>
        </div>
      </section>

      <section v-if="canManage" class="storage-section">
        <header class="section-head">
          <div class="section-title">
            <span class="section-bar" />
            <h2>存储占用</h2>
            <span class="section-count">{{ storage?.projects?.length || 0 }}</span>
          </div>
          <div class="storage-head-actions">
            <span v-if="storage" class="storage-total">合计 {{ formatBytes(storage.total_bytes) }}</span>
            <n-button size="small" quaternary round :loading="storageLoading" @click="loadStorage(true)">
              <template #icon><n-icon :component="RefreshOutline" /></template>
              重新统计
            </n-button>
          </div>
        </header>

        <div class="storage-panel">
          <div class="storage-legend">
            <span v-for="part in STORAGE_PARTS" :key="part.key" class="legend-item">
              <i :style="{ background: part.color }" />
              {{ part.label }}
            </span>
          </div>

          <div v-if="storageError" class="storage-empty">{{ storageError }}</div>
          <div v-else-if="!storage && storageLoading" class="storage-empty">正在统计项目目录…</div>
          <div v-else-if="!storage?.projects?.length" class="storage-empty">暂无可统计的项目目录</div>
          <div v-else class="storage-list">
            <div v-for="item in storage.projects" :key="item.id" class="storage-row">
              <div class="storage-row-head">
                <span class="storage-name">
                  {{ item.name }}
                  <n-tag v-if="item.current" size="tiny" round type="success" :bordered="false">当前</n-tag>
                </span>
                <div class="storage-row-right">
                  <span class="storage-size">
                    {{ formatBytes(item.total_bytes) }}
                    <em>{{ item.total_files }} 个文件</em>
                  </span>
                  <n-button size="tiny" quaternary round @click="toggleDetail(item)">
                    <template #icon>
                      <n-icon :component="detailId === item.id ? ChevronUpOutline : ChevronDownOutline" />
                    </template>
                    {{ detailId === item.id ? '收起明细' : '明细清理' }}
                  </n-button>
                </div>
              </div>
              <div
                class="storage-bar"
                role="img"
                :aria-label="storageLabel(item)"
              >
                <span
                  v-for="part in STORAGE_PARTS"
                  v-show="partBytes(item, part.key) > 0"
                  :key="part.key"
                  class="storage-seg"
                  :style="{ width: partPercent(item, part.key) + '%', background: part.color }"
                  :title="`${part.label} ${formatBytes(partBytes(item, part.key))}`"
                />
              </div>
              <div class="storage-parts">
                <span v-for="part in STORAGE_PARTS" :key="part.key" class="part-stat">
                  <i :style="{ background: part.color }" />
                  {{ part.label }}
                  <b>{{ formatBytes(partBytes(item, part.key)) }}</b>
                </span>
              </div>

              <div v-if="detailId === item.id" class="storage-detail">
                <div class="detail-bar">
                  <n-button
                    size="tiny"
                    quaternary
                    circle
                    :disabled="!detailData || detailData.parent == null"
                    title="上一级"
                    @click="detailGoUp"
                  >
                    <template #icon><n-icon :component="ArrowBackOutline" /></template>
                  </n-button>
                  <code class="detail-path">projects/{{ item.id }}/{{ detailData?.path || '' }}</code>
                  <span v-if="detailLoading" class="detail-state">加载中…</span>
                </div>

                <div v-if="detailError" class="detail-empty">{{ detailError }}</div>
                <div v-else-if="detailData?.entries?.length" class="detail-list">
                  <div v-for="entry in detailData.entries" :key="entry.path" class="detail-row">
                    <span class="detail-icon" :class="entry.type">
                      <n-icon :component="entry.type === 'dir' ? FolderOutline : DocumentOutline" />
                    </span>
                    <button
                      v-if="entry.type === 'dir'"
                      type="button"
                      class="detail-name detail-link"
                      @click="openDetailDir(entry)"
                    >
                      {{ entry.name }}
                      <em v-if="entry.tag" class="detail-tag">{{ entry.tag }}</em>
                    </button>
                    <span v-else class="detail-name">
                      {{ entry.name }}
                      <em v-if="entry.tag" class="detail-tag">{{ entry.tag }}</em>
                    </span>
                    <span class="detail-meta">
                      {{ formatBytes(entry.size) }}
                      <em v-if="entry.type === 'dir'">· {{ entry.files }} 个文件</em>
                    </span>
                    <span class="detail-time">{{ formatTime(entry.mtime) }}</span>
                    <n-button
                      v-if="entry.deletable"
                      size="tiny"
                      quaternary
                      circle
                      type="error"
                      :loading="cleanupBusy === entry.path"
                      :title="`清理 ${entry.name}`"
                      @click="confirmCleanup(entry)"
                    >
                      <template #icon><n-icon :component="TrashOutline" /></template>
                    </n-button>
                    <span v-else class="detail-protected">配置</span>
                  </div>
                </div>
                <div v-else-if="!detailLoading" class="detail-empty">此目录为空</div>

                <p v-if="detailData?.truncated" class="detail-note">
                  目录项过多，仅显示前 {{ detailData.limit }} 项。
                </p>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section class="project-section">
        <header class="section-head">
          <div class="section-title">
            <span class="section-bar" />
            <h2>所有项目</h2>
            <span class="section-count">{{ projects.length }}</span>
          </div>
          <p v-if="needsSetup" class="section-hint">当前项目尚未初始化，建议先完成引导</p>
        </header>

        <div v-if="!projects.length && !loading" class="empty-card">
          <div class="empty-icon"><n-icon :component="LayersOutline" :size="28" /></div>
          <p class="empty-title">还没有项目</p>
          <p class="empty-desc">新建第一个项目，或让系统把当前 config.toml 迁移成默认项目。</p>
          <n-button size="small" type="primary" round :disabled="!canManage" @click="openCreate">新建项目</n-button>
        </div>

        <div v-else class="project-grid">
          <article
            v-for="project in projects"
            :key="project.id"
            class="project-card"
            :class="{ current: project.current }"
          >
            <div class="card-top">
              <div class="card-avatar" :class="{ muted: !project.current }">{{ initialOf(project.name) }}</div>
              <div class="card-title">
                <span class="card-name">{{ project.name }}</span>
                <span class="card-sub">
                  <template v-if="project.current">当前使用中</template>
                  <template v-else-if="project.initialized">可切换</template>
                  <template v-else>待初始化</template>
                </span>
              </div>
              <span v-if="project.current" class="current-mark">
                <n-icon :component="CheckmarkCircle" :size="19" />
              </span>
              <n-tag v-else-if="!project.initialized" size="tiny" type="warning" round :bordered="false">
                待初始化
              </n-tag>
            </div>

            <div class="card-meta">
              <span><em>ID</em><code>{{ project.id }}</code></span>
              <span v-if="project.created_at"><em>创建</em>{{ formatTime(project.created_at) }}</span>
              <span v-if="storageFor(project.id)">
                <em>占用</em>{{ formatBytes(storageFor(project.id).total_bytes) }}
                <span class="meta-dim">· {{ storageFor(project.id).total_files }} 个文件</span>
              </span>
            </div>

            <div class="card-foot">
              <span v-if="project.current" class="foot-current">
                <n-icon :component="CheckmarkCircle" /> 配置已替换到根目录
              </span>
              <div v-else class="card-actions">
                <n-button
                  size="small"
                  quaternary
                  circle
                  type="error"
                  :disabled="!canManage"
                  :title="canManage ? '删除此项目' : '仅本机或白名单 IP 可删除项目'"
                  @click="confirmDelete(project)"
                >
                  <template #icon><n-icon :component="TrashOutline" /></template>
                </n-button>
                <n-button
                  size="small"
                  secondary
                  round
                  :disabled="!canManage"
                  :title="canManage ? '' : '仅本机或白名单 IP 可切换项目'"
                  :loading="switchingId === project.id"
                  @click="confirmSwitch(project)"
                >
                  切换到此项目
                </n-button>
              </div>
            </div>
          </article>
        </div>
      </section>
    </n-spin>

    <n-modal
      v-model:show="createVisible"
      preset="card"
      class="create-modal"
      :mask-closable="false"
      style="width: min(480px, 92vw)"
    >
      <template #header>
        <div class="create-head" :style="accentStyle">
          <span class="create-icon"><n-icon :component="RocketOutline" :size="20" /></span>
          <div>
            <h3>新建项目</h3>
            <p>按内置模板生成一份独立配置</p>
          </div>
        </div>
      </template>

      <div class="create-body" :style="accentStyle">
        <p class="modal-tip">
          新项目不继承当前项目的账号密码，RCS / EXMQ / AGV 密码、AI Key、脚本 Key
          都会清空；管理白名单会保留。创建后立即切换、重启并进入初始化引导。
        </p>
        <n-input
          v-model:value="newName"
          size="large"
          round
          placeholder="项目名称"
          maxlength="64"
          show-count
          @keyup.enter="createProject"
        />
      </div>

      <template #footer>
        <div class="modal-footer">
          <n-button quaternary round @click="createVisible = false">取消</n-button>
          <n-button type="primary" round :loading="creating" @click="createProject">
            创建并切换
          </n-button>
        </div>
      </template>
    </n-modal>

    <n-modal
      v-model:show="deleteVisible"
      preset="card"
      class="create-modal"
      :mask-closable="false"
      style="width: min(480px, 92vw)"
    >
      <template #header>
        <div class="create-head delete-head" :style="accentStyle">
          <span class="create-icon delete-icon"><n-icon :component="TrashOutline" :size="20" /></span>
          <div>
            <h3>删除项目</h3>
            <p>目录、配置与 Redis 数据都会永久移除</p>
          </div>
        </div>
      </template>

      <div class="create-body" :style="accentStyle">
        <n-alert type="error" :bordered="false" class="delete-alert">
          即将删除「{{ deleteTarget?.name }}」，<b>无法恢复</b>。项目目录
          <code>projects/{{ deleteTarget?.id }}/</code> 及对应的 Redis 数据会被一并清除。
        </n-alert>
        <p class="modal-tip">
          当前正在使用的项目不能删除，请先切换到其他项目。删除后配置与历史缓存、日志都会消失，
          需要保留请先备份。
        </p>
        <n-input
          v-model:value="deleteConfirmName"
          size="large"
          round
          :placeholder="`输入「${deleteTarget?.name || ''}」以确认`"
          @keyup.enter="doDelete"
        />
      </div>

      <template #footer>
        <div class="modal-footer">
          <n-button quaternary round @click="deleteVisible = false">取消</n-button>
          <n-button
            type="error"
            round
            :disabled="deleteConfirmName.trim() !== (deleteTarget?.name || '')"
            :loading="deleting"
            @click="doDelete"
          >
            永久删除
          </n-button>
        </div>
      </template>
    </n-modal>

    <n-modal
      :show="restartPending"
      preset="card"
      style="width: min(420px, 92vw)"
      :mask-closable="false"
      :closable="false"
    >
      <div class="restart-body">
        <n-spin size="large" />
        <p class="restart-hint">{{ restartHint }}</p>
      </div>
    </n-modal>
  </div>
</template>

<script setup>
import {
  AddOutline,
  ArrowBackOutline,
  CheckmarkCircle,
  ChevronDownOutline,
  ChevronUpOutline,
  DocumentOutline,
  FingerPrintOutline,
  FolderOutline,
  LayersOutline,
  RefreshOutline,
  RocketOutline,
  TimeOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import {
  NAlert,
  NButton,
  NIcon,
  NInput,
  NModal,
  NSpin,
  NTag,
  useDialog,
  useMessage,
} from 'naive-ui'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { currentProjectName, openSetupWizard } from '../composables/projectSetup'
import { loadProjectStatus } from '../composables/projectStatus'
import { useAccentColor } from '../composables/theme'

const message = useMessage()
const dialog = useDialog()
const { accentColor } = useAccentColor()
const accentStyle = computed(() => ({ '--accent': accentColor.value || '#18a058' }))

const loading = ref(false)
const error = ref('')
const forbidden = ref(false)
const canManage = ref(false)
const current = ref(null)
const projects = ref([])
const needsSetup = ref(false)

const createVisible = ref(false)
const newName = ref('')
const creating = ref(false)
const switchingId = ref('')
const restartPending = ref(false)
const restartHint = ref('')
let restartPollTimer = null

const storage = ref(null)
const storageLoading = ref(false)
const storageError = ref('')

const detailId = ref('')
const detailData = ref(null)
const detailLoading = ref(false)
const detailError = ref('')
const cleanupBusy = ref('')

const deleteVisible = ref(false)
const deleteTarget = ref(null)
const deleteConfirmName = ref('')
const deleting = ref(false)

const STORAGE_PARTS = [
  { key: 'config', label: '配置', color: 'var(--part-config)' },
  { key: 'cache', label: '缓存', color: 'var(--part-cache)' },
  { key: 'data', label: '数据', color: 'var(--part-data)' },
  { key: 'logs', label: '日志', color: 'var(--part-logs)' },
  { key: 'other', label: '其他', color: 'var(--part-other)' },
]

const storageIndex = computed(() => {
  const index = {}
  for (const item of storage.value?.projects || []) index[item.id] = item
  return index
})

function storageFor(projectId) {
  return storageIndex.value[projectId] || null
}

function partBytes(item, key) {
  return Number(item?.parts?.[key]?.bytes || 0)
}

function partPercent(item, key) {
  const total = Number(item?.total_bytes || 0)
  if (!total) return 0
  return Math.round((partBytes(item, key) / total) * 1000) / 10
}

function formatBytes(value) {
  const n = Number(value)
  if (!Number.isFinite(n) || n <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let size = n
  let i = 0
  while (size >= 1024 && i < units.length - 1) {
    size /= 1024
    i += 1
  }
  const digits = size >= 100 ? 0 : size >= 10 ? 1 : 2
  return `${size.toFixed(digits).replace(/\.0+$/, '')} ${units[i]}`
}

function storageLabel(item) {
  const parts = STORAGE_PARTS
    .filter((part) => partBytes(item, part.key) > 0)
    .map((part) => `${part.label} ${formatBytes(partBytes(item, part.key))}`)
  return `${item.name} 存储占用：${parts.join('，') || '0 B'}`
}

function initialOf(name) {
  return String(name || '?').trim().slice(0, 1).toUpperCase() || '?'
}

function formatTime(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

async function readJson(res) {
  try {
    return await res.json()
  } catch {
    return {}
  }
}

function requestError(data, fallback) {
  const message = data.message && data.message !== 'error' ? data.message : ''
  return data.errors?.[0] || data.detail || message || fallback
}

async function restartService() {
  restartPending.value = true
  restartHint.value = '正在发送重启指令…'

  // 记录重启前的启动时间：旧进程退出前仍会响应，只有 started_at 变了才算新进程就绪
  let beforeStartedAt = null
  try {
    const r = await fetch('/api/util/system', { cache: 'no-store' })
    if (r.ok) beforeStartedAt = (await r.json()).started_at
  } catch { /* 读不到也不影响重启 */ }

  try {
    const res = await fetch('/api/util/restart', { method: 'POST' })
    const data = await readJson(res)
    if (res.status === 403) {
      restartPending.value = false
      restartHint.value = ''
      message.error('配置已切换，但当前来源没有重启权限：' + requestError(data, '请手动重启服务'))
      return
    }
    if (!res.ok || data.status !== 'restarting') {
      restartPending.value = false
      restartHint.value = ''
      message.error('配置已切换，但重启失败：' + requestError(data, '请手动重启服务'))
      return
    }
  } catch {
    // 服务可能已立即退出，视为重启已开始
  }

  restartHint.value = '服务重启中，页面会在恢复后自动刷新…'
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
      if (!r.ok) return
      const info = await r.json()
      // 旧进程退出前仍可能响应：有基线时等 started_at 变化；没有基线时至少等 4 秒
      const ready = beforeStartedAt
        ? info.started_at !== beforeStartedAt
        : Date.now() - startedAt > 4000
      if (ready) {
        clearInterval(restartPollTimer)
        window.location.reload()
      }
    } catch { /* 重启中，继续等待 */ }
  }, 2000)
}

async function load(force = false) {
  loading.value = true
  error.value = ''
  forbidden.value = false
  try {
    const data = await loadProjectStatus({ force, ttl: 5000 })
    canManage.value = data.can_manage === true
    current.value = data.current || null
    projects.value = data.projects || []
    needsSetup.value = !!data.needs_setup
    if (current.value?.name) currentProjectName.value = current.value.name
    if (canManage.value) loadStorage()
    else storage.value = null
  } catch (e) {
    if (e.status === 403) {
      forbidden.value = true
      canManage.value = false
      current.value = null
      projects.value = []
      storage.value = null
      return
    }
    error.value = '加载项目列表失败：' + (e.data?.errors?.[0] || e.message)
  } finally {
    loading.value = false
  }
}

async function loadStorage(refresh = false) {
  if (!canManage.value) {
    storage.value = null
    return
  }
  storageLoading.value = true
  storageError.value = ''
  try {
    const res = await fetch(`/api/projects/storage${refresh ? '?refresh=1' : ''}`, { cache: 'no-store' })
    if (res.status === 403) {
      canManage.value = false
      storage.value = null
      return
    }
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    if (data.message !== 'success') throw new Error(data.errors?.[0] || '统计失败')
    storage.value = data
  } catch (e) {
    storageError.value = '存储统计失败：' + e.message
  } finally {
    storageLoading.value = false
  }
}

async function toggleDetail(item) {
  if (detailId.value === item.id) {
    closeDetail()
    return
  }
  detailId.value = item.id
  detailData.value = null
  detailError.value = ''
  await loadDetail(item.id, '')
}

function closeDetail() {
  detailId.value = ''
  detailData.value = null
  detailError.value = ''
  detailLoading.value = false
}

async function loadDetail(projectId, path = '') {
  detailLoading.value = true
  detailError.value = ''
  try {
    const res = await fetch(
      `/api/projects/${encodeURIComponent(projectId)}/files?path=${encodeURIComponent(path)}`,
      { cache: 'no-store' }
    )
    const data = await readJson(res)
    if (res.status === 403) {
      canManage.value = false
      detailError.value = '当前来源没有项目管理权限'
      return
    }
    if (!res.ok || data.message !== 'success') {
      detailError.value = requestError(data, `读取目录失败（HTTP ${res.status}）`)
      return
    }
    detailData.value = data
  } catch (e) {
    detailError.value = '读取目录失败：' + e.message
  } finally {
    detailLoading.value = false
  }
}

function openDetailDir(entry) {
  if (entry?.type === 'dir') loadDetail(detailId.value, entry.path)
}

function detailGoUp() {
  const parent = detailData.value?.parent
  if (parent != null) loadDetail(detailId.value, parent)
}

function confirmCleanup(entry) {
  if (!entry?.deletable) return
  const label =
    entry.type === 'dir'
      ? `目录「${entry.name}」及其中的 ${entry.files} 个文件`
      : `文件「${entry.name}」`
  dialog.warning({
    title: '清理存储项？',
    content: `将永久删除${label}，释放 ${formatBytes(entry.size)}。此操作不可恢复。`,
    positiveText: '删除',
    negativeText: '取消',
    onPositiveClick: () => cleanupEntry(entry),
  })
}

async function cleanupEntry(entry) {
  if (!detailId.value || !entry?.deletable) return
  cleanupBusy.value = entry.path
  try {
    const res = await fetch(
      `/api/projects/${encodeURIComponent(detailId.value)}/cleanup`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: entry.path }),
      }
    )
    const data = await readJson(res)
    if (res.status === 403) {
      canManage.value = false
      message.error('清理失败：' + requestError(data, '当前来源没有项目管理权限'))
      return
    }
    if (!res.ok || data.message !== 'success') {
      message.error('清理失败：' + requestError(data, `请求失败（HTTP ${res.status}）`))
      return
    }
    message.success(`已清理「${entry.name}」，释放 ${formatBytes(data.freed_bytes)}`)
    await loadDetail(detailId.value, detailData.value?.path || '')
    await loadStorage(true)
  } catch (e) {
    message.error('清理失败：' + e.message)
  } finally {
    cleanupBusy.value = ''
  }
}

function confirmDelete(project) {
  if (!project || project.current) return
  deleteTarget.value = project
  deleteConfirmName.value = ''
  deleteVisible.value = true
}

async function doDelete() {
  const target = deleteTarget.value
  if (!target || target.current) return
  if (deleteConfirmName.value.trim() !== target.name) return
  deleting.value = true
  try {
    const res = await fetch('/api/projects/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: target.id }),
    })
    const data = await readJson(res)
    if (res.status === 403) {
      canManage.value = false
      message.error('删除失败：' + requestError(data, '当前来源没有项目管理权限'))
      return
    }
    if (!res.ok || data.message !== 'success') {
      message.error('删除失败：' + requestError(data, `请求失败（HTTP ${res.status}）`))
      return
    }
    deleteVisible.value = false
    deleteTarget.value = null
    deleteConfirmName.value = ''
    const cleared = Number(data.redis_keys_deleted || 0)
    message.success(`已删除「${target.name}」${cleared ? `，清理 ${cleared} 个 Redis 键` : ''}`)
    await load(true)
  } catch (e) {
    message.error('删除失败：' + e.message)
  } finally {
    deleting.value = false
  }
}

function confirmSwitch(project) {
  dialog.warning({
    title: `切换到「${project.name}」？`,
    content: '当前根目录 config.toml 会被该项目的配置替换，并自动重启服务。重启期间页面会短暂断开，恢复后自动刷新。',
    positiveText: '切换',
    negativeText: '取消',
    onPositiveClick: () => switchTo(project),
  })
}

async function switchTo(project) {
  switchingId.value = project.id
  try {
    const res = await fetch('/api/projects/switch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: project.id }),
    })
    const data = await readJson(res)
    if (res.status === 403) {
      canManage.value = false
      message.error('切换失败：' + requestError(data, '当前来源没有项目管理权限'))
      return
    }
    if (!res.ok || data.message !== 'success') {
      message.error('切换失败：' + requestError(data, `请求失败（HTTP ${res.status}）`))
      return
    }
    currentProjectName.value = data.current?.name || project.name
    message.success(`已切换到「${project.name}」，正在重启服务…`)
    await restartService()
  } catch (e) {
    message.error('切换失败：' + e.message)
  } finally {
    switchingId.value = ''
  }
}

function openCreate() {
  newName.value = ''
  createVisible.value = true
}

async function createProject() {
  const name = newName.value.trim()
  if (!name) {
    message.warning('请填写项目名称')
    return
  }
  creating.value = true
  try {
    const res = await fetch('/api/projects/create', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    })
    const data = await readJson(res)
    if (res.status === 403) {
      canManage.value = false
      message.error('创建失败：' + requestError(data, '当前来源没有项目管理权限'))
      return
    }
    if (!res.ok || data.message !== 'success') {
      message.error('创建失败：' + requestError(data, `请求失败（HTTP ${res.status}）`))
      return
    }
    createVisible.value = false
    currentProjectName.value = name
    message.success(`已创建并切换到「${name}」，正在重启服务…`)
    await restartService()
  } catch (e) {
    message.error('创建失败：' + e.message)
  } finally {
    creating.value = false
  }
}

onMounted(() => load())
onUnmounted(() => clearInterval(restartPollTimer))
</script>

<style scoped>
.projects-page {
  --accent: #18a058;
  /* Naive 的主题变量只注入到组件内部；<n-spin> 还会把自身颜色写成 --n-color，
     所以自定义面板必须自带一套变量，不能依赖继承。 */
  --surface: #ffffff;
  --surface-soft: #f6f8fa;
  --surface-raised: #ffffff;
  --line: #e8ebf0;
  --text: #1f2329;
  --text-soft: #4e5969;
  --muted: #86909c;
  --shadow-sm: 0 1px 2px rgba(16, 24, 40, 0.05);
  --shadow-md: 0 18px 40px -28px rgba(16, 24, 40, 0.55);
  --shadow-lg: 0 30px 70px -34px rgba(16, 24, 40, 0.6);
  --part-config: #2a78d6;
  --part-cache: #eb6834;
  --part-data: #1baf7a;
  --part-logs: #eda100;
  --part-other: #898781;
  position: relative;
  max-width: 1120px;
  margin: 0 auto;
  padding: 30px 20px 90px;
  color: var(--text);
}

[data-theme='dark'] .projects-page {
  --surface: #1b1b20;
  --surface-soft: #232329;
  --surface-raised: #202026;
  --line: rgba(255, 255, 255, 0.09);
  --text: rgba(255, 255, 255, 0.92);
  --text-soft: rgba(255, 255, 255, 0.72);
  --muted: rgba(255, 255, 255, 0.5);
  --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.3);
  --shadow-md: 0 18px 40px -28px rgba(0, 0, 0, 0.9);
  --shadow-lg: 0 30px 70px -34px rgba(0, 0, 0, 0.95);
  --part-config: #3987e5;
  --part-cache: #d95926;
  --part-data: #199e70;
  --part-logs: #c98500;
  --part-other: #898781;
}

.ambient {
  position: absolute;
  inset: -20px 0 auto;
  height: 320px;
  overflow: hidden;
  pointer-events: none;
  z-index: 0;
  -webkit-mask-image: linear-gradient(to bottom, #000 35%, transparent);
  mask-image: linear-gradient(to bottom, #000 35%, transparent);
}

.ambient-blob {
  position: absolute;
  border-radius: 50%;
  filter: blur(70px);
  opacity: 0.5;
}

.blob-a {
  width: 360px;
  height: 360px;
  left: -60px;
  top: -120px;
  background: color-mix(in srgb, var(--accent) 32%, transparent);
}

.blob-b {
  width: 300px;
  height: 300px;
  right: 4%;
  top: -80px;
  background: color-mix(in srgb, #2080f0 26%, transparent);
}

.page-head,
.current-card,
.project-section {
  position: relative;
  z-index: 1;
}

/* ── 页头 ── */
.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
  flex-wrap: wrap;
  padding: 2px 4px 22px;
}

.eyebrow {
  display: inline-block;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.16em;
  color: var(--accent);
  opacity: 0.9;
  margin-bottom: 6px;
}

.page-title {
  margin: 0;
  font-size: 30px;
  font-weight: 800;
  letter-spacing: -0.01em;
  line-height: 1.15;
}

.page-subtitle {
  margin: 8px 0 0;
  font-size: 13px;
  color: var(--muted);
}

.head-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.page-alert {
  position: relative;
  z-index: 1;
  margin-bottom: 16px;
  border-radius: 12px;
}

/* ── 当前项目 ── */
.current-card {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
  padding: 22px 24px;
  border: 1px solid color-mix(in srgb, var(--accent) 24%, var(--line));
  border-radius: 20px;
  background:
    linear-gradient(135deg, color-mix(in srgb, var(--accent) 10%, var(--surface)) 0%, var(--surface) 58%);
  box-shadow: var(--shadow-md);
  overflow: hidden;
  animation: rise-in 0.4s cubic-bezier(0.22, 0.61, 0.36, 1) both;
}

.current-glow {
  position: absolute;
  right: -70px;
  top: -110px;
  width: 280px;
  height: 280px;
  border-radius: 50%;
  background: radial-gradient(circle, color-mix(in srgb, var(--accent) 26%, transparent), transparent 68%);
  pointer-events: none;
}

.current-main {
  display: flex;
  align-items: center;
  gap: 16px;
  min-width: 0;
}

.current-avatar {
  display: grid;
  place-items: center;
  width: 58px;
  height: 58px;
  flex-shrink: 0;
  border-radius: 18px;
  font-size: 25px;
  font-weight: 800;
  color: #fff;
  background: linear-gradient(135deg, color-mix(in srgb, var(--accent) 88%, #fff), var(--accent));
  box-shadow: 0 12px 24px -12px color-mix(in srgb, var(--accent) 70%, transparent);
}

.current-text {
  min-width: 0;
}

.current-label {
  font-size: 11px;
  letter-spacing: 0.12em;
  font-weight: 700;
  color: var(--muted);
  text-transform: uppercase;
}

.current-name {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 3px;
  font-size: 26px;
  font-weight: 800;
  letter-spacing: -0.01em;
}

.current-meta {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  margin-top: 8px;
  font-size: 12px;
  color: var(--muted);
}

.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.meta-item code {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--surface-soft);
  border: 1px solid var(--line);
}

.current-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

/* ── 存储占用 ── */
.storage-section {
  position: relative;
  z-index: 1;
  margin-top: 30px;
}

.storage-head-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.storage-total {
  font-size: 12px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.storage-panel {
  padding: 18px 20px;
  border: 1px solid var(--line);
  border-radius: 18px;
  background: var(--surface-raised);
  box-shadow: var(--shadow-sm);
}

.storage-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
  font-size: 12px;
  color: var(--text-soft);
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.legend-item i {
  width: 10px;
  height: 10px;
  border-radius: 3px;
}

.storage-empty {
  padding: 26px 4px 10px;
  text-align: center;
  font-size: 12px;
  color: var(--muted);
}

.storage-list {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding-top: 16px;
}

.storage-row {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.storage-row-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.storage-name {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 700;
}

.storage-size {
  font-size: 12px;
  color: var(--text-soft);
  font-variant-numeric: tabular-nums;
}

.storage-size em {
  margin-left: 6px;
  font-style: normal;
  color: var(--muted);
}

.storage-row-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.storage-bar {
  display: flex;
  gap: 2px;
  height: 12px;
  border-radius: 6px;
  overflow: hidden;
  background: var(--surface-soft);
}

.storage-seg {
  height: 100%;
  min-width: 2px;
  transition: width 0.4s ease;
}

.storage-seg:first-child {
  border-radius: 6px 0 0 6px;
}

.storage-seg:last-child {
  border-radius: 0 6px 6px 0;
}

.storage-parts {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 11px;
  color: var(--muted);
}

.part-stat {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.part-stat i {
  width: 7px;
  height: 7px;
  border-radius: 2px;
}

.part-stat b {
  font-weight: 600;
  color: var(--text-soft);
  font-variant-numeric: tabular-nums;
}

.storage-detail {
  margin-top: 4px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--surface-soft);
}

.detail-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 8px;
}

.detail-path {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--text-soft);
}

.detail-state {
  font-size: 11px;
  color: var(--muted);
}

.detail-list {
  display: flex;
  flex-direction: column;
}

.detail-row {
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr) auto auto 28px;
  align-items: center;
  gap: 10px;
  padding: 7px 4px;
  border-top: 1px solid var(--line);
  font-size: 12px;
}

.detail-icon {
  display: inline-flex;
  color: var(--muted);
}

.detail-icon.dir {
  color: var(--part-config);
}

.detail-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-soft);
}

.detail-link {
  padding: 0;
  border: none;
  background: none;
  font: inherit;
  text-align: left;
  cursor: pointer;
  color: var(--text);
}

.detail-link:hover {
  color: var(--accent);
  text-decoration: underline;
}

.detail-tag {
  display: inline-block;
  margin-left: 7px;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10px;
  font-style: normal;
  font-weight: 500;
  color: var(--muted);
  background: var(--surface-raised);
  border: 1px solid var(--line);
  vertical-align: 1px;
}

.detail-meta {
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.detail-meta em {
  font-style: normal;
  opacity: 0.8;
}

.detail-time {
  font-size: 11px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.detail-protected {
  font-size: 10px;
  color: var(--muted);
  text-align: center;
}

.detail-empty {
  padding: 16px 4px 8px;
  text-align: center;
  font-size: 12px;
  color: var(--muted);
}

.detail-note {
  margin: 8px 0 0;
  font-size: 11px;
  color: #f0a020;
}

/* ── 列表 ── */
.project-section {
  margin-top: 30px;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 14px;
  padding: 0 4px;
}

.section-title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.section-bar {
  width: 4px;
  height: 18px;
  border-radius: 999px;
  background: linear-gradient(to bottom, var(--accent), color-mix(in srgb, var(--accent) 40%, transparent));
}

.section-title h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 700;
}

.section-count {
  display: inline-grid;
  place-items: center;
  min-width: 22px;
  height: 22px;
  padding: 0 7px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 700;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 12%, transparent);
}

.section-hint {
  margin: 0;
  font-size: 12px;
  color: #f0a020;
}

.project-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 16px;
}

.project-card {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px;
  border: 1px solid var(--line);
  border-radius: 18px;
  background: var(--surface-raised);
  box-shadow: var(--shadow-sm);
  transition: transform 0.18s ease, box-shadow 0.18s ease, border-color 0.18s ease;
  animation: rise-in 0.4s cubic-bezier(0.22, 0.61, 0.36, 1) both;
}

.project-card:hover {
  transform: translateY(-3px);
  box-shadow: var(--shadow-md);
  border-color: color-mix(in srgb, var(--accent) 26%, var(--line));
}

.project-card.current {
  border-color: color-mix(in srgb, var(--accent) 46%, var(--line));
  background:
    linear-gradient(160deg, color-mix(in srgb, var(--accent) 6%, var(--surface-raised)), var(--surface-raised) 62%);
}

.project-card.current::before {
  content: '';
  position: absolute;
  inset: 0 0 auto;
  height: 3px;
  border-radius: 18px 18px 0 0;
  background: linear-gradient(90deg, var(--accent), color-mix(in srgb, var(--accent) 30%, transparent));
}

.card-top {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.card-avatar {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  flex-shrink: 0;
  border-radius: 13px;
  font-size: 18px;
  font-weight: 800;
  color: #fff;
  background: linear-gradient(135deg, color-mix(in srgb, var(--accent) 82%, #fff), var(--accent));
}

.card-avatar.muted {
  color: var(--text-soft);
  background: var(--surface-soft);
  border: 1px solid var(--line);
}

.card-title {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.card-name {
  font-size: 15px;
  font-weight: 700;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.card-sub {
  font-size: 11px;
  color: var(--muted);
}

.current-mark {
  color: var(--accent);
  display: inline-flex;
}

.card-meta {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 11px 12px;
  border-radius: 11px;
  background: var(--surface-soft);
  border: 1px solid var(--line);
  font-size: 11px;
  color: var(--muted);
}

.card-meta span {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.card-meta em {
  font-style: normal;
  min-width: 26px;
  opacity: 0.75;
}

.card-meta code {
  font-size: 11px;
  color: var(--text-soft);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.card-foot {
  margin-top: auto;
  display: flex;
  align-items: center;
  justify-content: flex-end;
}

.card-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.meta-dim {
  color: var(--muted);
  opacity: 0.8;
}

.foot-current {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 600;
  color: var(--accent);
}

/* ── 空状态 ── */
.empty-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 52px 20px;
  border: 1px dashed color-mix(in srgb, var(--accent) 30%, var(--line));
  border-radius: 20px;
  background: color-mix(in srgb, var(--accent) 3%, var(--surface));
  text-align: center;
}

.empty-icon {
  display: grid;
  place-items: center;
  width: 58px;
  height: 58px;
  border-radius: 18px;
  margin-bottom: 6px;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 12%, transparent);
}

.empty-title {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
}

.empty-desc {
  margin: 0 0 10px;
  max-width: 420px;
  font-size: 12px;
  color: var(--muted);
}

/* ── 新建弹窗 ── */
.create-head,
.create-body {
  --surface: #ffffff;
  --surface-soft: #f6f8fa;
  --line: #e8ebf0;
  --text: #1f2329;
  --muted: #86909c;
  --accent: #18a058;
  color: var(--text);
}

.create-head {
  display: flex;
  align-items: center;
  gap: 12px;
}

.create-icon {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  border-radius: 13px;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 12%, transparent);
}

.create-head h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
}

.create-head p {
  margin: 3px 0 0;
  font-size: 12px;
  color: var(--muted);
}

.delete-icon {
  color: #d03050;
  background: color-mix(in srgb, #d03050 12%, transparent);
}

.delete-alert {
  margin-bottom: 14px;
  border-radius: 12px;
  line-height: 1.65;
}

.delete-alert code {
  padding: 1px 5px;
  border-radius: 5px;
  background: color-mix(in srgb, #d03050 8%, transparent);
  font-size: 11px;
}

.modal-tip {
  margin: 0 0 14px;
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--surface-soft);
  border: 1px solid var(--line);
  font-size: 12px;
  line-height: 1.65;
  color: var(--muted);
}

.modal-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

[data-theme='dark'] .create-head,
[data-theme='dark'] .create-body {
  --surface: #1b1b20;
  --surface-soft: #232329;
  --line: rgba(255, 255, 255, 0.09);
  --text: rgba(255, 255, 255, 0.92);
  --muted: rgba(255, 255, 255, 0.5);
}

@keyframes rise-in {
  from {
    opacity: 0;
    transform: translateY(8px);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

.restart-body {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 18px;
  padding: 20px 8px 10px;
}

.restart-hint {
  margin: 0;
  color: #4e5969;
  font-size: 14px;
  text-align: center;
}

[data-theme='dark'] .restart-hint {
  color: #a9b4c0;
}

@media (max-width: 640px) {
  .projects-page {
    padding: 20px 14px 80px;
  }

  .page-title {
    font-size: 24px;
  }

  .current-card {
    padding: 18px;
  }

  .current-avatar {
    width: 48px;
    height: 48px;
    border-radius: 15px;
    font-size: 21px;
  }

  .current-name {
    font-size: 22px;
  }

  .project-grid {
    grid-template-columns: 1fr;
  }

  .detail-row {
    grid-template-columns: 20px minmax(0, 1fr) auto 28px;
  }

  .detail-time {
    display: none;
  }
}
</style>