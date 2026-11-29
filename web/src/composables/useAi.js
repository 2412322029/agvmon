/**
 * AI 助手会话 —— 单例 composable。
 *
 * 负责和 /api/ai/* 打交道的全部细节：SSE 读取、事件落到消息上、工具调用轨迹、
 * 危险接口的确认中断、以及"这一轮省了多少 token"的统计。页面只关心渲染。
 *
 * Usage:
 *   import { useAi } from '../composables/useAi'
 *   const ai = useAi()
 *   ai.send('6 号车为什么不动了')
 *
 * 对话内容存 localStorage：刷新页面不丢，且会把纯文本历史带回给后端
 * （后端会话是进程内的，重启即清，靠前端这份历史续上上下文）。
 */

import { computed, ref } from 'vue'

const API = '/api/ai'
const STORE_KEY = 'agvmon.ai.chat'
const MAX_STORED = 60
// 回传给模型的历史轮数：太旧的内容后端也会摘要化，前端不必多带
const HISTORY_TURNS = 8

// ── module-level singleton state ──────────────────────────────

const messages = ref([])
const busy = ref(false)
const sessionId = ref('')
const error = ref('')
const usage = ref({ prompt: 0, completion: 0, total: 0, cached: 0 })
const stats = ref(null)
const pendingConfirm = ref(null)
const config = ref(null)
const capabilities = ref(null)

let controller = null

// ── helpers ───────────────────────────────────────────────────

function formatBytes(n) {
  if (!n && n !== 0) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(2)} MB`
}

function newMessage(role = 'assistant') {
  return {
    role,
    content: '',
    reasoning: '',
    trace: [],
    error: '',
    streaming: false,
    startedAt: Date.now(),
    elapsed: 0,
    time: Date.now(),
  }
}

function persist() {
  try {
    const keep = messages.value.slice(-MAX_STORED).map((m) => ({
      role: m.role,
      content: m.content,
      reasoning: m.reasoning,
      trace: m.trace,
      error: m.error,
      elapsed: m.elapsed,
      time: m.time,
    }))
    localStorage.setItem(STORE_KEY, JSON.stringify({ sessionId: sessionId.value, messages: keep }))
  } catch (e) {
    // 隐私模式或配额满：对话照常用，只是刷新后不保留
  }
}

function restore() {
  try {
    const raw = localStorage.getItem(STORE_KEY)
    if (!raw) return
    const data = JSON.parse(raw)
    if (Array.isArray(data.messages)) messages.value = data.messages.map((m) => ({ ...newMessage(m.role), ...m }))
    sessionId.value = data.sessionId || ''
  } catch (e) {
    /* 存坏了就重新开始 */
  }
}

function textHistory() {
  const recent = messages.value.filter((m) => !m.error).slice(-(HISTORY_TURNS * 2))
  return recent
    .filter((m) => (m.role === 'user' || m.role === 'assistant') && m.content && m.content.trim())
    .map((m) => ({ role: m.role, content: m.content }))
}

/** 消费一段 SSE 流，把 data: 事件逐个回调出去。 */
async function readStream(resp, onEvent) {
  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const blocks = buffer.split('\n\n')
    buffer = blocks.pop()

    for (const block of blocks) {
      const line = block.trim()
      if (!line.startsWith('data: ')) continue
      const payload = line.slice(6)
      if (payload === '[DONE]') return
      try {
        onEvent(JSON.parse(payload))
      } catch (e) {
        /* 半个包：等下一次拼接 */
      }
    }
  }
}

function applyEvent(msg, ev) {
  switch (ev.type) {
    case 'delta':
      msg.content += ev.text
      break
    case 'reasoning':
      // 端点单独流式返回的思考内容（DeepSeek-R1 / 豆包深度思考）
      msg.reasoning += ev.text
      break
    case 'status':
      msg.trace.push({ kind: 'status', text: ev.message, time: Date.now() })
      break
    case 'tool_call':
      msg.trace.push({
        kind: ev.name && ev.name !== 'call_api' ? 'meta' : 'api',
        id: ev.id,
        method: ev.method,
        path: ev.path,
        tier: ev.tier,
        tool: ev.name,
        argsBrief: ev.args_brief,
        query: ev.query,
        body: ev.body,
        fields: ev.fields,
        round: ev.round,
        state: 'running',
        time: Date.now(),
      })
      break
    case 'tool_result': {
      const hit = msg.trace.find((t) => t.id === ev.id && t.state === 'running')
      const info = {
        kind: ev.name && ev.name !== 'call_api' ? 'meta' : 'api',
        id: ev.id,
        method: ev.method,
        path: ev.path,
        // tool_result 事件不带 tier，别把 tool_call 已经标好的档位覆盖成 undefined
        tier: ev.tier || (hit && hit.tier) || 'readonly',
        tool: ev.name,
        round: ev.round || (hit && hit.round),
        time: Date.now(),
      }
      if (hit) Object.assign(hit, info, {
        state: ev.ok ? 'ok' : 'fail',
        brief: ev.brief,
        saved: ev.saved || 0,
        out: ev.out_bytes,
        ms: ev.ms,
        confirmed: ev.confirmed || hit.confirmed,
        duplicate: !!ev.duplicate,
      })
      else msg.trace.push({ ...info, state: ev.ok ? 'ok' : 'fail', brief: ev.brief, saved: ev.saved || 0, ms: ev.ms })
      break
    }
    case 'usage':
      usage.value = { prompt: 0, completion: 0, total: 0, cached: 0, ...ev.usage }
      break
    case 'confirm_required':
      pendingConfirm.value = { confirmId: ev.confirm_id, calls: ev.calls || [], index: messages.value.indexOf(msg) }
      break
    case 'error':
      msg.error = ev.message
      error.value = ev.message
      break
    case 'done':
      stats.value = ev
      sessionId.value = ev.session_id || sessionId.value
      break
    default:
      break
  }
}

// ── actions ───────────────────────────────────────────────────

async function streamTo(url, body, msg) {
  error.value = ''
  controller = new AbortController()
  try {
    const resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: controller.signal,
    })
    if (!resp.ok) {
      const detail = await resp.text()
      msg.error = `${resp.status} ${detail.slice(0, 300)}`
      error.value = msg.error
      return
    }
    await readStream(resp, (ev) => applyEvent(msg, ev))
  } catch (e) {
    if (e.name !== 'AbortError') {
      msg.error = `网络错误: ${e.message}`
      error.value = msg.error
    }
  } finally {
    msg.streaming = false
    msg.elapsed = Date.now() - (msg.startedAt || Date.now())
    busy.value = false
    persist()
  }
}

async function send(text) {
  const content = (text || '').trim()
  if (!content || busy.value) return
  busy.value = true
  messages.value.push({ ...newMessage('user'), content })
  const msg = newMessage('assistant')
  msg.streaming = true
  messages.value.push(msg)
  persist()
  await streamTo(`${API}/chat`, { message: content, session_id: sessionId.value || null, history: textHistory() }, msg)
}

/** 用户对危险接口点头/摇头后继续同一轮输出。 */
async function resolveConfirm(approve) {
  const pending = pendingConfirm.value
  if (!pending || busy.value) return
  pendingConfirm.value = null
  const msg = messages.value[pending.index] || messages.value[messages.value.length - 1]
  if (!msg) return
  busy.value = true
  msg.streaming = true
  await streamTo(`${API}/confirm`, {
    session_id: sessionId.value,
    confirm_id: pending.confirmId,
    approve: !!approve,
  }, msg)
}

function stop() {
  if (controller) controller.abort()
  busy.value = false
  const last = messages.value[messages.value.length - 1]
  if (last) last.streaming = false
  persist()
}

function clearChat() {
  const sid = sessionId.value
  messages.value = []
  sessionId.value = ''
  stats.value = null
  usage.value = { prompt: 0, completion: 0, total: 0, cached: 0 }
  pendingConfirm.value = null
  error.value = ''
  try { localStorage.removeItem(STORE_KEY) } catch (e) { /* ignore */ }
  if (sid) fetch(`${API}/reset`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(sid) }).catch(() => {})
}

async function loadConfig() {
  try {
    const resp = await fetch(`${API}/config`)
    const data = await resp.json()
    config.value = data.data || null
    return config.value
  } catch (e) {
    error.value = `读取 AI 配置失败: ${e.message}`
    return null
  }
}

async function saveConfig(values) {
  try {
    const resp = await fetch(`${API}/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ values }),
    })
    const data = await resp.json()
    if (data.message !== 'success') {
      return { ok: false, error: (data.errors || []).join('; ') || '保存失败' }
    }
    config.value = data.data
    return { ok: true, ignored: data.ignored || [] }
  } catch (e) {
    return { ok: false, error: e.message }
  }
}

async function testConnection() {
  try {
    const resp = await fetch(`${API}/test`, { method: 'POST' })
    return await resp.json()
  } catch (e) {
    return { ok: false, error: e.message }
  }
}

async function loadCapabilities(q = '') {
  try {
    const resp = await fetch(`${API}/capabilities?q=${encodeURIComponent(q)}`)
    const data = await resp.json()
    capabilities.value = data.data || null
    return capabilities.value
  } catch (e) {
    return null
  }
}

restore()

// ── exports ───────────────────────────────────────────────────

export function useAi() {
  const traceCount = computed(() => messages.value.reduce((n, m) => n + (m.trace?.length || 0), 0))

  return {
    // state
    messages,
    busy,
    sessionId,
    error,
    usage,
    stats,
    pendingConfirm,
    config,
    capabilities,
    traceCount,
    // actions
    send,
    stop,
    reset: clearChat,
    clearChat,
    resolveConfirm,
    loadConfig,
    saveConfig,
    testConnection,
    loadCapabilities,
    // utils
    formatBytes,
  }
}
