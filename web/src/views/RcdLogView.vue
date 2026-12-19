<template>
  <div
    class="rcd-view"
    @dragover.prevent="onDragOver"
    @dragleave="onDragLeave"
    @drop.prevent="onDrop"
  >
    <div class="rcd-toolbar">
      <n-select
        v-model:value="currentId"
        class="file-select"
        size="small"
        filterable
        :options="fileOptions"
        :loading="filesLoading"
        placeholder="选择 RCD 日志文件"
      />
      <n-button size="small" type="primary" :loading="uploading" @click="pickFile">
        上传 .hiklog
      </n-button>
      <n-button size="small" secondary :loading="filesLoading" @click="refreshFiles()">
        刷新
      </n-button>
      <n-popconfirm v-if="currentId" @positive-click="removeCurrent">
        <template #trigger>
          <n-button size="small" secondary type="error" :loading="deleting">
            删除当前
          </n-button>
        </template>
        确定删除该 RCD 日志文件吗？
      </n-popconfirm>
      <span class="toolbar-hint">支持 RCD 录制的 .hiklog 日志，可单选查看或拖拽上传</span>
      <input
        ref="fileInput"
        type="file"
        accept=".hiklog"
        multiple
        style="display: none"
        @change="onFileInputChange"
      />
    </div>

    <div v-if="!currentId" class="rcd-empty">
      <div class="empty-title">未选择 RCD 日志</div>
      <div class="empty-sub">上传或从上方选择一个 .hiklog 格式的 RCD 日志文件开始查看</div>
      <n-button type="primary" :loading="uploading" @click="pickFile">上传 .hiklog 文件</n-button>
    </div>

    <div v-else-if="infoError" class="rcd-empty error">
      <div class="empty-title">解析日志失败</div>
      <div class="empty-sub">{{ infoError }}</div>
      <n-button size="small" @click="loadCurrent(currentId)">重试</n-button>
    </div>

    <div v-else-if="infoLoading || !info" class="rcd-state">
      <n-spin size="large" />
      <span>正在解析 RCD 日志…</span>
    </div>

    <template v-else>
      <div class="rcd-tabs">
        <div class="tab-buttons">
          <button
            v-for="t in TABS"
            :key="t.key"
            class="tab-btn"
            :class="{ active: tab === t.key }"
            @click="setTab(t.key)"
          >
            {{ t.label }}
          </button>
        </div>
        <div class="file-summary">
          <span class="summary-name" :title="info.name">{{ info.name }}</span>
          <span class="summary-meta">{{ info.session }} · {{ info.duration.toFixed(3) }} s · {{ info.record_count }} 条记录</span>
        </div>
      </div>

      <!-- 概览 -->
      <div v-show="tab === 'overview'" class="panel">
        <div class="stat-grid">
          <div class="stat-card">
            <div class="stat-label">会话名</div>
            <div class="stat-value mono">{{ info.session || '—' }}</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">时间跨度</div>
            <div class="stat-value">{{ info.duration.toFixed(3) }} s</div>
            <div class="stat-sub">{{ info.date_start || '—' }} → {{ info.date_end || '—' }}</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">内部记录</div>
            <div class="stat-value">{{ info.record_count.toLocaleString() }}</div>
            <div class="stat-sub">{{ info.schema_count }} 个 topic</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">文件大小</div>
            <div class="stat-value">{{ formatBytes(info.size) }}</div>
            <div class="stat-sub">数据流 {{ formatBytes(info.stream_len) }}</div>
          </div>
        </div>

        <div class="overview-grid">
          <section class="card">
            <div class="card-title">版本信息</div>
            <table class="mini-table">
              <thead>
                <tr><th>项</th><th>值</th></tr>
              </thead>
              <tbody>
                <tr v-for="[k, v] in metaEntries" :key="k">
                  <td><code>{{ k }}</code></td>
                  <td class="wrap">{{ formatMetaValue(v) }}</td>
                </tr>
                <tr v-if="!metaEntries.length">
                  <td colspan="2" class="muted">无版本元数据</td>
                </tr>
              </tbody>
            </table>
          </section>

          <section class="card">
            <div class="card-title">文件结构</div>
            <div class="kv-grid">
              <div><span class="k">$AGV 记录</span><span class="v">{{ info.agv_records }}</span></div>
              <div><span class="k">数据块</span><span class="v">{{ info.data_chunks }}</span></div>
              <div><span class="k">数据流</span><span class="v">{{ info.stream_len.toLocaleString() }} B（未用 {{ info.stream_unused }} B）</span></div>
              <div>
                <span class="k">尾部截断</span>
                <span class="v">
                  <span class="chip" :class="{ warn: info.truncated_tail }">{{ info.truncated_tail ? '是' : '否' }}</span>
                  <span class="chip" :class="{ warn: info.tail_incomplete_record }">尾部残记录：{{ info.tail_incomplete_record ? '是' : '否' }}</span>
                </span>
              </div>
              <div><span class="k">时间戳范围</span><span class="v mono">{{ info.time_start_ms ?? '—' }} → {{ info.time_end_ms ?? '—' }}</span></div>
              <div><span class="k">墙钟起点</span><span class="v mono">{{ formatWallStart() }}</span></div>
            </div>

            <div class="card-title top-title">高频 Topic</div>
            <div class="top-topics">
              <button
                v-for="t in topTopics"
                :key="t.id"
                class="top-topic"
                :title="`点击查看 ${t.name} 数据`"
                @click="openTopic(t)"
              >
                <span class="tt-id">{{ t.id_hex }}</span>
                <span class="tt-name">{{ t.name }}</span>
                <span class="tt-count">{{ t.count }}</span>
              </button>
            </div>
          </section>
        </div>
      </div>

      <!-- 主题列表 -->
      <div v-show="tab === 'topics'" class="panel">
        <div class="panel-tools">
          <n-input
            v-model:value="topicQuery"
            size="small"
            clearable
            placeholder="搜索 topic 名称 / ID / 布局 / 字段名"
            class="search-input"
          />
          <span class="muted">共 {{ filteredTopics.length }} / {{ topics.length }} 个 topic，点击「查看数据」浏览记录</span>
        </div>
        <div class="table-wrap">
          <n-data-table
            size="small"
            :columns="topicColumns"
            :data="filteredTopics"
            :pagination="topicPagination"
            :row-key="(row) => row.id"
            :scroll-x="980"
            @update:page="onTopicPage"
            @update:page-size="onTopicPageSize"
          />
        </div>
      </div>

      <!-- 数据浏览 -->
      <div v-show="tab === 'data'" class="panel">
        <div class="panel-tools">
          <n-select
            v-model:value="activeTopicId"
            class="data-topic-select"
            size="small"
            filterable
            :options="dataTopicOptions"
            placeholder="选择 topic"
            @update:value="onSelectTopic"
          />
          <n-button size="small" secondary :disabled="activeTopicId == null" @click="exportCsv">
            导出 CSV
          </n-button>
          <label class="ctl">
            排序
            <select v-model="rowOrder" class="sel" @change="onOrderChange">
              <option value="asc">正序（最早在前）</option>
              <option value="desc">倒序（最新在前）</option>
            </select>
          </label>
          <span v-if="rowTopic" class="muted">
            共 {{ rowTotal.toLocaleString() }} 条记录 · {{ rowColumnsLabels.length }} 列
          </span>
        </div>

        <div v-if="activeTopicId == null" class="placeholder">请选择要查看的 topic</div>
        <template v-else>
          <div v-if="rowTopic" class="topic-detail">
            <div class="topic-detail-head">
              <span class="badge">{{ rowTopic.id_hex }}</span>
              <b>{{ rowTopic.name }}</b>
              <span class="muted">{{ rowTopic.size }} 字节</span>
              <code>{{ rowTopic.layout }}</code>
            </div>
            <div class="field-list">
              字段：<span v-for="f in rowTopic.fields" :key="f" class="chip">{{ f }}</span>
            </div>
          </div>
          <div class="table-wrap">
            <n-data-table
              remote
              size="small"
              :columns="rowColumns"
              :data="rowData"
              :loading="rowsLoading"
              :pagination="rowPagination"
              :row-key="(row) => row.__key"
              :scroll-x="rowScrollX"
              :max-height="620"
              @update:page="onRowPage"
              @update:page-size="onRowPageSize"
            />
          </div>
        </template>
      </div>

      <!-- 诊断摘要 -->
      <div v-show="tab === 'diagnose'" class="panel">
        <div v-if="diagnoseLoading" class="diag-state">
          <n-spin size="small" />
          <span>正在分析日志…</span>
        </div>
        <div v-else-if="diagnoseError" class="diag-state error">
          <span>{{ diagnoseError }}</span>
          <n-button size="tiny" secondary @click="retryDiagnose">重试</n-button>
        </div>
        <div v-else-if="diagnose" class="diag-stack">
          <section class="card">
            <div class="card-title">状态 / 告警</div>
            <div v-if="!diagnose.status.length && !diagnose.alarms.length" class="muted">未找到相关主题</div>
            <div v-for="st in diagnose.status" :key="'st-' + st.topic.id" class="sub-card">
              <div class="sub-title">
                <span class="badge">{{ st.topic.id_hex }}</span>
                <b>{{ st.topic.name }}</b>
                <span class="muted">共 {{ st.total }} 条</span>
              </div>
              <div class="table-scroll">
                <table class="mini-table">
                  <thead>
                    <tr>
                      <th>次数</th>
                      <th>时长 (s)</th>
                      <th>状态码 sta_cod</th>
                      <th>状态</th>
                      <th>原因码 rsn_cod</th>
                      <th>原因</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(s, i) in st.states" :key="i">
                      <td class="num">{{ s.count }}</td>
                      <td class="num">{{ s.duration_s.toFixed(2) }}</td>
                      <td><code>{{ s.sta_cod.join(', ') }}</code></td>
                      <td :class="{ warn: s.sta_str && s.sta_str.includes('等待') }">{{ s.sta_str || '—' }}</td>
                      <td><code>{{ s.rsn_cod.join(', ') }}</code></td>
                      <td>{{ s.rsn_str || '—' }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
            <div v-for="al in diagnose.alarms" :key="'al-' + al.topic.id" class="sub-card">
              <div class="sub-title">
                <span class="badge">{{ al.topic.id_hex }}</span>
                <b>{{ al.topic.name }}</b>
                <span class="muted">告警与残差 · 共 {{ al.total }} 条</span>
              </div>
              <div class="alarm-cols">
                <div>
                  <div class="mini-label">alarm0 / alarm1 组合分布</div>
                  <table class="mini-table">
                    <thead>
                      <tr><th>alarm0</th><th>alarm1</th><th>次数</th></tr>
                    </thead>
                    <tbody>
                      <tr v-for="(a, i) in al.alarms" :key="i">
                        <td>{{ a.alarm0 }}</td>
                        <td>{{ a.alarm1 }}</td>
                        <td class="num">{{ a.count }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <div>
                  <div class="mini-label">gsigm 残差范围</div>
                  <table class="mini-table">
                    <thead>
                      <tr><th>字段</th><th>最小</th><th>最大</th><th>均值</th></tr>
                    </thead>
                    <tbody>
                      <tr v-for="(v, k) in al.gsigm" :key="k">
                        <td><code>{{ k }}</code></td>
                        <td class="num">{{ v ? v.min : '—' }}</td>
                        <td class="num">{{ v ? v.max : '—' }}</td>
                        <td class="num">{{ v ? v.mean : '—' }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </section>

          <section class="card">
            <div class="card-title">定位观测输入 (flc_in_obv*)</div>
            <div v-if="!diagnose.observations.length" class="muted">未找到相关主题</div>
            <div class="obs-grid">
              <div v-for="ob in diagnose.observations" :key="'ob-' + ob.topic.id" class="sub-card">
                <div class="sub-title">
                  <span class="badge">{{ ob.topic.id_hex }}</span>
                  <b>{{ ob.topic.name }}</b>
                  <span class="muted">共 {{ ob.total }} 条</span>
                </div>
                <div class="kv-grid">
                  <div>
                    <span class="k">有效 / 无效</span>
                    <span class="v"><b>{{ ob.valid }}</b> / {{ ob.invalid }}</span>
                  </div>
                  <div>
                    <span class="k">来源 tag / gorl / porv</span>
                    <span class="v">
                      <template v-if="ob.tags.length">
                        <span v-for="(t, i) in ob.tags" :key="i" class="chip">
                          {{ t.tag }}/{{ t.gorl }}/{{ t.porv }} ×{{ t.count }}
                        </span>
                      </template>
                      <span v-else>—</span>
                    </span>
                  </div>
                  <div>
                    <span class="k">位姿取值数</span>
                    <span class="v">{{ ob.pose_unique }}</span>
                  </div>
                  <div>
                    <span class="k">最常见位姿 (x, y, θ)</span>
                    <span class="v">
                      <template v-if="ob.top_poses.length">
                        <span v-for="(p, i) in ob.top_poses" :key="i" class="chip">
                          ({{ p.x }}, {{ p.y }}, {{ p.theta }}) ×{{ p.count }}
                        </span>
                      </template>
                      <span v-else>—</span>
                    </span>
                  </div>
                  <div v-if="ob.last" class="span2">
                    <span class="k">末条</span>
                    <span class="v">
                      <span v-for="(v, k) in ob.last" :key="k" class="chip">
                        {{ k }}={{ formatValue(v) }}
                      </span>
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <section class="card">
            <div class="card-title">任务 / 决策快照</div>
            <div v-if="!diagnose.tasks.length" class="muted">未找到相关主题</div>
            <div v-for="(tk, ti) in diagnose.tasks" :key="'tk-' + ti" class="sub-card">
              <div class="sub-title">
                <span class="badge">{{ tk.topic.id_hex }}</span>
                <b>{{ tk.topic.name }}</b>
                <span class="muted">共 {{ tk.total }} 条 · 取值 {{ tk.unique }} 种 · {{ tk.topic.size }} 字节</span>
              </div>
              <div v-for="(sm, si) in tk.samples" :key="si" class="sample-row">
                <span class="sample-count">×{{ sm.count }}</span>
                <span v-for="c in sm.columns" :key="c.name" class="kv">
                  <span class="k">{{ c.name }}</span>
                  <span class="v">{{ formatValue(c.value) }}</span>
                </span>
                <span v-if="!sm.columns.length" class="muted">（非常量字段均为 0 / 空）</span>
              </div>
            </div>
          </section>

          <section class="card">
            <div class="card-title">运动 / 执行机构</div>
            <div v-if="!diagnose.motion.length" class="muted">未找到相关主题</div>
            <div class="motion-grid">
              <div v-for="(m, mi) in diagnose.motion" :key="'mo-' + mi" class="sub-card">
                <div class="sub-title">
                  <span class="badge">{{ m.topic.id_hex }}</span>
                  <b>{{ m.topic.name }}</b>
                  <span class="muted">共 {{ m.total }} 条</span>
                </div>
                <table v-if="m.kind === 'odom'" class="mini-table">
                  <thead>
                    <tr><th>字段</th><th>首条</th><th>末条</th></tr>
                  </thead>
                  <tbody>
                    <tr v-for="(v, k) in m.first" :key="k">
                      <td><code>{{ k }}</code></td>
                      <td class="num">{{ formatValue(v) }}</td>
                      <td class="num">{{ formatValue(m.last[k]) }}</td>
                    </tr>
                  </tbody>
                </table>
                <table v-else class="mini-table">
                  <thead>
                    <tr><th>电机</th><th>实际速度</th><th>目标速度</th><th>受控</th></tr>
                  </thead>
                  <tbody>
                    <tr v-for="(mo, i) in m.motors" :key="i">
                      <td>motor[{{ i }}]</td>
                      <td class="num">{{ formatValue(mo.actual_velocity) }}</td>
                      <td class="num">{{ formatValue(mo.target_velocity) }}</td>
                      <td class="num">{{ formatValue(mo.b_under_ctrl) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </section>

          <section class="card">
            <div class="card-title">各模块运行态 / 错误码</div>
            <div v-if="!diagnose.modules.length" class="muted">未找到相关主题</div>
            <div v-else class="table-scroll">
              <table class="mini-table">
                <thead>
                  <tr><th>Topic</th><th>记录数</th><th>运行态</th><th>错误码</th></tr>
                </thead>
                <tbody>
                  <tr v-for="(m, i) in diagnose.modules" :key="i">
                    <td>
                      <span class="badge">{{ m.topic.id_hex }}</span>
                      {{ m.topic.name }}
                    </td>
                    <td class="num">{{ m.total }}</td>
                    <td>
                      <span v-for="(s, j) in m.states" :key="j" class="chip">
                        {{ m.state_field }}={{ formatValue(s.value) }} ×{{ s.count }}
                      </span>
                    </td>
                    <td>
                      <span v-for="(e, j) in m.errors" :key="j" class="chip">
                        {{ m.error_field }}={{ formatValue(e.value) }} ×{{ e.count }}
                      </span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </div>
      </div>
    </template>

    <div v-if="draggingOver" class="drop-mask">
      <div class="drop-mask-inner">松开上传 RCD 日志</div>
    </div>
  </div>
</template>

<script setup>
import axios from 'axios'
import { NButton, NDataTable, NInput, NPopconfirm, NSelect, NSpin, useMessage } from 'naive-ui'
import { computed, h, onMounted, ref, watch } from 'vue'
import {
  deleteRcdFile,
  loadRcdFiles,
  rcdFiles,
  rcdFilesLoading,
  uploadRcdFile,
} from '@/composables/rcdFiles'
import { formatBytes } from '@/composables/hkMapCanvas'

const TABS = [
  { key: 'overview', label: '概览' },
  { key: 'topics', label: '主题列表' },
  { key: 'data', label: '数据浏览' },
  { key: 'diagnose', label: '诊断摘要' },
]

const message = useMessage()

const currentId = ref(null)
const uploading = ref(false)
const deleting = ref(false)
const draggingOver = ref(false)
const fileInput = ref(null)
const filesLoading = rcdFilesLoading

const tab = ref('overview')
const info = ref(null)
const infoLoading = ref(false)
const infoError = ref('')
const topics = ref([])
const topicQuery = ref('')
const topicPage = ref(1)
const topicPageSize = ref(15)

const activeTopicId = ref(null)
const rowOrder = ref('asc')
const rowTopic = ref(null)
const rowColumnsLabels = ref([])
const rowData = ref([])
const rowTotal = ref(0)
const rowPage = ref(1)
const rowPageSize = ref(50)
const rowsLoading = ref(false)

const diagnose = ref(null)
const diagnoseLoading = ref(false)
const diagnoseError = ref('')

let infoToken = 0
let rowsToken = 0
let diagnoseToken = 0

const fileOptions = computed(() =>
  rcdFiles.value.map((f) => ({
    label: `${f.name}（${formatBytes(f.size)}）`,
    value: f.id,
  })),
)

const metaEntries = computed(() => {
  const meta = info.value?.meta || {}
  return Object.keys(meta)
    .sort()
    .map((k) => [k, meta[k]])
})

const topTopics = computed(() => topics.value.slice(0, 10))

const filteredTopics = computed(() => {
  const q = topicQuery.value.trim().toLowerCase()
  if (!q) return topics.value
  return topics.value.filter((t) => {
    const hay = `${t.name} ${t.id_hex} ${t.layout} ${t.fields.join(',')} ${t.labels.join(',')}`.toLowerCase()
    return hay.includes(q)
  })
})

const topicPagination = computed(() => ({
  page: topicPage.value,
  pageSize: topicPageSize.value,
  itemCount: filteredTopics.value.length,
  showSizePicker: true,
  pageSizes: [15, 30, 50],
}))

const dataTopicOptions = computed(() =>
  topics.value.map((t) => ({
    label: `${t.id_hex}  ${t.name}  (${t.count})`,
    value: t.id,
  })),
)

const rowPagination = computed(() => ({
  page: rowPage.value,
  pageSize: rowPageSize.value,
  itemCount: rowTotal.value,
  showSizePicker: true,
  pageSizes: [50, 100, 200],
}))

const rowScrollX = computed(
  () =>
    Math.max(
      900,
      74 + 88 + (info.value?.wall_start_ms != null ? 108 : 0) + rowColumnsLabels.value.length * 140,
    ),
)

const topicColumns = computed(() => [
  {
    title: 'ID',
    key: 'id_hex',
    width: 82,
    render: (row) => h('code', row.id_hex),
  },
  {
    title: '名称',
    key: 'name',
    width: 190,
    ellipsis: { tooltip: true },
    render: (row) =>
      h(
        'span',
        {
          class: 'topic-link',
          onClick: () => openTopic(row),
        },
        row.name,
      ),
  },
  {
    title: '记录数',
    key: 'count',
    width: 88,
    align: 'right',
    sorter: (a, b) => a.count - b.count,
  },
  {
    title: '字节',
    key: 'size',
    width: 68,
    align: 'right',
  },
  {
    title: '布局',
    key: 'layout',
    width: 210,
    ellipsis: { tooltip: true },
    render: (row) => h('code', row.layout),
  },
  {
    title: '字段',
    key: 'fields',
    ellipsis: { tooltip: true },
    render: (row) => row.fields.join(', '),
  },
  {
    title: '',
    key: 'action',
    width: 86,
    render: (row) =>
      h(
        NButton,
        {
          size: 'tiny',
          secondary: true,
          type: 'primary',
          onClick: () => openTopic(row),
        },
        { default: () => '查看数据' },
      ),
  },
])

const rowColumns = computed(() => {
  const cols = [
    { title: '#', key: '__index', width: 74, fixed: 'left', align: 'right' },
    { title: 't (s)', key: '__t', width: 88, fixed: 'left', align: 'right' },
  ]
  if (info.value?.wall_start_ms != null) {
    cols.push({ title: '墙钟', key: '__wall', width: 108, fixed: 'left' })
  }
  rowColumnsLabels.value.forEach((label, i) => {
    cols.push({
      title: label,
      key: 'c' + i,
      minWidth: Math.max(96, Math.min(240, label.length * 9)),
      ellipsis: { tooltip: true },
    })
  })
  return cols
})

function formatValue(v) {
  if (v === null || v === undefined) return ''
  if (typeof v === 'number') {
    if (!Number.isFinite(v)) return ''
    if (Number.isInteger(v)) return String(v)
    const a = Math.abs(v)
    if (a >= 100000) return v.toFixed(3).replace(/\.?0+$/, '')
    if (a >= 1) return parseFloat(v.toFixed(4)).toString()
    return parseFloat(v.toPrecision(4)).toString()
  }
  return String(v)
}

function formatMetaValue(v) {
  if (v && typeof v === 'object') return JSON.stringify(v)
  return v == null ? '' : String(v)
}

function fmtFullTime(ms) {
  if (ms == null || !Number.isFinite(ms)) return '—'
  const d = new Date(ms)
  const p = (x, n = 2) => String(x).padStart(n, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(
    d.getMinutes(),
  )}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`
}

function fmtWallOffset(t, withMs = true) {
  const start = info.value?.wall_start_ms
  if (start == null || t == null) return ''
  const d = new Date(start + t * 1000)
  const p = (x, n = 2) => String(x).padStart(n, '0')
  const base = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
  return withMs ? `${base}.${p(d.getMilliseconds(), 3)}` : base
}

function formatWallStart() {
  const start = info.value?.wall_start_ms
  if (start == null) return '—'
  return `${fmtFullTime(start)}（会话内相对 0s）`
}

function setTab(key) {
  tab.value = key
  if (key === 'diagnose') loadDiagnose()
}

function pickFile() {
  fileInput.value?.click()
}

function onFileInputChange(e) {
  const list = Array.from(e.target.files || [])
  e.target.value = ''
  if (list.length) uploadFiles(list)
}

async function uploadFiles(list) {
  const files = Array.from(list || []).filter((f) => f && f.name.toLowerCase().endsWith('.hiklog'))
  if (!files.length) {
    message.error('只支持 .hiklog 格式的 RCD 日志文件')
    return
  }
  uploading.value = true
  try {
    for (const file of files) {
      try {
        const data = await uploadRcdFile(file)
        if (data.duplicated) message.info(`相同文件已存在：${data.name}`)
        else message.success(`上传成功：${data.name}`)
        await loadRcdFiles()
        currentId.value = data.id
      } catch (e) {
        message.error(`上传失败 ${file.name}：${e.response?.data?.detail || e.message}`)
      }
    }
  } finally {
    uploading.value = false
  }
}

async function refreshFiles(initial = false) {
  try {
    await loadRcdFiles()
    const exist = new Set(rcdFiles.value.map((f) => f.id))
    if (currentId.value && !exist.has(currentId.value)) currentId.value = null
    if (!currentId.value && rcdFiles.value.length) {
      let pick = null
      if (initial) {
        try {
          const saved = localStorage.getItem('rcd_sel_id')
          if (saved && exist.has(saved)) pick = saved
        } catch {
          /* ignore */
        }
      }
      currentId.value = pick || rcdFiles.value[0].id
    }
  } catch (e) {
    message.error(`获取 RCD 日志列表失败：${e.response?.data?.detail || e.message}`)
  }
}

async function removeCurrent() {
  const id = currentId.value
  if (!id) return
  deleting.value = true
  try {
    await deleteRcdFile(id)
    message.success('已删除')
    currentId.value = null
    await loadRcdFiles()
    if (rcdFiles.value.length) currentId.value = rcdFiles.value[0].id
  } catch (e) {
    message.error(`删除失败：${e.response?.data?.detail || e.message}`)
  } finally {
    deleting.value = false
  }
}

function resetDetail() {
  infoToken++
  rowsToken++
  diagnoseToken++
  info.value = null
  infoError.value = ''
  infoLoading.value = false
  topics.value = []
  topicQuery.value = ''
  topicPage.value = 1
  activeTopicId.value = null
  rowOrder.value = 'asc'
  rowTopic.value = null
  rowColumnsLabels.value = []
  rowData.value = []
  rowTotal.value = 0
  rowPage.value = 1
  rowsLoading.value = false
  diagnose.value = null
  diagnoseError.value = ''
  diagnoseLoading.value = false
}

async function loadCurrent(id) {
  resetDetail()
  if (!id) return
  const token = ++infoToken
  infoLoading.value = true
  try {
    const [infoRes, topicsRes] = await Promise.all([
      axios.get(`/rcd/${encodeURIComponent(id)}/info`),
      axios.get(`/rcd/${encodeURIComponent(id)}/topics`),
    ])
    if (token !== infoToken) return
    info.value = infoRes.data
    topics.value = topicsRes.data.topics || []
    infoLoading.value = false
    if (topics.value.length) {
      activeTopicId.value = topics.value[0].id
      loadRows()
    }
    if (tab.value === 'diagnose') loadDiagnose()
  } catch (e) {
    if (token !== infoToken) return
    infoError.value = e.response?.data?.detail || `加载失败：${e.message}`
    infoLoading.value = false
  }
}

function openTopic(topic) {
  activeTopicId.value = topic.id
  tab.value = 'data'
  rowPage.value = 1
  loadRows()
}

function onSelectTopic() {
  rowPage.value = 1
  loadRows()
}

function onOrderChange() {
  rowPage.value = 1
  loadRows()
}

function onRowPage(page) {
  rowPage.value = page
  loadRows()
}

function onRowPageSize(size) {
  rowPageSize.value = size
  rowPage.value = 1
  loadRows()
}

function onTopicPage(page) {
  topicPage.value = page
}

function onTopicPageSize(size) {
  topicPageSize.value = size
  topicPage.value = 1
}

watch(topicQuery, () => {
  topicPage.value = 1
})

async function loadRows() {
  const id = currentId.value
  const sid = activeTopicId.value
  if (!id || sid == null) {
    rowData.value = []
    rowTotal.value = 0
    rowTopic.value = null
    return
  }
  const token = ++rowsToken
  rowsLoading.value = true
  try {
    const { data } = await axios.get(
      `/rcd/${encodeURIComponent(id)}/topics/${encodeURIComponent(sid)}/rows`,
      {
        params: {
          offset: (rowPage.value - 1) * rowPageSize.value,
          limit: rowPageSize.value,
          order: rowOrder.value,
        },
      },
    )
    if (token !== rowsToken) return
    rowTopic.value = data.topic
    rowColumnsLabels.value = data.columns || []
    rowTotal.value = data.total || 0
    const hasWall = info.value?.wall_start_ms != null
    rowData.value = (data.rows || []).map((r, idx) => {
      const obj = {
        __key: `${r.index}-${idx}`,
        __index: r.index,
        __t: r.t == null ? '' : r.t.toFixed(3),
        __wall: hasWall && r.t != null ? fmtWallOffset(r.t) : '',
      }
      ;(r.values || []).forEach((v, i) => {
        obj['c' + i] = formatValue(v)
      })
      return obj
    })
  } catch (e) {
    if (token !== rowsToken) return
    message.error(`加载数据失败：${e.response?.data?.detail || e.message}`)
    rowData.value = []
    rowTotal.value = 0
  } finally {
    if (token === rowsToken) rowsLoading.value = false
  }
}

function exportCsv() {
  const id = currentId.value
  const sid = activeTopicId.value
  if (!id || sid == null) return
  const a = document.createElement('a')
  a.href = `/api/rcd/${encodeURIComponent(id)}/topics/${encodeURIComponent(sid)}/export`
  a.download = ''
  document.body.appendChild(a)
  a.click()
  a.remove()
}

async function loadDiagnose(force = false) {
  const id = currentId.value
  if (!id) return
  if (!force && (diagnose.value || diagnoseLoading.value)) return
  const token = ++diagnoseToken
  diagnoseLoading.value = true
  diagnoseError.value = ''
  try {
    const { data } = await axios.get(`/rcd/${encodeURIComponent(id)}/diagnose`, { timeout: 0 })
    if (token !== diagnoseToken) return
    diagnose.value = data
  } catch (e) {
    if (token !== diagnoseToken) return
    diagnoseError.value = e.response?.data?.detail || `分析失败：${e.message}`
  } finally {
    if (token === diagnoseToken) diagnoseLoading.value = false
  }
}

function retryDiagnose() {
  diagnose.value = null
  loadDiagnose(true)
}

function onDragOver(e) {
  if (e.dataTransfer?.types?.includes('Files')) draggingOver.value = true
}

function onDragLeave(e) {
  if (!e.currentTarget?.contains(e.relatedTarget)) draggingOver.value = false
}

function onDrop(e) {
  draggingOver.value = false
  const list = Array.from(e.dataTransfer?.files || [])
  if (list.length) uploadFiles(list)
}

watch(currentId, (id) => {
  if (id) {
    try {
      localStorage.setItem('rcd_sel_id', id)
    } catch {
      /* ignore */
    }
  }
  loadCurrent(id)
})

onMounted(() => {
  refreshFiles(true)
})
</script>

<style scoped>
.rcd-view {
  --rcd-border: #e3e6ec;
  --rcd-muted: #6b7280;
  --rcd-card: #ffffff;
  --rcd-sub: #f6f7f9;
  --rcd-accent: #18a058;
  padding: 5px 6px 12px;
  color: inherit;
}

[data-theme='dark'] .rcd-view {
  --rcd-border: rgba(255, 255, 255, 0.12);
  --rcd-muted: rgba(255, 255, 255, 0.55);
  --rcd-card: #1c2029;
  --rcd-sub: #232833;
}

.rcd-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.file-select {
  width: 380px;
  max-width: 100%;
}

.rcd-toolbar :deep(.n-button) {
  padding: 0 8px;
  font-size: 12.5px;
}

.toolbar-hint {
  color: var(--rcd-muted);
  font-size: 12px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}

.rcd-empty,
.rcd-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 420px;
  border: 1px dashed var(--rcd-border);
  border-radius: 12px;
  background: var(--rcd-card);
  color: var(--rcd-muted);
  text-align: center;
  padding: 24px;
}

.rcd-empty.error .empty-title {
  color: #e5484d;
}

.empty-title {
  font-size: 16px;
  font-weight: 600;
}

.empty-sub {
  font-size: 13px;
  max-width: 560px;
  word-break: break-all;
}

.rcd-tabs {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.tab-buttons {
  display: inline-flex;
  flex-shrink: 0;
  padding: 2px;
  border-radius: 9px;
  border: 1px solid var(--rcd-border);
  background: var(--rcd-card);
  gap: 2px;
}

.tab-btn {
  border: none;
  background: transparent;
  color: var(--rcd-muted);
  font-size: 12.5px;
  padding: 4px 11px;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
  font-family: inherit;
  white-space: nowrap;
}

.tab-btn:hover {
  color: var(--rcd-accent);
}

.tab-btn.active {
  background: rgba(24, 160, 88, 0.14);
  color: var(--rcd-accent);
  font-weight: 600;
}

.file-summary {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  overflow: hidden;
}

.summary-name {
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 360px;
}

.summary-meta {
  color: var(--rcd-muted);
  font-size: 12px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.stat-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.stat-card {
  border: 1px solid var(--rcd-border);
  border-radius: 10px;
  background: var(--rcd-card);
  padding: 10px 12px;
  min-width: 0;
}

.stat-label {
  font-size: 12px;
  color: var(--rcd-muted);
  margin-bottom: 2px;
}

.stat-value {
  font-size: 19px;
  font-weight: 600;
  word-break: break-all;
}

.stat-sub {
  font-size: 11.5px;
  color: var(--rcd-muted);
  margin-top: 2px;
  word-break: break-all;
}

.mono {
  font-variant-numeric: tabular-nums;
  font-family: ui-monospace, SFMono-Regular, Consolas, 'Liberation Mono', monospace;
}

.overview-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 10px;
  align-items: start;
}

.card {
  border: 1px solid var(--rcd-border);
  border-radius: 10px;
  background: var(--rcd-card);
  padding: 10px 12px 12px;
  min-width: 0;
}

.card-title {
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 8px;
}

.top-title {
  margin-top: 14px;
}

.sub-card {
  border: 1px solid var(--rcd-border);
  border-radius: 8px;
  background: var(--rcd-sub);
  padding: 8px 10px;
  min-width: 0;
}

.sub-card + .sub-card {
  margin-top: 8px;
}

.sub-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12.5px;
  margin-bottom: 6px;
}

.badge {
  display: inline-block;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11px;
  padding: 0 5px;
  line-height: 17px;
  border-radius: 4px;
  background: rgba(24, 160, 88, 0.14);
  color: var(--rcd-accent);
}

.muted {
  color: var(--rcd-muted);
  font-size: 12px;
}

.mini-label {
  font-size: 12px;
  color: var(--rcd-muted);
  margin: 2px 0 4px;
}

.mini-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.mini-table th,
.mini-table td {
  padding: 4px 8px;
  border-bottom: 1px solid var(--rcd-border);
  text-align: left;
  vertical-align: top;
}

.mini-table th {
  color: var(--rcd-muted);
  font-weight: 500;
  white-space: nowrap;
}

.mini-table tr:last-child td {
  border-bottom: none;
}

.mini-table td.num,
.mini-table th.num {
  text-align: right;
  white-space: nowrap;
}

.mini-table td.warn {
  color: #d97706;
  font-weight: 600;
}

.mini-table td.wrap {
  word-break: break-all;
}

code {
  font-family: ui-monospace, SFMono-Regular, Consolas, 'Liberation Mono', monospace;
  font-size: 11.5px;
}

.chip {
  display: inline-block;
  padding: 0 6px;
  line-height: 19px;
  margin: 1px 4px 1px 0;
  border-radius: 4px;
  background: rgba(127, 127, 127, 0.12);
  font-size: 11.5px;
  white-space: nowrap;
}

.chip.warn {
  color: #d97706;
  background: rgba(217, 119, 6, 0.14);
}

.kv-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 4px;
  font-size: 12px;
}

.kv-grid > div {
  display: flex;
  gap: 8px;
  align-items: baseline;
}

.kv-grid .k {
  flex: 0 0 122px;
  color: var(--rcd-muted);
}

.kv-grid .v {
  flex: 1 1 auto;
  min-width: 0;
  word-break: break-all;
}

.top-topics {
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 240px;
  overflow: auto;
}

.top-topic {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 4px 6px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font-family: inherit;
  font-size: 12px;
  cursor: pointer;
  text-align: left;
}

.top-topic:hover {
  background: rgba(24, 160, 88, 0.1);
}

.tt-id {
  width: 62px;
  flex-shrink: 0;
  color: var(--rcd-muted);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.tt-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tt-count {
  flex-shrink: 0;
  color: var(--rcd-accent);
  font-variant-numeric: tabular-nums;
}

.panel-tools {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.search-input {
  max-width: 340px;
  flex: 1 1 220px;
}

.data-topic-select {
  width: 380px;
  max-width: 100%;
}

.ctl {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--rcd-muted);
  font-size: 12.5px;
  white-space: nowrap;
}

.sel {
  background: var(--rcd-card);
  color: inherit;
  border: 1px solid var(--rcd-border);
  border-radius: 6px;
  padding: 3px 6px;
  font-size: 12.5px;
}

.table-wrap {
  border: 1px solid var(--rcd-border);
  border-radius: 10px;
  background: var(--rcd-card);
  overflow: hidden;
}

.topic-link {
  color: var(--rcd-accent);
  cursor: pointer;
}

.topic-link:hover {
  text-decoration: underline;
}

.placeholder {
  padding: 36px 16px;
  text-align: center;
  color: var(--rcd-muted);
  font-size: 13px;
  border: 1px dashed var(--rcd-border);
  border-radius: 10px;
  background: var(--rcd-card);
}

.topic-detail {
  border: 1px solid var(--rcd-border);
  border-radius: 10px;
  background: var(--rcd-card);
  padding: 8px 10px;
  font-size: 12.5px;
}

.topic-detail-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.field-list {
  margin-top: 4px;
  color: var(--rcd-muted);
  font-size: 12px;
  line-height: 1.9;
  word-break: break-all;
}

.table-scroll {
  overflow-x: auto;
}

.alarm-cols {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.obs-grid,
.motion-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.obs-grid .sub-card + .sub-card,
.motion-grid .sub-card + .sub-card {
  margin-top: 0;
}

.obs-grid .span2 {
  grid-column: 1 / -1;
}

.sample-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
  padding: 3px 0;
  font-size: 12px;
}

.sample-count {
  color: var(--rcd-muted);
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}

.kv {
  display: inline-flex;
  align-items: center;
  border-radius: 4px;
  overflow: hidden;
  font-size: 11.5px;
  line-height: 19px;
  white-space: nowrap;
}

.kv .k {
  padding: 0 5px;
  background: rgba(127, 127, 127, 0.14);
  color: var(--rcd-muted);
}

.kv .v {
  padding: 0 5px;
  background: rgba(24, 160, 88, 0.12);
}

.diag-stack {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.diag-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 200px;
  color: var(--rcd-muted);
  font-size: 13px;
}

.diag-state.error {
  color: #e5484d;
}

.drop-mask {
  position: fixed;
  inset: 0;
  z-index: 2000;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(24, 160, 88, 0.14);
  backdrop-filter: blur(2px);
  pointer-events: none;
}

.drop-mask-inner {
  padding: 28px 42px;
  border-radius: 16px;
  border: 2px dashed var(--rcd-accent);
  background: var(--rcd-card);
  color: var(--rcd-accent);
  font-size: 18px;
  font-weight: 600;
}

@media (max-width: 960px) {
  .stat-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .overview-grid,
  .alarm-cols,
  .obs-grid,
  .motion-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 720px) {
  .file-select,
  .data-topic-select {
    width: 100%;
  }
  .toolbar-hint,
  .summary-meta {
    display: none;
  }
  .summary-name {
    max-width: none;
  }
  .stat-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .kv-grid .k {
    flex-basis: 96px;
  }
}
</style>