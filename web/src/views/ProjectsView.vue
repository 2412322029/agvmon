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
        <n-button quaternary round :loading="loading" @click="load">
          <template #icon><n-icon :component="RefreshOutline" /></template>
          刷新
        </n-button>
        <n-button type="primary" round @click="openCreate">
          <template #icon><n-icon :component="AddOutline" /></template>
          新建项目
        </n-button>
      </div>
    </header>

    <n-alert v-if="forbidden" type="warning" :bordered="false" class="page-alert">
      项目管理仅允许本机或白名单 IP 使用。请在本机打开本页，或把来源 IP 加入
      config.toml 的 <code>[admin] allowed_hosts</code> 后重启服务。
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
          <n-button v-if="!current.initialized" type="primary" round @click="openSetupWizard">
            开始初始化
          </n-button>
          <n-button v-else secondary round @click="openSetupWizard">重新引导</n-button>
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
          <n-button size="small" type="primary" round @click="openCreate">新建项目</n-button>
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
            </div>

            <div class="card-foot">
              <span v-if="project.current" class="foot-current">
                <n-icon :component="CheckmarkCircle" /> 配置已替换到根目录
              </span>
              <n-button
                v-else
                size="small"
                secondary
                round
                :loading="switchingId === project.id"
                @click="confirmSwitch(project)"
              >
                切换到此项目
              </n-button>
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
          和管理白名单都会清空；创建后立即切换并进入初始化引导。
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
  </div>
</template>

<script setup>
import {
  AddOutline,
  CheckmarkCircle,
  FingerPrintOutline,
  LayersOutline,
  RefreshOutline,
  RocketOutline,
  TimeOutline,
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
import { computed, onMounted, ref } from 'vue'
import { currentProjectName, openSetupWizard } from '../composables/projectSetup'
import { useAccentColor } from '../composables/theme'

const message = useMessage()
const dialog = useDialog()
const { accentColor } = useAccentColor()
const accentStyle = computed(() => ({ '--accent': accentColor.value || '#18a058' }))

const loading = ref(false)
const error = ref('')
const forbidden = ref(false)
const current = ref(null)
const projects = ref([])
const needsSetup = ref(false)

const createVisible = ref(false)
const newName = ref('')
const creating = ref(false)
const switchingId = ref('')

function initialOf(name) {
  return String(name || '?').trim().slice(0, 1).toUpperCase() || '?'
}

function formatTime(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

async function load() {
  loading.value = true
  error.value = ''
  forbidden.value = false
  try {
    const res = await fetch('/api/projects', { cache: 'no-store' })
    if (res.status === 403) {
      forbidden.value = true
      current.value = null
      projects.value = []
      return
    }
    const data = await res.json()
    if (data.message !== 'success') {
      error.value = data.errors?.[0] || '加载项目列表失败'
      return
    }
    current.value = data.current || null
    projects.value = data.projects || []
    needsSetup.value = !!data.needs_setup
    if (current.value?.name) currentProjectName.value = current.value.name
  } catch (e) {
    error.value = '加载项目列表失败：' + e.message
  } finally {
    loading.value = false
  }
}

function confirmSwitch(project) {
  dialog.warning({
    title: `切换到「${project.name}」？`,
    content: '当前根目录 config.toml 会被该项目的配置替换。端口、Redis、实时数据源等启动期配置需要重启服务后才会完全生效。',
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
    const data = await res.json()
    if (data.message !== 'success') {
      message.error('切换失败：' + (data.errors?.[0] || '未知错误'))
      return
    }
    currentProjectName.value = data.current?.name || project.name
    message.success(`已切换到「${project.name}」，配置已替换；建议重启服务`)
    setTimeout(() => window.location.reload(), 1200)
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
    const data = await res.json()
    if (data.message !== 'success') {
      message.error('创建失败：' + (data.errors?.[0] || '未知错误'))
      return
    }
    createVisible.value = false
    currentProjectName.value = name
    message.success(`已创建并切换到「${name}」，即将进入初始化引导`)
    setTimeout(() => window.location.reload(), 1200)
  } catch (e) {
    message.error('创建失败：' + e.message)
  } finally {
    creating.value = false
  }
}

onMounted(load)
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
}
</style>