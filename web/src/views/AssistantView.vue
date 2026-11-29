<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { marked } from 'marked'
import {
  NAlert,
  NButton,
  NCard,
  NInput,
  NPopover,
  NScrollbar,
  NSpace,
  NSpin,
  NTag,
  NText,
  useMessage,
} from 'naive-ui'
import { useRouter } from 'vue-router'
import { useAi } from '../composables/useAi'

const router = useRouter()
const message = useMessage()
const ai = useAi()

const input = ref('')
const scrollRef = ref(null)
const showTrace = ref({})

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

function toggleTrace(index) {
  showTrace.value[index] = !showTrace.value[index]
}

const runningText = computed(() => {
  const last = ai.messages.value[ai.messages.value.length - 1]
  if (!last || !last.streaming) return ''
  const api = (last.trace || []).filter((t) => t.kind === 'api' && t.state === 'running').pop()
  if (api) return `正在调用 ${api.method} ${api.path}`
  return '模型思考中…'
})

watch(
  () => [ai.messages.value.length, ai.messages.value.map((m) => (m.content || '') + (m.trace || []).length).join(',')],
  async () => {
    await nextTick()
    const el = scrollRef.value?.getScrollContainer?.() || scrollRef.value?.wrapEl
    if (el) el.scrollTop = el.scrollHeight
  }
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
  if (tier === 'write') return '写操作'
  return '只读'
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

onMounted(() => {
  ai.loadConfig()
})
</script>

<template>
  <div class="assistant-page">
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
          <n-text v-if="!configured" depth="3" style="font-size: 12px; margin-left: 8px;">
            未配置 API Key
          </n-text>
        </div>
        <n-space :size="8">
          <n-button size="small" tertiary :disabled="!ai.messages.value.length" @click="copyLast">复制回答</n-button>
          <n-button size="small" secondary @click="ai.reset()">新对话</n-button>
          <n-button size="small" type="primary" @click="router.push('/setting')">设置</n-button>
        </n-space>
      </div>
    </n-card>

    <n-alert v-if="notLocal" type="warning" :bordered="false" class="gate-alert" title="当前浏览器不在本机">
      AI 接口默认只允许本机调用。远程使用时需要在 config.toml 的 [ai] 里设
      <code>allow_remote = true</code> 并配 <code>api_key_remote</code>。
    </n-alert>

    <n-scrollbar ref="scrollRef" class="chat-area">
      <div v-if="!ai.messages.value.length" class="welcome">
        <div class="welcome-title">直接问现场情况，答案来自本系统的真实接口</div>
        <div class="welcome-desc">
          我会自己检索并调用 agvmon 的 {{ ai.capabilities?.total || 100 }}+ 个接口（任务、车辆状态、日志、地图、异常记录…），
          默认只读，不会下发任何指令。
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
            <div v-if="m.trace && m.trace.length" class="trace-bar">
              <span class="trace-toggle" @click="toggleTrace(i)">
                {{ showTrace[i] ? '▾' : '▸' }} 调用了 {{ m.trace.filter((t) => t.kind === 'api').length }} 个接口<template
                  v-if="m.trace.reduce((n, t) => n + (t.saved || 0), 0)">，省了 {{ ai.formatBytes(m.trace.reduce((n, t) => n + (t.saved || 0), 0)) }}</template>
              </span>
              <span v-if="m.streaming" class="trace-running">{{ runningText }}</span>
            </div>
            <div v-if="showTrace[i] && m.trace && m.trace.length" class="trace-list">
              <div v-for="t in m.trace" :key="t.id + t.time" class="trace-item">
                <n-tag v-if="t.kind === 'api'" size="tiny" :bordered="false" :type="tierType(t.tier)">{{ tierLabel(t.tier) }}</n-tag>
                <n-tag v-else size="tiny" :bordered="false">{{ t.kind === 'status' ? '提示' : '检索' }}</n-tag>
                <code v-if="t.kind === 'api'" class="trace-api">{{ t.method }} {{ t.path }}</code>
                <span v-else class="trace-text">{{ t.text || t.brief }}</span>
                <n-text v-if="t.state === 'running'" depth="3" class="trace-state">执行中…</n-text>
                <n-text v-else-if="t.kind === 'api'" :depth="t.state === 'ok' ? 3 : 1" class="trace-state">
                  {{ t.duplicate ? '重复，已省略' : t.brief }}
                </n-text>
              </div>
            </div>

            <div v-if="m.content" class="markdown" v-html="renderMarkdown(m.content)"></div>

            <div v-if="m.error" class="msg-error">
              <n-alert type="error" :bordered="false" size="small" :title="null">{{ m.error }}</n-alert>
            </div>

            <div v-if="ai.pendingConfirm && ai.pendingConfirm.index === i" class="confirm-box">
              <n-alert type="warning" :bordered="false" title="需要你确认">
                <div class="confirm-title">AI 准备执行下面这些操作，会真实影响现场：</div>
                <div v-for="(c, ci) in ai.pendingConfirm.calls" :key="ci" class="confirm-call">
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

            <div v-if="!m.content && !m.error && m.streaming" class="typing">
              <n-spin size="small" />
              <n-text depth="3" style="margin-left: 8px;">{{ runningText }}</n-text>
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
        </template>
        <template v-else>答案由模型生成，涉及现场操作请自行核对</template>
      </n-text>
      <n-text v-if="ai.messages.value.length" depth="3" style="font-size: 12px;">
        会话 {{ (ai.sessionId || '').slice(0, 8) }}
      </n-text>
    </div>
  </div>
</template>

<style scoped>
.assistant-page {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 120px);
  max-width: 1000px;
  margin: 0 auto;
  gap: 10px;
}

.head-card {
  border-radius: 12px;
  backdrop-filter: blur(14px) saturate(1.2);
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
  border: 1px solid rgba(128, 128, 128, 0.25);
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
  max-width: 88%;
  padding: 10px 14px;
  border-radius: 14px;
  line-height: 1.65;
  font-size: 14px;
  white-space: pre-wrap;
  word-break: break-word;
}

.bubble-user {
  background: rgba(24, 144, 255, 0.16);
  border-bottom-right-radius: 4px;
}

.bubble-ai {
  background: rgba(128, 128, 128, 0.1);
  border-bottom-left-radius: 4px;
  white-space: normal;
  min-width: 240px;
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
}

.markdown :deep(th),
.markdown :deep(td) {
  border: 1px solid rgba(128, 128, 128, 0.3);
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
  background: rgba(0, 0, 0, 0.28);
  padding: 10px;
  border-radius: 8px;
  overflow: auto;
}

.markdown :deep(ul),
.markdown :deep(ol) {
  padding-left: 20px;
  margin: 6px 0;
}

.msg-error {
  margin-top: 8px;
}

.trace-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
  color: var(--n-text-color-3);
  margin-bottom: 6px;
  flex-wrap: wrap;
}

.trace-toggle {
  cursor: pointer;
  user-select: none;
}

.trace-toggle:hover {
  color: rgb(24, 144, 255);
}

.trace-running {
  font-size: 12px;
  opacity: 0.8;
}

.trace-list {
  border-left: 2px solid rgba(128, 128, 128, 0.25);
  padding: 4px 0 4px 10px;
  margin-bottom: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.trace-item {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  flex-wrap: wrap;
}

.trace-api {
  font-size: 12px;
  opacity: 0.9;
}

.trace-text {
  opacity: 0.8;
}

.trace-state {
  font-size: 11.5px;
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
  max-height: 260px;
  overflow: auto;
  font-size: 12px;
  margin: 0;
}

.link-ish {
  color: rgb(24, 144, 255);
  cursor: pointer;
  font-size: 12px;
}

.typing {
  display: flex;
  align-items: center;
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
    max-width: 96%;
  }

  .suggestions {
    grid-template-columns: 1fr;
  }
}
</style>
