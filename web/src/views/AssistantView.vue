<script setup>
import { computed, inject, onUnmounted, reactive, ref, watch, nextTick, onMounted } from 'vue'
import { marked } from 'marked'
import {
  NAlert,
  NButton,
  NCard,
  NForm,
  NFormItem,
  NInput,
  NInputNumber,
  NModal,
  NPopover,
  NScrollbar,
  NSpace,
  NSpin,
  NSwitch,
  NTag,
  NText,
  useMessage,
} from 'naive-ui'
import { useRouter } from 'vue-router'
import { useAi } from '../composables/useAi'

const router = useRouter()
const message = useMessage()
const ai = useAi()

// 对话区要实心底：本站支持自定义背景图和毛玻璃，透明底读日志/表格很累
const darkMode = inject('darkMode', ref(localStorage.getItem('dark_mode') === 'true'))
// 后端 /api/ai/config 只接受本机写入；这里只是提前把表单置灰，别让人白填
const isLocalhost = ['localhost', '127.0.0.1', '::1', '[::1]'].includes(location.hostname)
const surfaces = computed(() =>
  darkMode.value
    ? {
        '--page': '#1e1f22', '--card': '#26272b', '--ai': '#2c2d32', '--ai-border': '#3a3b40',
        '--user': '#173753', '--user-border': '#1f4c73', '--line': '#3a3b40', '--head': '#2f3035',
      }
    : {
        '--page': '#fbfbfd', '--card': '#ffffff', '--ai': '#f3f4f7', '--ai-border': '#e4e6ea',
        '--user': '#e8f3ff', '--user-border': '#c9e2ff', '--line': '#e4e6ea', '--head': '#f5f6f8',
      }
)

const input = ref('')
const scrollRef = ref(null)
const collapsed = ref({})

// AI 配置直接在这一页改：设置页靠 config.toml 里存在 [ai] 段才渲染，
// 现场很多机器是手改文件，找不到地方填 key 就等于功能不可用
const showConfig = ref(false)
const saving = ref(false)
const testing = ref(false)
const testResult = ref(null)

const form = reactive({
  base_url: '',
  model: '',
  api_key: '',
  allow_write: false,
  require_confirm: true,
  allow_remote: false,
  api_key_remote: '',
  max_tool_rounds: 8,
  max_api_calls: 6,
  max_search_calls: 2,
  result_budget_bytes: 6000,
  legacy_apis: false,
  upstream_probe: true,
  probe_timeout_s: 2,
  system_hint: '',
})
const keySet = ref({ api_key: false, api_key_remote: false })

// 远程调用方自己的通行证（X-API-Key）。和上面那把模型 Key 完全是两回事：
// 模型 Key 只写进服务端 config.toml，永远不下发；这把由使用页面的人填，存本机。
const showKeyBox = ref(false)
const keyDraft = ref('')

function openKeyBox() {
  keyDraft.value = ai.remoteKey.value
  showKeyBox.value = true
}

function saveKey() {
  ai.setRemoteKey(keyDraft.value)
  showKeyBox.value = false
  message.success(ai.remoteKey.value ? '已保存，本浏览器后续请求都会带上' : '已清除本浏览器的 Key')
  ai.loadConfig().then(syncForm)
}

watch(
  () => ai.needKey.value,
  (need) => { if (need) openKeyBox() }
)

function syncForm() {
  const c = ai.config.value
  if (!c) return
  for (const k of Object.keys(form)) {
    if (c[k] !== undefined && c[k] !== null) form[k] = c[k]
  }
  keySet.value = { api_key: !!c.api_key_set, api_key_remote: !!c.api_key_remote_set }
}

async function saveConfig() {
  saving.value = true
  const values = { ...form }
  // 后端只回"配没配"不回明文 key，所以留空 = 保持原值不动
  if (!values.api_key) delete values.api_key
  if (!values.api_key_remote) delete values.api_key_remote
  const res = await ai.saveConfig(values)
  saving.value = false
  if (res.ok) {
    await ai.loadConfig()
    syncForm()
    message.success('已保存到 config.toml')
  } else {
    message.error(res.error || '保存失败')
  }
}

async function runTest() {
  testing.value = true
  testResult.value = await ai.testConnection()
  testing.value = false
  if (!testResult.value?.error) await ai.loadConfig()
}

const SUGGESTIONS = [
  '现在有几台车在线？分别在干什么',
  '最近 30 分钟的异常记录里，最严重的是哪条，原因是什么',
  '1 号车为什么不动了？查任务、状态和路径',
  '封锁区域和充电桩现在什么情况',
  'WCS 设备有没有离线或故障',
  '地图配置里有多少节点和边，有没有孤立点',
]

const configured = computed(() => !ai.config.value || ai.config.value.api_key_set)
const notLocal = computed(() => /只允许本机/.test(ai.error.value || ''))
const busy = ai.busy

// 运行过程要有"活着"的感觉：跑的时候每 200ms 刷一次耗时
const now = ref(Date.now())
let ticker = null
watch(
  busy,
  (running) => {
    if (running) {
      now.value = Date.now()
      ticker = setInterval(() => { now.value = Date.now() }, 200)
    } else if (ticker) {
      clearInterval(ticker)
      ticker = null
    }
  }
)
onUnmounted(() => { if (ticker) clearInterval(ticker) })

// 模型输出里可能夹带 HTML（日志文本、外部数据都可能进提示词），
// 所以先把原文转义再交给 marked：只渲染 markdown 语法，不渲染任何 HTML 标签。
function escapeHtml(text) {
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

marked.use({
  gfm: true,
  breaks: true,
  renderer: {
    link({ href, title, tokens }) {
      const url = href || ''
      if (!/^(https?:|mailto:|#|\/)/i.test(url)) return escapeHtml(this.parser.parseInline(tokens))
      const label = this.parser.parseInline(tokens)
      const t = title ? ` title="${escapeHtml(title)}"` : ''
      return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer"${t}>${label}</a>`
    },
  },
})

function renderMarkdown(text) {
  if (!text) return ''
  return marked.parse(escapeHtml(text))
}

const isOpen = (index) => collapsed.value[index] !== false

function toggleTrace(index) {
  collapsed.value[index] = !isOpen(index)
}

function stepsOf(msg) {
  const out = []
  let round = null
  for (const t of msg.trace || []) {
    const r = t.round ?? round
    const newRound = r !== null && r !== round
    round = r ?? round
    out.push({ ...t, key: `${t.id}-${t.time}-${out.length}`, newRound })
  }
  return out
}

function apiCount(msg) {
  return (msg.trace || []).filter((t) => t.kind === 'api').length
}

function msText(ms) {
  if (ms == null) return ''
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`
}

function stepElapsed(t) {
  if (t.state !== 'running') return ''
  return msText(Math.max(0, now.value - t.time))
}

function msgElapsed(msg) {
  if (msg.elapsed) return msText(msg.elapsed)
  if (msg.streaming) return msText(Math.max(0, now.value - (msg.startedAt || msg.time)))
  return ''
}

function argsText(t) {
  if (t.kind === 'meta') return t.argsBrief || ''
  const bits = []
  if (t.query && Object.keys(t.query).length) bits.push('query ' + JSON.stringify(t.query))
  if (t.body !== undefined && t.body !== null && t.body !== '') {
    const b = typeof t.body === 'string' ? t.body : JSON.stringify(t.body)
    bits.push('body ' + (b.length > 90 ? b.slice(0, 90) + '…' : b))
  }
  if (t.fields && t.fields.length) bits.push('fields ' + t.fields.join(','))
  return bits.join(' · ')
}

function stepText(t) {
  if (t.kind === 'meta') return t.tool === 'search_apis' ? `检索接口 ${t.argsBrief || ''}` : `查看参数 ${t.argsBrief || ''}`
  return `${t.method} ${t.path}`
}

function stateIcon(t) {
  if (t.state === 'running') return '…'
  if (t.state === 'interrupted') return '⏹'
  return t.state === 'ok' ? '✓' : '✕'
}

const runningHint = computed(() => {
  const last = ai.messages.value[ai.messages.value.length - 1]
  if (!last || !last.streaming) return ''
  const running = (last.trace || []).filter((t) => t.state === 'running').pop()
  if (running) return `正在 ${stepText(running)}`
  const n = (last.trace || []).length
  return n ? `等模型回话（已查 ${apiCount(last)} 个接口）…` : '模型思考中…'
})

async function scrollToBottom() {
  await nextTick()
  const el = scrollRef.value?.getScrollContainer?.() || scrollRef.value?.wrapEl
  if (el) el.scrollTop = el.scrollHeight
}

watch(
  () => [
    ai.messages.value.length,
    ai.messages.value.map((m) => (m.content || '') + (m.reasoning || '') + (m.trace || []).length).join(','),
  ].join('|'),
  scrollToBottom
)

function submit() {
  if (busy.value) return
  const text = input.value.trim()
  if (!text) return
  input.value = ''
  ai.send(text)
}

function useSuggestion(text) {
  input.value = text
  submit()
}

function tierLabel(tier) {
  if (tier === 'dangerous') return '危险'
  if (tier === 'write') return '写'
  return '查'
}

function tierType(tier) {
  if (tier === 'dangerous') return 'error'
  if (tier === 'write') return 'warning'
  return 'default'
}

async function copyLast() {
  const last = [...ai.messages.value].reverse().find((m) => m.role === 'assistant' && m.content)
  if (!last) return
  try {
    await navigator.clipboard.writeText(last.content)
    message.success('已复制回答')
  } catch (e) {
    message.error('复制失败，可手动选择文本')
  }
}

function onKeydown(e) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    submit()
  }
}

onMounted(async () => {
  await ai.loadConfig()
  syncForm()
  ai.loadCapabilities()
})
</script>

<template>
  <div class="assistant-page" :style="surfaces">
    <n-card :bordered="false" class="head-card" size="small">
      <div class="head-row">
        <div class="head-left">
          <n-text style="font-size: 18px; font-weight: 600;">AI 运维助手</n-text>
          <n-tag v-if="ai.config.value" size="small" :bordered="false" type="info" style="margin-left: 8px;">
            {{ ai.config.value.model }}
          </n-tag>
          <n-tag v-if="ai.config.value && !ai.config.value.allow_write" size="small" :bordered="false" type="warning">
            只读
          </n-tag>
          <n-text v-if="!configured" depth="3" style="font-size: 12px; margin-left: 8px;">未配置 API Key</n-text>
        </div>
        <n-space :size="8">
          <n-button size="small" tertiary :disabled="!ai.messages.value.length" @click="copyLast">复制回答</n-button>
          <n-button size="small" secondary @click="ai.reset()">新对话</n-button>
          <n-button size="small" secondary @click="showConfig = true">模型配置</n-button>
          <n-button size="small" :type="ai.needKey.value ? 'warning' : 'default'" tertiary @click="openKeyBox">
            {{ ai.remoteKey.value ? '调用 Key ✓' : '调用 Key' }}
          </n-button>
          <n-button size="small" tertiary @click="router.push('/setting')">设置</n-button>
        </n-space>
      </div>
    </n-card>

    <n-modal v-model:show="showKeyBox" preset="card" title="远程调用 Key（X-API-Key）"
      style="width: 520px; max-width: 94vw;" :bordered="false" size="small">
      <n-alert type="info" :bordered="false" size="small" style="margin-bottom: 12px;">
        从别的电脑打开本页面时，服务端要求请求头带 <code>X-API-Key</code>。
        这里填的是服务端 <code>[ai] api_key_remote</code> 的值（由运行 agvmon 的那台机器设置），
        不是模型的 API Key。本机访问不需要填。
      </n-alert>
      <n-input v-model:value="keyDraft" type="password" show-password-on="click"
        placeholder="服务端设置的 api_key_remote" @keyup.enter="saveKey" />
      <n-space justify="space-between" align="center" style="margin-top: 12px;">
        <n-text depth="3" style="font-size: 12px;">只存在本浏览器的 localStorage，随每次请求发出</n-text>
        <n-space :size="8">
          <n-button size="small" tertiary @click="keyDraft = ''">清除</n-button>
          <n-button size="small" type="primary" @click="saveKey">保存</n-button>
        </n-space>
      </n-space>
    </n-modal>

    <n-modal v-model:show="showConfig" preset="card" title="AI 助手配置" style="width: 620px; max-width: 94vw;"
      :bordered="false" size="small">
      <n-alert v-if="!isLocalhost" type="warning" :bordered="false" size="small" style="margin-bottom: 12px;">
        当前浏览器不是本机，配置只能由运行 agvmon 的那台电脑修改。
      </n-alert>
      <n-form label-placement="left" label-width="112" size="small" :disabled="!isLocalhost">
        <n-form-item label="接口地址">
          <n-input v-model:value="form.base_url" placeholder="https://…/v1" />
        </n-form-item>
        <n-form-item label="模型名">
          <n-input v-model:value="form.model" placeholder="模型 ID 或 ep-xxx 接入点" />
        </n-form-item>
        <n-form-item label="API Key">
          <n-input v-model:value="form.api_key" type="password" show-password-on="click"
            :placeholder="keySet.api_key ? '已配置（留空表示不修改）' : '必填'" />
        </n-form-item>
        <n-form-item label="允许下发指令">
          <n-switch v-model:value="form.allow_write" size="small" />
          <n-text depth="3" style="margin-left: 10px; font-size: 12px;">
            关闭时只能查询；开启后危险接口仍需逐次确认
          </n-text>
        </n-form-item>
        <n-form-item label="允许远程调用">
          <n-switch v-model:value="form.allow_remote" size="small" />
          <n-text depth="3" style="margin-left: 10px; font-size: 12px;">
            开启后别的电脑要带请求头 X-API-Key
          </n-text>
        </n-form-item>
        <n-form-item v-if="form.allow_remote" label="远程调用 Key">
          <n-input v-model:value="form.api_key_remote" type="password" show-password-on="click"
            :placeholder="keySet.api_key_remote ? '已配置（留空表示不修改）' : '别的电脑填到「调用 Key」里的那把'" />
        </n-form-item>
        <n-form-item label="最多轮次">
          <n-input-number v-model:value="form.max_tool_rounds" :min="1" :max="30" size="small" />
          <n-text depth="3" style="margin-left: 10px; font-size: 12px;">模型往返几轮；每轮都重发上下文</n-text>
        </n-form-item>
        <n-form-item label="最多调用数">
          <n-input-number v-model:value="form.max_api_calls" :min="1" :max="40" size="small" />
          <n-text depth="3" style="margin-left: 10px; font-size: 12px;">一个问题最多调几个接口，防乱查</n-text>
        </n-form-item>
        <n-form-item label="返回预算">
          <n-input-number v-model:value="form.result_budget_bytes" :min="1000" :max="40000" :step="1000" size="small" />
          <n-text depth="3" style="margin-left: 10px; font-size: 12px;">单个接口结果进上下文的字节上限</n-text>
        </n-form-item>
        <n-form-item label="3.x 遗留接口">
          <n-switch v-model:value="form.legacy_apis" size="small" />
          <n-text depth="3" style="margin-left: 10px; font-size: 12px;">
            现场是 RCS 4.x 就保持关闭，否则模型会去调 XML 地图等无关接口
          </n-text>
        </n-form-item>
        <n-form-item label="调用前预检">
          <n-switch v-model:value="form.upstream_probe" size="small" />
          <n-text depth="3" style="margin-left: 10px; font-size: 12px;">
            先探 RCS/WCS 通不通再调接口；离线现场就不会把次数耗在超时上
          </n-text>
        </n-form-item>
        <n-form-item label="预检超时(秒)">
          <n-input-number v-model:value="form.probe_timeout_s" :min="0.2" :max="10" :step="0.5" size="small" />
        </n-form-item>
        <n-form-item label="现场约定">
          <n-input v-model:value="form.system_hint" type="textarea" :autosize="{ minRows: 1, maxRows: 3 }"
            placeholder="追加到系统提示，如：只关注 BB 厂区，车号 1-20" />
        </n-form-item>
      </n-form>
      <n-space justify="space-between" align="center">
        <n-text depth="3" style="font-size: 12px;">
          <template v-if="testResult">
            <span :style="{ color: testResult.ok ? '#18a058' : '#d03050' }">
              {{ testResult.ok ? `连通正常（${testResult.latency_ms}ms）：${testResult.reply || ''}` : (testResult.error || testResult.reply || '失败') }}
            </span>
          </template>
          <template v-else>Key 只写进 config.toml，不会回传给页面</template>
        </n-text>
        <n-space :size="8">
          <n-button size="small" secondary :loading="testing" @click="runTest">测试连接</n-button>
          <n-button size="small" type="primary" :loading="saving" @click="saveConfig">保存</n-button>
        </n-space>
      </n-space>
    </n-modal>

    <n-alert v-if="notLocal" type="warning" :bordered="false" class="gate-alert" title="当前浏览器不在本机">
      AI 接口默认只允许本机调用。远程使用时需要在 config.toml 的 [ai] 里设
      <code>allow_remote = true</code> 并配 <code>api_key_remote</code>，
      然后点右上角「调用 Key」把那把 Key 填进来。
    </n-alert>

    <n-alert v-else-if="ai.needKey.value" type="warning" :bordered="false" class="gate-alert" title="需要调用 Key">
      服务端拒绝了这个请求（缺少或不匹配 <code>X-API-Key</code>）。
      <span class="link-ish" @click="openKeyBox">点这里填写</span>。
    </n-alert>

    <n-scrollbar ref="scrollRef" class="chat-area">
      <div v-if="!ai.messages.value.length" class="welcome">
        <div class="welcome-title">直接问现场情况，答案来自本系统的真实接口</div>
        <div class="welcome-desc">
          我会自己检索并调用 agvmon 的 {{ ai.capabilities.value?.total || 126 }} 个接口（任务、车辆状态、日志、地图、异常记录…），
          默认只读，不会下发任何指令。运行过程中每一步调了哪个接口都会实时列出来。
        </div>
        <div class="suggestions">
          <div v-for="s in SUGGESTIONS" :key="s" class="suggestion" @click="useSuggestion(s)">{{ s }}</div>
        </div>
      </div>

      <div
        v-for="(m, i) in ai.messages.value"
        :key="i"
        class="msg"
        :class="m.role === 'user' ? 'msg-user' : 'msg-ai'"
      >
        <div class="bubble" :class="m.role === 'user' ? 'bubble-user' : 'bubble-ai'">
          <template v-if="m.role === 'user'">{{ m.content }}</template>
          <template v-else>
            <div v-if="(m.trace && m.trace.length) || m.streaming || m.reasoning" class="process">
              <div class="process-head" @click="toggleTrace(i)">
                <span class="proc-toggle">{{ isOpen(i) ? '▾' : '▸' }} 运行过程</span>
                <span class="proc-meta">
                  <template v-if="apiCount(m)">调了 {{ apiCount(m) }} 个接口</template>
                  <template v-if="m.trace && m.trace.reduce((n, t) => n + (t.saved || 0), 0)">
                    · 压缩省了 {{ ai.formatBytes(m.trace.reduce((n, t) => n + (t.saved || 0), 0)) }}</template>
                  <template v-if="msgElapsed(m)"> · {{ msgElapsed(m) }}</template>
                </span>
              </div>

              <div v-show="isOpen(i)" class="process-body">
                <div v-if="m.reasoning" class="reasoning">
                  <div class="reason-label">模型思考</div>
                  <div class="reason-text">{{ m.reasoning }}</div>
                </div>

                <div v-for="t in stepsOf(m)" :key="t.key" class="step-wrap">
                  <div v-if="t.newRound && t.round" class="round-chip">第 {{ t.round }} 轮</div>
                  <div class="step" :class="'step-' + t.state">
                    <span class="step-state" :class="'st-' + t.state">
                      <n-spin v-if="t.state === 'running' && m.streaming" size="small" />
                      <template v-else>{{ stateIcon(t) }}</template>
                    </span>
                    <n-tag v-if="t.kind === 'api'" size="tiny" :bordered="false" :type="tierType(t.tier)">
                      {{ tierLabel(t.tier) }}
                    </n-tag>
                    <n-tag v-else size="tiny" :bordered="false"
                      :type="t.kind === 'meta' ? 'info' : (t.kind === 'notice' ? 'warning' : 'default')">
                      {{ t.kind === 'meta' ? '检索' : (t.kind === 'notice' ? '说明' : '提示') }}
                    </n-tag>
                    <code v-if="t.kind === 'api' || t.kind === 'meta'" class="step-main">{{ stepText(t) }}</code>
                    <span v-else class="step-main">{{ t.text }}</span>
                    <span v-if="t.confirmed" class="step-flag">已确认</span>
                    <span v-if="t.upstreamDown" class="step-flag">上游不可达</span>
                    <span v-else-if="t.skipped" class="step-flag">已拦下</span>
                    <span v-if="t.why" class="step-why" :title="t.why">{{ t.why }}</span>
                    <span v-if="argsText(t)" class="step-args">{{ argsText(t) }}</span>
                    <span class="step-tail">
                      <n-text v-if="stepElapsed(t)" depth="3">{{ stepElapsed(t) }}</n-text>
                      <n-text v-else-if="t.ms != null && t.kind !== 'status'" depth="3">{{ msText(t.ms) }}</n-text>
                      <n-text v-if="t.brief" :depth="t.state === 'fail' ? 1 : 3" class="step-brief">{{ t.brief }}</n-text>
                      <n-text v-if="t.saved" depth="3">{{ ai.formatBytes(t.saved) }}</n-text>
                    </span>
                  </div>
                </div>

                <div v-if="m.streaming && !(m.trace || []).some((t) => t.state === 'running')" class="step step-running">
                  <span class="step-state st-running"><n-spin size="small" /></span>
                  <span class="step-main">{{ runningHint }}</span>
                </div>
              </div>
            </div>

            <div v-if="(m.notices || []).length" class="notices">
              <n-alert v-for="(n, ni) in m.notices" :key="ni" :type="n.level === 'warn' ? 'warning' : 'info'"
                :bordered="false" size="small" :title="null">{{ n.text }}</n-alert>
            </div>

            <div v-if="m.content" class="markdown" v-html="renderMarkdown(m.content)"></div>

            <div v-if="m.error" class="msg-error">
              <n-alert type="error" :bordered="false" size="small" :title="null">{{ m.error }}</n-alert>
            </div>

            <div v-if="ai.pendingConfirm.value && ai.pendingConfirm.value.index === i" class="confirm-box">
              <n-alert type="warning" :bordered="false" title="需要你确认">
                <div class="confirm-title">AI 准备执行下面这些操作，会真实影响现场：</div>
                <div v-for="(c, ci) in ai.pendingConfirm.value.calls" :key="ci" class="confirm-call">
                  <n-tag size="tiny" type="error" :bordered="false">{{ c.method }}</n-tag>
                  <code>{{ c.path }}</code>
                  <n-popover trigger="click" placement="bottom">
                    <template #trigger>
                      <span class="link-ish">参数</span>
                    </template>
                    <pre class="confirm-json">{{ JSON.stringify({ query: c.query, body: c.body }, null, 2) }}</pre>
                  </n-popover>
                </div>
                <n-space style="margin-top: 10px;">
                  <n-button size="small" type="error" @click="ai.resolveConfirm(true)">确认执行</n-button>
                  <n-button size="small" tertiary @click="ai.resolveConfirm(false)">取消</n-button>
                </n-space>
              </n-alert>
            </div>
          </template>
        </div>
      </div>
    </n-scrollbar>

    <div class="composer">
      <n-input
        v-model:value="input"
        type="textarea"
        :autosize="{ minRows: 2, maxRows: 8 }"
        :placeholder="busy ? '回答中…（可点右侧停止）' : '问点什么，Enter 发送，Shift+Enter 换行'"
        @keydown="onKeydown"
      />
      <div class="composer-side">
        <n-button v-if="busy" type="warning" secondary @click="ai.stop()">停止</n-button>
        <n-button v-else type="primary" :disabled="!input.trim()" @click="submit">发送</n-button>
      </div>
    </div>

    <div class="statusbar">
      <n-text depth="3" style="font-size: 12px;">
        <template v-if="ai.stats.value">
          本轮 {{ ai.stats.value.rounds }} 轮 · {{ ai.stats.value.api_calls }} 次接口调用 · 返回压缩
          {{ ai.formatBytes(ai.stats.value.raw_bytes) }} → {{ ai.formatBytes(ai.stats.value.out_bytes) }}
          <template v-if="ai.stats.value.usage?.prompt"> · 输入 {{ ai.stats.value.usage.prompt }} / 输出 {{ ai.stats.value.usage.completion }} tokens</template>
          <template v-if="ai.stats.value.usage?.cached"> · 命中缓存 {{ ai.stats.value.usage.cached }}</template>
          <template v-if="ai.stats.value.limit_hit"> · 已触发{{ ai.stats.value.limit_hit }}</template>
        </template>
        <template v-else>答案由模型生成，涉及现场操作请自行核对</template>
      </n-text>
      <n-text v-if="ai.messages.value.length" depth="3" style="font-size: 12px;">
        会话 {{ (ai.sessionId.value || '').slice(0, 8) }}
      </n-text>
    </div>
  </div>
</template>

<style scoped>
/* 整页只有对话区一个滚动容器：高度按视口减去固定导航算准，
   否则 document 也会出一条滚动条，和对话区的滚轮互相抢。
   页脚在 App.vue 里对本路由隐藏（同 /chat）。 */
.assistant-page {
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  height: calc(100vh - 66px);
  max-width: 1000px;
  margin: 0 auto;
  gap: 10px;
  overflow: hidden;
}

@media (max-width: 992px) {
  .assistant-page {
    height: calc(100vh - 36px);
  }
}

.assistant-page {
  background: var(--page);
  border-radius: 12px;
  padding: 10px 12px 4px;
}

.head-card {
  border-radius: 12px;
  background: var(--card) !important;
}

.head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.head-left {
  display: flex;
  align-items: center;
}

.gate-alert {
  flex-shrink: 0;
}

.chat-area {
  flex: 1;
  min-height: 0;
}

.welcome {
  padding: 28px 8px;
}

.welcome-title {
  font-size: 16px;
  font-weight: 600;
  margin-bottom: 6px;
}

.welcome-desc {
  color: var(--n-text-color-3);
  font-size: 13px;
  margin-bottom: 18px;
  line-height: 1.6;
}

.suggestions {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 10px;
}

.suggestion {
  padding: 10px 12px;
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 10px;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.suggestion:hover {
  border-color: rgb(24, 144, 255);
  color: rgb(24, 144, 255);
  transform: translateY(-1px);
}

.msg {
  display: flex;
  margin-bottom: 12px;
}

.msg-user {
  justify-content: flex-end;
}

.msg-ai {
  justify-content: flex-start;
}

.bubble {
  max-width: 92%;
  padding: 10px 14px;
  border-radius: 14px;
  line-height: 1.65;
  font-size: 14px;
  white-space: pre-wrap;
  word-break: break-word;
}

.bubble-user {
  background: var(--user);
  border: 1px solid var(--user-border);
  border-bottom-right-radius: 4px;
}

.bubble-ai {
  background: var(--ai);
  border: 1px solid var(--ai-border);
  border-bottom-left-radius: 4px;
  white-space: normal;
  min-width: 320px;
}

/* ── 运行过程 ── */
.process {
  margin-bottom: 8px;
  border: 1px solid var(--line);
  border-radius: 10px;
  overflow: hidden;
}

.process-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 10px;
  font-size: 12px;
  cursor: pointer;
  user-select: none;
  background: var(--head);
  flex-wrap: wrap;
}

.proc-toggle:hover {
  color: rgb(24, 144, 255);
}

.proc-meta {
  opacity: 0.75;
}

.process-body {
  padding: 6px 10px 8px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.reasoning {
  margin-bottom: 4px;
}

.reason-label {
  font-size: 11px;
  opacity: 0.65;
  margin-bottom: 2px;
}

.reason-text {
  font-size: 12px;
  line-height: 1.55;
  opacity: 0.8;
  white-space: pre-wrap;
  border-left: 2px solid rgba(128, 128, 128, 0.3);
  padding-left: 8px;
}

.round-chip {
  font-size: 11px;
  opacity: 0.6;
  margin: 6px 0 2px;
}

.step-wrap {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.step {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  line-height: 1.5;
  flex-wrap: wrap;
}

.step-state {
  width: 14px;
  text-align: center;
  font-size: 11px;
  flex-shrink: 0;
}

.st-ok {
  color: #18a058;
}

.st-fail {
  color: #d03050;
}

.st-running {
  color: #2080f0;
}

/* 流中断/手动停止：结果没回来，但不是失败，用灰色区分 */
.st-interrupted {
  color: #909399;
}

.step-main {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

.step-why {
  color: rgb(24, 144, 255);
  opacity: 0.85;
  font-size: 11.5px;
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.step-args {
  opacity: 0.6;
  font-size: 11.5px;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.step-flag {
  font-size: 11px;
  color: #f0a020;
}

.step-tail {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  font-size: 11.5px;
  margin-left: auto;
}

.step-brief {
  font-size: 11.5px;
}

.step-fail .step-main {
  color: #d03050;
}

.markdown :deep(p) {
  margin: 0 0 8px;
}

.markdown :deep(p:last-child) {
  margin-bottom: 0;
}

.markdown :deep(h1),
.markdown :deep(h2),
.markdown :deep(h3) {
  margin: 12px 0 6px;
  font-size: 15px;
}

.markdown :deep(table) {
  border-collapse: collapse;
  margin: 8px 0;
  font-size: 13px;
  width: 100%;
  display: block;
  overflow-x: auto;
}

.markdown :deep(th),
.markdown :deep(td) {
  border: 1px solid var(--line);
  padding: 4px 8px;
  text-align: left;
}

.markdown :deep(code) {
  background: rgba(128, 128, 128, 0.16);
  padding: 1px 4px;
  border-radius: 4px;
  font-size: 12.5px;
}

.markdown :deep(pre) {
  background: var(--head);
  padding: 10px;
  border-radius: 8px;
  overflow-x: auto;
}

.markdown :deep(ul),
.markdown :deep(ol) {
  padding-left: 20px;
  margin: 6px 0;
}

.notices {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 8px 0;
}

.msg-error {
  margin-top: 8px;
}

.confirm-box {
  margin-top: 10px;
}

.confirm-title {
  font-size: 13px;
  margin-bottom: 6px;
}

.confirm-call {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  margin-bottom: 4px;
}

.confirm-json {
  max-width: 420px;
  font-size: 12px;
  margin: 0;
  white-space: pre-wrap;
  word-break: break-all;
}

.link-ish {
  color: rgb(24, 144, 255);
  cursor: pointer;
  font-size: 12px;
}

.composer {
  display: flex;
  gap: 10px;
  align-items: flex-end;
  flex-shrink: 0;
}

.composer-side {
  display: flex;
  align-items: center;
}

.statusbar {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding-bottom: 4px;
}

@media (max-width: 760px) {
  .bubble {
    max-width: 97%;
    min-width: 0;
  }

  .suggestions {
    grid-template-columns: 1fr;
  }

  .step-tail {
    margin-left: 0;
  }
}
</style>
