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
const KEY_STORE = 'agvmon.ai.remoteKey'
const MAX_STORED = 60
// 回传给模型的历史轮数：太旧的内容后端也会摘要化，前端不必多带
const HISTORY_TURNS = 8
// 多久没收到任何 SSE 事件就认为流卡死。长接口/长思考也要给足时间，
// 这里只是兜住"永远不来"的情况，不是响应速度限制。
const IDLE_MS = 120000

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
// 远程浏览器调用时要带的 X-API-Key（对应服务端 [ai] api_key_remote）。
// 注意它和"模型 api_key"是两回事：模型密钥只留在服务端，永远不下发浏览器；
// 这一把是调用方自己的通行证，由使用页面的人填，存在本机 localStorage。
const remoteKey = ref('')
const needKey = ref(false)

let controller = null

function loadRemoteKey() {
  try {
    remoteKey.value = localStorage.getItem(KEY_STORE) || ''
  } catch (e) {
    remoteKey.value = ''
  }
}

function setRemoteKey(value) {
  remoteKey.value = (value || '').trim()
  needKey.value = false
  try {
    if (remoteKey.value) localStorage.setItem(KEY_STORE, remoteKey.value)
    else localStorage.removeItem(KEY_STORE)
  } catch (e) {
    /* 隐私模式：本次会话内有效 */
  }
}

/** 所有 /api/ai/* 请求都带上调用方的 Key（本机调用时后端不看它）。 */
function headers(json = true) {
  const h = json ? { 'Content-Type': 'application/json' } : {}
  if (remoteKey.value) h['X-API-Key'] = remoteKey.value
  return h
}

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
    notices: [],
    error: '',
    streaming: false,
    startedAt: Date.now(),
    elapsed: 0,
    time: Date.now(),
  }
}

/**
 * 收尾：把还挂着 running 的过程条目结掉。
 *
 * 过程条目的状态只靠配对的 tool_result 翻成 ok/fail。可一旦流被中断（点停止、
 * 网络断、服务端异常、服务端刚发完 tool_call 就抛错），那条 tool_call 永远等不到
 * 结果，界面上的转圈就永远转下去。所以流的三个出口——正常结束、出错、手动停止——
 * 都必须扫一遍残留，标成"已中断"。
 */
function settleRunning(msg, reason = '未收到结果（已中断）') {
  if (!msg || !Array.isArray(msg.trace)) return
  const at = Date.now()
  for (const t of msg.trace) {
    if (t.state !== 'running') continue
    t.state = 'interrupted'
    if (!t.brief) t.brief = reason
    if (t.ms == null) t.ms = Math.max(0, at - (t.time || at))
  }
}

function persist() {
  try {
    const keep = messages.value.slice(-MAX_STORED).map((m) => ({
      role: m.role,
      content: m.content,
      reasoning: m.reasoning,
      trace: m.trace,
      notices: m.notices,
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
    case 'notice':
      // "为什么停了"这类说明要出现在对话里，不能只埋在过程时间线里
      if (!Array.isArray(msg.notices)) msg.notices = []
      msg.notices.push({ level: ev.level || 'info', text: ev.message, time: Date.now() })
      msg.trace.push({ kind: 'notice', text: ev.message, level: ev.level, time: Date.now() })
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
        why: ev.why,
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
        why: ev.why || (hit && hit.why),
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
        skipped: !!ev.skipped,
        upstreamDown: ev.upstream_down || null,
      })
      else msg.trace.push({
        ...info, state: ev.ok ? 'ok' : 'fail', brief: ev.brief, saved: ev.saved || 0, ms: ev.ms,
        skipped: !!ev.skipped, upstreamDown: ev.upstream_down || null,
      })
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
      settleRunning(msg, '出错中断')
      break
    case 'done':
      stats.value = ev
      sessionId.value = ev.session_id || sessionId.value
      // 正常收尾时服务端不该留下 running 条目，留着就是配对漏了，别让它一直转
      settleRunning(msg, '未收到结果')
      break
    default:
      break
  }
}

// ── actions ───────────────────────────────────────────────────

async function streamTo(url, body, msg) {
  error.value = ''
  controller = new AbortController()
  // 看门狗：服务端一直不吐字节（模型卡住、长连接被中间设备挂住）时浏览器不会自己超时，
  // busy 会一直挂着、转圈不消失、后面的提问还被 !busy 挡掉。所以按"多久没收到事件"兜底。
  let idleTimer = null
  let idleFired = false
  const bump = () => {
    if (idleTimer) clearTimeout(idleTimer)
    idleTimer = setTimeout(() => {
      idleFired = true
      if (controller) controller.abort()
    }, IDLE_MS)
  }
  try {
    bump()
    const resp = await fetch(url, {
      method: 'POST',
      headers: headers(),
      body: JSON.stringify(body),
      signal: controller.signal,
    })
    if (!resp.ok) {
      const detail = await resp.text()
      msg.error = `${resp.status} ${detail.slice(0, 300)}`
      error.value = msg.error
      if (resp.status === 401 || resp.status === 403) needKey.value = true
      return
    }
    await readStream(resp, (ev) => {
      bump()
      applyEvent(msg, ev)
    })
  } catch (e) {
    if (e.name === 'AbortError') {
      if (idleFired) {
        msg.error = `模型超过 ${Math.round(IDLE_MS / 1000)} 秒没有返回任何内容，已中断`
        error.value = msg.error
      }
    } else {
      msg.error = `网络错误: ${e.message}`
      error.value = msg.error
    }
  } finally {
    if (idleTimer) clearTimeout(idleTimer)
    // 不管怎么结束的，都不许留转圈：停止/断流/异常都从这里走一次收尾
    settleRunning(msg, idleFired ? '超时未返回' : undefined)
    msg.streaming = false
    msg.elapsed = Date.now() - (msg.startedAt || Date.now())
    busy.value = false
    persist()
  }
}

async function send(text, options = {}) {
  const content = (text || '').trim()
  if (!content || busy.value) return
  busy.value = true
  messages.value.push({ ...newMessage('user'), content })
  const msg = newMessage('assistant')
  msg.streaming = true
  messages.value.push(msg)
  persist()
  // 悬浮窗会把当前页面作为上下文带给模型；只进请求体，不改对话里显示的内容。
  const context = String(options.context || '').trim()
  const history = textHistory()
  if (context && history.length && history[history.length - 1].role === 'user') history.pop()
  const payload = context ? `【当前页面】${context}\n${content}` : content
  await streamTo(`${API}/chat`, { message: payload, session_id: sessionId.value || null, history }, msg)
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
  if (last) {
    settleRunning(last, '已手动停止')
    last.streaming = false
  }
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
  if (sid) fetch(`${API}/reset`, { method: 'POST', headers: headers(), body: JSON.stringify(sid) }).catch(() => {})
}

async function loadConfig() {
  try {
    const resp = await fetch(`${API}/config`, { headers: headers(false) })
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
      headers: headers(),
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
    const resp = await fetch(`${API}/test`, { method: 'POST', headers: headers(false) })
    return await resp.json()
  } catch (e) {
    return { ok: false, error: e.message }
  }
}

async function loadCapabilities(q = '') {
  try {
    const resp = await fetch(`${API}/capabilities?q=${encodeURIComponent(q)}`, { headers: headers(false) })
    const data = await resp.json()
    capabilities.value = data.data || null
    return capabilities.value
  } catch (e) {
    return null
  }
}

restore()
loadRemoteKey()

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
    remoteKey,
    needKey,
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
    setRemoteKey,
    // utils
    formatBytes,
  }
}
