<template>
  <n-modal
    :show="setupWizardVisible"
    preset="card"
    class="project-setup-modal"
    style="width: min(820px, 94vw)"
    :mask-closable="false"
    @update:show="onShowChange"
  >
    <template #header>
      <div class="wizard-header" :style="accentStyle">
        <span class="header-icon"><n-icon :component="SettingsOutline" :size="22" /></span>
        <div class="header-copy">
          <h2>项目初始化引导</h2>
          <p>确认必要连接参数与安全设置，保存后写入当前项目的 config.toml</p>
        </div>
        <n-tag v-if="currentName" size="small" round :bordered="false" class="header-chip">
          {{ currentName }}
        </n-tag>
      </div>
    </template>

    <div class="wizard" :style="accentStyle">
      <div class="wizard-summary">
        <span class="summary-item">
          <n-icon :component="LayersOutline" />
          {{ GROUPS.length }} 组配置
        </span>
        <span class="summary-item">
          <n-icon :component="CheckmarkCircleOutline" />
          {{ fieldCount }} 项
        </span>
        <span class="summary-item security">
          <n-icon :component="ShieldCheckmarkOutline" />
          {{ securityCount }} 项安全配置
        </span>
      </div>

      <n-alert v-if="!loading && !canWrite" type="error" :bordered="false" class="wizard-alert">
        当前来源没有配置读写权限。请在本机操作，或把来源 IP 加入 config.toml 的
        <code>[admin] allowed_hosts</code> 后重启服务。
      </n-alert>

      <n-spin :show="loading">
        <div class="wizard-body">
          <section
            v-for="(group, index) in GROUPS"
            :key="group.title"
            class="wizard-section"
            :class="{ security: group.security }"
          >
            <header class="section-head">
              <span class="section-index">{{ String(index + 1).padStart(2, '0') }}</span>
              <div class="section-copy">
                <h3>
                  {{ group.title }}
                  <span v-if="group.security" class="sec-badge">
                    <n-icon :component="ShieldCheckmarkOutline" />
                    安全
                  </span>
                </h3>
                <p v-if="group.desc">{{ group.desc }}</p>
              </div>
            </header>

            <div class="section-fields">
              <div v-for="field in group.fields" :key="field.key" class="field-row">
                <div class="field-label">
                  <span class="field-name">
                    {{ field.label }}
                    <span v-if="field.required" class="required">*</span>
                  </span>
                  <code>{{ field.key }}</code>
                </div>

                <div class="field-control">
                  <n-switch
                    v-if="field.type === 'bool'"
                    v-model:value="form[field.key]"
                    :disabled="!canWrite"
                  >
                    <template #checked>开启</template>
                    <template #unchecked>关闭</template>
                  </n-switch>

                  <n-input-number
                    v-else-if="field.type === 'int'"
                    v-model:value="form[field.key]"
                    size="small"
                    :disabled="!canWrite"
                    style="width: 180px"
                  />

                  <n-select
                    v-else-if="field.type === 'select'"
                    v-model:value="form[field.key]"
                    size="small"
                    :options="field.options"
                    :disabled="!canWrite"
                  />

                  <n-input
                    v-else-if="field.type === 'list' || field.type === 'list-secret'"
                    v-model:value="form[field.key]"
                    type="textarea"
                    size="small"
                    :autosize="{ minRows: 2, maxRows: 5 }"
                    :disabled="!canWrite"
                    :placeholder="field.placeholder || '一行一个'"
                    class="mono-input"
                  />

                  <n-input
                    v-else
                    v-model:value="form[field.key]"
                    size="small"
                    :type="field.type === 'secret' ? 'password' : 'text'"
                    show-password-on="click"
                    :disabled="!canWrite"
                    :placeholder="field.placeholder || ''"
                  />

                  <span v-if="field.hint" class="field-hint">{{ field.hint }}</span>
                </div>
              </div>
            </div>
          </section>
        </div>
      </n-spin>
    </div>

    <template #footer>
      <div class="wizard-footer" :style="accentStyle">
        <span class="footer-note">
          保存后建议重启服务，端口、Redis、实时数据源等启动期配置才会完全生效。
        </span>
        <div class="footer-actions">
          <n-button quaternary round @click="closeSetupWizard">稍后再说</n-button>
          <n-button
            type="primary"
            round
            :loading="saving"
            :disabled="loading || !canWrite"
            @click="save"
          >
            保存初始化配置
          </n-button>
        </div>
      </div>
    </template>
  </n-modal>
</template>

<script setup>
import {
  CheckmarkCircleOutline,
  LayersOutline,
  SettingsOutline,
  ShieldCheckmarkOutline,
} from '@vicons/ionicons5'
import {
  NAlert,
  NButton,
  NIcon,
  NInput,
  NInputNumber,
  NModal,
  NSelect,
  NSpin,
  NSwitch,
  NTag,
  useMessage,
} from 'naive-ui'
import { computed, reactive, ref, watch } from 'vue'
import {
  closeSetupWizard,
  currentProjectName,
  setupWizardVisible,
} from '../composables/projectSetup'
import { useAccentColor } from '../composables/theme'

const message = useMessage()
const { accentColor } = useAccentColor()
const accentStyle = computed(() => ({ '--accent': accentColor.value || '#18a058' }))

const loading = ref(false)
const saving = ref(false)
const canWrite = ref(false)
const currentName = ref('')
const form = reactive({})

const GROUPS = [
  {
    title: '项目',
    desc: '项目名称用于项目列表与切换，会随配置一起保存。',
    fields: [
      { key: 'project.name', label: '项目名称', type: 'str', required: true, placeholder: '如：默认项目' },
    ],
  },
  {
    title: 'RCS 连接（必要）',
    desc: '监控、地图、任务与实时数据都依赖这里的 RCS 地址和账号。',
    fields: [
      { key: 'rcms.host', label: 'RCS Portal 地址', type: 'str', placeholder: 'https://host/portal/' },
      { key: 'rcms.username', label: 'RCS 用户名', type: 'str' },
      { key: 'rcms.password', label: 'RCS 密码', type: 'secret', placeholder: '留空表示不修改' },
      { key: 'rcms.map_code', label: '默认地图代码', type: 'str', placeholder: '如 BB' },
    ],
  },
  {
    title: '实时数据（必要）',
    fields: [
      {
        key: 'realtime.source',
        label: '实时数据源',
        type: 'select',
        options: [
          { label: 'EXMQ（RCS 4.x MQTT）', value: 'exmq' },
          { label: 'UDP 监控流（无需 MQTT 账号）', value: 'udp' },
          { label: 'ZeroMQ（兼容旧 3.x）', value: 'zeromq' },
        ],
      },
    ],
  },
  {
    title: '服务与存储（必要）',
    desc: '修改监听端口、Redis 地址后必须重启服务才会生效。',
    fields: [
      { key: 'web.host', label: '监听地址', type: 'str', hint: '0.0.0.0 所有网卡 / 127.0.0.1 仅本机' },
      { key: 'web.port', label: 'Web 端口', type: 'int' },
      { key: 'redis.host', label: 'Redis 地址', type: 'str' },
      { key: 'redis.port', label: 'Redis 端口', type: 'int' },
      { key: 'redis.db', label: 'Redis 库号', type: 'int' },
    ],
  },
  {
    title: '安全设置',
    security: true,
    desc: '这些配置决定谁能远程管理、执行脚本或使用终端，建议首次就确认。',
    fields: [
      {
        key: 'admin.allowed_hosts',
        label: '远程管理白名单 IP',
        type: 'list',
        hint: '一行一个。进入白名单后与在本机操作等同：可重启、改配置并看到明文密钥。',
      },
      { key: 'user_script.allow_remote', label: '允许远程调用用户脚本', type: 'bool' },
      {
        key: 'user_script.api_key',
        label: '用户脚本 API Key',
        type: 'secret',
        placeholder: '留空表示不修改或不允许远程调用',
      },
      { key: 'webshell.enabled', label: '启用 Web Shell', type: 'bool' },
      { key: 'webshell.allowed_hosts', label: 'Web Shell 允许的 IP', type: 'list' },
      { key: 'ai.enabled', label: '启用 AI 助手', type: 'bool' },
      { key: 'ai.api_key', label: 'AI 模型 API Key', type: 'secret', placeholder: '留空表示不修改' },
    ],
  },
  {
    title: 'AGV 连接',
    desc: 'SSH 登录 AGV 时依次尝试的账号；留空列表表示不配置。',
    fields: [
      { key: 'agv.usernames', label: 'SSH 用户名', type: 'list' },
      { key: 'agv.passwords', label: 'SSH 密码', type: 'list-secret' },
    ],
  },
]

const fieldCount = computed(() => GROUPS.reduce((sum, group) => sum + group.fields.length, 0))
const securityCount = computed(() =>
  GROUPS.filter((group) => group.security).reduce((sum, group) => sum + group.fields.length, 0),
)

function flattenConfig(obj, prefix = '', out = {}) {
  for (const [k, v] of Object.entries(obj || {})) {
    const full = prefix ? `${prefix}.${k}` : k
    if (v !== null && typeof v === 'object' && !Array.isArray(v)) {
      flattenConfig(v, full, out)
    } else {
      out[full] = v
    }
  }
  return out
}

function splitLines(value) {
  return String(value ?? '')
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean)
}

async function load() {
  loading.value = true
  canWrite.value = false
  try {
    const res = await fetch('/api/rcms/get_config', { cache: 'no-store' })
    const data = await res.json()
    if (data.message !== 'success') {
      message.error('加载配置失败：' + (data.errors?.[0] || '未知错误'))
      return
    }
    canWrite.value = data.can_write === true
    const flat = flattenConfig(data.data)
    for (const group of GROUPS) {
      for (const field of group.fields) {
        const value = flat[field.key]
        if (field.type === 'bool') form[field.key] = value === true
        else if (field.type === 'int') form[field.key] = value == null ? null : Number(value)
        else if (field.type === 'list' || field.type === 'list-secret') {
          form[field.key] = Array.isArray(value) ? value.join('\n') : ''
        } else form[field.key] = value == null ? '' : String(value)
      }
    }
    currentName.value = String(form['project.name'] || currentProjectName.value || '')
  } catch (e) {
    message.error('加载配置失败：' + e.message)
  } finally {
    loading.value = false
  }
}

async function save() {
  const projectName = String(form['project.name'] || '').trim()
  if (!projectName) {
    message.warning('请填写项目名称')
    return
  }
  for (const [key, label] of [['web.port', 'Web 端口'], ['redis.port', 'Redis 端口'], ['redis.db', 'Redis 库号']]) {
    const n = Number(form[key])
    const invalid = !Number.isInteger(n) || n < 0 || (key !== 'redis.db' && (n < 1 || n > 65535))
    if (invalid) {
      message.warning(`请填写有效的${label}`)
      return
    }
  }

  const payload = { 'project.initialized': true }
  for (const group of GROUPS) {
    for (const field of group.fields) {
      const raw = form[field.key]
      if (field.type === 'bool') payload[field.key] = raw === true
      else if (field.type === 'int') payload[field.key] = raw == null ? 0 : Number(raw)
      else if (field.type === 'list' || field.type === 'list-secret') payload[field.key] = splitLines(raw)
      else payload[field.key] = String(raw ?? '')
    }
  }

  saving.value = true
  try {
    const res = await fetch('/api/rcms/update_config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    const data = await res.json()
    if (data.message !== 'success') {
      message.error('保存失败：' + (data.errors?.[0] || '未知错误'))
      return
    }
    currentProjectName.value = projectName
    message.success('初始化配置已保存，建议重启服务使其完全生效')
    closeSetupWizard()
  } catch (e) {
    message.error('保存失败：' + e.message)
  } finally {
    saving.value = false
  }
}

function onShowChange(show) {
  if (!show) closeSetupWizard()
}

watch(setupWizardVisible, (visible) => {
  if (visible) load()
})
</script>

<style scoped>
.wizard,
.wizard-header,
.wizard-footer {
  --surface: #ffffff;
  --surface-soft: #f6f8fa;
  --line: #e8ebf0;
  --text: #1f2329;
  --text-soft: #4e5969;
  --muted: #86909c;
  color: var(--text);
}

/* ── 自定义头部 ── */
.wizard-header {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 4px 2px;
}

.header-icon {
  display: grid;
  place-items: center;
  width: 46px;
  height: 46px;
  flex-shrink: 0;
  border-radius: 14px;
  color: #fff;
  background: linear-gradient(135deg, color-mix(in srgb, var(--accent) 86%, #fff), var(--accent));
  box-shadow: 0 12px 24px -14px color-mix(in srgb, var(--accent) 70%, transparent);
}

.header-copy {
  flex: 1;
  min-width: 0;
}

.header-copy h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 800;
  letter-spacing: -0.01em;
}

.header-copy p {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--muted);
}

.header-chip {
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 12%, transparent);
  font-weight: 600;
}

/* ── 顶部摘要 ── */
.wizard-summary {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.summary-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-soft);
  background: var(--surface-soft);
  border: 1px solid var(--line);
}

.summary-item.security {
  color: #b7791f;
  background: rgba(240, 160, 32, 0.09);
  border-color: rgba(240, 160, 32, 0.24);
}

.wizard-alert {
  margin-bottom: 14px;
  border-radius: 12px;
}

/* ── 表单区 ── */
.wizard-body {
  max-height: min(60vh, 620px);
  overflow-y: auto;
  padding: 2px 6px 2px 2px;
  scrollbar-width: thin;
}

.wizard-body::-webkit-scrollbar {
  width: 8px;
}

.wizard-body::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: color-mix(in srgb, var(--muted) 28%, transparent);
}

.wizard-section {
  padding: 16px 18px 6px;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: var(--surface);
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.03);
}

.wizard-section + .wizard-section {
  margin-top: 14px;
}

.wizard-section.security {
  border-color: rgba(240, 160, 32, 0.28);
  background:
    linear-gradient(150deg, rgba(240, 160, 32, 0.055), var(--surface) 46%);
}

.section-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding-bottom: 12px;
  border-bottom: 1px dashed var(--line);
}

.section-index {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  flex-shrink: 0;
  border-radius: 10px;
  font-size: 11px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 11%, transparent);
}

.wizard-section.security .section-index {
  color: #b7791f;
  background: rgba(240, 160, 32, 0.14);
}

.section-copy {
  min-width: 0;
}

.section-copy h3 {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  font-size: 14px;
  font-weight: 700;
}

.section-copy p {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.55;
  color: var(--muted);
}

.sec-badge {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 700;
  color: #b7791f;
  background: rgba(240, 160, 32, 0.13);
}

/* ── 字段行 ── */
.section-fields {
  padding: 4px 0;
}

.field-row {
  display: grid;
  grid-template-columns: 190px 1fr;
  gap: 16px;
  padding: 11px 0;
  align-items: start;
}

.field-row + .field-row {
  border-top: 1px solid color-mix(in srgb, var(--line) 65%, transparent);
}

.field-label {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding-top: 3px;
}

.field-name {
  font-size: 13px;
  font-weight: 600;
  line-height: 1.35;
}

.field-label code {
  font-size: 11px;
  color: var(--muted);
  opacity: 0.8;
  word-break: break-all;
}

.field-control {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.field-control :deep(.n-switch) {
  align-self: flex-start;
}

.mono-input :deep(textarea) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

.field-hint {
  font-size: 11px;
  line-height: 1.55;
  color: var(--muted);
}

.required {
  color: #d03050;
}

/* ── 底部 ── */
.wizard-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}

.footer-note {
  max-width: 520px;
  font-size: 11px;
  line-height: 1.55;
  color: var(--muted);
}

.footer-actions {
  display: flex;
  gap: 10px;
}

[data-theme='dark'] .wizard,
[data-theme='dark'] .wizard-header,
[data-theme='dark'] .wizard-footer {
  --surface: #1b1b20;
  --surface-soft: #232329;
  --line: rgba(255, 255, 255, 0.09);
  --text: rgba(255, 255, 255, 0.92);
  --text-soft: rgba(255, 255, 255, 0.72);
  --muted: rgba(255, 255, 255, 0.5);
}

[data-theme='dark'] .wizard-section.security {
  background:
    linear-gradient(150deg, rgba(240, 160, 32, 0.09), var(--surface) 50%);
}

@media (max-width: 640px) {
  .wizard-header {
    gap: 10px;
  }

  .header-icon {
    width: 40px;
    height: 40px;
  }

  .header-copy h2 {
    font-size: 16px;
  }

  .header-chip {
    display: none;
  }

  .wizard-section {
    padding: 14px 14px 4px;
  }

  .field-row {
    grid-template-columns: 1fr;
    gap: 7px;
  }

  .wizard-footer {
    align-items: stretch;
    flex-direction: column;
  }

  .footer-actions {
    justify-content: flex-end;
  }
}
</style>