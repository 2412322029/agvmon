<script setup>
import { computed, onMounted, ref } from 'vue'
import { NButton, NInput, NTag } from 'naive-ui'

const STORAGE_KEY = 'agvmon.shell.state.v1'
const shell = typeof window !== 'undefined' ? window.AndroidShell : null
const hasShell = !!(
  shell &&
  typeof shell.getState === 'function' &&
  typeof shell.setState === 'function' &&
  typeof shell.setServer === 'function' &&
  typeof shell.openApp === 'function'
)

const servers = ref([])
const history = ref([])
const currentServer = ref('')
const editing = ref(false)
const formUrl = ref('')
const formName = ref('')
const error = ref('')

const sortedServers = computed(() =>
  servers.value
    .slice()
    .sort((a, b) => (b.lastConnectedAt || b.createdAt || 0) - (a.lastConnectedAt || a.createdAt || 0))
)

function readState() {
  try {
    const raw = hasShell ? shell.getState() : localStorage.getItem(STORAGE_KEY) || ''
    return raw ? JSON.parse(raw) : {}
  } catch {
    return {}
  }
}

function writeState(state) {
  try {
    const raw = JSON.stringify(state)
    if (hasShell) shell.setState(raw)
    else localStorage.setItem(STORAGE_KEY, raw)
  } catch {
    /* ignore */
  }
}

function hostOf(url) {
  try {
    return new URL(url).host
  } catch {
    return url
  }
}

function normalizeUrl(raw) {
  const value = String(raw || '').trim()
  if (!value) return null
  let text = value
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(text)) text = 'http://' + text
  let url
  try {
    url = new URL(text)
  } catch {
    return null
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return null
  if (!url.hostname) return null
  if (url.pathname === '/' && !url.search && !url.hash) return url.origin
  return url.href
}

function relTime(timestamp) {
  if (!timestamp) return ''
  const diff = Date.now() - timestamp
  if (diff < 60e3) return '刚刚'
  if (diff < 3600e3) return Math.floor(diff / 60e3) + ' 分钟前'
  if (diff < 86400e3) return Math.floor(diff / 3600e3) + ' 小时前'
  if (diff < 30 * 86400e3) return Math.floor(diff / 86400e3) + ' 天前'
  const date = new Date(timestamp)
  return `${date.getMonth() + 1}月${date.getDate()}日`
}

function isCurrent(url) {
  const normalized = normalizeUrl(url)
  return !!normalized && !!currentServer.value && normalized === currentServer.value
}

function load() {
  const state = readState()
  servers.value = Array.isArray(state.servers) ? state.servers : []
  history.value = Array.isArray(state.history) ? state.history : []
  if (hasShell && typeof shell.getServer === 'function') {
    try {
      currentServer.value = normalizeUrl(shell.getServer()) || ''
    } catch {
      currentServer.value = ''
    }
  }
}

function rememberConnected(url, name) {
  const state = readState()
  const list = Array.isArray(state.servers) ? state.servers : []
  const now = Date.now()
  const normalized = normalizeUrl(url)
  let server = list.find((item) => normalizeUrl(item.url) === normalized)
  if (!server) {
    server = {
      id: 's' + now.toString(36),
      url: normalized,
      name: (name || '').trim() || hostOf(normalized),
      createdAt: now,
      lastConnectedAt: now,
    }
    list.push(server)
  } else {
    server.lastConnectedAt = now
    if (name && String(name).trim()) server.name = String(name).trim()
  }
  const recent = Array.isArray(state.history) ? state.history : []
  const filtered = recent.filter((item) => normalizeUrl(item.url) !== normalized)
  filtered.unshift({ url: normalized, name: server.name, at: now })
  state.servers = list
  state.history = filtered.slice(0, 30)
  state.lastUrl = normalized
  writeState(state)
  servers.value = list
  history.value = state.history
}

function connect(rawUrl, rawName) {
  error.value = ''
  const url = normalizeUrl(rawUrl)
  if (!url) {
    error.value = '请输入正确的服务器地址，例如 192.168.1.10:8000'
    return
  }
  if (!hasShell) {
    window.location.href = url
    return
  }
  let ok = false
  try {
    ok = shell.setServer(url)
  } catch {
    ok = false
  }
  if (!ok) {
    error.value = '无法使用该地址，请检查格式'
    return
  }
  rememberConnected(url, rawName)
  shell.openApp()
}

function saveOnly() {
  error.value = ''
  const url = normalizeUrl(formUrl.value)
  if (!url) {
    error.value = '请输入正确的服务器地址，例如 192.168.1.10:8000'
    return
  }
  const state = readState()
  const list = Array.isArray(state.servers) ? state.servers : []
  const existing = list.find((item) => normalizeUrl(item.url) === url)
  if (existing) {
    if (formName.value.trim()) existing.name = formName.value.trim()
  } else {
    list.push({
      id: 's' + Date.now().toString(36),
      url,
      name: formName.value.trim() || hostOf(url),
      createdAt: Date.now(),
      lastConnectedAt: 0,
    })
  }
  state.servers = list
  writeState(state)
  servers.value = list
  formUrl.value = ''
  formName.value = ''
  editing.value = false
}

function remove(server) {
  if (!window.confirm(`删除服务器\n${server.url}？`)) return
  const state = readState()
  const list = (Array.isArray(state.servers) ? state.servers : []).filter(
    (item) => normalizeUrl(item.url) !== normalizeUrl(server.url)
  )
  state.servers = list
  writeState(state)
  servers.value = list
}

function toggleForm() {
  editing.value = !editing.value
  error.value = ''
  if (!editing.value) {
    formUrl.value = ''
    formName.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div class="servers-page">
    <header class="servers-head">
      <div class="servers-brand">AGV<span>mon</span></div>
      <h1>选择服务器</h1>
      <p>连接到现场的 AGVmon 监控服务</p>
      <p v-if="currentServer" class="servers-current">当前：{{ currentServer }}</p>
    </header>

    <section class="servers-card">
      <div class="servers-card-head">
        <h2>已保存服务器</h2>
        <NButton size="small" @click="toggleForm">{{ editing ? '取消' : '添加' }}</NButton>
      </div>

      <div v-if="editing" class="servers-form">
        <NInput
          v-model:value="formUrl"
          placeholder="http://192.168.1.10:8000"
          :input-props="{ inputmode: 'url', autocapitalize: 'off', autocorrect: 'off' }"
          @keyup.enter="saveOnly"
        />
        <NInput v-model:value="formName" placeholder="名称（可选）" @keyup.enter="saveOnly" />
        <div v-if="error" class="servers-error">{{ error }}</div>
        <div class="servers-form-actions">
          <NButton size="small" @click="saveOnly">仅保存</NButton>
          <NButton size="small" type="primary" @click="connect(formUrl, formName)">保存并连接</NButton>
        </div>
      </div>

      <div v-if="!sortedServers.length && !editing" class="servers-empty">
        还没有服务器，点击「添加」输入地址
      </div>

      <div
        v-for="item in sortedServers"
        :key="item.url"
        class="servers-row"
        :class="{ 'is-current': isCurrent(item.url) }"
      >
        <div class="servers-row-main">
          <div class="servers-row-title">
            {{ item.name || hostOf(item.url) }}
            <NTag v-if="isCurrent(item.url)" size="small" :bordered="false" type="success">当前</NTag>
          </div>
          <div class="servers-row-url">{{ item.url }}</div>
          <div class="servers-row-meta">
            {{ item.lastConnectedAt ? '上次连接 ' + relTime(item.lastConnectedAt) : '未连接' }}
          </div>
        </div>
        <div class="servers-row-actions">
          <NButton
            size="small"
            :type="isCurrent(item.url) ? 'default' : 'primary'"
            @click="connect(item.url, item.name)"
          >
            {{ isCurrent(item.url) ? '进入' : '连接' }}
          </NButton>
          <NButton size="small" quaternary @click="remove(item)">删除</NButton>
        </div>
      </div>
    </section>

    <section v-if="history.length" class="servers-card">
      <div class="servers-card-head">
        <h2>最近连接</h2>
      </div>
      <div
        v-for="item in history.slice(0, 8)"
        :key="item.url + item.at"
        class="servers-hist"
        @click="connect(item.url, item.name)"
      >
        <span class="servers-hist-url">{{ item.url }}</span>
        <span class="servers-hist-time">{{ relTime(item.at) }}</span>
      </div>
    </section>

    <p class="servers-note">
      <template v-if="hasShell">服务器地址保存在本机客户端；按返回键可随时回到此页。</template>
      <template v-else>当前在浏览器中，连接会直接跳转到该地址。</template>
    </p>
  </div>
</template>

<style scoped>
.servers-page {
  max-width: 720px;
  margin: 0 auto;
  padding: 28px 16px 40px;
}

.servers-head {
  text-align: center;
  margin-bottom: 20px;
}

.servers-brand {
  font-size: 22px;
  font-weight: 700;
  letter-spacing: 0.4px;
  color: var(--accent, #18a058);
}

.servers-brand span {
  color: inherit;
  opacity: 0.55;
}

.servers-head h1 {
  margin: 10px 0 4px;
  font-size: 20px;
  font-weight: 600;
}

.servers-head p {
  margin: 0;
  font-size: 13px;
  opacity: 0.6;
}

.servers-current {
  margin-top: 8px !important;
  font-size: 12.5px !important;
  opacity: 0.8 !important;
  word-break: break-all;
}

.servers-card {
  margin-bottom: 14px;
  padding: 14px 16px;
  border-radius: 14px;
  border: 1px solid rgba(125, 125, 125, 0.18);
  background: rgba(125, 125, 125, 0.06);
}

.servers-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
}

.servers-card-head h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.servers-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 0 4px;
}

.servers-error {
  font-size: 12px;
  color: #d03050;
}

.servers-form-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.servers-empty {
  padding: 14px 0;
  font-size: 12.5px;
  opacity: 0.55;
  text-align: center;
}

.servers-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 0;
  border-top: 1px solid rgba(125, 125, 125, 0.14);
}

.servers-row:first-of-type {
  border-top: none;
}

.servers-row.is-current .servers-row-title {
  color: var(--accent, #18a058);
}

.servers-row-main {
  min-width: 0;
}

.servers-row-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  font-weight: 600;
}

.servers-row-url {
  margin-top: 2px;
  font-size: 12.5px;
  opacity: 0.7;
  word-break: break-all;
}

.servers-row-meta {
  margin-top: 2px;
  font-size: 11.5px;
  opacity: 0.5;
}

.servers-row-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: none;
}

.servers-hist {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 0;
  border-top: 1px solid rgba(125, 125, 125, 0.14);
  cursor: pointer;
}

.servers-hist:first-of-type {
  border-top: none;
}

.servers-hist-url {
  font-size: 12.5px;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.servers-hist-time {
  flex: none;
  font-size: 11.5px;
  opacity: 0.5;
}

.servers-note {
  margin-top: 16px;
  text-align: center;
  font-size: 12px;
  opacity: 0.55;
}
</style>