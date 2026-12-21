<template>
  <div
    class="lo-view"
    data-no-pull-refresh
    @dragover.prevent
    @drop.prevent
  >
    <div class="lo-toolbar">
      <div class="conn-fields">
        <label class="field-label" for="lo-host">机器人</label>
        <input
          id="lo-host"
          v-model.trim="host"
          class="text-input host-input"
          placeholder="机器人 IP，如 192.168.5.120"
          spellcheck="false"
          :disabled="isBusy"
          @keyup.enter="onConnectClick"
        />
        <label class="field-label" for="lo-port">端口</label>
        <input
          id="lo-port"
          v-model.number="port"
          class="text-input port-input"
          type="number"
          min="1"
          max="65535"
          placeholder="9011"
          :disabled="isBusy"
          @keyup.enter="onConnectClick"
        />
        <button
          class="lo-btn"
          :class="isConnected || connState === 'connecting' ? 'danger' : 'primary'"
          @click="onConnectClick"
        >
          {{ isConnected || connState === 'connecting' ? '断开' : '连接' }}
        </button>
      </div>

      <div class="status-pill" :class="connState" :title="statusMsg">
        <span class="status-dot" />
        <span class="status-text">{{ stateLabel }}</span>
      </div>

      <span class="toolbar-sep" />

      <button class="lo-btn mobile-only" :disabled="!frame" @click="mobilePanelOpen = !mobilePanelOpen">
        ☰ 面板
      </button>
      <button class="lo-btn" :disabled="!isConnected" @click="openConfig">
        {{ isMobile ? '配置' : '激光配置' }}{{ configApplied ? ' ✓' : '' }}
      </button>
      <button
        class="lo-btn"
        :class="{ active: frozen }"
        :disabled="!isConnected"
        @click="frozen = !frozen"
      >
        {{
          frozen
            ? isMobile ? '▶ 实时' : '▶ 恢复实时'
            : isMobile ? '❚❚ 冻结' : '❚❚ 冻结画面'
        }}
      </button>
      <button class="lo-btn" :disabled="!frame" @click="fitView">
        {{ isMobile ? '适应' : '适应视图' }}
      </button>
    </div>

    <div class="lo-body">
      <div
        ref="stageEl"
        class="stage"
        :class="{ dragging: dragging }"
      >
        <canvas
          ref="canvasEl"
          @wheel.prevent="onWheel"
          @pointerdown="onPointerDown"
          @pointermove="onPointerMove"
          @pointerup="onPointerUp"
          @pointercancel="onPointerUp"
          @pointerleave="onPointerLeave"
          @dblclick="fitView"
        />

        <div v-if="!frame && !isConnected && connState !== 'connecting'" class="empty">
          <div class="empty-icon">◈</div>
          <div class="empty-title">AMR 实时激光轮廓 · Laser OutLine</div>
          <div class="empty-sub">
            输入机器人 IP 与激光数据端口（默认 9011），直连机器人 HKMV 实时数据流，
            实时解析并绘制激光点阵、机器人本体与车体系障碍物。
          </div>
          <button class="lo-btn primary big" :disabled="!host" @click="connect">
            {{ connState === 'error' || connState === 'closed' ? '重新连接' : '连接机器人' }}
          </button>
          <div v-if="statusMsg && connState !== 'idle'" class="empty-msg">{{ statusMsg }}</div>
          <div class="empty-tips">
            <span>HKMV 实时流</span>
            <span>SLAM_MAP_CLIENT_DATA_NEW</span>
            <span>多激光点阵</span>
            <span>0.25° 步进默认</span>
          </div>
        </div>

        <div v-if="connState === 'connecting'" class="stage-overlay">
          <span class="spinner" />
          <span>{{ statusMsg || '正在连接机器人…' }}</span>
        </div>

        <div v-if="error" class="stage-error">
          <span>{{ error }}</span>
          <button class="lo-btn tiny" @click="error = ''">关闭</button>
        </div>

        <div v-if="frame" class="hud">
          <div class="hud-line">
            <b>实时 · 帧 #{{ frame.frame }}</b>
            <span>{{ fps.toFixed(1) }} fps</span>
            <span v-if="frozen" class="freeze-tag">已冻结</span>
          </div>
          <div
            v-for="l in frame.lasers"
            :key="l.index"
            class="hud-line"
            :class="{
              'hud-active': activeLaser === l.index,
              'hud-inactive': liveLasers.length > 1 && activeLaser !== null && activeLaser !== l.index,
            }"
            :style="{ opacity: laserVisible[l.index] === false ? 0.35 : 1 }"
          >
            <i class="dot" :style="{ background: colorOf(l.index) }" />
            L{{ l.index }}
            <span v-if="nameOf(l.index)" class="muted">{{ nameOf(l.index) }}</span>
            <span v-if="activeLaser === l.index" class="active-tag">当前</span>
            <b>{{ l.valid }}</b>/{{ l.count }} 点
          </div>
          <div class="hud-line muted">
            障碍物 {{ frame.obstacles.length }} · 屏蔽区 {{ frame.counts.screen }} ·
            blob {{ frame.blob_bytes }}B · {{ formatAbs(frame.ts_ms) }}
          </div>
        </div>

        <div v-if="hoverInfo" class="tip" :style="tipStyle">
          <div>
            <i class="dot" :style="{ background: colorOf(hoverInfo.laser) }" />
            L{{ hoverInfo.laser }} #{{ hoverInfo.idx }}
            <span v-if="hoverInfo.hi" class="hi-tag">高反</span>
          </div>
          <div>x={{ hoverInfo.x.toFixed(1) }} y={{ hoverInfo.y.toFixed(1) }} mm</div>
          <div>距离 {{ hoverInfo.dist.toFixed(1) }} mm · 角度 {{ hoverInfo.angle.toFixed(2) }}°</div>
          <div>反射强度 {{ hoverInfo.refl }}</div>
        </div>

        <div v-if="frame" class="zoom-ctl">
          <button title="放大" @click="zoomBy(1.25)">+</button>
          <button title="缩小" @click="zoomBy(0.8)">−</button>
        </div>

        <div v-if="frame" class="stage-hint">滚轮缩放 · 拖拽平移 · 双击适应</div>

        <div v-if="frozen" class="freeze-banner">画面已冻结，数据仍在后台接收</div>
      </div>

      <div v-if="mobilePanelOpen" class="sheet-backdrop" @click="mobilePanelOpen = false" />

      <aside class="side" :class="{ open: mobilePanelOpen }">
        <div class="sheet-head">
          <span class="sheet-grip" />
          <span class="sheet-title">实时信息与图层</span>
          <button class="lo-btn tiny" @click="mobilePanelOpen = false">收起</button>
        </div>
        <section class="card">
          <div class="card-title">
            实时状态
            <span class="badge" :class="{ on: isConnected }">{{ stateLabel }}</span>
          </div>
          <div class="kv">
            <span>目标</span><b class="mono">{{ host || '—' }}:{{ port || '—' }}</b>
          </div>
          <div v-if="statusMsg" class="kv">
            <span>消息</span><b>{{ statusMsg }}</b>
          </div>
          <div class="kv"><span>接收帧率</span><b>{{ fps.toFixed(1) }} fps</b></div>
          <div class="kv"><span>已接收帧</span><b>{{ framesReceived }}</b></div>
          <template v-if="frame">
            <div class="kv"><span>当前帧</span><b>#{{ frame.frame }}</b></div>
            <div class="kv"><span>帧时间</span><b>{{ formatAbs(frame.ts_ms) }}</b></div>
            <div class="kv"><span>帧长度</span><b>{{ frame.hdr.frame_len }} B</b></div>
            <div class="kv">
              <span>校验</span>
              <b :class="frame.hdr.crc_ok ? 'ok' : 'warn'">
                {{ frame.hdr.crc_ok === true ? '通过' : frame.hdr.crc_ok === null ? '—' : '不匹配' }}
              </b>
            </div>
            <div class="kv">
              <span>机器人位姿(地图)</span>
              <b>{{ frame.pose.x }}, {{ frame.pose.y }} · {{ frame.pose.yaw }}°</b>
            </div>
            <div class="kv">
              <span>障碍 / 屏蔽 / 过滤 / 碰撞</span>
              <b>
                {{ frame.counts.obs }} / {{ frame.counts.screen }} /
                {{ frame.counts.sensor_filter }} / {{ frame.counts.collision }}
              </b>
            </div>
          </template>
          <div v-else class="muted">尚未收到激光数据</div>
        </section>

        <section class="card">
          <div class="card-title">
            激光传感器
            <span class="badge" :class="{ on: sourceOn }">
              {{ sourceLabel }}
            </span>
          </div>
          <div v-if="!liveLasers.length" class="muted">等待机器人推送…</div>
          <template v-else>
            <div class="laser-tip">
              点击传感器行或单选按钮选择「当前激光」，右侧复选框控制是否显示
            </div>
            <div
              v-for="m in liveLasers"
              :key="m.index"
              class="laser-row"
              :class="{
                dim: laserVisible[m.index] === false,
                active: activeLaser === m.index,
              }"
              role="button"
              tabindex="0"
              :aria-pressed="activeLaser === m.index"
              @click="selectLaser(m.index)"
              @keydown.enter.prevent="selectLaser(m.index)"
              @keydown.space.prevent="selectLaser(m.index)"
            >
              <div class="laser-head">
                <input
                  class="laser-radio"
                  type="radio"
                  name="lo-active-laser"
                  :checked="activeLaser === m.index"
                  :aria-label="'选择激光传感器 L' + m.index"
                  @change="selectLaser(m.index)"
                />
                <i class="dot" :style="{ background: m.color }" />
                <b>L{{ m.index }}</b>
                <span class="laser-name">{{ m.sensor_name || (m.sensor_type_name !== '未知' ? m.sensor_type_name : '默认激光') }}</span>
                <span v-if="activeLaser === m.index" class="active-tag">当前</span>
                <label class="laser-vis" @click.stop>
                  <input v-model="laserVisible[m.index]" type="checkbox" /> 显示
                </label>
              </div>
              <div class="laser-sub">
                采样 {{ currentLaserStat(m.index).count ?? m.sample }} ·
                有效 {{ currentLaserStat(m.index).valid ?? '—' }}
              </div>
              <div class="laser-sub">
                步进 {{ m.step_deg }}° · {{ m.start_deg }}° ~ {{ m.end_deg }}°
                <template v-if="m.reflect_threshold > 0"> · 阈值 {{ m.reflect_threshold }}</template>
              </div>
              <div v-if="hasCalib(m)" class="laser-sub">
                标定 x={{ m.calib.x }} y={{ m.calib.y }} θ={{ m.calib.theta }}°
                <span v-if="m.source === 'auto'" class="src-tag">自动对齐</span>
              </div>
            </div>
          </template>
          <div v-if="liveLasers.length && autoCalib && sourceLabel !== 'CFG_LASER'" class="notice auto">
            已根据障碍物轮廓自动对齐激光标定（x={{ autoCalib.calib.x }} mm · y={{ autoCalib.calib.y }} mm ·
            θ={{ autoCalib.calib.theta }}°），激光点阵已从传感器系变换到车体系，与机器人本体/障碍物对齐。
            可通过「激光配置」发送 CFG_LASER 覆盖。
          </div>
          <div v-else-if="liveLasers.length && sourceLabel === '默认参数'" class="notice">
            未提供 CFG_LASER：按实测数据默认 0.25°/点、居中角度解析。可在连接后点击「激光配置」
            发送 CFG_LASER JSON 获取精确角度、阈值与标定。
          </div>
        </section>

        <section class="card">
          <div class="card-title">图层</div>
          <div class="layer-grid">
            <label><input v-model="layers.points" type="checkbox" /> 激光点阵</label>
            <label><input v-model="layers.hi" type="checkbox" /> 高反点</label>
            <label><input v-model="layers.lines" type="checkbox" /> 点阵连线</label>
            <label><input v-model="layers.body" type="checkbox" /> 机器人本体</label>
            <label><input v-model="layers.obstacles" type="checkbox" /> 障碍物(车体系)</label>
            <label><input v-model="layers.grid" type="checkbox" /> 网格</label>
            <label><input v-model="layers.axis" type="checkbox" /> 坐标轴</label>
            <label><input v-model="layers.xUp" type="checkbox" /> X轴朝上</label>
          </div>
        </section>

        <section class="card">
          <div class="card-title">说明</div>
          <div class="hint-text">
            连接机器人激光数据端口（HKMV 推流，抓包实测为 9011）。连接后机器人会持续推送
            <code>SLAM_MAP_CLIENT_DATA_NEW</code> 帧；关闭页面或点击「断开」会释放 TCP 连接。
          </div>
        </section>
      </aside>
    </div>

    <div v-if="configOpen" class="modal-mask" @click.self="configOpen = false">
      <div class="modal">
        <div class="modal-title">激光参数配置 CFG_LASER</div>
        <div class="modal-desc">
          粘贴或选择机器人 <code>CFG_LASER</code> 配置响应 JSON
          （<code>{"data":[{"paramType":"CFG_LASER","param":[...]}]}</code>），
          将通过当前实时连接下发到后端，用于精确计算每支激光的起始角、步进、角度范围、
          反射阈值和安装标定（车体系对齐优先使用此处的标定；未提供时后端会自动按障碍物轮廓估计安装偏移）。
          留空并应用可恢复默认参数（0.25°/点，居中角度 + 自动对齐）。
        </div>
        <textarea
          v-model="cfgText"
          class="cfg-textarea"
          spellcheck="false"
          placeholder='{"data":[{"paramType":"CFG_LASER","num":2,"param":[{"sample":1000,"range":250000,"start_angle":-125000,"end_angle":125000,...}]}]}'
        />
        <div v-if="cfgError" class="cfg-error">{{ cfgError }}</div>
        <div class="modal-actions">
          <button class="lo-btn" @click="cfgFileInput?.click()">选择配置文件</button>
          <input
            ref="cfgFileInput"
            type="file"
            accept=".json,.txt"
            style="display: none"
            @change="onCfgFilePicked"
          />
          <button class="lo-btn" :disabled="!configApplied || applyingConfig" @click="clearConfig">
            清除配置
          </button>
          <span class="spacer" />
          <button class="lo-btn" @click="configOpen = false">取消</button>
          <button class="lo-btn primary" :disabled="applyingConfig || !isConnected" @click="applyConfig">
            {{ applyingConfig ? '应用中…' : '应用' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  shallowRef,
  watch,
} from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()

const canvasEl = ref(null)
const stageEl = ref(null)
const cfgFileInput = ref(null)

const host = ref(localStorage.getItem('lo_host') || '')
const port = ref(Number(localStorage.getItem('lo_port') || 9011) || 9011)
const queryHost = typeof route.query.host === 'string' ? route.query.host.trim() : ''
if (queryHost) {
  host.value = queryHost
  localStorage.setItem('lo_host', queryHost)
}
const queryPort = Number(route.query.port)
if (Number.isInteger(queryPort) && queryPort > 0 && queryPort <= 65535) {
  port.value = queryPort
}
const autoConnect = route.query.auto === '1' || route.query.auto === 'true'

const connState = ref('idle') // idle | connecting | connected | closed | error
const statusMsg = ref('')
const error = ref('')
const frame = shallowRef(null)
const framesReceived = ref(0)
const fps = ref(0)
const frozen = ref(false)
const liveLasers = ref([])
const activeLaser = ref(null)
const configApplied = ref(false)
const isMobile = ref(false)
const mobilePanelOpen = ref(false)

const dragging = ref(false)
const hoverInfo = ref(null)
const hoverPos = ref({ x: 0, y: 0 })

const configOpen = ref(false)
const cfgText = ref('')
const cfgError = ref('')
const applyingConfig = ref(false)

const laserVisible = reactive({})
const layers = reactive({
  points: true,
  hi: true,
  lines: false,
  body: true,
  obstacles: true,
  grid: true,
  axis: true,
  xUp: true,
})

const view = reactive({ cx: 0, cy: 0, scale: 0.08 })
const canvasSize = reactive({ w: 0, h: 0 })

let ws = null
let wsGen = 0
let rafRender = 0
let resizeObserver = null
let mobileMedia = null
let dpr = 1
let dragLast = { x: 0, y: 0 }
let needAutoFit = true
let fpsWindow = []
let configResolve = null
let configTimer = 0
// 多指触控状态
const activePointers = new Map()
let pinchState = null
let tapStart = null
let lastTap = { t: 0, x: 0, y: 0 }

const isConnected = computed(() => connState.value === 'connected')
const isBusy = computed(() => connState.value === 'connecting')

const autoCalib = computed(() => liveLasers.value.find((m) => m.source === 'auto') || null)
const sourceLabel = computed(() => {
  if (configApplied.value || liveLasers.value.some((m) => m.source === 'config')) return 'CFG_LASER'
  if (autoCalib.value) return '自动对齐'
  return '默认参数'
})
const sourceOn = computed(() => sourceLabel.value !== '默认参数')

function selectLaser(idx) {
  if (activeLaser.value === idx) return
  activeLaser.value = idx
  requestRender()
}

const stateLabel = computed(() => {
  switch (connState.value) {
    case 'connecting':
      return '连接中'
    case 'connected':
      return '已连接'
    case 'closed':
      return '已断开'
    case 'error':
      return '异常'
    default:
      return '未连接'
  }
})

const tipStyle = computed(() => {
  const w = canvasSize.w
  const h = canvasSize.h
  let x = hoverPos.value.x + 14
  let y = hoverPos.value.y + 14
  if (x > w - 190) x = hoverPos.value.x - 194
  if (y > h - 110) y = hoverPos.value.y - 112
  return { left: `${Math.max(4, x)}px`, top: `${Math.max(4, y)}px` }
})

function pad2(n) {
  return String(n).padStart(2, '0')
}

function formatAbs(ms) {
  if (ms == null) return '—'
  const d = new Date(ms)
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}.${String(
    d.getMilliseconds(),
  ).padStart(3, '0')}`
}

function colorOf(idx) {
  const m = liveLasers.value.find((x) => x.index === idx)
  return m?.color || '#00CED1'
}

function nameOf(idx) {
  const m = liveLasers.value.find((x) => x.index === idx)
  if (!m) return ''
  if (m.sensor_name) return m.sensor_name
  if (m.sensor_type_name && m.sensor_type_name !== '未知') return m.sensor_type_name
  return ''
}

function hasCalib(m) {
  const c = m.calib || {}
  return !!(c.x || c.y || c.z || c.theta || c.roll || c.pitch)
}

function currentLaserStat(idx) {
  const l = frame.value?.lasers?.find((x) => x.index === idx)
  return l ? { count: l.count, valid: l.valid } : {}
}

function syncLaserVisible(lasers) {
  const keep = {}
  for (const m of lasers || []) {
    keep[m.index] = laserVisible[m.index] !== false
  }
  for (const k of Object.keys(laserVisible)) {
    if (!(k in keep)) delete laserVisible[k]
  }
  for (const k of Object.keys(keep)) {
    if (!(k in laserVisible)) laserVisible[k] = keep[k]
  }
  const list = lasers || []
  if (!list.some((m) => m.index === activeLaser.value)) {
    activeLaser.value = list.length ? list[0].index : null
  }
}

// ---- WebSocket 实时连接 ----
function wsUrl() {
  const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${proto}://${window.location.host}/ws/laser-outline?host=${encodeURIComponent(
    host.value,
  )}&port=${encodeURIComponent(port.value)}`
}

function onConnectClick() {
  if (isConnected.value || connState.value === 'connecting') {
    disconnect()
  } else {
    connect()
  }
}

function connect() {
  const h = (host.value || '').trim()
  const p = Number(port.value)
  if (!h) {
    error.value = '请输入机器人 IP 或主机名'
    return
  }
  if (!Number.isInteger(p) || p <= 0 || p > 65535) {
    error.value = '端口无效（1-65535）'
    return
  }
  localStorage.setItem('lo_host', h)
  localStorage.setItem('lo_port', String(p))
  closeSocket()
  configApplied.value = false
  cfgText.value = ''
  frame.value = null
  liveLasers.value = []
  activeLaser.value = null
  framesReceived.value = 0
  fps.value = 0
  fpsWindow = []
  error.value = ''
  frozen.value = false
  hoverInfo.value = null
  needAutoFit = true
  for (const k of Object.keys(laserVisible)) delete laserVisible[k]
  connState.value = 'connecting'
  statusMsg.value = `正在连接 ${h}:${p} …`

  const gen = ++wsGen
  let sock
  try {
    sock = new WebSocket(wsUrl())
  } catch (e) {
    connState.value = 'error'
    statusMsg.value = `创建连接失败：${e?.message || e}`
    return
  }
  ws = sock
  sock.onopen = () => {
    if (gen !== wsGen) return
    statusMsg.value = '正在等待机器人推送激光数据…'
  }
  sock.onmessage = (ev) => {
    if (gen !== wsGen) return
    let msg
    try {
      msg = JSON.parse(ev.data)
    } catch {
      return
    }
    handleMessage(msg)
  }
  sock.onerror = () => {
    if (gen !== wsGen) return
    if (connState.value !== 'error') {
      statusMsg.value = 'WebSocket 连接异常'
    }
  }
  sock.onclose = () => {
    if (gen !== wsGen) return
    ws = null
    if (connState.value === 'connecting') {
      connState.value = 'error'
      if (!statusMsg.value) statusMsg.value = '连接失败'
    } else if (connState.value === 'connected') {
      connState.value = 'closed'
      statusMsg.value = statusMsg.value || '连接已断开'
    }
    resolveConfig({ ok: false, message: '连接已断开' })
  }
}

function closeSocket() {
  wsGen += 1
  const sock = ws
  ws = null
  configApplied.value = false
  if (sock) {
    sock.onopen = null
    sock.onmessage = null
    sock.onerror = null
    sock.onclose = null
    try {
      sock.close()
    } catch {
      /* ignore */
    }
  }
  resolveConfig({ ok: false, message: '连接已断开' })
}

function disconnect() {
  closeSocket()
  connState.value = 'idle'
  statusMsg.value = ''
  fps.value = 0
  hoverInfo.value = null
  resolveConfig({ ok: false, message: '连接已断开' })
}

function handleMessage(msg) {
  if (!msg || typeof msg !== 'object') return
  if (msg.type === 'status') {
    const st = msg.state
    statusMsg.value = msg.message || ''
    if (st === 'connecting') {
      connState.value = 'connecting'
    } else if (st === 'connected') {
      connState.value = 'connected'
    } else if (st === 'error' || st === 'closed') {
      connState.value = st
      if (st === 'error' && msg.message) error.value = msg.message
    }
    return
  }
  if (msg.type === 'frame') {
    onLiveFrame(msg)
    return
  }
  if (msg.type === 'config_ack') {
    resolveConfig(msg)
  }
}

function resolveConfig(result) {
  if (configTimer) {
    clearTimeout(configTimer)
    configTimer = 0
  }
  const fn = configResolve
  configResolve = null
  if (fn) fn(result)
}

function prepareFrame(f) {
  for (const l of f.lasers || []) {
    l._hiSet = l.hi?.length ? new Set(l.hi) : null
  }
  return f
}

function onLiveFrame(f) {
  framesReceived.value += 1
  const now = performance.now()
  fpsWindow.push(now)
  while (fpsWindow.length && now - fpsWindow[0] > 3000) fpsWindow.shift()
  if (fpsWindow.length > 1) {
    const span = (fpsWindow[fpsWindow.length - 1] - fpsWindow[0]) / 1000
    fps.value = span > 0 ? (fpsWindow.length - 1) / span : 0
  }
  if (frozen.value) return
  const pf = prepareFrame(f)
  liveLasers.value = pf.lasers_meta || []
  syncLaserVisible(liveLasers.value)
  frame.value = pf
  if (needAutoFit) {
    needAutoFit = false
    fitView()
  } else {
    requestRender()
  }
}

// ---- 配置 ----
function openConfig() {
  cfgError.value = ''
  configOpen.value = true
}

function onCfgFilePicked(e) {
  const f = e.target.files?.[0]
  if (!f) return
  const reader = new FileReader()
  reader.onload = () => {
    cfgText.value = String(reader.result || '')
    cfgError.value = ''
  }
  reader.readAsText(f, 'utf-8')
  e.target.value = ''
}

function sendConfig(content) {
  return new Promise((resolve) => {
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      resolve({ ok: false, message: '当前未连接机器人' })
      return
    }
    if (configResolve) resolveConfig({ ok: false, message: '上一次配置操作已取消' })
    configResolve = resolve
    configTimer = setTimeout(() => {
      resolveConfig({ ok: false, message: '等待配置确认超时' })
    }, 6000)
    try {
      ws.send(JSON.stringify({ type: 'config', content }))
    } catch (e) {
      resolveConfig({ ok: false, message: `发送失败：${e?.message || e}` })
    }
  })
}

async function applyConfig() {
  applyingConfig.value = true
  cfgError.value = ''
  const res = await sendConfig(cfgText.value)
  applyingConfig.value = false
  if (!res.ok) {
    cfgError.value = res.message || '配置应用失败'
    return
  }
  configApplied.value = !!res.applied
  if (Array.isArray(res.lasers) && res.lasers.length && !frozen.value) {
    liveLasers.value = res.lasers
    syncLaserVisible(liveLasers.value)
  }
  configOpen.value = false
}

async function clearConfig() {
  applyingConfig.value = true
  cfgError.value = ''
  const res = await sendConfig('')
  applyingConfig.value = false
  if (!res.ok) {
    cfgError.value = res.message || '清除配置失败'
    return
  }
  cfgText.value = ''
  configApplied.value = false
  configOpen.value = false
}

// ---- 画布视图 ----
function s2w(sx, sy) {
  const dx = sx - canvasSize.w / 2
  const dy = sy - canvasSize.h / 2
  if (layers.xUp) {
    return [view.cx - dy / view.scale, view.cy - dx / view.scale]
  }
  return [view.cx + dx / view.scale, view.cy - dy / view.scale]
}

function w2s(x, y) {
  if (layers.xUp) {
    return [
      canvasSize.w / 2 - (y - view.cy) * view.scale,
      canvasSize.h / 2 - (x - view.cx) * view.scale,
    ]
  }
  return [
    canvasSize.w / 2 + (x - view.cx) * view.scale,
    canvasSize.h / 2 - (y - view.cy) * view.scale,
  ]
}

function resizeCanvas() {
  const el = stageEl.value
  const cv = canvasEl.value
  if (!el || !cv) return
  const rect = el.getBoundingClientRect()
  const w = Math.max(1, Math.round(rect.width))
  const h = Math.max(1, Math.round(rect.height))
  dpr = window.devicePixelRatio || 1
  if (canvasSize.w !== w || canvasSize.h !== h) {
    canvasSize.w = w
    canvasSize.h = h
  }
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr)
    cv.height = Math.round(h * dpr)
  }
  requestRender()
}

function fitView() {
  const w = canvasSize.w
  const h = canvasSize.h
  if (!w || !h) return
  const f = frame.value
  if (!f) {
    view.cx = 0
    view.cy = 0
    view.scale = 0.08
    requestRender()
    return
  }
  let x0 = Infinity
  let x1 = -Infinity
  let y0 = Infinity
  let y1 = -Infinity
  // 少量远端噪点（如 50~60m 多径）会把视图拉得很远，按半径分位数裁掉尾部
  const radii = []
  for (const l of f.lasers || []) {
    if (laserVisible[l.index] === false) continue
    for (let i = 0; i < l.x.length; i++) radii.push(Math.hypot(l.x[i], l.y[i]))
  }
  radii.sort((a, b) => a - b)
  const cut = radii.length ? radii[Math.floor((radii.length - 1) * 0.92)] : Infinity
  const add = (x, y) => {
    if (Math.hypot(x, y) > cut) return
    if (x < x0) x0 = x
    if (x > x1) x1 = x
    if (y < y0) y0 = y
    if (y > y1) y1 = y
  }
  for (const l of f.lasers || []) {
    if (laserVisible[l.index] === false) continue
    for (let i = 0; i < l.x.length; i++) add(l.x[i], l.y[i])
  }
  if (layers.body && f.body?.length) {
    for (const p of f.body) add(p[0], p[1])
  }
  if (!Number.isFinite(x0)) {
    x0 = -5000
    x1 = 5000
    y0 = -5000
    y1 = 5000
  }
  const spanX = Math.max(1200, x1 - x0) * 1.12
  const spanY = Math.max(1200, y1 - y0) * 1.12
  view.scale = Math.max(0.002, Math.min(4, Math.min(w / spanX, h / spanY)))
  view.cx = (x0 + x1) / 2
  view.cy = (y0 + y1) / 2
  hoverInfo.value = null
  requestRender()
}

function zoomBy(factor) {
  const w = canvasSize.w
  const h = canvasSize.h
  if (!w || !h) return
  zoomAt(w / 2, h / 2, factor)
}

function zoomAt(sx, sy, factor) {
  const [wx, wy] = s2w(sx, sy)
  const ns = Math.max(0.001, Math.min(8, view.scale * factor))
  view.scale = ns
  const dx = sx - canvasSize.w / 2
  const dy = sy - canvasSize.h / 2
  if (layers.xUp) {
    view.cx = wx + dy / ns
    view.cy = wy + dx / ns
  } else {
    view.cx = wx - dx / ns
    view.cy = wy + dy / ns
  }
  hoverInfo.value = null
  requestRender()
}

function onWheel(e) {
  const rect = canvasEl.value.getBoundingClientRect()
  zoomAt(e.clientX - rect.left, e.clientY - rect.top, e.deltaY < 0 ? 1.15 : 1 / 1.15)
}

function pointerPos(e) {
  const rect = canvasEl.value.getBoundingClientRect()
  return { x: e.clientX - rect.left, y: e.clientY - rect.top }
}

function pointerPair() {
  const pts = Array.from(activePointers.values())
  return [pts[0], pts[1]]
}

function startPinch() {
  const [a, b] = pointerPair()
  if (!a || !b) return
  const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
  const dist = Math.hypot(a.x - b.x, a.y - b.y) || 1
  pinchState = {
    dist0: dist,
    scale0: view.scale,
    world: s2w(mid.x, mid.y),
  }
}

function onPointerDown(e) {
  if (e.pointerType === 'mouse' && e.button !== 0) return
  e.preventDefault()
  try {
    canvasEl.value?.setPointerCapture?.(e.pointerId)
  } catch {
    /* 合成事件或不支持指针捕获时忽略 */
  }
  activePointers.set(e.pointerId, pointerPos(e))
  hoverInfo.value = null
  if (activePointers.size === 1) {
    dragging.value = true
    dragLast.x = e.clientX
    dragLast.y = e.clientY
    tapStart = {
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      t: performance.now(),
      moved: false,
    }
    pinchState = null
  } else if (activePointers.size === 2) {
    dragging.value = false
    tapStart = null
    startPinch()
  }
}

function onPointerMove(e) {
  const pos = pointerPos(e)
  if (activePointers.has(e.pointerId)) activePointers.set(e.pointerId, pos)

  if (activePointers.size >= 2 && pinchState) {
    const [a, b] = pointerPair()
    if (a && b) {
      const dist = Math.hypot(a.x - b.x, a.y - b.y) || 1
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
      const ns = Math.max(0.001, Math.min(8, pinchState.scale0 * (dist / pinchState.dist0)))
      view.scale = ns
      const dx = mid.x - canvasSize.w / 2
      const dy = mid.y - canvasSize.h / 2
      const [wx, wy] = pinchState.world
      if (layers.xUp) {
        view.cx = wx + dy / ns
        view.cy = wy + dx / ns
      } else {
        view.cx = wx - dx / ns
        view.cy = wy + dy / ns
      }
      requestRender()
    }
    return
  }

  if (activePointers.size === 1 && dragging.value) {
    if (tapStart && tapStart.id === e.pointerId && !tapStart.moved) {
      if (Math.hypot(e.clientX - tapStart.x, e.clientY - tapStart.y) > 8) {
        tapStart.moved = true
      }
    }
    const dx = e.clientX - dragLast.x
    const dy = e.clientY - dragLast.y
    dragLast.x = e.clientX
    dragLast.y = e.clientY
    if (dx || dy) {
      if (layers.xUp) {
        view.cx += dy / view.scale
        view.cy += dx / view.scale
      } else {
        view.cx -= dx / view.scale
        view.cy += dy / view.scale
      }
      requestRender()
    }
    return
  }

  if (e.pointerType === 'mouse') updateHover(pos.x, pos.y, 14)
}

function handleTap(e) {
  const pos = pointerPos(e)
  const now = performance.now()
  if (
    now - lastTap.t < 320 &&
    Math.hypot(e.clientX - lastTap.x, e.clientY - lastTap.y) < 26
  ) {
    lastTap = { t: 0, x: 0, y: 0 }
    fitView()
    return
  }
  lastTap = { t: now, x: e.clientX, y: e.clientY }
  updateHover(pos.x, pos.y, e.pointerType === 'touch' ? 28 : 14)
}

function onPointerUp(e) {
  const had = activePointers.has(e.pointerId)
  activePointers.delete(e.pointerId)
  try {
    canvasEl.value?.releasePointerCapture?.(e.pointerId)
  } catch {
    /* ignore */
  }
  if (activePointers.size === 0) {
    dragging.value = false
    pinchState = null
    if (
      had &&
      e.type === 'pointerup' &&
      tapStart &&
      tapStart.id === e.pointerId &&
      !tapStart.moved
    ) {
      handleTap(e)
    }
    tapStart = null
  } else if (activePointers.size === 1) {
    pinchState = null
    dragging.value = true
    tapStart = null
    const p = Array.from(activePointers.values())[0]
    const rect = canvasEl.value.getBoundingClientRect()
    dragLast.x = rect.left + p.x
    dragLast.y = rect.top + p.y
  }
}

function onPointerLeave(e) {
  if (e.pointerType === 'mouse') hoverInfo.value = null
}

function updateHover(sx, sy, radius = 14) {
  const f = frame.value
  if (!f || !layers.points) {
    hoverInfo.value = null
    return
  }
  let best = null
  let bestD = radius * radius
  for (const l of f.lasers || []) {
    if (laserVisible[l.index] === false) continue
    const xs = l.x
    const ys = l.y
    for (let i = 0; i < xs.length; i++) {
      const [px, py] = w2s(xs[i], ys[i])
      const dx = px - sx
      const dy = py - sy
      const d = dx * dx + dy * dy
      if (d < bestD) {
        bestD = d
        best = {
          laser: l.index,
          idx: i,
          x: xs[i],
          y: ys[i],
          refl: l.refl[i],
          hi: !!(layers.hi && l._hiSet?.has(i)),
          dist: Math.hypot(xs[i], ys[i]),
          angle: (Math.atan2(ys[i], xs[i]) * 180) / Math.PI,
        }
      }
    }
  }
  hoverPos.value = { x: sx, y: sy }
  hoverInfo.value = best
}

function requestRender() {
  if (rafRender) return
  rafRender = requestAnimationFrame(() => {
    rafRender = 0
    render()
  })
}

const GRID_STEPS = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000]

function niceGridStep(scale) {
  for (const s of GRID_STEPS) {
    if (s * scale >= 42) return s
  }
  return GRID_STEPS[GRID_STEPS.length - 1]
}

function formatGridLabel(v) {
  if (Math.abs(v) >= 10000) return `${(v / 1000).toFixed(0)}m`
  if (Math.abs(v) >= 1000) return `${(v / 1000).toFixed(1)}m`
  return `${Math.round(v)}`
}

function render() {
  const cv = canvasEl.value
  const ctx = cv?.getContext('2d')
  const w = canvasSize.w
  const h = canvasSize.h
  if (!ctx || !w || !h) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  const bg = ctx.createRadialGradient(w * 0.5, h * 0.5, 20, w * 0.5, h * 0.5, Math.max(w, h) * 0.75)
  bg.addColorStop(0, '#111822')
  bg.addColorStop(1, '#080c11')
  ctx.fillStyle = bg
  ctx.fillRect(0, 0, w, h)

  const scale = view.scale
  const xUp = layers.xUp
  const halfW = w * 0.5
  const halfH = h * 0.5
  const sxOf = xUp
    ? (x, y) => halfW - (y - view.cy) * scale
    : (x, y) => halfW + (x - view.cx) * scale
  const syOf = xUp
    ? (x, y) => halfH - (x - view.cx) * scale
    : (x, y) => halfH - (y - view.cy) * scale

  if (layers.grid) {
    const step = niceGridStep(scale)
    const corners = [s2w(0, 0), s2w(w, 0), s2w(0, h), s2w(w, h)]
    const minX = Math.min(...corners.map((c) => c[0]))
    const maxX = Math.max(...corners.map((c) => c[0]))
    const minY = Math.min(...corners.map((c) => c[1]))
    const maxY = Math.max(...corners.map((c) => c[1]))
    ctx.lineWidth = 1
    ctx.font = '10px ui-monospace, SFMono-Regular, Consolas, monospace'
    ctx.textAlign = 'left'
    for (let gx = Math.floor(minX / step) * step; gx <= maxX; gx += step) {
      const a = w2s(gx, minY)
      const b = w2s(gx, maxY)
      ctx.strokeStyle = Math.abs(gx) < 1e-6 ? 'rgba(120,170,220,0.32)' : 'rgba(120,150,180,0.12)'
      ctx.beginPath()
      ctx.moveTo(a[0], a[1])
      ctx.lineTo(b[0], b[1])
      ctx.stroke()
      ctx.fillStyle = 'rgba(170,195,220,0.42)'
      if (xUp) {
        ctx.textBaseline = 'bottom'
        if (a[1] > 14 && a[1] < h - 4) ctx.fillText(formatGridLabel(gx), 4, a[1] - 2)
      } else {
        ctx.textBaseline = 'bottom'
        ctx.fillText(formatGridLabel(gx), a[0] + 3, h - 4)
      }
    }
    for (let gy = Math.floor(minY / step) * step; gy <= maxY; gy += step) {
      const a = w2s(minX, gy)
      const b = w2s(maxX, gy)
      ctx.strokeStyle = Math.abs(gy) < 1e-6 ? 'rgba(120,170,220,0.32)' : 'rgba(120,150,180,0.12)'
      ctx.beginPath()
      ctx.moveTo(a[0], a[1])
      ctx.lineTo(b[0], b[1])
      ctx.stroke()
      ctx.fillStyle = 'rgba(170,195,220,0.42)'
      ctx.textBaseline = 'bottom'
      if (xUp) {
        if (a[0] > -4 && a[0] < w - 4) ctx.fillText(formatGridLabel(gy), a[0] + 3, h - 4)
      } else {
        ctx.textBaseline = 'middle'
        ctx.fillText(formatGridLabel(gy), 4, a[1] - 6)
      }
    }
  }

  const f = frame.value
  if (!f) return

  if (layers.obstacles) {
    ctx.lineWidth = 1
    for (const ob of f.obstacles || []) {
      const pts = ob.local || ob.world
      if (!ob.local && f.pose && (f.pose.x || f.pose.y)) continue
      if (!pts?.length) continue
      const ox = ob.local ? 0 : -f.pose.x
      const oy = ob.local ? 0 : -f.pose.y
      const screen = pts.map((p) => w2s(p[0] + ox, p[1] + oy))
      ctx.beginPath()
      ctx.moveTo(screen[0][0], screen[0][1])
      for (let i = 1; i < screen.length; i++) ctx.lineTo(screen[i][0], screen[i][1])
      ctx.closePath()
      ctx.fillStyle = 'rgba(255,120,100,0.10)'
      ctx.strokeStyle = 'rgba(255,140,120,0.58)'
      ctx.fill()
      ctx.stroke()
    }
  }

  if (layers.body && f.body?.length) {
    const screen = f.body.map((p) => w2s(p[0], p[1]))
    ctx.beginPath()
    ctx.moveTo(screen[0][0], screen[0][1])
    for (let i = 1; i < screen.length; i++) ctx.lineTo(screen[i][0], screen[i][1])
    ctx.closePath()
    ctx.fillStyle = 'rgba(74,222,128,0.10)'
    ctx.strokeStyle = '#4ade80'
    ctx.lineWidth = 1.5
    ctx.fill()
    ctx.stroke()
  }

  if (layers.axis) {
    const ox = w2s(0, 0)
    const ax = w2s(500, 0)
    const ay = w2s(0, 500)
    ctx.lineWidth = 1.5
    ctx.strokeStyle = '#7ee787'
    ctx.beginPath()
    ctx.moveTo(ox[0], ox[1])
    ctx.lineTo(ax[0], ax[1])
    ctx.stroke()
    ctx.strokeStyle = 'rgba(110,155,205,0.55)'
    ctx.beginPath()
    ctx.moveTo(ox[0], ox[1])
    ctx.lineTo(ay[0], ay[1])
    ctx.stroke()
    ctx.fillStyle = '#7ee787'
    ctx.beginPath()
    ctx.arc(ox[0], ox[1], 3, 0, Math.PI * 2)
    ctx.fill()
    ctx.font = '11px ui-monospace, Consolas, monospace'
    ctx.fillStyle = 'rgba(126,231,135,0.9)'
    ctx.fillText('X', ax[0] + 4, ax[1] - 4)
    ctx.fillStyle = 'rgba(150,190,230,0.8)'
    ctx.fillText('Y', ay[0] + 4, ay[1] - 4)
  }

  if (layers.points) {
    for (const l of f.lasers || []) {
      if (laserVisible[l.index] === false) continue
      const xs = l.x
      const ys = l.y
      const color = colorOf(l.index)
      const isInactive =
        liveLasers.value.length > 1 && activeLaser.value !== null && l.index !== activeLaser.value
      ctx.globalAlpha = isInactive ? 0.32 : 1
      if (layers.lines && xs.length > 1) {
        ctx.beginPath()
        for (let i = 0; i < xs.length; i++) {
          const sx = sxOf(xs[i], ys[i])
          const sy = syOf(xs[i], ys[i])
          if (i === 0) ctx.moveTo(sx, sy)
          else ctx.lineTo(sx, sy)
        }
        ctx.strokeStyle = 'rgba(0,206,209,0.35)'
        ctx.lineWidth = 1
        ctx.stroke()
      }
      ctx.fillStyle = color
      const sz = isInactive ? 2.2 : 2.8
      for (let i = 0; i < xs.length; i++) {
        const sx = sxOf(xs[i], ys[i])
        const sy = syOf(xs[i], ys[i])
        if (sx < -4 || sy < -4 || sx > w + 4 || sy > h + 4) continue
        ctx.fillRect(sx - sz / 2, sy - sz / 2, sz, sz)
      }
      if (layers.hi && l._hiSet?.size) {
        ctx.fillStyle = '#ffe14d'
        for (const i of l.hi) {
          const sx = sxOf(xs[i], ys[i])
          const sy = syOf(xs[i], ys[i])
          ctx.beginPath()
          ctx.arc(sx, sy, 2.8, 0, Math.PI * 2)
          ctx.fill()
        }
      }
      ctx.globalAlpha = 1
    }
  }
}

watch(
  () => layers.points,
  (v) => {
    if (!v) hoverInfo.value = null
    requestRender()
  },
)
watch(
  () => [layers.hi, layers.lines, layers.body, layers.obstacles, layers.grid, layers.axis, layers.xUp],
  () => requestRender(),
)
watch(laserVisible, () => {
  hoverInfo.value = null
  requestRender()
})
watch(frozen, (v) => {
  if (!v) requestRender()
})

function onKeydown(e) {
  if (configOpen.value) return
  const tag = (e.target?.tagName || '').toLowerCase()
  if (tag === 'input' || tag === 'textarea' || tag === 'select' || e.target?.isContentEditable) return
  if (e.code === 'KeyF') fitView()
}

function syncMobile(ev) {
  const matches = ev ? ev.matches : mobileMedia ? mobileMedia.matches : window.innerWidth <= 900
  isMobile.value = matches
  if (!matches) mobilePanelOpen.value = false
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  mobileMedia = window.matchMedia('(max-width: 900px)')
  syncMobile()
  if (mobileMedia.addEventListener) {
    mobileMedia.addEventListener('change', syncMobile)
  } else if (mobileMedia.addListener) {
    mobileMedia.addListener(syncMobile)
  }
  if (typeof ResizeObserver !== 'undefined' && stageEl.value) {
    resizeObserver = new ResizeObserver(() => resizeCanvas())
    resizeObserver.observe(stageEl.value)
  }
  window.addEventListener('resize', resizeCanvas)
  nextTick(() => {
    resizeCanvas()
    if (autoConnect && host.value) {
      setTimeout(() => {
        if (connState.value === 'idle' && !ws) connect()
      }, 0)
    }
  })
})

onBeforeUnmount(() => {
  closeSocket()
  if (rafRender) cancelAnimationFrame(rafRender)
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('resize', resizeCanvas)
  if (mobileMedia?.removeEventListener) {
    mobileMedia.removeEventListener('change', syncMobile)
  } else if (mobileMedia?.removeListener) {
    mobileMedia.removeListener(syncMobile)
  }
  resizeObserver?.disconnect()
  resizeObserver = null
})
</script>

<style scoped>
.lo-view {
  --lo-border: #e3e6ec;
  --lo-card: #ffffff;
  --lo-sub: #f6f7f9;
  --lo-text: #1f2937;
  --lo-muted: #6b7280;
  --lo-accent: #18a058;
  --lo-accent-soft: rgba(24, 160, 88, 0.12);
  display: flex;
  flex-direction: column;
  gap: 8px;
  height: calc(100vh - 132px);
  min-height: 540px;
  padding: 4px 6px 10px;
  color: var(--lo-text);
  box-sizing: border-box;
}

[data-theme='dark'] .lo-view {
  --lo-border: rgba(255, 255, 255, 0.14);
  --lo-card: #1c2029;
  --lo-sub: #232833;
  --lo-text: #e5e7eb;
  --lo-muted: rgba(255, 255, 255, 0.64);
  --lo-accent: #4ade80;
  --lo-accent-soft: rgba(74, 222, 128, 0.16);
}

.lo-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  background: var(--lo-card);
  border: 1px solid var(--lo-border);
  border-radius: 10px;
}

.conn-fields {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.field-label {
  font-size: 12px;
  color: var(--lo-muted);
}

.text-input {
  height: 28px;
  padding: 0 8px;
  border-radius: 6px;
  border: 1px solid var(--lo-border);
  background: var(--lo-sub);
  color: var(--lo-text);
  font-size: 12px;
  outline: none;
  box-sizing: border-box;
}

.text-input:focus {
  border-color: var(--lo-accent);
}

.text-input:disabled {
  opacity: 0.6;
}

.host-input {
  width: 172px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.port-input {
  width: 74px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  border: 1px solid var(--lo-border);
  background: var(--lo-sub);
  font-size: 12px;
  white-space: nowrap;
}

.status-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #9ca3af;
}

.status-pill.connecting .status-dot {
  background: #f59e0b;
  animation: lo-pulse 1s ease-in-out infinite;
}

.status-pill.connected .status-dot {
  background: #22c55e;
  box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.18);
}

.status-pill.connected .status-text {
  color: #16a34a;
  font-weight: 600;
}

.status-pill.error .status-dot,
.status-pill.closed .status-dot {
  background: #ef4444;
}

.status-pill.error .status-text,
.status-pill.closed .status-text {
  color: #dc2626;
}

@keyframes lo-pulse {
  50% {
    opacity: 0.35;
  }
}

.toolbar-sep {
  width: 1px;
  height: 20px;
  background: var(--lo-border);
}

.lo-btn {
  height: 28px;
  padding: 0 11px;
  border-radius: 6px;
  border: 1px solid var(--lo-border);
  background: var(--lo-sub);
  color: var(--lo-text);
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.15s, border-color 0.15s, opacity 0.15s;
}

.lo-btn:hover:not(:disabled) {
  border-color: var(--lo-accent);
}

.lo-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.lo-btn.primary {
  background: var(--lo-accent);
  border-color: var(--lo-accent);
  color: #fff;
  font-weight: 600;
}

[data-theme='dark'] .lo-btn.primary {
  color: #0b1a10;
}

.lo-btn.danger {
  background: #ef4444;
  border-color: #ef4444;
  color: #fff;
  font-weight: 600;
}

.lo-btn.active {
  background: rgba(245, 158, 11, 0.16);
  border-color: #f59e0b;
  color: #b45309;
}

[data-theme='dark'] .lo-btn.active {
  color: #fbbf24;
}

.lo-btn.big {
  height: 36px;
  padding: 0 22px;
  font-size: 14px;
}

.lo-btn.tiny {
  height: 22px;
  padding: 0 8px;
  font-size: 11px;
}

.lo-body {
  display: flex;
  gap: 8px;
  flex: 1;
  min-height: 0;
}

.stage {
  position: relative;
  flex: 1;
  min-width: 0;
  border-radius: 10px;
  overflow: hidden;
  background: #0b1016;
  border: 1px solid rgba(255, 255, 255, 0.08);
  user-select: none;
}

.stage canvas {
  display: block;
  width: 100%;
  height: 100%;
  cursor: grab;
  touch-action: none;
}

.stage.dragging canvas {
  cursor: grabbing;
}

.empty {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 24px;
  text-align: center;
  color: #cbd5e1;
  background: radial-gradient(circle at 50% 40%, #16202c, #0b1016 70%);
}

.empty-icon {
  font-size: 42px;
  color: #00ced1;
  opacity: 0.85;
}

.empty-title {
  font-size: 19px;
  font-weight: 700;
  color: #e6edf3;
}

.empty-sub {
  max-width: 520px;
  font-size: 13px;
  line-height: 1.65;
  color: #9fb0c0;
}

.empty-msg {
  max-width: 560px;
  padding: 6px 10px;
  border-radius: 7px;
  background: rgba(239, 68, 68, 0.16);
  border: 1px solid rgba(239, 68, 68, 0.4);
  color: #fca5a5;
  font-size: 12px;
  word-break: break-all;
}

.empty-tips {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 6px;
  margin-top: 6px;
}

.empty-tips span {
  padding: 3px 8px;
  border-radius: 999px;
  font-size: 11px;
  color: #8fb3c9;
  background: rgba(0, 206, 209, 0.1);
  border: 1px solid rgba(0, 206, 209, 0.25);
}

.stage-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  background: rgba(8, 12, 17, 0.72);
  color: #dbe6f0;
  font-size: 13px;
  z-index: 4;
}

.spinner {
  width: 18px;
  height: 18px;
  border: 2px solid rgba(255, 255, 255, 0.2);
  border-top-color: #00ced1;
  border-radius: 50%;
  animation: lo-spin 0.8s linear infinite;
}

@keyframes lo-spin {
  to {
    transform: rotate(360deg);
  }
}

.stage-error {
  position: absolute;
  left: 50%;
  top: 12px;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 10px;
  max-width: 80%;
  padding: 8px 12px;
  border-radius: 8px;
  background: rgba(160, 40, 40, 0.88);
  color: #fff;
  font-size: 12px;
  z-index: 8;
  word-break: break-all;
}

.hud {
  position: absolute;
  left: 10px;
  top: 8px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border-radius: 8px;
  background: rgba(8, 13, 19, 0.72);
  border: 1px solid rgba(255, 255, 255, 0.08);
  color: #cfdbe6;
  font: 11.5px/1.5 ui-monospace, SFMono-Regular, Consolas, monospace;
  pointer-events: none;
  z-index: 2;
}

.hud-line {
  display: flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}

.hud-line b {
  color: #f3f7fb;
}

.hud-line.hud-active {
  color: #e9f9fa;
}

.hud-line.hud-inactive {
  opacity: 0.55;
}

.muted {
  color: var(--lo-muted);
}

.hud .muted {
  color: #8ea2b5;
}

.freeze-tag {
  padding: 0 5px;
  border-radius: 3px;
  background: rgba(245, 158, 11, 0.22);
  color: #fbbf24;
  font-size: 10px;
}

.dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.tip {
  position: absolute;
  z-index: 7;
  min-width: 150px;
  padding: 7px 9px;
  border-radius: 7px;
  background: rgba(8, 13, 19, 0.92);
  border: 1px solid rgba(255, 255, 255, 0.14);
  color: #dbe6f0;
  font: 11px/1.55 ui-monospace, SFMono-Regular, Consolas, monospace;
  pointer-events: none;
  white-space: nowrap;
}

.tip .dot {
  margin-right: 4px;
}

.hi-tag {
  margin-left: 4px;
  padding: 0 4px;
  border-radius: 3px;
  background: rgba(255, 225, 77, 0.2);
  color: #ffe14d;
  font-size: 10px;
}

.zoom-ctl {
  position: absolute;
  right: 10px;
  bottom: 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  z-index: 3;
}

.zoom-ctl button {
  width: 30px;
  height: 30px;
  border-radius: 7px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(16, 24, 34, 0.85);
  color: #dbe6f0;
  font-size: 17px;
  line-height: 1;
  cursor: pointer;
}

.zoom-ctl button:hover {
  border-color: #00ced1;
}

.stage-hint {
  position: absolute;
  right: 10px;
  top: 8px;
  font-size: 11px;
  color: rgba(200, 216, 230, 0.55);
  pointer-events: none;
  z-index: 2;
}

.freeze-banner {
  position: absolute;
  left: 50%;
  bottom: 12px;
  transform: translateX(-50%);
  padding: 5px 12px;
  border-radius: 999px;
  background: rgba(245, 158, 11, 0.2);
  border: 1px solid rgba(245, 158, 11, 0.55);
  color: #fbbf24;
  font-size: 11.5px;
  z-index: 5;
  pointer-events: none;
}

.side {
  width: 292px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
  padding-right: 2px;
}

.card {
  padding: 10px 11px;
  border-radius: 10px;
  background: var(--lo-card);
  border: 1px solid var(--lo-border);
}

.card-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  font-size: 12.5px;
  font-weight: 700;
}

.badge {
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 500;
  color: var(--lo-muted);
  background: var(--lo-sub);
  border: 1px solid var(--lo-border);
}

.badge.on {
  color: var(--lo-accent);
  background: var(--lo-accent-soft);
  border-color: transparent;
}

.kv {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 2px 0;
  font-size: 11.5px;
  line-height: 1.55;
}

.kv span {
  color: var(--lo-muted);
  flex-shrink: 0;
}

.kv b {
  font-weight: 500;
  text-align: right;
  word-break: break-all;
}

.kv b.mono {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 10.5px;
}

.kv b.ok {
  color: #22c55e;
}

.kv b.warn {
  color: #f59e0b;
}

.laser-tip {
  margin-bottom: 6px;
  color: var(--lo-muted);
  font-size: 11px;
  line-height: 1.5;
}

.laser-row {
  margin: 0 -5px;
  padding: 7px 6px;
  border: 1px solid transparent;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}

.laser-row + .laser-row {
  margin-top: 3px;
}

.laser-row:hover {
  background: rgba(255, 255, 255, 0.035);
}

.laser-row.active {
  background: rgba(0, 206, 209, 0.1);
  border-color: rgba(0, 206, 209, 0.42);
}

.laser-row.dim {
  opacity: 0.5;
}

.laser-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  cursor: pointer;
}

.laser-radio {
  margin: 0;
  width: 14px;
  height: 14px;
  accent-color: var(--lo-accent);
  cursor: pointer;
  flex-shrink: 0;
}

.laser-name {
  color: var(--lo-muted);
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.laser-vis {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: auto;
  color: var(--lo-muted);
  font-size: 11px;
  cursor: pointer;
  flex-shrink: 0;
}

.laser-vis input {
  margin: 0;
  cursor: pointer;
}

.active-tag {
  padding: 0 5px;
  border-radius: 999px;
  background: rgba(0, 206, 209, 0.2);
  color: #5ce1e6;
  font-size: 10px;
  font-weight: 500;
  line-height: 1.5;
  flex-shrink: 0;
}

.src-tag {
  margin-left: 4px;
  padding: 0 4px;
  border-radius: 3px;
  background: rgba(0, 206, 209, 0.16);
  color: #5ce1e6;
  font-size: 10px;
}

.laser-sub {
  margin-top: 2px;
  padding-left: 20px;
  font-size: 11px;
  color: var(--lo-muted);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.notice.auto {
  color: #9bdbe0;
  border: 1px solid rgba(0, 206, 209, 0.28);
  background: rgba(0, 206, 209, 0.08);
}

.notice {
  margin-top: 8px;
  padding: 7px 8px;
  border-radius: 7px;
  background: var(--lo-sub);
  color: var(--lo-muted);
  font-size: 11px;
  line-height: 1.55;
}

.hint-text {
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--lo-muted);
}

.hint-text code {
  padding: 0 3px;
  border-radius: 3px;
  background: var(--lo-sub);
  font-size: 10.5px;
}

.layer-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px 8px;
  font-size: 12px;
}

.layer-grid label {
  display: flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
}

.modal-mask {
  position: fixed;
  inset: 0;
  z-index: 50;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 18px;
  background: rgba(0, 0, 0, 0.5);
}

.modal {
  width: min(680px, 94vw);
  max-height: 86vh;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px;
  border-radius: 12px;
  background: var(--lo-card);
  color: var(--lo-text);
  border: 1px solid var(--lo-border);
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.35);
}

.modal-title {
  font-size: 15px;
  font-weight: 700;
}

.modal-desc {
  font-size: 12px;
  line-height: 1.65;
  color: var(--lo-muted);
}

.modal-desc code {
  padding: 0 4px;
  border-radius: 3px;
  background: var(--lo-sub);
  font-size: 11px;
}

.cfg-textarea {
  width: 100%;
  min-height: 220px;
  max-height: 46vh;
  padding: 9px 10px;
  border-radius: 8px;
  border: 1px solid var(--lo-border);
  background: var(--lo-sub);
  color: var(--lo-text);
  font: 11.5px/1.5 ui-monospace, SFMono-Regular, Consolas, monospace;
  resize: vertical;
  box-sizing: border-box;
  outline: none;
}

.cfg-textarea:focus {
  border-color: var(--lo-accent);
}

.cfg-error {
  padding: 6px 9px;
  border-radius: 6px;
  background: rgba(220, 60, 60, 0.12);
  color: #ef4444;
  font-size: 12px;
}

.modal-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.modal-actions .spacer {
  flex: 1;
}

.mobile-only {
  display: none !important;
}

.sheet-head,
.sheet-backdrop {
  display: none;
}

@media (max-width: 900px) {
  .lo-view {
    height: calc(100dvh - 46px - env(safe-area-inset-top));
    min-height: 0;
    margin-top: 10px;
    padding: 0 4px calc(6px + env(safe-area-inset-bottom));
    gap: 6px;
    overflow: hidden;
    -webkit-tap-highlight-color: transparent;
  }
  .lo-toolbar {
    padding: 7px 8px;
    gap: 6px;
    border-radius: 12px;
  }
  .conn-fields {
    width: 100%;
    flex-wrap: nowrap;
    gap: 6px;
  }
  .field-label {
    display: none;
  }
  .text-input {
    height: 36px;
    padding: 0 10px;
    font-size: 13px;
  }
  .host-input {
    flex: 1;
    width: auto;
    min-width: 0;
  }
  .port-input {
    width: 64px;
    flex: none;
  }
  .conn-fields .lo-btn {
    height: 36px;
    min-width: 62px;
    flex: none;
    font-size: 13px;
  }
  .status-pill {
    height: 34px;
    padding: 0 9px;
    font-size: 12px;
  }
  .toolbar-sep {
    display: none;
  }
  .lo-toolbar > .lo-btn {
    height: 34px;
    padding: 0 6px;
    font-size: 11.5px;
    flex: 1 1 auto;
    min-width: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }
  .mobile-only {
    display: inline-flex !important;
  }
  .lo-body {
    position: relative;
    flex-direction: column;
    flex: 1;
    min-height: 0;
    gap: 0;
  }
  .stage {
    flex: 1;
    width: 100%;
    height: auto;
    min-height: 220px;
    border-radius: 12px;
  }
  .stage canvas {
    -webkit-touch-callout: none;
    -webkit-user-select: none;
  }
  .stage-hint {
    display: none;
  }
  .hud {
    left: 8px;
    top: 6px;
    padding: 6px 8px;
    font-size: 10.5px;
    gap: 2px;
    border-radius: 7px;
    max-width: calc(100% - 16px);
  }
  .hud-line.muted {
    display: none;
  }
  .zoom-ctl {
    right: auto;
    left: 8px;
    bottom: 8px;
    flex-direction: row;
  }
  .zoom-ctl button {
    width: 38px;
    height: 38px;
    font-size: 19px;
  }
  .freeze-banner {
    left: auto;
    right: 8px;
    bottom: 10px;
    transform: none;
    max-width: 58%;
    padding: 4px 9px;
    font-size: 10.5px;
  }
  .tip {
    min-width: 0;
    padding: 6px 8px;
    font-size: 10.5px;
  }
  .empty {
    padding: 16px;
    gap: 10px;
  }
  .empty-icon {
    font-size: 34px;
  }
  .empty-title {
    font-size: 16px;
  }
  .empty-sub {
    font-size: 12px;
    line-height: 1.55;
  }
  .empty-tips span {
    padding: 2px 7px;
    font-size: 10px;
  }
  .lo-btn.big {
    height: 40px;
    padding: 0 20px;
    font-size: 14px;
  }
  .stage-overlay {
    padding: 0 16px;
    font-size: 12px;
    text-align: center;
  }
  .stage-error {
    top: 8px;
    max-width: 92%;
    padding: 7px 10px;
    font-size: 11.5px;
  }
  .side {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    width: auto;
    max-height: 72dvh;
    padding: 0 10px calc(12px + env(safe-area-inset-bottom));
    gap: 8px;
    background: var(--lo-card);
    border: 1px solid var(--lo-border);
    border-bottom: 0;
    border-radius: 16px 16px 0 0;
    box-shadow: 0 -12px 36px rgba(0, 0, 0, 0.28);
    transform: translateY(105%);
    transition: transform 0.22s ease, visibility 0.22s;
    visibility: hidden;
    overflow-y: auto;
    overscroll-behavior: contain;
    z-index: 20;
  }
  .side.open {
    transform: translateY(0);
    visibility: visible;
  }
  .sheet-head {
    position: sticky;
    top: 0;
    z-index: 2;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin: 0 -10px 4px;
    padding: 12px 12px 8px;
    background: var(--lo-card);
    border-bottom: 1px solid var(--lo-border);
  }
  .sheet-grip {
    position: absolute;
    left: 50%;
    top: 5px;
    width: 36px;
    height: 4px;
    margin-left: -18px;
    border-radius: 999px;
    background: var(--lo-border);
  }
  .sheet-title {
    font-size: 13px;
    font-weight: 700;
  }
  .sheet-backdrop {
    position: absolute;
    inset: 0;
    z-index: 15;
    display: block;
    background: rgba(0, 0, 0, 0.35);
    border-radius: 12px;
  }
  .side .card {
    padding: 10px;
  }
  .kv {
    font-size: 12px;
  }
  .laser-sub {
    font-size: 11.5px;
  }
  .laser-head {
    min-height: 28px;
  }
  .layer-grid {
    gap: 10px 8px;
    font-size: 13px;
  }
  .layer-grid label {
    min-height: 28px;
  }
  .layer-grid input,
  .laser-vis input {
    width: 16px;
    height: 16px;
  }
  .laser-radio {
    width: 18px;
    height: 18px;
  }
  .modal {
    padding: 14px;
    gap: 9px;
  }
  .modal-actions .lo-btn {
    height: 34px;
  }
  .cfg-textarea {
    min-height: 180px;
  }
}
</style>
