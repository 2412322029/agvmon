<script setup>
/**
 * 全站悬浮 AI 对话：右下角按钮 → 小窗，与「AI 助手」页面共用同一个会话。
 * 右上角可以展开到完整页面或关闭；每次提问都会带上当前页面作为上下文。
 */
import { CloseOutlined, MessageOutlined } from '@vicons/antd'
import { NButton, NIcon, NInput, NSpin } from 'naive-ui'
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { renderAiMarkdown } from '../composables/aiMarkdown'
import { useAi } from '../composables/useAi'

const ai = useAi()
const route = useRoute()
const router = useRouter()
const darkMode = inject('darkMode', ref(false))

const open = ref(false)
const input = ref('')
const scrollRef = ref(null)
const inputRef = ref(null)

const pageTitle = computed(() => route.meta?.disc || '当前页面')
const pageContext = computed(() => `${pageTitle.value}（${route.fullPath}）`)
const visible = computed(() => route.path !== '/assistant')

const PAGE_SUGGESTIONS = {
  '/': ['现在有几台车在线？分别在干什么', '有没有车辆异常或离线？'],
  '/topology': ['地图上有哪些车在运行？', '有没有车辆离线或卡住？'],
  '/task-dispatch': ['这个页面能做什么？', '现在 RCS 有哪些任务类型？'],
  '/task-query': ['最近有哪些 RCS 任务在运行？', '有没有状态异常的任务？'],
  '/wcs-status': ['WCS 设备有没有离线或故障？'],
  '/exception-records': ['最近最严重的异常是哪条？原因是什么？'],
  '/log-parser': ['怎么用日志分析排查车辆故障？'],
}
const suggestions = computed(() => PAGE_SUGGESTIONS[route.path] || [
  '这个页面是做什么的？',
  '介绍一下当前页面的数据',
  '现在现场有几台车在线？',
])

function apiCount(msg) {
  return (msg.trace || []).filter((t) => t.kind === 'api').length
}

function traceText(msg) {
  if (!msg) return ''
  const running = (msg.trace || []).filter((t) => t.state === 'running').pop()
  if (running && msg.streaming) {
    return running.kind === 'api'
      ? `正在查询 ${running.method} ${running.path}`
      : '正在检索接口…'
  }
  const n = apiCount(msg)
  if (msg.streaming) return n ? `已查 ${n} 个接口，等模型回答…` : '模型思考中…'
  if (!n) return ''
  const ms = msg.elapsed
  const tail = ms ? ` · ${ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`}` : ''
  return `查询了 ${n} 个接口${tail}`
}

function toggle() {
  open.value = !open.value
  if (open.value) {
    scrollToBottom()
    nextTick(() => inputRef.value?.focus?.())
  }
}

function jumpToAssistant() {
  open.value = false
  router.push('/assistant')
}

function submit() {
  const text = input.value.trim()
  if (!text || ai.busy.value) return
  input.value = ''
  ai.send(text, { context: pageContext.value })
}

function askSuggestion(text) {
  if (ai.busy.value) return
  ai.send(text, { context: pageContext.value })
}

function onKeydown(event) {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault()
    submit()
  }
}

async function scrollToBottom() {
  await nextTick()
  const el = scrollRef.value
  if (el) el.scrollTop = el.scrollHeight
}

watch(
  () => [
    ai.messages.value.length,
    ai.messages.value.map((m) => (m.content || '') + (m.trace || []).length).join(','),
  ].join('|'),
  () => { if (open.value) scrollToBottom() },
)

watch(open, (isOpen) => {
  if (isOpen) scrollToBottom()
})

watch(visible, (shown) => {
  if (!shown) open.value = false
})

function onWindowKeydown(event) {
  if (event.key === 'Escape' && open.value) open.value = false
}
if (typeof window !== 'undefined') window.addEventListener('keydown', onWindowKeydown)
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onWindowKeydown)
})
</script>

<template>
  <div v-if="visible" class="ai-fab-root" :class="{ dark: darkMode }">
    <Transition name="ai-fab-pop">
      <section v-if="open" class="ai-fab-panel" role="dialog" aria-label="AI 助手对话">
        <header class="ai-fab-head">
          <div class="ai-fab-title">
            <span class="ai-fab-dot" :class="{ busy: ai.busy.value }" />
            <span class="ai-fab-name">AI 助手</span>
            <span class="ai-fab-page" :title="pageContext">{{ pageTitle }}</span>
          </div>
          <div class="ai-fab-actions">
            <button type="button" class="ai-fab-link" @click="jumpToAssistant">展开</button>
            <button type="button" class="ai-fab-close" aria-label="关闭" @click="open = false">
              <NIcon :component="CloseOutlined" :size="16" />
            </button>
          </div>
        </header>

        <div ref="scrollRef" class="ai-fab-body">
          <div v-if="!ai.messages.value.length" class="ai-fab-welcome">
            <div class="ai-fab-welcome-title">可以问当前页面的情况</div>
            <div class="ai-fab-welcome-desc">{{ pageTitle }} · 答案来自本系统接口</div>
            <button
              v-for="s in suggestions"
              :key="s"
              type="button"
              class="ai-fab-sugg"
              @click="askSuggestion(s)"
            >{{ s }}</button>
          </div>

          <div
            v-for="(m, i) in ai.messages.value"
            :key="i"
            class="ai-fab-msg"
            :class="m.role === 'user' ? 'is-user' : 'is-ai'"
          >
            <div v-if="m.role === 'user'" class="ai-fab-bubble is-user">{{ m.content }}</div>
            <div v-else class="ai-fab-bubble is-ai">
              <div v-if="traceText(m)" class="ai-fab-trace">
                <NSpin v-if="m.streaming" size="small" />
                <span>{{ traceText(m) }}</span>
              </div>
              <div v-for="(n, ni) in (m.notices || [])" :key="'n' + ni" class="ai-fab-notice">
                {{ n.text }}
              </div>
              <div v-if="m.content" class="ai-fab-md" v-html="renderAiMarkdown(m.content)" />
              <div v-if="m.error" class="ai-fab-error">{{ m.error }}</div>
              <div
                v-if="ai.pendingConfirm.value && ai.pendingConfirm.value.index === i"
                class="ai-fab-confirm"
              >
                <div class="ai-fab-confirm-title">
                  准备调用 {{ ai.pendingConfirm.value.calls.length }} 个危险接口：
                </div>
                <code
                  v-for="(c, ci) in ai.pendingConfirm.value.calls"
                  :key="ci"
                  class="ai-fab-confirm-call"
                >{{ c.method }} {{ c.path }}</code>
                <div class="ai-fab-confirm-actions">
                  <NButton size="tiny" type="error" @click="ai.resolveConfirm(true)">确认执行</NButton>
                  <NButton size="tiny" tertiary @click="ai.resolveConfirm(false)">取消</NButton>
                </div>
              </div>
            </div>
          </div>
        </div>

        <footer class="ai-fab-composer">
          <NInput
            ref="inputRef"
            v-model:value="input"
            type="textarea"
            size="small"
            :autosize="{ minRows: 1, maxRows: 4 }"
            :placeholder="ai.busy.value ? '回答中…（可点停止）' : '问当前页面或现场情况，Enter 发送'"
            @keydown="onKeydown"
          />
          <NButton
            v-if="ai.busy.value"
            size="small"
            type="warning"
            secondary
            @click="ai.stop()"
          >停止</NButton>
          <NButton
            v-else
            size="small"
            type="primary"
            :disabled="!input.trim()"
            @click="submit"
          >发送</NButton>
        </footer>
      </section>
    </Transition>

    <div class="ai-fab-dock" :class="{ 'is-open': open }">
      <button
        type="button"
        class="ai-fab-button"
        :class="{ 'is-busy': ai.busy.value }"
        :title="open ? '收起 AI 助手' : '打开 AI 助手'"
        aria-label="AI 助手"
        @click="toggle"
      >
        <NIcon :component="MessageOutlined" :size="24" />
      </button>
    </div>
  </div>
</template>

<style scoped>
.ai-fab-root {
  --fab-bg: #ffffff;
  --fab-border: rgba(15, 23, 42, 0.1);
  --fab-shadow: 0 18px 50px rgba(15, 23, 42, 0.18);
  --fab-head: #f5f6f8;
  --fab-user: #e8f3ff;
  --fab-user-border: #c9e2ff;
  --fab-ai: #f3f4f7;
  --fab-line: #e4e6ea;
  --fab-text: #1f2329;
  --fab-muted: #6b7280;
  --fab-accent: #18a058;
  color: var(--fab-text);
}

.ai-fab-root.dark {
  --fab-bg: #26272b;
  --fab-border: rgba(255, 255, 255, 0.14);
  --fab-shadow: 0 18px 50px rgba(0, 0, 0, 0.55);
  --fab-head: #2f3035;
  --fab-user: #173753;
  --fab-user-border: #1f4c73;
  --fab-ai: #2c2d32;
  --fab-line: #3a3b40;
  --fab-text: rgba(255, 255, 255, 0.86);
  --fab-muted: rgba(255, 255, 255, 0.5);
}

/* 默认收在右侧边缘、半透明；鼠标移入或展开对话时滑出并变清晰 */
.ai-fab-dock {
  position: fixed;
  right: env(safe-area-inset-right, 0px);
  bottom: calc(20px + env(safe-area-inset-bottom, 0px));
  z-index: 1600;
  width: 54px;
  height: 54px;
}

.ai-fab-button {
  position: absolute;
  top: 0;
  right: -14px;
  display: grid;
  place-items: center;
  width: 54px;
  height: 54px;
  opacity: 0.42;
  border: none;
  border-radius: 50%;
  color: #fff;
  cursor: pointer;
  background: linear-gradient(135deg, #18a058, #2080f0);
  box-shadow: 0 10px 26px rgba(24, 160, 88, 0.35);
  transition: transform 0.18s ease, box-shadow 0.18s ease, right 0.18s ease, opacity 0.18s ease;
}

.ai-fab-dock:hover .ai-fab-button,
.ai-fab-dock.is-open .ai-fab-button,
.ai-fab-button:focus-visible {
  right: 20px;
  opacity: 1;
}

.ai-fab-button:hover {
  transform: translateY(-2px) scale(1.03);
  box-shadow: 0 14px 32px rgba(24, 160, 88, 0.45);
}

.ai-fab-button.is-busy {
  animation: ai-fab-breathe 1.6s ease-in-out infinite;
}

@keyframes ai-fab-breathe {
  0%, 100% { box-shadow: 0 10px 26px rgba(24, 160, 88, 0.35); }
  50% { box-shadow: 0 10px 34px rgba(32, 128, 240, 0.65); }
}

.ai-fab-panel {
  position: fixed;
  right: calc(20px + env(safe-area-inset-right, 0px));
  bottom: calc(86px + env(safe-area-inset-bottom, 0px));
  z-index: 1600;
  display: flex;
  flex-direction: column;
  width: 400px;
  max-width: calc(100vw - 24px);
  height: min(560px, calc(100vh - 120px));
  overflow: hidden;
  background: var(--fab-bg);
  border: 1px solid var(--fab-border);
  border-radius: 16px;
  box-shadow: var(--fab-shadow);
}

.ai-fab-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  background: var(--fab-head);
  border-bottom: 1px solid var(--fab-line);
  flex-shrink: 0;
}

.ai-fab-title {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.ai-fab-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--fab-accent);
  flex-shrink: 0;
}

.ai-fab-dot.busy {
  background: #2080f0;
  animation: ai-fab-blink 1s ease-in-out infinite;
}

@keyframes ai-fab-blink {
  50% { opacity: 0.35; }
}

.ai-fab-name {
  font-weight: 600;
  font-size: 14px;
}

.ai-fab-page {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11px;
  color: var(--fab-muted);
  background: rgba(128, 128, 128, 0.12);
}

.ai-fab-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.ai-fab-link {
  border: none;
  background: none;
  padding: 4px 6px;
  border-radius: 6px;
  font-size: 12px;
  color: #2080f0;
  cursor: pointer;
}

.ai-fab-link:hover {
  background: rgba(32, 128, 240, 0.1);
}

.ai-fab-close {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 6px;
  background: none;
  color: var(--fab-muted);
  cursor: pointer;
}

.ai-fab-close:hover {
  background: rgba(128, 128, 128, 0.15);
  color: var(--fab-text);
}

.ai-fab-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 12px;
  overscroll-behavior: contain;
}

.ai-fab-welcome {
  padding: 8px 4px;
}

.ai-fab-welcome-title {
  font-size: 14px;
  font-weight: 600;
  margin-bottom: 4px;
}

.ai-fab-welcome-desc {
  font-size: 12px;
  color: var(--fab-muted);
  margin-bottom: 12px;
}

.ai-fab-sugg {
  display: block;
  width: 100%;
  margin-bottom: 8px;
  padding: 8px 10px;
  text-align: left;
  font-size: 12.5px;
  color: var(--fab-text);
  background: var(--fab-ai);
  border: 1px solid var(--fab-line);
  border-radius: 9px;
  cursor: pointer;
}

.ai-fab-sugg:hover {
  border-color: #2080f0;
  color: #2080f0;
}

.ai-fab-msg {
  display: flex;
  margin-bottom: 10px;
}

.ai-fab-msg.is-user {
  justify-content: flex-end;
}

.ai-fab-bubble {
  max-width: 92%;
  padding: 8px 11px;
  border-radius: 12px;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

.ai-fab-bubble.is-user {
  background: var(--fab-user);
  border: 1px solid var(--fab-user-border);
  border-bottom-right-radius: 4px;
}

.ai-fab-bubble.is-ai {
  min-width: 0;
  max-width: 96%;
  background: var(--fab-ai);
  border: 1px solid var(--fab-line);
  border-bottom-left-radius: 4px;
  white-space: normal;
}

.ai-fab-trace {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
  font-size: 11.5px;
  color: var(--fab-muted);
}

.ai-fab-notice {
  margin-bottom: 6px;
  padding: 5px 8px;
  border-radius: 7px;
  font-size: 11.5px;
  line-height: 1.5;
  color: #b26a00;
  background: rgba(240, 160, 32, 0.12);
}

.ai-fab-error {
  margin-top: 6px;
  padding: 6px 8px;
  border-radius: 7px;
  font-size: 12px;
  color: #d03050;
  background: rgba(208, 48, 80, 0.1);
}

.ai-fab-confirm {
  margin-top: 8px;
  padding: 8px;
  border: 1px solid rgba(208, 48, 80, 0.35);
  border-radius: 8px;
}

.ai-fab-confirm-title {
  font-size: 12px;
  margin-bottom: 5px;
}

.ai-fab-confirm-call {
  display: block;
  font-size: 11.5px;
  margin-bottom: 3px;
  word-break: break-all;
}

.ai-fab-confirm-actions {
  display: flex;
  gap: 6px;
  margin-top: 7px;
}

.ai-fab-md :deep(p) {
  margin: 0 0 6px;
}

.ai-fab-md :deep(p:last-child) {
  margin-bottom: 0;
}

.ai-fab-md :deep(h1),
.ai-fab-md :deep(h2),
.ai-fab-md :deep(h3) {
  margin: 8px 0 4px;
  font-size: 13.5px;
}

.ai-fab-md :deep(table) {
  display: block;
  width: 100%;
  overflow-x: auto;
  border-collapse: collapse;
  margin: 6px 0;
  font-size: 12px;
}

.ai-fab-md :deep(th),
.ai-fab-md :deep(td) {
  border: 1px solid var(--fab-line);
  padding: 3px 6px;
  text-align: left;
}

.ai-fab-md :deep(code) {
  padding: 1px 4px;
  border-radius: 4px;
  font-size: 11.5px;
  background: rgba(128, 128, 128, 0.16);
}

.ai-fab-md :deep(pre) {
  padding: 8px;
  border-radius: 7px;
  overflow-x: auto;
  background: var(--fab-head);
}

.ai-fab-md :deep(ul),
.ai-fab-md :deep(ol) {
  margin: 4px 0;
  padding-left: 18px;
}

.ai-fab-composer {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  padding: 9px 10px;
  border-top: 1px solid var(--fab-line);
  background: var(--fab-bg);
  flex-shrink: 0;
}

.ai-fab-composer :deep(.n-input) {
  flex: 1;
  min-width: 0;
}

.ai-fab-pop-enter-active,
.ai-fab-pop-leave-active {
  transition: opacity 0.16s ease, transform 0.16s ease;
  transform-origin: bottom right;
}

.ai-fab-pop-enter-from,
.ai-fab-pop-leave-to {
  opacity: 0;
  transform: translateY(10px) scale(0.97);
}

@media (max-width: 768px) {
  /* 手机端隐藏右下角 AI 悬浮入口，仍可从顶部菜单进入 AI 助手页面 */
  .ai-fab-root {
    display: none;
  }

  .ai-fab-dock {
    bottom: calc(14px + env(safe-area-inset-bottom, 0px));
    width: 50px;
    height: 50px;
  }

  .ai-fab-button {
    width: 50px;
    height: 50px;
    right: 14px;
    opacity: 0.8;
  }

  .ai-fab-dock:hover .ai-fab-button,
  .ai-fab-dock.is-open .ai-fab-button {
    right: 14px;
    opacity: 1;
  }

  .ai-fab-panel {
    right: calc(8px + env(safe-area-inset-right, 0px));
    left: calc(8px + env(safe-area-inset-left, 0px));
    bottom: calc(76px + env(safe-area-inset-bottom, 0px));
    width: auto;
    max-width: none;
    height: min(72vh, 560px);
  }
}
</style>