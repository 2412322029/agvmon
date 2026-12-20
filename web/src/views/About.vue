<template>
  <div id="top" class="about-page" :style="{ '--accent': accentColor || '#18a058' }">
    <!-- ═══════════════ 当前设备 ═══════════════ -->
    <section class="client-panel panel" aria-label="当前设备信息">
      <div class="client-head">
        <span class="client-badge" :class="{ 'is-app': !!clientInfo }">
          {{ clientInfo ? '客户端' : '浏览器' }}
        </span>
        <span class="client-title">{{ clientInfo ? '当前设备（安卓客户端）' : '当前浏览器' }}</span>
      </div>
      <div v-if="clientRows.length" class="client-grid">
        <div v-for="row in clientRows" :key="row.label" class="client-cell">
          <span>{{ row.label }}</span>
          <b>{{ row.value }}</b>
        </div>
      </div>
    </section>

    <!-- ═══════════════ Hero ═══════════════ -->
    <header class="hero panel">
      <div class="hero-inner">
        <div class="hero-main">
          <div class="brand">
            <span class="brand-mark">
              <n-icon :component="RobotOutlined" />
            </span>
            <div class="brand-text">
              <h1 class="brand-title">AGV<span>mon</span></h1>
              <p class="brand-kicker">AGV MONITOR · 运维工作台</p>
            </div>
          </div>

          <h2 class="hero-title">打开一个网页工具合集。</h2>
          <p class="hero-desc">
            AGVmon 把 RCS2000 / RCMS 的数据、AGV 地图与机器人状态、任务、日志和远程诊断工具，
            收进同一个客户端工作台。可用范围取决于现场接入的 RCS、WCS 与车型；打开网页即可操作。
          </p>

          <div class="hero-actions">
            <a class="btn-primary" href="#start" @click.prevent="goSection('start')">
              快速开始
              <svg class="btn-arrow" viewBox="0 0 16 16" aria-hidden="true">
                <path d="M8 3v9M4.5 8.5 8 12l3.5-3.5" />
              </svg>
            </a>
            <a class="btn-ghost" href="#modules" @click.prevent="goSection('modules')">
              浏览功能地图
            </a>
            <a class="btn-link" :href="REPO" target="_blank" rel="noopener">
              <n-icon :component="GithubOutlined" />
              GitHub
            </a>
          </div>

          <div class="hero-meta">
            <span class="meta-chip"><i>✓</i> 无需客户端</span>
            <span class="meta-chip"><i>✓</i> 本地部署</span>
            <span class="meta-chip"><i>✓</i> WebSocket 实时</span>
            <span class="meta-chip"><i>✓</i> 明暗主题</span>
          </div>
        </div>

        <aside class="status-card" :class="{ 'is-warn': sysState !== 'online' }" aria-live="polite">
          <div class="status-top">
            <span class="status-live">
              <span class="status-dot" />
              {{ statusLabel }}
            </span>
            <div class="status-actions">
              <span class="status-ver">v{{ backendVersion.version || '—' }}</span>
              <n-button size="tiny" quaternary circle :loading="sysLoading" title="刷新" @click="loadSystem(true)">
                <template #icon><n-icon :component="ReloadOutlined" /></template>
              </n-button>
            </div>
          </div>

          <div class="status-uptime">
            <span class="status-label">已连续运行</span>
            <strong class="status-value">{{ uptimeText }}</strong>
          </div>

          <div class="status-grid">
            <div class="status-cell">
              <span>进程内存</span>
              <b>{{ sysInfo.process_rss_mb != null ? sysInfo.process_rss_mb + ' MB' : '—' }}</b>
            </div>
            <div class="status-cell">
              <span>Python</span>
              <b>{{ sysInfo.python || '—' }}</b>
            </div>
            <div class="status-cell">
              <span>主机</span>
              <b>{{ sysInfo.platform || '—' }}</b>
            </div>
            <div class="status-cell">
              <span>架构</span>
              <b>{{ sysInfo.machine || '—' }}</b>
            </div>
          </div>

          <div v-if="memComponents.length" class="status-procs">
            <div class="status-procs-label">内存构成</div>
            <div v-for="item in memComponents" :key="item.key" class="status-proc">
              <span class="status-proc-name">{{ item.label }}</span>
              <b>{{ formatRss(item.mb) }}</b>
            </div>
          </div>

          <div v-if="memPercent != null" class="status-mem">
            <div class="status-mem-head">
              <span>系统内存</span>
              <span>{{ memPercent }}%</span>
            </div>
            <div class="status-track">
              <i :style="{ width: memPercent + '%', background: memTone }" />
            </div>
          </div>

          <div class="status-build">{{ buildLine }}</div>
        </aside>
      </div>
    </header>

    <!-- ═══════════════ 章节导航 ═══════════════ -->
    <div class="nav-wrap">
      <nav class="section-nav" aria-label="页面章节">
        <a
          v-for="s in sections"
          :key="s.id"
          :href="'#' + s.id"
          :class="{ active: activeSection === s.id }"
          @click.prevent="goSection(s.id)"
        >
          {{ s.label }}
        </a>
      </nav>
    </div>

    <!-- ═══════════════ 快速开始 ═══════════════ -->
    <section id="start" class="section">
      <header class="section-head">
        <p class="section-eyebrow">01 · 快速开始</p>
        <h2>从连上服务，到控制操作</h2>
        <p>第一次使用建议按顺序走一遍；不同现场可用的功能不同，先确认已接入的系统。</p>
      </header>

      <div class="step-grid">
        <router-link
          v-for="(step, i) in quickSteps"
          :key="step.title"
          :to="step.to"
          class="step-card panel"
          :style="{ animationDelay: i * 50 + 'ms' }"
        >
          <div class="step-top">
            <span class="step-no">{{ String(i + 1).padStart(2, '0') }}</span>
            <n-icon class="step-icon" :component="step.icon" />
          </div>
          <h3>{{ step.title }}</h3>
          <p>{{ step.desc }}</p>
          <span class="step-go">{{ step.action }} <span aria-hidden="true">→</span></span>
        </router-link>
      </div>

      <div class="tip-strip">
        <n-icon class="tip-icon" :component="BulbOutlined" />
        <span>
          <b>小技巧</b>：开启 Web Shell 后，任意页面按 <kbd>Ctrl</kbd> + <kbd>`</kbd> 呼出快速终端；
          设置页支持搜索全部配置项，并能预览差异后再保存。
        </span>
      </div>
    </section>

    <!-- ═══════════════ 功能地图 ═══════════════ -->
    <section id="modules" class="section">
      <header class="section-head">
        <p class="section-eyebrow">02 · 功能地图</p>
        <h2>六个方向，按现场需要取用</h2>
        <p>六个方向、{{ moduleCount }} 个页面；不同 RCS / WCS / 车型支持的能力不同，卡片上标注了主要依赖。</p>
      </header>

      <div class="module-grid">
        <article
          v-for="(group, i) in moduleGroups"
          :key="group.key"
          class="module-group panel"
          :style="{ '--cat': group.color, animationDelay: i * 40 + 'ms' }"
        >
          <header class="module-head">
            <span class="module-icon">
              <n-icon :component="group.icon" />
            </span>
            <div class="module-heading">
              <h3>{{ group.name }}</h3>
              <p>{{ group.desc }}</p>
            </div>
            <span class="module-count">{{ group.items.length }}</span>
          </header>

          <div class="module-list">
            <router-link v-for="item in group.items" :key="item.to" :to="item.to" class="module-link">
              <span class="module-name">
                {{ item.name }}
                <span v-if="item.tag" class="mini-tag">{{ item.tag }}</span>
              </span>
              <span class="module-desc">{{ item.desc }}</span>
              <n-icon class="module-arrow" :component="ArrowRightOutlined" />
            </router-link>
          </div>
        </article>
      </div>

      <div class="scope-note">
        <n-icon class="scope-icon" :component="SafetyCertificateOutlined" />
        <div>
          <b>适用范围</b>
          <p>
            可用功能取决于现场接入的系统和车型。地图监控、拓扑地图依赖 RCS 4.x 拓扑接口；
            任务查询与点选移动依赖 RCS Web；WCS 设备状态、电梯报文需要现场接入对应系统。
          </p>
          <p>
            SSH、Web Shell、用户脚本与 Gossip 需在服务端或设置中启用。部分状态字段和协议解析只对特定车型
            （如3.x）有效，其他系统可能不支持；缺少数据时页面会显示空状态或缓存，以现场实际配置为准。
          </p>
        </div>
      </div>
    </section>

    <!-- ═══════════════ 工作原理 ═══════════════ -->
    <section id="flow" class="section">
      <header class="section-head">
        <p class="section-eyebrow">03 · 工作原理</p>
        <h2>数据是怎么到客户端里的</h2>
        <p>AGVmon 不替代 RCMS，而是站在它和现场之间，把分散的数据实时汇到一个页面。</p>
      </header>

      <div class="flow-panel panel">
        <div class="flow">
          <div v-for="node in flowNodes" :key="node.title" class="flow-node">
            <span class="flow-icon">
              <n-icon :component="node.icon" />
            </span>
            <b>{{ node.title }}</b>
            <p>{{ node.desc }}</p>
            <span class="flow-items">{{ node.items }}</span>
          </div>
        </div>

        <div class="flow-notes">
          <div class="flow-note">
            <n-icon class="note-icon" :component="ThunderboltOutlined" />
            <div>
              <b>实时更新</b>
              <p>接入 ZeroMQ / MQTT 等实时通道后，机器人位置与状态通过 WebSocket 推送，地图与规划路径随车刷新。</p>
            </div>
          </div>
          <div class="flow-note">
            <n-icon class="note-icon" :component="DatabaseOutlined" />
            <div>
              <b>离线可查</b>
              <p>地图与原始数据可缓存到本地；RCMS 短暂不可用时，部分页面仍能打开历史缓存。</p>
            </div>
          </div>
          <div class="flow-note">
            <n-icon class="note-icon" :component="SafetyCertificateOutlined" />
            <div>
              <b>操作有边界</b>
              <p>大多数页面只读；移动机器人、控制任务、保存配置或重启服务会改变现场或服务，执行前请确认。</p>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- ═══════════════ 技术栈 ═══════════════ -->
    <section id="stack" class="section">
      <header class="section-head">
        <p class="section-eyebrow">04 · 技术栈</p>
        <h2>一套轻量的本地技术栈</h2>
        <p>单机即可运行，前后端由同一个服务托管，适合部署在车间或现场服务器。</p>
      </header>

      <div class="stack-grid">
        <article v-for="stack in stackGroups" :key="stack.name" class="stack-card panel">
          <header class="stack-head">
            <span class="stack-icon"><n-icon :component="stack.icon" /></span>
            <b>{{ stack.name }}</b>
          </header>
          <div class="chip-row">
            <span v-for="tech in stack.tech" :key="tech" class="tech-chip">{{ tech }}</span>
          </div>
          <p class="stack-desc">{{ stack.desc }}</p>
        </article>
      </div>

      <div class="stack-req">
        <span class="req-label">运行要求</span>
        <span class="tech-chip">Python ≥ 3.12</span>
        <span class="tech-chip">Node.js ≥ 20（构建前端）</span>
        <span class="tech-chip">Redis</span>
        <span class="tech-chip">uv</span>
      </div>
    </section>

    <!-- ═══════════════ 版本记录 ═══════════════ -->
    <section id="history" class="section">
      <header class="section-head history-head">
        <div>
          <p class="section-eyebrow">05 · 版本记录</p>
          <h2>最近的改动</h2>
          <p>从 Git 提交记录自动读取；完整历史可以在 GitHub 查看。</p>
        </div>
        <a class="section-link" :href="REPO + '/commits'" target="_blank" rel="noopener">
          完整历史 <span aria-hidden="true">↗</span>
        </a>
      </header>

      <div class="history-panel panel">
        <p v-if="!historyLoaded" class="history-empty">正在读取提交记录…</p>
        <p v-else-if="!historyItems.length" class="history-empty">
          暂时没有读到提交记录，可以前往 GitHub 查看完整历史。
        </p>

        <template v-else>
          <ol class="timeline">
            <li
              v-for="commit in visibleHistory"
              :key="commit.hash"
              class="timeline-item"
              :style="{ '--tag': commit.color }"
            >
              <span class="timeline-dot" />
              <div class="timeline-head">
                <span class="commit-tag">{{ commit.tag }}</span>
                <a
                  class="commit-hash"
                  :href="REPO + '/commit/' + commit.hash"
                  target="_blank"
                  rel="noopener"
                >{{ commit.short_hash }}</a>
                <time :title="commit.time">{{ shortTime(commit.time) }}</time>
              </div>
              <p class="commit-title">{{ commit.title }}</p>
              <p v-if="commit.body" class="commit-body">{{ commit.body }}</p>
            </li>
          </ol>

          <button
            v-if="historyItems.length > HISTORY_PREVIEW"
            class="history-toggle"
            type="button"
            @click="showAllHistory = !showAllHistory"
          >
            {{ showAllHistory ? '收起' : `展开全部 ${historyItems.length} 条` }}
          </button>
        </template>
      </div>
    </section>

    <!-- ═══════════════ 开发与部署 ═══════════════ -->
    <section id="develop" class="section">
      <header class="section-head">
        <p class="section-eyebrow">06 · 开发与部署</p>
        <h2>自己部署，或者继续改</h2>
        <p>下面是本机开发流程；配置文件在 <code>util/config.toml</code>，也可以直接在「设置」页在线修改。</p>
      </header>

      <div class="dev-panel panel">
        <details class="dev-box" open>
          <summary>
            <span class="dev-chevron">›</span>
            本地运行与构建
            <span class="dev-hint">uv / npm</span>
          </summary>
          <div class="dev-body">
            <pre class="code-block"><code>uv sync
cd web && npm install && npm run build && cd ..

uv run python main.py build raw    # 从 RCMS 拉取原始数据
uv run python main.py build cache  # 从缓存重建数据模型
uv run python main.py build genmap # 生成地图 PNG + SVG
uv run python main.py run web      # → http://localhost:8000</code></pre>
          </div>
        </details>

        <details class="dev-box">
          <summary>
            <span class="dev-chevron">›</span>
            实时数据进程
            <span class="dev-hint">按现场通道选择</span>
          </summary>
          <div class="dev-body">
            <pre class="code-block"><code>uv run python main.py run zeromq   # ZeroMQ 实时地图推送
uv run python main.py run exmq     # EXMQ (MQTT) 实时地图推送
uv run python main.py run rabbitmq # RabbitMQ 消息消费</code></pre>
          </div>
        </details>

        <details class="dev-box">
          <summary>
            <span class="dev-chevron">›</span>
            CLI 工具与打包
            <span class="dev-hint">运维 &amp; 发布</span>
          </summary>
          <div class="dev-body">
            <pre class="code-block"><code>uv run python main.py tools show-robot  # 查看机器人实时状态
uv run python main.py tools agvlog      # 下载并分析 AGV 日志
uv run python main.py tools wcslog      # 解析 WCS 日志
uv run python main.py tools clean       # 清理日志文件
uv run python build_nuitka.py           # 打包独立 exe → dist/</code></pre>
          </div>
        </details>
      </div>
    </section>
  </div>
</template>

<script setup>
import {
  ApiOutlined,
  ArrowRightOutlined,
  BugOutlined,
  BulbOutlined,
  CloudServerOutlined,
  ClusterOutlined,
  CodeOutlined,
  CompassOutlined,
  DashboardOutlined,
  DatabaseOutlined,
  DeploymentUnitOutlined,
  GithubOutlined,
  LinkOutlined,
  MonitorOutlined,
  ReloadOutlined,
  RobotOutlined,
  RocketOutlined,
  SafetyCertificateOutlined,
  TeamOutlined,
  ThunderboltOutlined,
} from '@vicons/antd'
import { NButton, NIcon } from 'naive-ui'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useBackendVersion } from '../composables/backendVersion'
import { useAccentColor } from '../composables/theme'

const REPO = 'https://github.com/2412322029/agvmon'
const HISTORY_PREVIEW = 8

const { accentColor, loadFromServer } = useAccentColor()
loadFromServer()

// ── 服务信息 ──────────────────────────────────────────────────────────
const { versionInfo: backendVersion, loadBackendVersion } = useBackendVersion()
const sysInfo = ref({})
const sysFetchedAt = ref(0)
const sysState = ref('loading') // loading | online | error
const sysLoading = ref(false)
const nowTick = ref(Date.now())

// ── 当前设备 / 客户端信息 ─────────────────────────────────────────────
const clientInfo = ref(null)
const browserInfo = ref(null)

function detectBrowser() {
  const ua = navigator.userAgent || ''
  const pick = (re) => {
    const m = ua.match(re)
    return m ? m[1] : ''
  }
  let name = '浏览器'
  let version = ''
  if (/Edg\//.test(ua)) {
    name = 'Edge'
    version = pick(/Edg\/([\d.]+)/)
  } else if (/OPR\//.test(ua)) {
    name = 'Opera'
    version = pick(/OPR\/([\d.]+)/)
  } else if (/Firefox\//.test(ua)) {
    name = 'Firefox'
    version = pick(/Firefox\/([\d.]+)/)
  } else if (/Chrome\//.test(ua)) {
    name = 'Chrome'
    version = pick(/Chrome\/([\d.]+)/)
  } else if (/Version\/[\d.]+.*Safari/.test(ua)) {
    name = 'Safari'
    version = pick(/Version\/([\d.]+)/)
  }

  let system = navigator.platform || '—'
  if (/Android\s([\d.]+)/.test(ua)) {
    system = 'Android ' + pick(/Android\s([\d.]+)/)
  } else if (/iPhone|iPad|iPod/.test(ua)) {
    system = 'iOS ' + pick(/OS (\d+[_.]\d+)/).replace('_', '.')
  } else if (/Windows NT 10/.test(ua)) {
    system = 'Windows 10/11'
  } else if (/Windows NT/.test(ua)) {
    system = 'Windows'
  } else if (/Mac OS X/.test(ua)) {
    system = 'macOS'
  } else if (/Linux/.test(ua)) {
    system = 'Linux'
  }

  return {
    name: version ? `${name} ${version}` : name,
    system,
    screen: `${screen.width}×${screen.height} · ${devicePixelRatio || 1}x`,
    language: navigator.language || '—',
    ua,
  }
}

function loadClientInfo() {
  try {
    const shell = window.AndroidShell
    if (shell && typeof shell.getDeviceInfo === 'function') {
      const parsed = JSON.parse(shell.getDeviceInfo() || '{}')
      if (parsed && parsed.isApp) {
        clientInfo.value = parsed
        return
      }
    }
  } catch {
    /* 桥接异常时按浏览器处理 */
  }
  browserInfo.value = detectBrowser()
}

const clientRows = computed(() => {
  const app = clientInfo.value
  if (app) {
    return [
      { label: '客户端版本', value: `v${app.versionName || '—'} (${app.versionCode || '—'})` },
      { label: '前端版本', value: app.webVersion || '—' },
      { label: '设备', value: [app.manufacturer, app.model].filter(Boolean).join(' ') || '—' },
      { label: '系统', value: `Android ${app.androidVersion || '—'} · SDK ${app.sdkInt ?? '—'}` },
      { label: 'WebView', value: app.webViewVersion || '—' },
      { label: '屏幕', value: `${app.screenWidth || '—'}×${app.screenHeight || '—'} · ${app.density || 1}x` },
      { label: '架构', value: app.abi || '—' },
      { label: '当前服务器', value: app.server || '—' },
    ]
  }
  const b = browserInfo.value
  if (!b) return []
  return [
    { label: '运行环境', value: '浏览器' },
    { label: '浏览器', value: b.name },
    { label: '系统', value: b.system },
    { label: '屏幕', value: b.screen },
    { label: '语言', value: b.language },
    { label: '地址', value: typeof location !== 'undefined' ? location.origin : '—' },
    // { label: 'User-Agent', value: b.ua },
  ]
})

const statusLabel = computed(() => {
  if (sysState.value === 'online') return '服务运行中'
  if (sysState.value === 'error') return '状态不可用'
  return '正在连接'
})

const uptimeText = computed(() => {
  if (sysState.value !== 'online') return '—'
  const base = sysInfo.value.uptime_seconds
  if (base == null) return '—'
  const s = Math.max(0, Math.round(base + (nowTick.value - sysFetchedAt.value) / 1000))
  const d = Math.floor(s / 86400)
  const hh = Math.floor((s % 86400) / 3600)
  const mm = Math.floor((s % 3600) / 60)
  const ss = s % 60
  if (d) return `${d} 天 ${hh} 小时 ${mm} 分`
  if (hh) return `${hh} 小时 ${mm} 分 ${ss} 秒`
  if (mm) return `${mm} 分 ${ss} 秒`
  return `${ss} 秒`
})

const memPercent = computed(() => sysInfo.value.sys_mem_used_percent ?? null)
const memTone = computed(() => {
  if (memPercent.value >= 85) return '#d03050'
  if (memPercent.value >= 70) return '#f0a020'
  return 'var(--accent)'
})

const buildLine = computed(() => {
  const v = backendVersion.value
  const parts = []
  if (v.build_time) parts.push('构建于 ' + v.build_time)
  if (v.git_hash) parts.push(v.git_hash)
  return parts.length ? parts.join(' · ') : '本地开发构建'
})

let sysPollTimer = null
let tickTimer = null

async function loadSystem(manual = false) {
  if (manual) sysLoading.value = true
  try {
    const res = await fetch('/api/util/system')
    if (!res.ok) throw new Error(String(res.status))
    sysInfo.value = await res.json()
    sysFetchedAt.value = Date.now()
    sysState.value = 'online'
  } catch {
    sysState.value = 'error'
  } finally {
    if (manual) sysLoading.value = false
  }
}

// ── 服务进程 ──────────────────────────────────────────────────────────
const memComponents = computed(() => sysInfo.value.memory_components || [])

function formatRss(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return `${n.toFixed(1).replace(/\.0$/, '')} MB`
}

// ── 章节导航 ──────────────────────────────────────────────────────────
const sections = [
  { id: 'start', label: '快速开始' },
  { id: 'modules', label: '功能地图' },
  { id: 'flow', label: '工作原理' },
  { id: 'stack', label: '技术栈' },
  { id: 'history', label: '版本记录' },
  { id: 'develop', label: '开发部署' },
]
const activeSection = ref('start')
let sectionScrollTicking = false

function prefersReducedMotion() {
  return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
}

function goSection(id) {
  const el = document.getElementById(id)
  if (!el) return
  activeSection.value = id
  el.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start' })
}

function updateActiveSection() {
  const probe = window.scrollY + window.innerHeight * 0.38
  let current = 'start'
  for (const s of sections) {
    const el = document.getElementById(s.id)
    if (!el) continue
    const top = el.getBoundingClientRect().top + window.scrollY
    if (top <= probe) current = s.id
  }
  activeSection.value = current
}

function onSectionScroll() {
  if (sectionScrollTicking) return
  sectionScrollTicking = true
  requestAnimationFrame(() => {
    sectionScrollTicking = false
    updateActiveSection()
  })
}

// ── 快速开始 ──────────────────────────────────────────────────────────
const quickSteps = [
  {
    title: '先连接服务',
    icon: LinkOutlined,
    to: '/setting',
    action: '打开设置',
    desc: '确认 RCMS、Redis 与 Web 端口。首次部署先构建一次缓存和地图，页面才会有数据可看。',
  },
  {
    title: '看懂服务',
    icon: CompassOutlined,
    to: '/topology',
    action: '打开地图监控',
    desc: '首页汇总机器人与任务；在现场支持 RCS 4.x 拓扑时，地图监控会叠加实时位置和路径，用来确认数据是否在更新。',
  },
  {
    title: '定位问题',
    icon: BugOutlined,
    to: '/log-parser',
    action: '打开日志分析',
    desc: '任务卡住先查任务；AGV 报错看异常记录与日志；通信对不上时用已适配的协议逐字段核对。',
  },
  {
    title: '远程处理',
    icon: CloudServerOutlined,
    to: '/ssh',
    action: '打开 SSH 连接',
    desc: '在已开启 SSH / Web Shell 时，改文件、看终端、重启服务都不必跑到现场。',
  },
]

// ── 功能地图 ──────────────────────────────────────────────────────────
const moduleGroups = [
  {
    key: 'monitor',
    name: '实时监控',
    desc: '先看服务是否正常，再决定做什么',
    icon: DashboardOutlined,
    color: '#2080f0',
    items: [
      { name: '实时仪表盘', to: '/', desc: '机器人位置、电量、速度、载货与告警，一屏完成日常巡检；字段随车型与协议不同。', tag: '常用' },
      { name: '地图监控', to: '/topology', desc: '在 RCS 4.x 环境叠加实时位置与规划路径；选车后可点击目标点下发移动。', tag: 'RCS 4.x' },
      { name: '拓扑地图', to: '/map', desc: '查看 RCS 4.x 共享地图的 PNG / SVG 渲染、点和线属性；接口不可用时回退缓存。', tag: 'RCS 4.x' },
    ],
  },
  {
    key: 'task',
    name: '任务与设备',
    desc: '任务走到哪一步、设备是否到位',
    icon: DeploymentUnitOutlined,
    color: '#7c5cf0',
    items: [
      { name: '任务查询', to: '/task-query', desc: '通过 RCS 4.x 查询任务，展示全部原始字段与子任务详情，支持软取消（回区域）与强制取消。', tag: 'RCS Web' },
      { name: 'WCS 设备状态', to: '/wcs-status', desc: '现场接入 WCS 后，按设备类型查看 Buffer / Machine / CMS 状态与仓储位置。', tag: '需 WCS' },
      { name: 'RCS Web 登录', to: '/rcs-web-login', desc: '内嵌 RCS2000 管理后台登录入口；凭据可手动输入或读取配置，是否可用取决于 RCS Web。' },
    ],
  },
  {
    key: 'diagnose',
    name: '故障诊断',
    desc: '从服务状态到报文层，逐层定位问题',
    icon: BugOutlined,
    color: '#f0a020',
    items: [
      { name: '服务管理', to: '/service', desc: '查看 Redis 与服务状态，从缓存或原始数据重建模型、生成地图。' },
      { name: '异常记录', to: '/exception-records', desc: 'SQLite 持久化的异常事件，按时间与状态追溯现场发生过什么。' },
      { name: '日志分析', to: '/log-parser', desc: '下载 AGV 日志并统一解析潜伏/料箱日志（含 PIO 信号）；WCS 日志过滤需现场有对应日志。' },
      { name: 'AGV-EQ 协议解析', to: '/agv-eq-protocol-parser', desc: '对已适配的 AGV / EQ 报文逐字段翻译，协议版本不同时可能需要调整。', tag: '按协议' },
      { name: '电梯报文工具', to: '/lift-protocol', desc: '针对 AB66 电梯报文提供解析、组包与模拟调试。', tag: 'AB66' },
    ],
  },
  {
    key: 'remote',
    name: '远程运维',
    desc: '远程连接设备，进行运维操作',
    icon: CloudServerOutlined,
    color: '#18a058',
    items: [
      { name: 'SSH 连接', to: '/ssh', desc: '机器人开放 SSH 且网络可达时，浏览文件、预览文本，YUV 图像可直接转 PNG。', tag: '需 SSH' },
      { name: 'SSH 管理', to: '/ssh-mgr', desc: '查看已建立的 AGV SSH 连接，统一管理会话与连接参数。' },
      { name: 'Web Shell', to: '/shell', desc: '客户端内的多终端管理，按 IP 白名单限制访问；需在服务端启用。', tag: '需开启' },
      { name: '文件上传', to: '/file-upload', desc: '上传文件到 Redis 并集中管理，支持 TTL 自动过期。' },
    ],
  },
  {
    key: 'extend',
    name: '开发与扩展',
    desc: '给协议、脚本和自定义集成留出的接口',
    icon: CodeOutlined,
    color: '#d03050',
    items: [
      { name: 'TCP 客户端', to: '/tcp-client', desc: '连接任意 host:port 收发文本 / HEX，会话记录保存在后端可回看。' },
      { name: '用户脚本', to: '/user-script', desc: '用 Lua 沙箱处理 HTTP 请求体，支持编辑、启用与运行统计；需在服务端启用。', tag: '需启用' },
      { name: 'Lua 帮助', to: '/lua-help', desc: '随前端打包的 Lua API 手册与示例，离线也能查。' },
      { name: 'DM 编解码', to: '/dmdtx-decode', desc: 'DataMatrix 条码生成 SVG，或上传图片识别条码内容。' },
    ],
  },
  {
    key: 'system',
    name: '协作与系统',
    desc: '节点发现和全局配置',
    icon: TeamOutlined,
    color: '#64748b',
    items: [
      { name: '聊天室', to: '/chat', desc: 'WebSocket 多人实时沟通，支持 Markdown 与代码语法高亮。' },
      { name: '局域网', to: '/gossip', desc: 'Gossip 节点发现与服务状态互查，看清同网段还有谁在线；需在服务端启用。', tag: '需启用' },
      { name: '设置', to: '/setting', desc: '在线编辑 RCMS / Redis / Web / SSH 等配置；仅本机可写，远程只读。', tag: '仅本机' },
    ],
  },
]

const moduleCount = computed(() => moduleGroups.reduce((n, g) => n + g.items.length, 0))

// ── 工作原理 ──────────────────────────────────────────────────────────
const flowNodes = [
  { title: '设备', icon: ClusterOutlined, desc: '机器人、电梯、WCS 与仓储设备', items: 'RCS2000 · RCMS · AGV · WCS' },
  { title: '数据通道', icon: ApiOutlined, desc: '订阅推送，或按需从 RCMS 拉取', items: 'ZeroMQ · MQTT · RabbitMQ · HTTP' },
  { title: 'AGVmon 服务', icon: CloudServerOutlined, desc: '聚合、缓存并实时转发', items: 'FastAPI · WebSocket · Redis · SQLite' },
  { title: '客户端', icon: MonitorOutlined, desc: '巡检、查询、诊断与操作', items: 'Vue 3 · 无需安装' },
]

// ── 技术栈 ────────────────────────────────────────────────────────────
const stackGroups = [
  {
    name: '前端',
    icon: CodeOutlined,
    tech: ['Vue 3', 'Vite', 'Naive UI', 'Vue Router'],
    desc: '单页应用，构建产物由 FastAPI 直接托管。',
  },
  {
    name: '后端',
    icon: CloudServerOutlined,
    tech: ['Python 3.12+', 'FastAPI', 'uvicorn', 'asyncssh'],
    desc: '异步 API 与 SSH 远程能力，优先使用标准库。',
  },
  {
    name: '实时与数据',
    icon: DatabaseOutlined,
    tech: ['WebSocket', 'ZeroMQ', 'MQTT', 'RabbitMQ', 'Redis', 'SQLite'],
    desc: '实时推送、消息消费与本地持久化。',
  },
  {
    name: '解析与发布',
    icon: RocketOutlined,
    tech: ['lxml', 'orjson', 'Pillow', 'pylibdmtx', 'Nuitka'],
    desc: 'XML / JSON 解析、图像处理与独立 exe 打包。',
  },
]

// ── 版本记录 ──────────────────────────────────────────────────────────
const COMMIT_TAGS = {
  feat: { label: '新功能', color: '#18a058' },
  fix: { label: '修复', color: '#d03050' },
  refactor: { label: '重构', color: '#2080f0' },
  docs: { label: '文档', color: '#7c5cf0' },
  perf: { label: '性能', color: '#f0a020' },
  style: { label: '样式', color: '#d46b08' },
  chore: { label: '杂项', color: '#8c8c8c' },
  build: { label: '构建', color: '#8c8c8c' },
  update: { label: '更新', color: '#8c8c8c' },
}

const gitHistory = ref([])
const historyLoaded = ref(false)
const showAllHistory = ref(false)

function parseCommit(message) {
  const lines = String(message || '').split('\n')
  const first = lines[0] || ''
  const match = /^([a-zA-Z]+)\s*[:：]\s*(.*)$/.exec(first)
  const rawTag = match ? match[1].toLowerCase() : 'update'
  const known = COMMIT_TAGS[rawTag] || COMMIT_TAGS.update
  return {
    tag: known.label,
    color: known.color,
    title: match ? (match[2] || first) : first,
    body: lines.slice(1).join(' ').trim(),
  }
}

const historyItems = computed(() => gitHistory.value.map((c) => ({ ...c, ...parseCommit(c.message) })))
const visibleHistory = computed(() =>
  showAllHistory.value ? historyItems.value : historyItems.value.slice(0, HISTORY_PREVIEW)
)

function shortTime(time) {
  return String(time || '').slice(5, 16)
}

// ── 生命周期 ──────────────────────────────────────────────────────────
onMounted(async () => {
  loadClientInfo()
  loadBackendVersion().catch(() => {})
  try {
    const historyRes = await fetch('/api/util/changelog')
    if (historyRes.ok) {
      const data = await historyRes.json()
      gitHistory.value = Array.isArray(data) ? data : []
    }
  } catch {
    /* 离线时静默降级 */
  } finally {
    historyLoaded.value = true
  }

  loadSystem()
  sysPollTimer = setInterval(loadSystem, 30000)
  tickTimer = setInterval(() => { nowTick.value = Date.now() }, 1000)

  window.addEventListener('scroll', onSectionScroll, { passive: true })
  updateActiveSection()
})

onUnmounted(() => {
  clearInterval(sysPollTimer)
  clearInterval(tickTimer)
  window.removeEventListener('scroll', onSectionScroll)
})
</script>

<style scoped>
.about-page {
  --accent: #18a058;
  /* Naive 的主题变量只注入到组件内部，自定义面板需要自带一套 */
  --n-color: #fff;
  --n-color-embedded: #f5f6f8;
  --n-border-color: #ebebf0;
  --n-text-color-1: rgb(31, 34, 37);
  --n-text-color-2: rgb(51, 54, 57);
  --n-text-color-3: rgb(118, 124, 130);
  max-width: 960px;
  margin: 22px auto 0;
  padding: 0 16px;
  color: var(--n-text-color-2);
}

[data-theme='dark'] .about-page {
  --n-color: #18181c;
  --n-color-embedded: rgba(255, 255, 255, 0.07);
  --n-border-color: rgba(255, 255, 255, 0.12);
  --n-text-color-1: rgba(255, 255, 255, 0.9);
  --n-text-color-2: rgba(255, 255, 255, 0.82);
  --n-text-color-3: rgba(255, 255, 255, 0.52);
}

.about-page a:focus-visible,
.about-page button:focus-visible,
.about-page summary:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
  border-radius: 6px;
}

/* ── 面板基底 ── */
.panel {
  background: var(--n-color);
  border: 1px solid var(--n-border-color);
  border-radius: 16px;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 18px 40px -34px rgba(16, 24, 40, 0.55);
}

/* ═══════════════ 当前设备 ═══════════════ */
.client-panel {
  margin-bottom: 18px;
  padding: 16px 20px;
  animation: rise-in 0.32s cubic-bezier(0.22, 0.61, 0.36, 1) both;
}

.client-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.client-badge {
  font-size: 12px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 999px;
  background: rgba(32, 128, 240, 0.12);
  color: #2080f0;
}

.client-badge.is-app {
  background: color-mix(in srgb, var(--accent) 16%, transparent);
  color: var(--accent);
}

.client-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--n-text-color-1);
}

.client-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 2px 20px;
}

.client-cell {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  min-width: 0;
  padding: 7px 0;
  font-size: 12.5px;
  border-bottom: 1px dashed var(--n-border-color);
}

.client-cell span {
  flex: none;
  color: var(--n-text-color-3);
  white-space: nowrap;
}

.client-cell b {
  min-width: 0;
  font-weight: 500;
  text-align: right;
  word-break: break-all;
}

/* ═══════════════ Hero ═══════════════ */
.hero {
  position: relative;
  overflow: hidden;
  border-radius: 20px;
  padding: 34px 34px 30px;
  background:
    radial-gradient(120% 150% at 100% 0%, color-mix(in srgb, var(--accent) 13%, transparent), transparent 58%),
    radial-gradient(90% 130% at 0% 100%, rgba(32, 128, 240, 0.07), transparent 55%),
    var(--n-color);
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 28px 64px -44px rgba(16, 24, 40, 0.6);
  animation: rise-in 0.4s cubic-bezier(0.22, 0.61, 0.36, 1) both;
}

.hero::before {
  content: '';
  position: absolute;
  inset: 0;
  background-image: radial-gradient(
    circle at 1px 1px,
    color-mix(in srgb, var(--n-text-color-3) 24%, transparent) 1px,
    transparent 0
  );
  background-size: 20px 20px;
  -webkit-mask-image: linear-gradient(110deg, #000, transparent 62%);
  mask-image: linear-gradient(110deg, #000, transparent 62%);
  opacity: 0.32;
  pointer-events: none;
}

.hero > * {
  position: relative;
  z-index: 1;
}

.hero-inner {
  display: grid;
  grid-template-columns: minmax(0, 1.32fr) minmax(280px, 0.82fr);
  gap: 32px;
  align-items: center;
}

.brand {
  display: flex;
  align-items: center;
  gap: 14px;
}

.brand-mark {
  display: grid;
  place-items: center;
  width: 54px;
  height: 54px;
  flex-shrink: 0;
  border-radius: 16px;
  font-size: 28px;
  color: #fff;
  background: linear-gradient(145deg, color-mix(in srgb, var(--accent) 80%, #fff), var(--accent));
  box-shadow:
    0 12px 26px -14px color-mix(in srgb, var(--accent) 80%, transparent),
    inset 0 1px 0 rgba(255, 255, 255, 0.35);
}

.brand-title {
  margin: 0;
  font-size: 36px;
  line-height: 1.05;
  font-weight: 750;
  letter-spacing: -0.035em;
  color: var(--n-text-color-1);
}

.brand-title span {
  color: var(--accent);
}

.brand-kicker {
  margin: 5px 0 0;
  font-size: 10px;
  font-weight: 650;
  letter-spacing: 0.14em;
  color: var(--n-text-color-3);
}

.hero-title {
  margin: 24px 0 8px;
  font-size: 21px;
  line-height: 1.35;
  font-weight: 650;
  letter-spacing: -0.015em;
  color: var(--n-text-color-1);
}

.hero-desc {
  margin: 0;
  max-width: 560px;
  font-size: 13px;
  line-height: 1.85;
  color: var(--n-text-color-3);
}

.hero-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 9px;
  margin-top: 20px;
}

.btn-primary {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 10px 18px;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 600;
  color: #fff;
  text-decoration: none;
  background: var(--accent);
  box-shadow: 0 10px 22px -14px color-mix(in srgb, var(--accent) 90%, transparent);
  transition: transform 0.18s ease, box-shadow 0.18s ease;
}

.btn-primary:hover {
  color: #fff;
  transform: translateY(-1px);
  box-shadow: 0 14px 26px -14px color-mix(in srgb, var(--accent) 90%, transparent);
}

.btn-arrow {
  width: 14px;
  height: 14px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.6;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.btn-ghost {
  display: inline-flex;
  align-items: center;
  padding: 10px 16px;
  border: 1px solid var(--n-border-color);
  border-radius: 10px;
  font-size: 13px;
  font-weight: 550;
  color: var(--n-text-color-2);
  text-decoration: none;
  background: color-mix(in srgb, var(--n-color) 70%, transparent);
  transition: border-color 0.18s ease, color 0.18s ease, background 0.18s ease;
}

.btn-ghost:hover {
  color: var(--accent);
  border-color: color-mix(in srgb, var(--accent) 35%, var(--n-border-color));
  background: color-mix(in srgb, var(--accent) 5%, var(--n-color));
}

.btn-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 8px;
  font-size: 12.5px;
  color: var(--n-text-color-3);
  text-decoration: none;
  transition: color 0.18s ease;
}

.btn-link:hover {
  color: var(--n-text-color-1);
}

.hero-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  margin-top: 18px;
}

.meta-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  color: var(--n-text-color-3);
}

.meta-chip i {
  font-style: normal;
  font-size: 10px;
  color: var(--accent);
}

/* ── 服务状态卡 ── */
.status-card {
  padding: 18px;
  border: 1px solid var(--n-border-color);
  border-radius: 16px;
  background: color-mix(in srgb, var(--n-color) 86%, transparent);
  backdrop-filter: blur(14px) saturate(1.2);
  box-shadow: 0 22px 44px -36px rgba(16, 24, 40, 0.7);
}

.status-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.status-live {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  font-weight: 600;
  color: #18a058;
}

.status-card.is-warn .status-live {
  color: #f0a020;
}

.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 0 3px color-mix(in srgb, currentColor 16%, transparent);
  animation: status-pulse 2.4s ease-in-out infinite;
}

.status-ver {
  padding: 2px 8px;
  border-radius: 999px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10.5px;
  color: var(--n-text-color-3);
  background: var(--n-color-embedded);
  white-space: nowrap;
}

.status-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.status-uptime {
  margin: 15px 0 14px;
  padding-bottom: 14px;
  border-bottom: 1px dashed var(--n-border-color);
}

.status-label {
  display: block;
  font-size: 10.5px;
  letter-spacing: 0.06em;
  color: var(--n-text-color-3);
}

.status-value {
  display: block;
  margin-top: 4px;
  font-size: 21px;
  line-height: 1.2;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--n-text-color-1);
  font-variant-numeric: tabular-nums;
}

.status-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 14px;
}

.status-cell span {
  display: block;
  margin-bottom: 2px;
  font-size: 10.5px;
  color: var(--n-text-color-3);
}

.status-cell b {
  display: block;
  font-size: 12px;
  font-weight: 600;
  color: var(--n-text-color-2);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}

.status-mem {
  margin-top: 14px;
}

.status-mem-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 6px;
  font-size: 10.5px;
  color: var(--n-text-color-3);
}

.status-track {
  height: 5px;
  border-radius: 999px;
  background: var(--n-color-embedded);
  overflow: hidden;
}

.status-track i {
  display: block;
  height: 100%;
  border-radius: inherit;
  transition: width 0.45s ease, background 0.3s ease;
}

.status-procs {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--n-border-color);
}

.status-procs-label {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--n-text-color-3);
}

.status-proc {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  font-size: 11.5px;
}

.status-proc-name {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  color: var(--n-text-color-2);
}

.status-proc-name em {
  font-style: normal;
  font-size: 10px;
  color: var(--n-text-color-3);
}

.status-proc b {
  font-weight: 600;
  color: var(--n-text-color-1);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.status-build {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--n-border-color);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10px;
  line-height: 1.6;
  color: var(--n-text-color-3);
  overflow-wrap: anywhere;
}

/* ═══════════════ 章节导航 ═══════════════ */
.nav-wrap {
  position: sticky;
  top: 66px;
  z-index: 30;
  margin: 18px 0 2px;
  display: flex;
  justify-content: center;
}

.section-nav {
  display: flex;
  gap: 2px;
  max-width: 100%;
  padding: 4px;
  border: 1px solid var(--n-border-color);
  border-radius: 999px;
  background: color-mix(in srgb, var(--n-color) 84%, transparent);
  backdrop-filter: blur(16px) saturate(1.3);
  box-shadow: 0 10px 28px -22px rgba(16, 24, 40, 0.7);
  overflow-x: auto;
  scrollbar-width: none;
}

.section-nav::-webkit-scrollbar {
  display: none;
}

.section-nav a {
  flex-shrink: 0;
  padding: 6px 13px;
  border-radius: 999px;
  font-size: 12px;
  color: var(--n-text-color-3);
  text-decoration: none;
  white-space: nowrap;
  transition: color 0.16s ease, background 0.16s ease;
}

.section-nav a:hover {
  color: var(--n-text-color-1);
  background: var(--n-color-embedded);
}

.section-nav a.active {
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 11%, transparent);
  font-weight: 600;
}

/* ═══════════════ 通用章节 ═══════════════ */
.section {
  margin-top: 42px;
  scroll-margin-top: 136px;
}

.section-head {
  margin: 0 4px 16px;
}

/* 背景有动态丝带时，给标题一层与底色同色的柔光，保证任何时刻都可读 */
.section-eyebrow,
.section-head h2,
.section-head > p:last-child,
.section-head > div > p:last-child {
  text-shadow: 0 1px 2px var(--n-color), 0 0 12px var(--n-color), 0 0 24px var(--n-color);
}

.section-head h2 {
  margin: 3px 0 0;
  font-size: 20px;
  line-height: 1.35;
  font-weight: 700;
  letter-spacing: -0.015em;
  color: var(--n-text-color-1);
}

.section-head > p:last-child,
.section-head > div > p:last-child {
  margin: 6px 0 0;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--n-text-color-3);
}

.section-eyebrow {
  margin: 0;
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--accent);
}

.section-head code {
  padding: 1px 5px;
  border-radius: 5px;
  font-size: 11.5px;
  background: var(--n-color-embedded);
}

/* ═══════════════ 快速开始 ═══════════════ */
.step-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.step-card {
  position: relative;
  display: block;
  padding: 17px 18px 15px;
  overflow: hidden;
  text-decoration: none;
  color: inherit;
  transition: transform 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease;
  animation: rise-in 0.4s cubic-bezier(0.22, 0.61, 0.36, 1) both;
}

.step-card::after {
  content: '';
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  height: 2px;
  background: linear-gradient(90deg, var(--accent), transparent 75%);
  opacity: 0;
  transition: opacity 0.18s ease;
}

.step-card:hover {
  transform: translateY(-2px);
  border-color: color-mix(in srgb, var(--accent) 28%, var(--n-border-color));
  box-shadow: 0 20px 38px -32px rgba(16, 24, 40, 0.7);
}

.step-card:hover::after {
  opacity: 1;
}

.step-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 11px;
}

.step-no {
  padding: 2px 8px;
  border-radius: 999px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 0.06em;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 10%, transparent);
}

.step-icon {
  font-size: 18px;
  color: var(--n-text-color-3);
  transition: color 0.18s ease;
}

.step-card:hover .step-icon {
  color: var(--accent);
}

.step-card h3 {
  margin: 0 0 5px;
  font-size: 14.5px;
  font-weight: 650;
  color: var(--n-text-color-1);
}

.step-card p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.72;
  color: var(--n-text-color-3);
}

.step-go {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin-top: 11px;
  font-size: 12px;
  font-weight: 600;
  color: var(--accent);
}

.tip-strip {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  margin-top: 12px;
  padding: 11px 14px;
  border: 1px dashed color-mix(in srgb, var(--accent) 30%, var(--n-border-color));
  border-radius: 11px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--n-text-color-3);
  background: color-mix(in srgb, var(--accent) 4%, transparent);
}

.tip-icon {
  flex-shrink: 0;
  margin-top: 1px;
  font-size: 14px;
  color: var(--accent);
}

.tip-strip b {
  color: var(--n-text-color-2);
}

.tip-strip kbd {
  display: inline-block;
  padding: 0 5px;
  border: 1px solid var(--n-border-color);
  border-bottom-width: 2px;
  border-radius: 4px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10px;
  line-height: 1.5;
  color: var(--n-text-color-2);
  background: var(--n-color);
}

/* ═══════════════ 系统进程 ═══════════════ */
/* ═══════════════ 功能地图 ═══════════════ */
.module-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  align-items: start;
}

.module-group {
  --cat: var(--accent);
  overflow: hidden;
  animation: rise-in 0.4s cubic-bezier(0.22, 0.61, 0.36, 1) both;
}

.module-head {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 13px 15px;
  border-bottom: 1px solid var(--n-border-color);
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--cat) 5%, var(--n-color)),
    var(--n-color)
  );
}

.module-icon {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  flex-shrink: 0;
  border-radius: 10px;
  font-size: 18px;
  color: var(--cat);
  background: color-mix(in srgb, var(--cat) 12%, transparent);
}

.module-heading {
  flex: 1;
  min-width: 0;
}

.module-heading h3 {
  margin: 0;
  font-size: 13.5px;
  font-weight: 650;
  color: var(--n-text-color-1);
}

.module-heading p {
  margin: 2px 0 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--n-text-color-3);
}

.module-count {
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 10.5px;
  font-variant-numeric: tabular-nums;
  color: var(--n-text-color-3);
  background: var(--n-color-embedded);
  white-space: nowrap;
}

.module-list {
  padding: 5px 7px 7px;
}

.module-link {
  position: relative;
  display: block;
  padding: 9px 30px 10px 10px;
  border-radius: 9px;
  text-decoration: none;
  color: inherit;
  transition: background 0.16s ease;
}

.module-name {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--n-text-color-1);
  transition: color 0.16s ease;
}

.mini-tag {
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 9.5px;
  font-weight: 600;
  color: var(--cat);
  background: color-mix(in srgb, var(--cat) 12%, transparent);
}

.module-desc {
  display: block;
  margin-top: 2px;
  font-size: 11.5px;
  line-height: 1.62;
  color: var(--n-text-color-3);
}

.module-arrow {
  position: absolute;
  top: 50%;
  right: 10px;
  transform: translate(-3px, -50%);
  font-size: 13px;
  color: var(--cat);
  opacity: 0;
  transition: opacity 0.16s ease, transform 0.16s ease;
}

.module-link:hover {
  background: color-mix(in srgb, var(--cat) 6%, transparent);
}

.module-link:hover .module-name {
  color: var(--cat);
}

.module-link:hover .module-arrow {
  opacity: 1;
  transform: translate(0, -50%);
}

.scope-note {
  display: flex;
  gap: 10px;
  margin-top: 14px;
  padding: 13px 16px;
  border: 1px solid color-mix(in srgb, #f0a020 24%, var(--n-border-color));
  border-radius: 12px;
  background: color-mix(in srgb, var(--n-color) 84%, #f0a020 4%);
  backdrop-filter: blur(12px);
}

.scope-icon {
  flex-shrink: 0;
  margin-top: 1px;
  font-size: 15px;
  color: #f0a020;
}

.scope-note b {
  display: block;
  font-size: 12px;
  font-weight: 650;
  color: var(--n-text-color-2);
}

.scope-note p {
  margin: 3px 0 0;
  font-size: 11.5px;
  line-height: 1.72;
  color: var(--n-text-color-3);
}

.scope-note p + p {
  margin-top: 4px;
}

/* ═══════════════ 工作原理 ═══════════════ */
.flow-panel {
  padding: 22px 20px;
}

.flow {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.flow-node {
  position: relative;
  padding: 14px 12px;
  border: 1px solid var(--n-border-color);
  border-radius: 12px;
  text-align: center;
  background: color-mix(in srgb, var(--n-color) 92%, var(--n-color-embedded));
}

.flow-node:not(:last-child)::after {
  content: '→';
  position: absolute;
  top: 50%;
  right: -15px;
  z-index: 1;
  transform: translate(50%, -50%);
  font-size: 13px;
  color: var(--n-text-color-3);
}

.flow-icon {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  margin: 0 auto 8px;
  border-radius: 9px;
  font-size: 17px;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 11%, transparent);
}

.flow-node b {
  display: block;
  font-size: 12.5px;
  font-weight: 650;
  color: var(--n-text-color-1);
}

.flow-node p {
  margin: 3px 0 7px;
  font-size: 11px;
  line-height: 1.55;
  color: var(--n-text-color-3);
}

.flow-items {
  display: block;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 9.5px;
  line-height: 1.55;
  color: var(--n-text-color-3);
  overflow-wrap: anywhere;
}

.flow-notes {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px dashed var(--n-border-color);
}

.flow-note {
  display: flex;
  gap: 9px;
}

.note-icon {
  flex-shrink: 0;
  margin-top: 1px;
  font-size: 15px;
  color: var(--accent);
}

.flow-note b {
  display: block;
  font-size: 11.5px;
  font-weight: 650;
  color: var(--n-text-color-2);
}

.flow-note p {
  margin: 3px 0 0;
  font-size: 11px;
  line-height: 1.65;
  color: var(--n-text-color-3);
}

/* ═══════════════ 技术栈 ═══════════════ */
.stack-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.stack-card {
  padding: 16px 17px;
}

.stack-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 11px;
}

.stack-icon {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 8px;
  font-size: 15px;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 11%, transparent);
}

.stack-head b {
  font-size: 12.5px;
  font-weight: 650;
  color: var(--n-text-color-1);
}

.chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.tech-chip {
  display: inline-block;
  padding: 3px 8px;
  border-radius: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10.5px;
  color: var(--n-text-color-2);
  background: var(--n-color-embedded);
}

.stack-desc {
  margin: 10px 0 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--n-text-color-3);
}

.stack-req {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 12px;
  padding: 0 4px;
}

.req-label {
  margin-right: 3px;
  font-size: 11px;
  color: var(--n-text-color-3);
}

/* ═══════════════ 版本记录 ═══════════════ */
.history-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.section-link {
  flex-shrink: 0;
  margin-bottom: 2px;
  font-size: 12px;
  font-weight: 550;
  color: var(--accent);
  text-decoration: none;
  white-space: nowrap;
}

.section-link:hover {
  text-decoration: underline;
}

.history-panel {
  padding: 18px 20px 14px;
}

.history-empty {
  margin: 8px 0;
  font-size: 12px;
  color: var(--n-text-color-3);
}

.timeline {
  position: relative;
  margin: 0;
  padding: 2px 0 0;
  list-style: none;
}

.timeline::before {
  content: '';
  position: absolute;
  top: 10px;
  bottom: 14px;
  left: 15px;
  width: 1px;
  background: var(--n-border-color);
}

.timeline-item {
  --tag: #8c8c8c;
  position: relative;
  padding: 0 0 20px 44px;
}

.timeline-item:last-child {
  padding-bottom: 2px;
}

.timeline-dot {
  position: absolute;
  top: 2px;
  left: 10px;
  width: 11px;
  height: 11px;
  border: 2.5px solid var(--tag);
  border-radius: 50%;
  background: var(--n-color);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--tag) 11%, transparent);
}

.timeline-item:first-child .timeline-dot {
  background: var(--tag);
}

.timeline-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.commit-tag {
  padding: 1px 7px;
  border-radius: 5px;
  font-size: 10px;
  font-weight: 600;
  color: var(--tag);
  background: color-mix(in srgb, var(--tag) 12%, transparent);
}

.commit-hash {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10.5px;
  color: var(--n-text-color-3);
  text-decoration: none;
}

.commit-hash:hover {
  color: var(--accent);
  text-decoration: underline;
}

.timeline-head time {
  margin-left: auto;
  font-size: 10.5px;
  color: var(--n-text-color-3);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.commit-title {
  margin: 5px 0 0;
  font-size: 12.5px;
  line-height: 1.6;
  font-weight: 550;
  color: var(--n-text-color-2);
  overflow-wrap: anywhere;
}

.commit-body {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  margin: 2px 0 0;
  overflow: hidden;
  font-size: 11px;
  line-height: 1.6;
  color: var(--n-text-color-3);
}

.history-toggle {
  display: block;
  width: 100%;
  margin-top: 4px;
  padding: 9px;
  border: 1px solid var(--n-border-color);
  border-radius: 9px;
  font-size: 11.5px;
  color: var(--n-text-color-3);
  background: transparent;
  cursor: pointer;
  transition: color 0.16s ease, border-color 0.16s ease, background 0.16s ease;
}

.history-toggle:hover {
  color: var(--accent);
  border-color: color-mix(in srgb, var(--accent) 30%, var(--n-border-color));
  background: color-mix(in srgb, var(--accent) 4%, transparent);
}

/* ═══════════════ 开发与部署 ═══════════════ */
.dev-panel {
  padding: 4px 20px;
}

.dev-box + .dev-box {
  border-top: 1px solid var(--n-border-color);
}

.dev-box summary {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 13px 0;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--n-text-color-2);
  cursor: pointer;
  list-style: none;
}

.dev-box summary::-webkit-details-marker {
  display: none;
}

.dev-chevron {
  font-size: 15px;
  line-height: 1;
  color: var(--n-text-color-3);
  transition: transform 0.18s ease;
}

.dev-box[open] .dev-chevron {
  transform: rotate(90deg);
  color: var(--accent);
}

.dev-hint {
  margin-left: auto;
  font-size: 10.5px;
  font-weight: 400;
  color: var(--n-text-color-3);
}

.dev-body {
  padding: 0 0 14px;
}

.code-block {
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--n-border-color);
  border-radius: 10px;
  background: var(--n-color-embedded);
  overflow-x: auto;
  font-family: 'Cascadia Code', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
  line-height: 1.75;
  color: var(--n-text-color-2);
}

/* ═══════════════ 动效 ═══════════════ */
@keyframes rise-in {
  from {
    opacity: 0;
    transform: translateY(7px);
  }

  to {
    opacity: 1;
    transform: none;
  }
}

@keyframes status-pulse {
  0%,
  100% {
    opacity: 1;
    transform: scale(1);
  }

  50% {
    opacity: 0.5;
    transform: scale(0.82);
  }
}

/* ═══════════════ 响应式 ═══════════════ */
@media (max-width: 992px) {
  .nav-wrap {
    top: 44px;
  }
}

@media (max-width: 860px) {
  .hero-inner {
    grid-template-columns: 1fr;
    gap: 24px;
  }

  .status-card {
    max-width: 520px;
  }

  .module-grid {
    grid-template-columns: 1fr;
  }

  .flow {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .flow-node:not(:last-child)::after {
    display: none;
  }

  .flow-notes {
    grid-template-columns: 1fr;
    gap: 12px;
  }
}

@media (max-width: 640px) {
  .about-page {
    margin-top: 16px;
    padding: 0 12px;
  }

  .hero {
    padding: 24px 20px 22px;
    border-radius: 16px;
  }

  .brand-mark {
    width: 46px;
    height: 46px;
    border-radius: 13px;
    font-size: 24px;
  }

  .brand-title {
    font-size: 30px;
  }

  .hero-title {
    margin-top: 18px;
    font-size: 18px;
  }

  .hero-desc {
    font-size: 12.5px;
    line-height: 1.8;
  }

  .btn-primary,
  .btn-ghost {
    padding: 9px 14px;
    font-size: 12px;
  }

  .btn-link {
    font-size: 12px;
  }

  .hero-meta {
    gap: 5px 12px;
  }

  .section {
    margin-top: 32px;
    scroll-margin-top: 116px;
  }

  .section-head h2 {
    font-size: 18px;
  }

  .step-grid,
  .stack-grid {
    grid-template-columns: 1fr;
  }

  .flow {
    grid-template-columns: 1fr;
    gap: 24px;
  }

  .flow-node:not(:last-child)::after {
    display: block;
    content: '↓';
    top: auto;
    right: auto;
    bottom: -20px;
    left: 50%;
    transform: translateX(-50%);
  }

  .history-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 6px;
  }

  .history-panel {
    padding: 16px 15px 12px;
  }

  .timeline-item {
    padding-left: 34px;
  }

  .timeline::before {
    left: 11px;
  }

  .timeline-dot {
    left: 6px;
  }

  .timeline-head {
    flex-wrap: wrap;
    gap: 6px;
  }

  .timeline-head time {
    margin-left: 0;
  }

  .dev-panel {
    padding: 4px 15px;
  }

  .dev-hint {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .hero,
  .step-card,
  .module-group,
  .status-dot {
    animation: none;
  }

  .step-card,
  .module-link,
  .btn-primary {
    transition: none;
  }
}
</style>
