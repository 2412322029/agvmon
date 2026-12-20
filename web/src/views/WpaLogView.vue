<template>
  <div class="wpa-view">
    <!-- 工具栏 -->
    <div class="wpa-toolbar">
      <n-select
        v-model:value="selectedFiles"
        class="file-select"
        size="small"
        multiple
        filterable
        clearable
        max-tag-count="responsive"
        :options="fileOptions"
        :loading="filesLoading"
        placeholder="选择 WPA 日志文件（可多选，同一天多文件自动按时间拼接）"
      />
      <n-button
        type="primary"
        size="small"
        :loading="analyzing"
        :disabled="!selectedFiles.length"
        @click="runAnalyze"
      >
        分析
      </n-button>
      <n-button size="small" secondary :loading="filesLoading" @click="refreshFiles()">
        刷新列表
      </n-button>
      <n-button size="small" secondary :loading="uploading" @click="pickUpload">
        上传日志
      </n-button>
      <span class="toolbar-hint">
        <template v-if="files.length">
          已选 {{ selectedFiles.length }} / {{ files.length }} 个文件
        </template>
        <template v-else>尚无 WPA 日志</template>
      </span>
      <input
        ref="uploadInput"
        type="file"
        accept=".log,.txt"
        multiple
        style="display: none"
        @change="onUploadPicked"
      />
    </div>

    <!-- 加载中 -->
    <div v-if="analyzing && !analysis" class="wpa-state">
      <n-spin size="large" />
      <span>正在解析 WPA 日志…</span>
    </div>

    <!-- 错误 -->
    <div v-else-if="error" class="wpa-empty error">
      <div class="empty-title">解析 WPA 日志失败</div>
      <div class="empty-sub">{{ error }}</div>
      <n-button size="small" :loading="analyzing" @click="runAnalyze">重试</n-button>
    </div>

    <!-- 空状态 -->
    <div v-else-if="!analysis" class="wpa-empty">
      <div class="empty-title">WPA 无线网络日志分析</div>
      <div class="empty-sub">
        解析 AGV 车载 wpa_supplicant 日志，展示连接状态时间轴、RSSI 信号曲线、
        断线/认证失败/漫游事件，以及 AP 与周边无线网络汇总。
      </div>
      <div class="feature-grid">
        <div class="feature-card">
          <div class="feature-tag blue">连接与断线</div>
          <div class="feature-name">状态机 · 断线原因码</div>
          <div class="feature-desc">
            还原 SCANNING / ASSOCIATING / 4WAY_HANDSHAKE / COMPLETED 过程，
            翻译断线 reason 与认证失败原因（WRONG_KEY 等）。
          </div>
        </div>
        <div class="feature-card">
          <div class="feature-tag green">漫游与信号</div>
          <div class="feature-name">BSSID 切换 · RSSI 曲线</div>
          <div class="feature-desc">
            标注 BSSID / 信道切换时间点，绘制按 AP 分色的 RSSI 采样曲线，
            识别弱信号与频繁漫游。
          </div>
        </div>
        <div class="feature-card">
          <div class="feature-tag amber">自动诊断</div>
          <div class="feature-name">问题定位 · 关联结论</div>
          <div class="feature-desc">
            自动归纳握手失败后切换 AP 成功、连续扫描失败、重关联失败等结论，
            并支持跳转原始日志行。
          </div>
        </div>
        <div class="feature-card">
          <div class="feature-tag purple">AP 与周边网络</div>
          <div class="feature-name">AP 汇总 · 邻居 AP</div>
          <div class="feature-desc">
            统计每个 AP 的连接次数、在线时长与信号质量，列出扫描到的周边 AP
            与信号强度，辅助无线覆盖优化。
          </div>
        </div>
      </div>
      <div class="empty-actions">
        <n-button type="primary" :loading="uploading" @click="pickUpload">
          上传 WPA 日志
        </n-button>
        <n-button secondary :loading="filesLoading" @click="refreshFiles()">
          刷新文件列表
        </n-button>
      </div>
      <div class="empty-hint">
        <template v-if="files.length">
          请在上方选择 WPA 日志文件后点击「分析」加载。
        </template>
        <template v-else>
          日志可从 AGV 日志的「下载与 PIO 分析」选择 WPA（/mnt/wpa）下载到服务器，
          或直接上传 WPA_*.log 文件。
        </template>
      </div>
    </div>

    <template v-else>
      <!-- 顶部信息 -->
      <div class="session-head">
        <div class="session-main">
          <span class="session-ssid">{{ analysis.summary.ssid || '未知 SSID' }}</span>
          <span v-if="analysis.summary.carid" class="session-chip">AGV {{ analysis.summary.carid }}</span>
          <span class="session-range">
            {{ analysis.time_range.start_text }} ~ {{ analysis.time_range.end_text.slice(11) }}
          </span>
        </div>
        <div class="session-meta">
          {{ analysis.files.length }} 个文件 · {{ analysis.summary.lines }} 行日志 ·
          {{ analysis.rssi.length }} 个 RSSI 采样
        </div>
      </div>

      <n-tabs v-model:value="activeTab" type="line" size="small" class="wpa-tabs">
        <!-- 总览 -->
        <n-tab-pane name="overview" tab="总览">
          <!-- 指标卡片 -->
          <div class="stat-grid">
            <div v-for="c in statCards" :key="c.key" class="stat-card" :class="c.tone">
              <div class="stat-label">{{ c.label }}</div>
              <div class="stat-value">{{ c.value }}</div>
              <div class="stat-sub">{{ c.sub }}</div>
            </div>
          </div>

          <!-- 自动诊断 -->
          <div class="section-title">自动诊断结论</div>
          <div v-if="analysis.findings.length" class="findings">
            <div
              v-for="(f, i) in analysis.findings"
              :key="i"
              class="finding"
              :class="f.severity"
            >
              <div class="finding-head">
                <span class="finding-dot"></span>
                <span class="finding-title">{{ f.title }}</span>
                <span v-if="f.time_text" class="finding-time">{{ f.time_text }}</span>
              </div>
              <div class="finding-detail">{{ f.detail }}</div>
            </div>
          </div>
          <div v-else class="muted-box">未发现明显异常</div>

          <!-- 连接状态时间轴 -->
          <div class="section-title">连接状态时间轴</div>
          <div v-if="timeline && timeline.segs.length" class="timeline-box" ref="timelineBox">
            <div class="legend-row">
              <span class="legend-title">按 BSSID 分色</span>
              <span v-for="lg in timelineLegend" :key="lg.bssid" class="legend-item">
                <i :style="{ background: lg.color }"></i>
                <span class="legend-mono">{{ lg.bssid }}</span>
                <span class="legend-muted">ch{{ lg.channel ?? '?' }} · {{ lg.freq }}MHz</span>
              </span>
              <span class="legend-spacer"></span>
              <span class="marker-legend">
                <i class="mk roam"></i>漫游
                <i class="mk danger"></i>断线/认证失败
                <i class="mk warn"></i>扫描失败
              </span>
            </div>
            <div class="tl-axis">
              <span v-for="tk in timeline.ticks" :key="tk.x" class="tl-tick" :style="{ left: tk.pct + '%' }">
                {{ tk.label }}
              </span>
            </div>
            <div class="tl-track">
              <div
                v-for="seg in timeline.segs"
                :key="seg.id"
                class="tl-seg"
                :style="{ left: seg.left + '%', width: seg.width + '%', background: seg.color }"
                @mouseenter="onSegEnter($event, seg)"
                @mousemove="onSegMove($event, seg)"
                @mouseleave="tlHover = null"
              ></div>
              <div
                v-for="(m, i) in timeline.markers"
                :key="'mk' + i"
                class="tl-marker"
                :class="m.cls"
                :style="{ left: m.left + '%' }"
                :title="m.title"
              ></div>
            </div>
            <div v-if="tlHover" class="tl-tooltip" :style="tlTipStyle">
              <div class="tt-title">{{ tlHover.seg.bssid }}</div>
              <div class="tt-row">
                <span>SSID</span><b>{{ tlHover.seg.ssid || '—' }}</b>
              </div>
              <div class="tt-row">
                <span>信道</span>
                <b>ch{{ tlHover.seg.channel ?? '?' }} · {{ tlHover.seg.freq ?? '?' }} MHz · {{ tlHover.seg.band || '—' }}</b>
              </div>
              <div class="tt-row">
                <span>时间</span>
                <b>{{ fmtClockMs(tlHover.seg.start_ms) }} ~ {{ fmtClockMs(tlHover.seg.end_ms) }}</b>
              </div>
              <div class="tt-row">
                <span>持续</span><b>{{ fmtDuration(tlHover.seg.duration_ms) }}</b>
              </div>
              <div class="tt-row">
                <span>信号</span>
                <b v-if="tlHover.seg.rssi_count">
                  平均 {{ tlHover.seg.rssi_avg }} · 最低 {{ tlHover.seg.rssi_min }} · 最高 {{ tlHover.seg.rssi_max }} dBm
                </b>
                <b v-else>—</b>
              </div>
              <div class="tt-row">
                <span>结束原因</span><b>{{ segEndLabel(tlHover.seg) }}</b>
              </div>
            </div>
          </div>
          <div v-else class="muted-box">没有连接记录</div>

          <!-- RSSI 曲线 -->
          <div class="section-title">RSSI 信号曲线</div>
          <div v-if="chart" class="chart-box" ref="chartBox">
            <div class="legend-row">
              <span v-for="lg in chartLegend" :key="lg.bssid" class="legend-item">
                <i :style="{ background: lg.color }"></i>
                <span class="legend-mono">{{ lg.bssid }}</span>
                <span class="legend-muted">ch{{ lg.channel ?? '?' }}</span>
              </span>
              <span class="legend-spacer"></span>
              <span class="chart-hint">移动鼠标查看采样点</span>
            </div>
            <svg
              ref="chartSvg"
              class="rssi-svg"
              :viewBox="`0 0 ${CHART.w} ${CHART.h}`"
              preserveAspectRatio="xMidYMid meet"
              @mousemove="onChartMove"
              @mouseleave="chartHover = null"
            >
              <g>
                <line
                  v-for="tk in chart.yTicks"
                  :key="'gy' + tk.v"
                  :x1="CHART.pl"
                  :x2="CHART.w - CHART.pr"
                  :y1="tk.y"
                  :y2="tk.y"
                  class="grid-line"
                />
                <text
                  v-for="tk in chart.yTicks"
                  :key="'ty' + tk.v"
                  :x="CHART.pl - 6"
                  :y="tk.y + 4"
                  text-anchor="end"
                  class="axis-text"
                >{{ tk.v }}</text>
                <text
                  v-for="tk in chart.xTicks"
                  :key="'tx' + tk.x"
                  :x="tk.x"
                  :y="CHART.h - 8"
                  text-anchor="middle"
                  class="axis-text"
                >{{ tk.label }}</text>
              </g>
              <g>
                <line
                  v-for="(m, i) in chart.markers"
                  :key="'cm' + i"
                  :x1="m.x"
                  :x2="m.x"
                  :y1="CHART.pt"
                  :y2="CHART.h - CHART.pb"
                  :stroke="m.color"
                  class="marker-line"
                />
              </g>
              <g>
                <polyline
                  v-for="s in chart.series"
                  :key="s.id"
                  :points="s.points"
                  fill="none"
                  :stroke="s.color"
                  stroke-width="1.6"
                  stroke-linejoin="round"
                  stroke-linecap="round"
                />
              </g>
              <g v-if="chartHover">
                <line
                  :x1="chartHover.px"
                  :x2="chartHover.px"
                  :y1="CHART.pt"
                  :y2="CHART.h - CHART.pb"
                  class="hover-line"
                />
                <circle
                  :cx="chartHover.px"
                  :cy="chartHover.py"
                  r="4"
                  :fill="chartHover.color"
                  stroke="#ffffff"
                  stroke-width="1.5"
                />
              </g>
            </svg>
            <div v-if="chartHover" class="chart-tooltip" :style="chartTipStyle">
              <div class="tt-title">{{ fmtClockMs(chartHover.sample.t) }}</div>
              <div class="tt-row">
                <span>RSSI</span><b :style="{ color: chartHover.color }">{{ chartHover.sample.rssi }} dBm</b>
              </div>
              <div class="tt-row">
                <span>BSSID</span><b>{{ chartHover.sample.bssid || '—' }}</b>
              </div>
              <div class="tt-row">
                <span>频率</span>
                <b>{{ chartHover.sample.freq }} MHz · ch{{ freqChannel(chartHover.sample.freq) ?? '?' }}</b>
              </div>
            </div>
          </div>
          <div v-else class="muted-box">没有 RSSI 采样数据</div>
        </n-tab-pane>

        <!-- 事件列表 -->
        <n-tab-pane name="events" :tab="`事件列表 (${analysis.events.length})`">
          <div class="filter-bar">
            <n-select
              v-model:value="eventFilter"
              size="small"
              style="width: 150px"
              :options="eventFilterOptions"
            />
            <n-input
              v-model:value="eventKeyword"
              size="small"
              clearable
              placeholder="搜索事件说明 / BSSID / SSID / 原因"
              style="width: 320px"
            />
            <span class="filter-count">筛选结果 {{ filteredEvents.length }} / {{ analysis.events.length }} 条</span>
          </div>
          <n-data-table
            :columns="eventColumns"
            :data="pagedEvents"
            :row-key="(row) => row.id"
            size="small"
            :bordered="false"
            :scroll-x="1080"
          />
          <div class="pager-row">
            <n-pagination
              v-model:page="eventPage"
              :item-count="filteredEvents.length"
              :page-size="EVENT_PAGE_SIZE"
              size="small"
              :page-slot="5"
            />
          </div>
        </n-tab-pane>

        <!-- AP / 周边网络 -->
        <n-tab-pane name="aps" :tab="`AP 与周边 (${analysis.aps.length})`">
          <div class="section-title">已连接 / 尝试连接的 AP</div>
          <n-data-table
            :columns="apColumns"
            :data="analysis.aps"
            :row-key="(row) => row.bssid"
            size="small"
            :bordered="false"
            :scroll-x="1020"
          />

          <div class="section-title neighbor-title">
            <span>周边扫描到的 AP（{{ neighborRows.length }} / {{ analysis.neighbors.length }}）</span>
            <span class="neighbor-toggles">
              <n-checkbox v-model:checked="onlySameSsid">仅同 SSID</n-checkbox>
              <n-checkbox v-model:checked="hideEmptyNeighbors">隐藏空 SSID</n-checkbox>
            </span>
          </div>
          <n-data-table
            :columns="neighborColumns"
            :data="neighborRows.slice(0, 80)"
            :row-key="(row) => row.bssid"
            size="small"
            :bordered="false"
            :scroll-x="860"
          />
          <div v-if="neighborRows.length > 80" class="table-hint">
            仅显示信号最强的前 80 个（共 {{ neighborRows.length }} 个）
          </div>
        </n-tab-pane>

        <!-- 原始日志 -->
        <n-tab-pane name="raw" tab="原始日志">
          <div class="filter-bar raw-bar">
            <n-select
              v-model:value="raw.filename"
              size="small"
              style="width: 340px"
              :options="rawFileOptions"
              placeholder="选择日志文件"
              @update:value="onRawFileChange"
            />
            <n-input
              v-model:value="raw.search"
              size="small"
              clearable
              placeholder="关键词搜索（如 WRONG_KEY / reason=15）"
              style="width: 300px"
              @keyup.enter="loadRaw({ page: 1, around_line: null })"
            />
            <n-button size="small" secondary :loading="raw.loading" @click="loadRaw({ page: 1, around_line: null })">
              搜索
            </n-button>
            <span class="filter-count">
              共 {{ raw.total }} 行
              <template v-if="raw.maskedCount"> · 已隐藏 {{ raw.maskedCount }} 行敏感信息</template>
            </span>
          </div>
          <div v-if="raw.loading" class="wpa-state small">
            <n-spin size="small" /><span>正在读取原始日志…</span>
          </div>
          <div v-else class="raw-viewer" ref="rawViewer">
            <div
              v-for="l in raw.lines"
              :key="l.line_no"
              :id="'wpa-raw-' + l.line_no"
              class="raw-line"
              :class="{
                'is-target': raw.highlightLine === l.line_no,
                'is-masked': l.text === MASKED_TEXT,
              }"
            >
              <span class="raw-ln">{{ l.line_no }}</span>
              <span class="raw-tx">{{ l.text || ' ' }}</span>
            </div>
            <div v-if="!raw.lines.length" class="muted-box">没有匹配的日志行</div>
          </div>
          <div class="pager-row">
            <n-pagination
              v-model:page="raw.page"
              :item-count="raw.total"
              :page-size="raw.pageSize"
              size="small"
              :page-slot="5"
              @update:page="(p) => loadRaw({ page: p, around_line: null })"
            />
          </div>
        </n-tab-pane>
      </n-tabs>
    </template>
  </div>
</template>

<script setup>
import {
  NButton,
  NCheckbox,
  NDataTable,
  NInput,
  NPagination,
  NSelect,
  NSpin,
  NTabPane,
  NTabs,
  NTag,
  useMessage,
} from 'naive-ui'
import { computed, h, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  analyzeWpaLogs,
  fetchWpaRaw,
  loadWpaFiles,
  uploadWpaLog,
} from '@/composables/wpaLog'

const MASKED_TEXT = '[已隐藏敏感信息]'
const EVENT_PAGE_SIZE = 15
const CHART = { w: 1000, h: 240, pl: 48, pr: 16, pt: 16, pb: 28 }
const LIGHT_PALETTE = [
  '#2563eb', '#16a34a', '#f59e0b', '#dc2626', '#9333ea', '#0891b2',
  '#db2777', '#65a30d', '#ea580c', '#4f46e5', '#0d9488', '#a16207',
]
const DARK_PALETTE = [
  '#60a5fa', '#4ade80', '#fbbf24', '#f87171', '#c084fc', '#22d3ee',
  '#f472b6', '#a3e635', '#fb923c', '#818cf8', '#2dd4bf', '#facc15',
]

const EVENT_META = {
  connected: { label: '连接成功', tag: 'success' },
  disconnected: { label: '断线', tag: 'error' },
  auth_fail: { label: '认证失败', tag: 'error' },
  roam: { label: '漫游切换', tag: 'info' },
  reassoc: { label: '重关联', tag: 'warning' },
  associate: { label: '尝试关联', tag: 'default' },
  roam_skip: { label: '漫游评估', tag: 'default' },
  scan_fail: { label: '扫描失败', tag: 'warning' },
  ssid_reenabled: { label: '重新启用', tag: 'default' },
}
const EVENT_FILTERS = [
  { key: 'all', label: '全部事件', types: null },
  { key: 'connect', label: '连接成功', types: ['connected'] },
  { key: 'associate', label: '尝试/重关联', types: ['associate', 'reassoc'] },
  { key: 'disconnect', label: '断线', types: ['disconnected'] },
  { key: 'roam', label: '漫游 / 评估', types: ['roam', 'roam_skip'] },
  { key: 'auth', label: '认证失败', types: ['auth_fail'] },
  { key: 'scan', label: '扫描失败', types: ['scan_fail'] },
  { key: 'other', label: '其他', types: ['ssid_reenabled'] },
]

const message = useMessage()
const isDark = ref(false)
let themeObserver = null

const files = ref([])
const filesLoading = ref(false)
const selectedFiles = ref([])
const uploading = ref(false)
const uploadInput = ref(null)
const analysis = ref(null)
const analyzing = ref(false)
const error = ref('')
const activeTab = ref('overview')

const eventFilter = ref('all')
const eventKeyword = ref('')
const eventPage = ref(1)
const onlySameSsid = ref(false)
const hideEmptyNeighbors = ref(true)

// ── 原始日志 ──────────────────────────────────────────────────────────
const raw = ref({
  filename: '',
  search: '',
  page: 1,
  pageSize: 200,
  total: 0,
  totalPages: 1,
  maskedCount: 0,
  lines: [],
  loading: false,
  highlightLine: null,
})
const rawViewer = ref(null)

// ── 时间轴 / 图表悬停状态 ────────────────────────────────────────────
const timelineBox = ref(null)
const tlHover = ref(null)
const chartBox = ref(null)
const chartSvg = ref(null)
const chartHover = ref(null)

// ── 工具函数 ──────────────────────────────────────────────────────────
function pad2(n) {
  return String(n).padStart(2, '0')
}
// WPA 日志时间戳为设备本地 CST (UTC+8)，统一按 UTC+8 展示，避免浏览器时区差异
function cstDate(ms) {
  return new Date(Number(ms) + 8 * 3600 * 1000)
}
function fmtClock(ms) {
  const d = cstDate(ms)
  return `${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}:${pad2(d.getUTCSeconds())}`
}
function fmtClockMs(ms) {
  const d = cstDate(ms)
  return `${fmtClock(ms)}.${String(d.getUTCMilliseconds()).padStart(3, '0')}`
}
function fmtDateTime(ms) {
  if (ms == null) return '—'
  const d = cstDate(ms)
  return `${d.getUTCMonth() + 1}-${pad2(d.getUTCDate())} ${fmtClock(ms)}`
}
function fmtDuration(ms) {
  const v = Number(ms) || 0
  if (v < 1000) return `${Math.round(v)} ms`
  const s = v / 1000
  if (s < 60) return `${s.toFixed(1)} s`
  const m = Math.floor(s / 60)
  const sec = Math.round(s - m * 60)
  if (m < 60) return `${m} 分 ${sec} 秒`
  const hr = Math.floor(m / 60)
  return `${hr} 小时 ${m % 60} 分`
}
function freqChannel(freq) {
  const f = Number(freq)
  if (!f) return null
  if (f >= 2400 && f <= 2500) return f === 2484 ? 14 : Math.max(1, Math.floor((f - 2407) / 5))
  if (f >= 4900 && f <= 5925) return Math.max(1, Math.floor((f - 5000) / 5))
  return null
}
function freqLabel(ev) {
  if (!ev.freq) return '—'
  const ch = ev.channel ?? freqChannel(ev.freq)
  return `${ch ? 'ch' + ch + ' · ' : ''}${ev.freq} MHz`
}
function segEndLabel(seg) {
  if (!seg) return '—'
  if (seg.end_reason === 'roam' && seg.end_to_bssid) {
    return `漫游切换到 ${seg.end_to_bssid}`
  }
  return seg.end_reason_label || '—'
}
function eventTagType(ev) {
  if (ev.type === 'disconnected' && ev.severity === 'warn') return 'warning'
  return EVENT_META[ev.type]?.tag || 'default'
}
function colorOf(bssid) {
  return bssidColors.value[bssid] || (isDark.value ? DARK_PALETTE : LIGHT_PALETTE)[0]
}

// ── 文件列表 ──────────────────────────────────────────────────────────
const fileOptions = computed(() =>
  files.value.map((f) => ({
    label: `${f.filename}  (${f.size_str}${f.carid ? ' · 车号 ' + f.carid : ''})`,
    value: f.filename,
  })),
)
const rawFileOptions = computed(() => {
  const names = analysis.value?.files?.length
    ? analysis.value.files.map((f) => f.filename)
    : files.value.map((f) => f.filename)
  return names.map((n) => ({ label: n, value: n }))
})

async function refreshFiles({ keepSelection = true } = {}) {
  filesLoading.value = true
  try {
    const data = await loadWpaFiles()
    files.value = data.files || []
    const available = new Set(files.value.map((f) => f.filename))
    selectedFiles.value = keepSelection
      ? selectedFiles.value.filter((n) => available.has(n))
      : []
  } catch (e) {
    message.error(`获取 WPA 文件列表失败：${e?.message || e}`)
  } finally {
    filesLoading.value = false
  }
}

function pickUpload() {
  uploadInput.value?.click()
}

async function onUploadPicked(e) {
  const list = Array.from(e?.target?.files || [])
  if (!list.length) return
  uploading.value = true
  const uploaded = []
  try {
    for (const file of list) {
      try {
        const res = await uploadWpaLog(file)
        uploaded.push(res.filename || file.name)
      } catch (err) {
        message.error(`上传失败 ${file.name}：${err?.response?.data?.detail || err?.message || err}`)
      }
    }
    if (uploaded.length) {
      message.success(`已上传 ${uploaded.length} 个文件，选中文件后点击「分析」加载`)
    }
  } finally {
    uploading.value = false
    if (uploadInput.value) uploadInput.value.value = ''
  }
  await refreshFiles({ keepSelection: false })
  const matched = uploaded.filter((n) => files.value.some((f) => f.filename === n))
  if (matched.length) {
    selectedFiles.value = matched
  }
}

// ── 分析 ──────────────────────────────────────────────────────────────
async function runAnalyze() {
  if (!selectedFiles.value.length) {
    message.warning('请先选择 WPA 日志文件')
    return
  }
  analyzing.value = true
  error.value = ''
  try {
    const data = await analyzeWpaLogs(selectedFiles.value)
    analysis.value = data
    eventFilter.value = 'all'
    eventKeyword.value = ''
    eventPage.value = 1
    raw.value.filename = data.files?.[0]?.filename || ''
    raw.value.search = ''
    raw.value.lines = []
    raw.value.total = 0
    raw.value.highlightLine = null
    if (activeTab.value === 'raw') {
      await loadRaw({ page: 1, around_line: null })
    }
  } catch (e) {
    error.value = e?.response?.data?.detail || e?.message || String(e)
    analysis.value = null
  } finally {
    analyzing.value = false
  }
}

// ── 颜色映射 ──────────────────────────────────────────────────────────
const bssidColors = computed(() => {
  const map = {}
  const palette = isDark.value ? DARK_PALETTE : LIGHT_PALETTE
  let i = 0
  const add = (bssid) => {
    if (bssid && !(bssid in map)) {
      map[bssid] = palette[i % palette.length]
      i += 1
    }
  }
  const a = analysis.value
  if (a) {
    a.segments.forEach((s) => add(s.bssid))
    a.aps.forEach((x) => add(x.bssid))
  }
  return map
})

// ── 概览卡片 ──────────────────────────────────────────────────────────
const statCards = computed(() => {
  const a = analysis.value
  if (!a) return []
  const s = a.summary
  return [
    {
      key: 'duration',
      label: '会话时长',
      value: fmtDuration(s.duration_ms),
      sub: `${a.time_range.start_text} ~ ${a.time_range.end_text.slice(11)}`,
      tone: '',
    },
    {
      key: 'ssid',
      label: '主 SSID',
      value: s.ssid || '—',
      sub: `${s.files} 个文件 · ${s.lines} 行${s.carid ? ' · 车号 ' + s.carid : ''}`,
      tone: '',
    },
    {
      key: 'connect',
      label: '连接成功',
      value: s.connect_count,
      sub: `涉及 ${s.ap_count} 个 AP · ${s.segment_count} 段在线`,
      tone: 'ok',
    },
    {
      key: 'disconnect',
      label: '断线 / 认证失败',
      value: `${s.disconnect_count} / ${s.auth_fail_count}`,
      sub: s.auth_fail_count ? '存在四次握手 / 密钥失败' : '无认证失败',
      tone: s.disconnect_count || s.auth_fail_count ? 'danger' : 'ok',
    },
    {
      key: 'roam',
      label: '漫游切换',
      value: s.roam_count,
      sub: `重关联 ${s.reassoc_count} 次 · 评估跳过 ${s.roam_skip_count} 次`,
      tone: s.roam_count ? 'warn' : 'ok',
    },
    {
      key: 'scan',
      label: '扫描失败',
      value: s.scan_fail_count,
      sub: s.scan_fail_count ? '多为驱动忙（EBUSY）' : '无扫描失败',
      tone: s.scan_fail_count ? 'warn' : 'ok',
    },
    {
      key: 'rssi',
      label: '信号 RSSI',
      value: s.rssi_avg != null ? `${s.rssi_avg} dBm` : '—',
      sub: s.rssi_count ? `最低 ${s.rssi_min} · 最高 ${s.rssi_max} dBm` : '无采样',
      tone: s.rssi_min != null && s.rssi_min <= -75 ? 'danger' : 'ok',
    },
    {
      key: 'neighbors',
      label: '周边 AP',
      value: s.neighbor_count,
      sub: `频段 ${s.bands?.length ? s.bands.join(' / ') : '—'}`,
      tone: '',
    },
  ]
})

// ── 时间轴 ────────────────────────────────────────────────────────────
function eventMarkerClass(ev) {
  if (ev.type === 'roam') return 'roam'
  if (ev.type === 'scan_fail') return 'warn'
  return 'danger'
}
function eventMarkerColor(ev) {
  if (ev.type === 'roam') return '#9333ea'
  if (ev.type === 'scan_fail') return '#f59e0b'
  return '#dc2626'
}
function markerEvents(a) {
  return a.events.filter((ev) => {
    if (ev.type === 'disconnected') {
      return !a.events.some(
        (x) => x.type === 'auth_fail' && Math.abs(x.t - ev.t) < 500,
      )
    }
    return ['auth_fail', 'roam', 'scan_fail'].includes(ev.type)
  })
}
function makeTicks(startMs, dur) {
  const out = []
  for (let i = 0; i <= 5; i += 1) {
    const ratio = i / 5
    const t = startMs + dur * ratio
    out.push({ pct: ratio * 100, x: ratio, label: fmtClock(t) })
  }
  return out
}
const timeline = computed(() => {
  const a = analysis.value
  if (!a) return null
  const { start_ms: start, end_ms: end } = a.time_range
  const dur = Math.max(1, end - start)
  const pct = (t) => Math.min(100, Math.max(0, ((t - start) / dur) * 100))
  const segs = a.segments.map((s) => ({
    ...s,
    left: pct(s.start_ms),
    width: Math.max(0, pct(s.end_ms) - pct(s.start_ms)),
    color: colorOf(s.bssid),
  }))
  const markers = markerEvents(a).map((ev) => ({
    ...ev,
    left: pct(ev.t),
    cls: eventMarkerClass(ev),
    color: eventMarkerColor(ev),
    title: `${ev.time_text} ${EVENT_META[ev.type]?.label || ev.type}：${ev.message}`,
  }))
  return {
    ticks: makeTicks(start, dur),
    segs,
    markers,
  }
})
const timelineLegend = computed(() => {
  const a = analysis.value
  if (!a) return []
  const seen = new Map()
  for (const s of a.segments) {
    if (!seen.has(s.bssid)) {
      seen.set(s.bssid, {
        bssid: s.bssid,
        color: colorOf(s.bssid),
        freq: s.freq,
        channel: s.channel,
      })
    }
  }
  return [...seen.values()]
})

function onSegEnter(e, seg) {
  tlHover.value = { seg, left: 0, top: 0 }
  onSegMove(e, seg)
}
function onSegMove(e, seg) {
  const box = timelineBox.value
  if (!box) return
  const rect = box.getBoundingClientRect()
  tlHover.value = {
    seg,
    left: Math.min(Math.max(8, e.clientX - rect.left), Math.max(8, rect.width - 280)),
    top: Math.max(8, e.clientY - rect.top - 12),
  }
}
const tlTipStyle = computed(() => {
  const hv = tlHover.value
  if (!hv) return {}
  return { left: `${hv.left}px`, top: `${hv.top}px` }
})

// ── RSSI 曲线 ─────────────────────────────────────────────────────────
const chartLegend = computed(() => {
  const a = analysis.value
  if (!a) return []
  const seen = new Map()
  for (const s of a.segments) {
    if (!seen.has(s.bssid)) {
      seen.set(s.bssid, {
        bssid: s.bssid,
        color: colorOf(s.bssid),
        channel: s.channel,
      })
    }
  }
  return [...seen.values()]
})

const chart = computed(() => {
  const a = analysis.value
  if (!a || !a.rssi?.length) return null
  const { start_ms: start, end_ms: end } = a.time_range
  const dur = Math.max(1, end - start)
  const sorted = [...a.rssi].sort((p, q) => p.t - q.t)
  let lo = Infinity
  let hi = -Infinity
  for (const s of sorted) {
    if (s.rssi < lo) lo = s.rssi
    if (s.rssi > hi) hi = s.rssi
  }
  lo = Math.floor((lo - 4) / 5) * 5
  hi = Math.ceil((hi + 4) / 5) * 5
  if (hi - lo < 20) {
    lo -= 10
    hi += 10
  }
  const plotW = CHART.w - CHART.pl - CHART.pr
  const plotH = CHART.h - CHART.pt - CHART.pb
  const x = (t) => CHART.pl + ((t - start) / dur) * plotW
  const y = (v) => CHART.pt + ((hi - v) / (hi - lo)) * plotH

  const series = []
  for (const seg of a.segments) {
    const pts = sorted.filter(
      (s) => s.t >= seg.start_ms && s.t <= seg.end_ms && (!s.bssid || s.bssid === seg.bssid),
    )
    if (!pts.length) continue
    const step = Math.max(1, Math.ceil(pts.length / 700))
    const sampled = step > 1 ? pts.filter((_, i) => i % step === 0) : pts
    series.push({
      id: seg.id,
      color: colorOf(seg.bssid),
      points: sampled
        .map((s) => `${x(s.t).toFixed(1)},${y(s.rssi).toFixed(1)}`)
        .join(' '),
    })
  }
  // 未归属任何在线段的采样（如断线期间）以灰色虚线点显示
  const segIntervals = a.segments.map((s) => [s.start_ms, s.end_ms])
  const gaps = sorted.filter(
    (s) => !segIntervals.some(([s0, s1]) => s.t >= s0 && s.t <= s1),
  )
  if (gaps.length) {
    const step = Math.max(1, Math.ceil(gaps.length / 300))
    const sampled = step > 1 ? gaps.filter((_, i) => i % step === 0) : gaps
    series.push({
      id: 'gap',
      color: isDark.value ? '#6b7280' : '#9ca3af',
      points: sampled
        .map((s) => `${x(s.t).toFixed(1)},${y(s.rssi).toFixed(1)}`)
        .join(' '),
    })
  }

  const yTicks = []
  for (let i = 0; i <= 4; i += 1) {
    const v = hi - ((hi - lo) * i) / 4
    yTicks.push({ v: Math.round(v), y: y(v) })
  }
  const xTicks = []
  for (let i = 0; i <= 5; i += 1) {
    const t = start + (dur * i) / 5
    xTicks.push({ x: x(t), label: fmtClock(t) })
  }
  const markers = markerEvents(a).map((ev) => ({
    x: x(ev.t),
    color: eventMarkerColor(ev),
  }))
  return { lo, hi, plotW, plotH, yTicks, xTicks, series, markers, sorted, start, dur, x, y }
})

function onChartMove(e) {
  const c = chart.value
  const svg = chartSvg.value
  if (!c || !svg) return
  const rect = svg.getBoundingClientRect()
  if (!rect.width || !rect.height) return
  const svgX = ((e.clientX - rect.left) / rect.width) * CHART.w
  if (svgX < CHART.pl || svgX > CHART.pl + c.plotW) {
    chartHover.value = null
    return
  }
  const t = c.start + ((svgX - CHART.pl) / c.plotW) * c.dur
  const arr = c.sorted
  let lo = 0
  let hi = arr.length - 1
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (arr[mid].t < t) lo = mid + 1
    else hi = mid
  }
  let idx = lo
  if (idx > 0 && Math.abs(arr[idx - 1].t - t) < Math.abs(arr[idx].t - t)) idx -= 1
  const sample = arr[idx]
  chartHover.value = {
    sample,
    px: c.x(sample.t),
    py: c.y(sample.rssi),
    left: e.clientX - rect.left,
    top: e.clientY - rect.top,
    boxW: rect.width,
    color: colorOf(sample.bssid),
  }
}
const chartTipStyle = computed(() => {
  const hv = chartHover.value
  if (!hv) return {}
  const tipW = 210
  const left = Math.min(Math.max(0, hv.left + 14), Math.max(0, hv.boxW - tipW))
  return {
    left: `${left}px`,
    top: `${Math.max(0, hv.top - 86)}px`,
  }
})

// ── 事件列表 ──────────────────────────────────────────────────────────
const eventFilterOptions = computed(() => {
  const a = analysis.value
  if (!a) return EVENT_FILTERS.map((f) => ({ label: f.label, value: f.key }))
  return EVENT_FILTERS.map((f) => {
    const count = f.types
      ? a.events.filter((ev) => f.types.includes(ev.type)).length
      : a.events.length
    return { label: `${f.label} (${count})`, value: f.key }
  })
})
const filteredEvents = computed(() => {
  const a = analysis.value
  if (!a) return []
  const f = EVENT_FILTERS.find((x) => x.key === eventFilter.value) || EVENT_FILTERS[0]
  const kw = eventKeyword.value.trim().toLowerCase()
  return a.events.filter((ev) => {
    if (f.types && !f.types.includes(ev.type)) return false
    if (!kw) return true
    return [ev.message, ev.bssid, ev.ssid, ev.reason_label, ev.type, ev.time_text, ev.filename]
      .some((v) => String(v || '').toLowerCase().includes(kw))
  })
})
const pagedEvents = computed(() => {
  const start = (eventPage.value - 1) * EVENT_PAGE_SIZE
  return filteredEvents.value.slice(start, start + EVENT_PAGE_SIZE)
})
watch([eventFilter, eventKeyword], () => {
  eventPage.value = 1
})
watch(
  () => filteredEvents.value.length,
  (len) => {
    const maxPage = Math.max(1, Math.ceil(len / EVENT_PAGE_SIZE))
    if (eventPage.value > maxPage) eventPage.value = maxPage
  },
)

const eventColumns = computed(() => [
  {
    title: '时间',
    key: 'time_text',
    width: 102,
    render: (row) => h('span', { class: 'mono' }, row.time_text || ''),
  },
  {
    title: '类型',
    key: 'type',
    width: 96,
    render: (row) =>
      h(
        NTag,
        { size: 'small', type: eventTagType(row), bordered: false },
        { default: () => EVENT_META[row.type]?.label || row.type },
      ),
  },
  {
    title: 'SSID',
    key: 'ssid',
    width: 88,
    render: (row) => row.ssid || '—',
  },
  {
    title: 'BSSID',
    key: 'bssid',
    width: 138,
    render: (row) => h('span', { class: 'mono' }, row.bssid || '—'),
  },
  {
    title: '频率 / 信道',
    key: 'freq',
    width: 128,
    render: (row) => (row.freq ? freqLabel(row) + (row.band ? ` · ${row.band}` : '') : '—'),
  },
  {
    title: '说明',
    key: 'message',
    minWidth: 300,
    render: (row) => h('span', { class: 'event-msg' }, row.message || ''),
  },
  {
    title: '操作',
    key: 'actions',
    width: 78,
    render: (row) =>
      h(
        NButton,
        {
          size: 'tiny',
          secondary: true,
          disabled: !row.filename,
          onClick: () => openRawAt(row),
        },
        { default: () => '原文' },
      ),
  },
])

// ── AP / 周边网络 ─────────────────────────────────────────────────────
const apColumns = computed(() => [
  {
    title: 'AP（BSSID）',
    key: 'bssid',
    width: 190,
    render: (row) =>
      h('span', { class: 'ap-cell' }, [
        h('i', { class: 'ap-dot', style: { background: colorOf(row.bssid) } }),
        h('span', { class: 'mono' }, row.bssid),
      ]),
  },
  {
    title: 'SSID',
    key: 'ssid',
    width: 96,
    render: (row) => row.ssid || '—',
  },
  {
    title: '频段 / 信道',
    key: 'channel',
    width: 130,
    render: (row) =>
      row.freq ? `${row.band || '—'} · ch${row.channel ?? '?'} (${row.freq} MHz)` : '—',
  },
  { title: '连接', key: 'connect_count', width: 60 },
  { title: '断线', key: 'disconnect_count', width: 60 },
  { title: '认证失败', key: 'auth_fail_count', width: 78 },
  {
    title: '信号（平均 / 最低）',
    key: 'avg_rssi',
    width: 150,
    render: (row) =>
      row.avg_rssi != null ? `${row.avg_rssi} / ${row.min_rssi} dBm` : '—',
  },
  {
    title: '累计在线',
    key: 'total_connected_ms',
    width: 104,
    render: (row) => fmtDuration(row.total_connected_ms),
  },
  {
    title: '最后活动',
    key: 'last_ms',
    width: 110,
    render: (row) => fmtDateTime(row.last_ms),
  },
])

const neighborRows = computed(() => {
  const a = analysis.value
  if (!a) return []
  const mainSsid = a.summary.ssid
  return a.neighbors.filter((n) => {
    if (onlySameSsid.value && n.ssid !== mainSsid) return false
    if (hideEmptyNeighbors.value && !n.ssid) return false
    return true
  })
})
const neighborColumns = [
  {
    title: 'SSID',
    key: 'ssid',
    width: 150,
    render: (row) => row.ssid || '（隐藏 / 无名）',
  },
  {
    title: 'BSSID',
    key: 'bssid',
    width: 150,
    render: (row) => h('span', { class: 'mono' }, row.bssid),
  },
  {
    title: '频段 / 信道',
    key: 'channel',
    width: 140,
    render: (row) => `${row.band || '—'} · ch${row.channel ?? '?'} (${row.freq} MHz)`,
  },
  {
    title: '最佳信号',
    key: 'best_level',
    width: 96,
    render: (row) => `${row.best_level} dBm`,
  },
  { title: '最佳 SNR', key: 'best_snr', width: 90 },
  { title: '出现次数', key: 'count', width: 88 },
  {
    title: '最近出现',
    key: 'last_ms',
    width: 110,
    render: (row) => row.last_text || fmtClockMs(row.last_ms),
  },
]

// ── 原始日志 ──────────────────────────────────────────────────────────
async function loadRaw({ page = 1, around_line = null } = {}) {
  const filename = raw.value.filename
  if (!filename) return
  raw.value.loading = true
  try {
    const data = await fetchWpaRaw({
      filename,
      search: raw.value.search || '',
      page,
      page_size: raw.value.pageSize,
      ...(around_line ? { around_line } : {}),
    })
    raw.value.total = data.total
    raw.value.totalPages = data.total_pages
    raw.value.page = data.page
    raw.value.maskedCount = data.masked_count || 0
    raw.value.lines = data.lines || []
    raw.value.highlightLine = around_line || null
    if (around_line) {
      await nextTick()
      const el = document.getElementById(`wpa-raw-${around_line}`)
      if (el) el.scrollIntoView({ block: 'center' })
    }
  } catch (e) {
    message.error(`读取原始日志失败：${e?.response?.data?.detail || e?.message || e}`)
  } finally {
    raw.value.loading = false
  }
}

async function onRawFileChange() {
  raw.value.search = ''
  raw.value.highlightLine = null
  await loadRaw({ page: 1, around_line: null })
}

async function openRawAt(ev) {
  const filename = ev.filename || analysis.value?.files?.[0]?.filename
  if (!filename) return
  activeTab.value = 'raw'
  raw.value.filename = filename
  raw.value.search = ''
  raw.value.highlightLine = ev.line_no || null
  await loadRaw({ page: 1, around_line: ev.line_no || null })
}

watch(activeTab, async (tab) => {
  if (tab === 'raw' && analysis.value && !raw.value.lines.length && !raw.value.loading) {
    if (!raw.value.filename) {
      raw.value.filename = analysis.value.files?.[0]?.filename || ''
    }
    if (raw.value.filename) await loadRaw({ page: 1, around_line: null })
  }
})

// ── 生命周期 ──────────────────────────────────────────────────────────
function syncTheme() {
  isDark.value = document.documentElement.dataset.theme === 'dark'
}

onMounted(async () => {
  syncTheme()
  themeObserver = new MutationObserver(syncTheme)
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-theme'],
  })
  await refreshFiles({ keepSelection: false })
})

onBeforeUnmount(() => {
  if (themeObserver) themeObserver.disconnect()
})
</script>

<style scoped>
.wpa-view {
  --wpa-border: #e3e6ec;
  --wpa-muted: #6b7280;
  --wpa-card: #ffffff;
  --wpa-sub: #f6f7f9;
  --wpa-accent: #18a058;
  --wpa-text: #1f2937;
  position: relative;
  padding: 5px 6px 16px;
  color: inherit;
}
[data-theme='dark'] .wpa-view {
  --wpa-border: rgba(255, 255, 255, 0.14);
  --wpa-muted: rgba(255, 255, 255, 0.68);
  --wpa-card: #1c2029;
  --wpa-sub: #232833;
  --wpa-accent: #4ade80;
  --wpa-text: #e5e7eb;
}

/* 工具栏 */
.wpa-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}
.file-select {
  min-width: 300px;
  max-width: 520px;
  flex: 1 1 300px;
}
.toolbar-hint {
  font-size: 12px;
  color: var(--wpa-muted);
}

.wpa-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 48px 0;
  color: var(--wpa-muted);
  font-size: 13px;
}
.wpa-state.small {
  padding: 18px 0;
}

/* 空状态 */
.wpa-empty {
  border: 1px dashed var(--wpa-border);
  border-radius: 10px;
  background: var(--wpa-card);
  padding: 32px 24px;
  text-align: center;
}
.wpa-empty.error {
  border-color: rgba(220, 38, 38, 0.45);
}
.empty-title {
  font-size: 18px;
  font-weight: 600;
  margin-bottom: 8px;
}
.empty-sub {
  font-size: 13px;
  color: var(--wpa-muted);
  max-width: 760px;
  margin: 0 auto 20px;
  line-height: 1.7;
}
.feature-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 12px;
  max-width: 960px;
  margin: 0 auto 22px;
  text-align: left;
}
.feature-card {
  border: 1px solid var(--wpa-border);
  border-radius: 8px;
  background: var(--wpa-sub);
  padding: 12px 14px;
}
.feature-tag {
  display: inline-block;
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 10px;
  margin-bottom: 8px;
  font-weight: 600;
}
.feature-tag.blue { color: #1d4ed8; background: rgba(37, 99, 235, 0.12); }
.feature-tag.green { color: #15803d; background: rgba(22, 163, 74, 0.12); }
.feature-tag.amber { color: #b45309; background: rgba(245, 158, 11, 0.14); }
.feature-tag.purple { color: #7e22ce; background: rgba(147, 51, 234, 0.12); }
[data-theme='dark'] .wpa-view .feature-tag.blue { color: #93c5fd; background: rgba(59, 130, 246, 0.2); }
[data-theme='dark'] .wpa-view .feature-tag.green { color: #86efac; background: rgba(74, 222, 128, 0.16); }
[data-theme='dark'] .wpa-view .feature-tag.amber { color: #fcd34d; background: rgba(251, 191, 36, 0.16); }
[data-theme='dark'] .wpa-view .feature-tag.purple { color: #d8b4fe; background: rgba(192, 132, 252, 0.18); }
.feature-name {
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 4px;
}
.feature-desc {
  font-size: 12px;
  color: var(--wpa-muted);
  line-height: 1.6;
}
.empty-actions {
  display: flex;
  justify-content: center;
  gap: 10px;
  margin-bottom: 14px;
}
.empty-hint {
  font-size: 12px;
  color: var(--wpa-muted);
}

/* 会话头部 */
.session-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
  padding: 8px 12px;
  border: 1px solid var(--wpa-border);
  border-radius: 8px;
  background: var(--wpa-card);
  margin-bottom: 6px;
}
.session-main {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.session-ssid {
  font-size: 16px;
  font-weight: 600;
}
.session-chip {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 10px;
  background: var(--wpa-sub);
  border: 1px solid var(--wpa-border);
}
.session-range {
  font-size: 12px;
  color: var(--wpa-muted);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}
.session-meta {
  font-size: 12px;
  color: var(--wpa-muted);
}

/* 指标卡片 */
.stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(165px, 1fr));
  gap: 10px;
  margin: 10px 0 4px;
}
.stat-card {
  background: var(--wpa-card);
  border: 1px solid var(--wpa-border);
  border-radius: 8px;
  padding: 10px 12px;
}
.stat-label {
  font-size: 12px;
  color: var(--wpa-muted);
  margin-bottom: 4px;
}
.stat-value {
  font-size: 19px;
  font-weight: 600;
  line-height: 1.3;
  word-break: break-all;
}
.stat-sub {
  font-size: 11px;
  color: var(--wpa-muted);
  margin-top: 3px;
  line-height: 1.5;
}
.stat-card.ok .stat-value { color: #15803d; }
.stat-card.warn .stat-value { color: #b45309; }
.stat-card.danger .stat-value { color: #dc2626; }
[data-theme='dark'] .wpa-view .stat-card.ok .stat-value { color: #4ade80; }
[data-theme='dark'] .wpa-view .stat-card.warn .stat-value { color: #fbbf24; }
[data-theme='dark'] .wpa-view .stat-card.danger .stat-value { color: #f87171; }

.section-title {
  display: flex;
  align-items: center;
  font-size: 13px;
  font-weight: 600;
  margin: 16px 0 8px;
}
.muted-box {
  padding: 14px;
  border: 1px dashed var(--wpa-border);
  border-radius: 8px;
  color: var(--wpa-muted);
  font-size: 12px;
  background: var(--wpa-sub);
}

/* 自动诊断 */
.findings {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.finding {
  border: 1px solid var(--wpa-border);
  border-left-width: 3px;
  border-radius: 8px;
  padding: 9px 12px;
  background: var(--wpa-card);
}
.finding.error { border-left-color: #dc2626; }
.finding.warn { border-left-color: #f59e0b; }
.finding.info { border-left-color: #2563eb; }
.finding-head {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 4px;
}
.finding-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #2563eb;
  flex: none;
}
.finding.error .finding-dot { background: #dc2626; }
.finding.warn .finding-dot { background: #f59e0b; }
.finding-title {
  font-size: 13px;
  font-weight: 600;
}
.finding-time {
  font-size: 11px;
  color: var(--wpa-muted);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}
.finding-detail {
  font-size: 12px;
  line-height: 1.65;
  color: var(--wpa-muted);
  word-break: break-all;
}

/* 时间轴 */
.timeline-box {
  position: relative;
  background: var(--wpa-card);
  border: 1px solid var(--wpa-border);
  border-radius: 8px;
  padding: 10px 14px 12px;
}
.legend-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 11px;
  color: var(--wpa-muted);
  margin-bottom: 8px;
}
.legend-title {
  font-weight: 600;
}
.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.legend-item i {
  width: 10px;
  height: 10px;
  border-radius: 2px;
  display: inline-block;
}
.legend-mono {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  color: var(--wpa-text);
}
.legend-muted {
  opacity: 0.8;
}
.legend-spacer {
  flex: 1;
}
.marker-legend {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.marker-legend .mk {
  width: 0;
  height: 0;
  border-left: 4px solid transparent;
  border-right: 4px solid transparent;
  border-top: 7px solid #dc2626;
  display: inline-block;
  margin-left: 6px;
}
.marker-legend .mk.roam { border-top-color: #9333ea; }
.marker-legend .mk.warn { border-top-color: #f59e0b; }
.tl-axis {
  position: relative;
  height: 18px;
  margin-left: 0;
}
.tl-tick {
  position: absolute;
  transform: translateX(-50%);
  font-size: 10px;
  color: var(--wpa-muted);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  white-space: nowrap;
}
.tl-tick:first-child { transform: translateX(0); }
.tl-tick:last-child { transform: translateX(-100%); }
.tl-track {
  position: relative;
  height: 34px;
  border-radius: 5px;
  background: var(--wpa-sub);
  overflow: visible;
}
.tl-seg {
  position: absolute;
  top: 0;
  height: 100%;
  min-width: 2px;
  opacity: 0.85;
  cursor: pointer;
  border-radius: 2px;
}
.tl-seg:hover { opacity: 1; }
.tl-marker {
  position: absolute;
  top: -1px;
  transform: translateX(-50%);
  width: 0;
  height: 0;
  border-left: 5px solid transparent;
  border-right: 5px solid transparent;
  border-top: 9px solid #dc2626;
  z-index: 2;
  cursor: default;
}
.tl-marker.roam { border-top-color: #9333ea; }
.tl-marker.warn { border-top-color: #f59e0b; }
.tl-tooltip,
.chart-tooltip {
  position: absolute;
  z-index: 10;
  min-width: 230px;
  max-width: 320px;
  background: var(--wpa-card);
  border: 1px solid var(--wpa-border);
  border-radius: 8px;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.16);
  padding: 8px 10px;
  font-size: 11px;
  pointer-events: none;
}
.tt-title {
  font-weight: 600;
  font-size: 12px;
  margin-bottom: 4px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}
.tt-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  line-height: 1.7;
}
.tt-row span {
  color: var(--wpa-muted);
  flex: none;
}
.tt-row b {
  font-weight: 500;
  text-align: right;
  word-break: break-all;
}

/* RSSI 图表 */
.chart-box {
  position: relative;
  background: var(--wpa-card);
  border: 1px solid var(--wpa-border);
  border-radius: 8px;
  padding: 10px 12px 6px;
}
.chart-hint {
  margin-left: auto;
}
.rssi-svg {
  display: block;
  width: 100%;
  height: auto;
  min-height: 210px;
  user-select: none;
}
.grid-line {
  stroke: var(--wpa-border);
  stroke-width: 1;
  stroke-dasharray: 3 3;
}
.axis-text {
  fill: var(--wpa-muted);
  font-size: 10px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}
.marker-line {
  stroke-width: 1;
  stroke-dasharray: 3 3;
  opacity: 0.55;
}
.hover-line {
  stroke: var(--wpa-muted);
  stroke-width: 1;
  stroke-dasharray: 2 2;
}

/* 筛选与表格 */
.wpa-tabs {
  margin-top: 2px;
}
.filter-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}
.filter-count {
  font-size: 12px;
  color: var(--wpa-muted);
}
.pager-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 12px;
}
.event-msg {
  font-size: 12px;
  line-height: 1.5;
}
.ap-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.ap-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  display: inline-block;
  flex: none;
}
.neighbor-title {
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.neighbor-toggles {
  display: inline-flex;
  align-items: center;
  gap: 14px;
  font-weight: 400;
}
.table-hint {
  font-size: 12px;
  color: var(--wpa-muted);
  margin-top: 6px;
}

/* 原始日志 */
.raw-viewer {
  border: 1px solid var(--wpa-border);
  border-radius: 8px;
  background: var(--wpa-card);
  max-height: 560px;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 12px;
  line-height: 1.55;
}
.raw-line {
  display: flex;
  gap: 10px;
  padding: 0 10px;
  white-space: pre;
}
.raw-line:hover { background: var(--wpa-sub); }
.raw-line.is-target { background: rgba(250, 204, 21, 0.25); }
.raw-line.is-masked .raw-tx { color: var(--wpa-muted); font-style: italic; }
.raw-ln {
  flex: none;
  width: 48px;
  text-align: right;
  color: var(--wpa-muted);
  user-select: none;
}
.raw-tx { flex: 1; }
</style>