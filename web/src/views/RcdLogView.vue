<template>
  <div
    class="rcd-view"
    @dragover.prevent="onDragOver"
    @dragleave="onDragLeave"
    @drop.prevent="onDrop"
  >
    <div class="rcd-toolbar">
      <n-select
        v-model:value="selectedId"
        class="file-select"
        size="small"
        filterable
        :options="fileOptions"
        :loading="filesLoading"
        placeholder="选择 RCD 日志文件"
      />
      <n-button
        size="small"
        type="primary"
        :disabled="!selectedId"
        @click="loadSelected"
      >
        加载
      </n-button>
      <n-button size="small" secondary :loading="uploading" @click="pickFile">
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
      <div class="empty-sub">
        从上方选择日志后点击「加载」查看，或上传 / 拖拽 .hiklog 格式的 RCD 日志文件
      </div>
      <div v-if="rcdFiles.length" class="quick-pick">
        <div class="quick-pick-title">已有日志（点击加载）</div>
        <div class="quick-pick-list">
          <button
            v-for="f in rcdFiles.slice(0, 12)"
            :key="f.id"
            type="button"
            class="quick-pick-item"
            @click="loadFileById(f.id)"
          >
            <span class="quick-pick-name">{{ f.name }}</span>
            <span class="quick-pick-meta">{{ [f.source_label, formatBytes(f.size)].filter(Boolean).join(' · ') }}</span>
          </button>
        </div>
      </div>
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

      <!-- 状态时间线 -->
      <div v-show="tab === 'timeline'" class="panel">
        <div class="card tl-overview-bar">
          <div class="tl-overview-main">
            <template v-if="timelineLoaded">
              <span class="tl-overview-item"><b>{{ fmtDuration(timelineData.duration) }}</b><span class="muted">日志时长</span></span>
              <span class="muted">·</span>
              <span class="tl-overview-item">{{ timelineData.modules.length }} 个模块 · {{ timelineData.lanes_total }} 个状态字段</span>
              <span class="muted">·</span>
              <span v-if="!timelineSummary.groups" class="ok-text">未发现告警或错误</span>
              <template v-else>
                <span v-if="timelineSummary.errorGroups" class="sev-text error">错误 {{ timelineSummary.errorGroups }} 类（{{ timelineSummary.errorCount }} 次）</span>
                <span v-if="timelineSummary.alarmGroups" class="sev-text alarm">告警 {{ timelineSummary.alarmGroups }} 类（{{ timelineSummary.alarmCount }} 次）</span>
              </template>
            </template>
            <span v-else-if="!timelineError" class="muted">正在分析状态变化…</span>
          </div>
          <div class="panel-tools">
            <div class="seg-pills">
              <button
                v-for="opt in TL_LEVEL_FILTERS"
                :key="opt.value"
                type="button"
                :class="{ active: tlLevelFilter === opt.value }"
                @click="onTimelineLevelFilter(opt.value)"
              >
                {{ opt.label }}
              </button>
            </div>
            <n-select
              v-model:value="tlModule"
              size="small"
              class="tl-select tl-module"
              clearable
              filterable
              placeholder="全部模块"
              :options="timelineModuleOptions"
              @update:value="onTimelineFilterChange"
            />
            <n-input
              v-model:value="tlKeyword"
              size="small"
              clearable
              placeholder="搜索字段 / 状态含义"
              class="search-input"
            />
            <n-button size="small" secondary :loading="timelineLoading" @click="loadTimeline(true)">
              刷新
            </n-button>
          </div>
        </div>
        <div v-if="timelineError" class="diag-state error">
          <span>{{ timelineError }}</span>
          <n-button size="tiny" secondary @click="loadTimeline(true)">重试</n-button>
        </div>
        <div v-else-if="timelineLoading && !timelineLoaded" class="diag-state">
          <n-spin size="small" />
          <span>正在分析状态变化…</span>
        </div>
        <template v-else>
          <section class="card tl-alerts-card">
            <div class="card-head-row">
              <div class="card-title">异常与告警</div>
              <span v-if="filteredAlertGroups.length" class="muted">
                共 {{ filteredAlertGroups.length }} 类，点击可定位到时间线
              </span>
            </div>
            <div v-if="!filteredAlertGroups.length" class="tl-all-clear">
              <span class="ok-dot"></span>
              {{ tlLevelFilter === 'all' && !tlModule && !tlKeyword.trim() ? '整段日志未发现告警或错误' : '当前筛选条件下没有告警或错误' }}
            </div>
            <div v-else class="alert-group-list">
              <button
                v-for="g in filteredAlertGroups"
                :key="alertGroupKey(g)"
                type="button"
                class="alert-group"
                :class="['lv-' + g.level, { active: tlFocus && tlFocus.key === alertGroupKey(g) }]"
                @click="focusAlertGroup(g)"
              >
                <div class="ag-head">
                  <span class="sev-tag" :class="g.level">{{ g.level === 'error' ? '错误' : '告警' }}</span>
                  <span class="ag-time">{{ fmtWallOffset(g.first_t) || fmtRelTime(g.first_t) }}</span>
                  <span class="ag-duration">
                    {{ g.count > 1 ? '累计' : '持续' }} {{ fmtDuration(g.total_duration) }}<template v-if="g.count > 1"> · 共 {{ g.count }} 次</template>
                  </span>
                  <span class="ag-module">{{ g.module }}</span>
                </div>
                <div class="ag-title">{{ g.tip }}</div>
                <div class="ag-desc">{{ g.text }}</div>
                <div v-if="g.advice" class="ag-advice">排查建议：{{ g.advice }}</div>
                <div v-if="g.count > 1" class="ag-occs">
                  <span
                    v-for="(o, oi) in g.occurrences.slice(0, 8)"
                    :key="oi"
                    class="occ-chip"
                    @click.stop="focusAlertOccurrence(g, o)"
                  >
                    {{ fmtRelTime(o.t) }} · {{ fmtDuration(o.duration) }}
                  </span>
                  <span v-if="g.count > 8" class="muted">等 {{ g.count }} 次</span>
                </div>
              </button>
            </div>
          </section>

          <section class="card tl-lanes-card">
            <div class="card-head-row">
              <div class="card-title">状态时间线</div>
              <div class="tl-legend">
                <span><i class="lg normal"></i>正常</span>
                <span><i class="lg alarm"></i>告警</span>
                <span><i class="lg error"></i>错误</span>
              </div>
              <div class="tl-lane-controls">
                <label class="ctl">
                  <input v-model="tlOnlyAlertLanes" type="checkbox" />
                  仅看含告警字段
                </label>
                <button
                  v-if="visibleTimelineLanes.length > tlLaneLimit"
                  type="button"
                  class="link-btn"
                  @click="tlShowAllLanes = !tlShowAllLanes"
                >
                  {{ tlShowAllLanes ? '收起' : '展开全部 ' + visibleTimelineLanes.length + ' 个字段' }}
                </button>
              </div>
            </div>
            <div v-if="tlSelected" class="tl-selected">
              <span class="chip">{{ tlSelected.lane.module }}</span>
              <b>{{ tlSelected.lane.tip }}</b>
              <span :class="'sel-text lv-' + tlSelected.seg.level">{{ tlSelected.seg.text }}</span>
              <span class="muted">
                {{ fmtRelTime(tlSelected.seg.start) }} → {{ fmtRelTime(tlSelected.seg.end) }} · 持续
                {{ fmtDuration(tlSelected.seg.end - tlSelected.seg.start) }}
              </span>
              <n-button
                size="tiny"
                secondary
                type="primary"
                @click="openTimelineTopic({ topic_id: tlSelected.lane.topic_id })"
              >
                查看原始数据
              </n-button>
            </div>
            <div v-if="!displayTimelineLanes.length" class="placeholder">
              当前筛选条件下没有可显示的状态字段
            </div>
            <RcdTimeline
              v-else
              :lanes="displayTimelineLanes"
              :duration="timelineDuration"
              :wall-start-ms="info?.wall_start_ms ?? null"
              :focus="tlFocus"
              :selected="tlSelected"
              @select="onTimelineSelect"
            />
          </section>
        </template>
      </div>

      <!-- 设备检查（按《RCD 日志解析说明书》） -->
      <div v-show="tab === 'checks'" class="panel">
        <div class="card">
          <div class="card-head-row">
            <div class="card-title">说明书自检</div>
            <span v-if="checksData" class="muted">
              {{ checksData.source }}
              <template v-if="checksData.summary">
                · 错误 {{ checksData.summary.error }} · 告警 {{ checksData.summary.alarm }} · 提示 {{ checksData.summary.info }}
              </template>
            </span>
            <n-button size="small" secondary :loading="checksLoading" @click="loadChecks(true)">重新检查</n-button>
          </div>
          <div v-if="checksError" class="diag-state error">
            <span>{{ checksError }}</span>
            <n-button size="tiny" secondary @click="loadChecks(true)">重试</n-button>
          </div>
          <div v-else-if="checksLoading && !checksData" class="diag-state">
            <n-spin size="small" />
            <span>正在按说明书检查设备状态…</span>
          </div>
          <template v-else-if="checksData">
            <div v-if="!checksData.findings?.length" class="tl-all-clear">
              <span class="ok-dot"></span>未发现异常项
            </div>
            <section
              v-for="sec in checksData.sections.filter((s) => s.available)"
              :key="sec.key"
              class="manual-check-section"
            >
              <div class="card-title top-title">
                {{ sec.title }}
                <span class="muted manual-check-summary">{{ sec.summary }}</span>
              </div>
              <div v-if="!sec.findings?.length" class="muted">本模块未发现异常</div>
              <ul v-else class="manual-check-list">
                <li v-for="(f, fi) in sec.findings" :key="fi" class="manual-check-item">
                  <div class="manual-check-head">
                    <span class="sev-tag" :class="f.level === 'error' ? 'error' : f.level === 'alarm' ? 'alarm' : 'normal'">
                      {{ f.level === 'error' ? '错误' : f.level === 'alarm' ? '告警' : '提示' }}
                    </span>
                    <b>{{ f.title }}</b>
                    <span v-if="f.topic" class="muted">{{ f.topic }}{{ f.field ? '.' + f.field : '' }}</span>
                    <span v-if="fmtWallOffset(f.t) || fmtRelTime(f.t)" class="muted">{{ fmtWallOffset(f.t) || fmtRelTime(f.t) }}</span>
                  </div>
                  <div class="manual-check-msg">{{ f.message }}</div>
                  <div v-if="f.advice" class="ag-advice">排查建议：{{ f.advice }}</div>
                </li>
              </ul>
            </section>
            <details class="tech-details">
              <summary>各模块统计指标</summary>
              <pre class="manual-metrics">{{ checksMetricsJson }}</pre>
            </details>
          </template>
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
            <div class="card-title">状态概览</div>
            <template v-if="timelineLoaded">
              <div v-if="!timelineSummary.groups" class="tl-all-clear">
                <span class="ok-dot"></span>未发现告警或错误
              </div>
              <template v-else>
                <div class="ov-summary-line">
                  <span v-if="timelineSummary.errorGroups" class="sev-text error">错误 {{ timelineSummary.errorGroups }} 类（{{ timelineSummary.errorCount }} 次）</span>
                  <span v-if="timelineSummary.alarmGroups" class="sev-text alarm">告警 {{ timelineSummary.alarmGroups }} 类（{{ timelineSummary.alarmCount }} 次）</span>
                </div>
                <div class="ov-alert-list">
                  <button
                    v-for="g in timelineData.alert_groups.slice(0, 4)"
                    :key="alertGroupKey(g)"
                    type="button"
                    class="ov-alert-item"
                    @click="jumpToAlert(g)"
                  >
                    <span class="sev-tag" :class="g.level">{{ g.level === 'error' ? '错误' : '告警' }}</span>
                    <span class="ov-alert-text">{{ g.tip }}：{{ g.text }}</span>
                    <span class="muted">{{ fmtWallOffset(g.first_t) || fmtRelTime(g.first_t) }}</span>
                  </button>
                  <span v-if="timelineData.alert_groups.length > 4" class="muted">
                    还有 {{ timelineData.alert_groups.length - 4 }} 类，详见状态时间线
                  </span>
                </div>
              </template>
              <div class="ov-actions">
                <n-button size="small" type="primary" secondary @click="setTab('timeline')">查看状态时间线</n-button>
              </div>
            </template>
            <div v-else class="muted">正在分析状态变化…</div>

            <div class="card-title top-title">高频 Topic</div>
            <div class="top-topics">
              <button
                v-for="t in topTopics"
                :key="t.id"
                class="top-topic"
                :title="'点击查看 ' + t.name + (t.topic_title ? '（' + t.topic_title + '）' : '') + ' 数据'"
                @click="openTopic(t)"
              >
                <span class="tt-id">{{ t.id_hex }}</span>
                <span class="tt-name">{{ t.name }}</span>
                <span class="tt-count">{{ t.count }}</span>
              </button>
            </div>
          </section>

          <section class="card">
            <div class="card-title">字段说明</div>
            <div class="muted ov-field-summary">{{ fieldMappingSummary }}</div>
            <div class="ov-actions">
              <n-button size="small" secondary @click="setTab('data')">浏览数据与主题</n-button>
              <n-button size="small" secondary @click="setTab('chart')">打开图表分析</n-button>
            </div>
            <details class="tech-details">
              <summary>技术信息（版本 / 文件结构）</summary>
              <div class="card-title top-title">版本信息</div>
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
              <div class="card-title top-title">文件结构</div>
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
            </details>
          </section>
        </div>
      </div>

      <!-- 图表分析 -->
      <div v-show="tab === 'chart'" class="panel">
        <div class="card analysis-bar">
          <div class="panel-tools">
            <n-select
              v-model:value="chartPreset"
              size="small"
              clearable
              class="chart-preset"
              placeholder="图表预设"
              :options="chartGroupOptions"
              @update:value="onChartPresetChange"
            />
            <n-select
              v-model:value="chartControlPreset"
              size="small"
              clearable
              class="chart-control"
              placeholder="RCU 控制图表"
              :options="controlChartOptions"
              @update:value="onControlChartChange"
            />
            <n-select
              v-model:value="chartFieldKeys"
              size="small"
              multiple
              filterable
              virtual-scroll
              clearable
              max-tag-count="responsive"
              class="chart-fields"
              :loading="fieldsLoading"
              :options="analysisFieldOptions"
              placeholder="或手动选择多个字段"
              @update:value="onChartFieldsChange"
            />
            <n-button
              size="small"
              type="primary"
              :loading="chartLoading"
              :disabled="chartMode === 'xy' ? !chartXyPairs.length : !chartFieldKeys.length"
              @click="drawChart"
            >
              绘制曲线
            </n-button>
            <n-button size="small" secondary @click="openCustomPresetModal">
              自定义预设
            </n-button>
            <span v-if="chartMode === 'xy' ? chartXySeries.length : chartSeries.length" class="muted">
              {{ chartSeriesSummary }}
            </span>
          </div>
          <div v-if="activeChartHint" class="chart-preset-hint">
            <span class="chart-preset-hint-title">{{ activeChartHint.title }}</span>
            <span class="chart-preset-hint-text">{{ activeChartHint.text }}</span>
          </div>
          <div v-if="hiddenPresetNote" class="chart-hidden-note muted">{{ hiddenPresetNote }}</div>
        </div>
        <div v-if="fieldsError" class="diag-state error">
          <span>{{ fieldsError }}</span>
          <n-button size="tiny" secondary @click="loadFieldCatalog(true)">重试</n-button>
        </div>
        <div v-else-if="chartError" class="diag-state error">
          <span>{{ chartError }}</span>
          <n-button size="tiny" secondary @click="drawChart">重试</n-button>
        </div>
        <div v-else-if="chartLoading && !chartSeries.length && !chartXySeries.length" class="diag-state">
          <n-spin size="small" />
          <span>正在读取曲线数据…</span>
        </div>
        <div v-else-if="chartMode === 'xy' && chartXySeries.length" class="card chart-card">
          <div class="chart-caption">{{ chartXyGroup }} · XY 轨迹</div>
          <RcdXyChart :series="chartXySeries" :height="430" />
        </div>
        <div v-else-if="chartSeries.length" class="card chart-card">
          <RcdLineChart
            :series="chartSeries"
            :wall-start-ms="info?.wall_start_ms ?? null"
            :height="430"
          />
        </div>
        <div v-else class="placeholder">
          {{
            fieldsLoading
              ? '正在加载字段目录…'
              : '选择图表预设、RCU 控制图表，或手动选择字段后点击「绘制曲线」'
          }}
        </div>
      </div>

      <!-- 数据浏览（含主题目录） -->
      <div v-show="tab === 'data'" class="panel">
        <div class="panel-tools">
          <div class="seg-pills">
            <button type="button" :class="{ active: dataView === 'rows' }" @click="dataView = 'rows'">记录数据</button>
            <button type="button" :class="{ active: dataView === 'topics' }" @click="dataView = 'topics'">
              主题目录（{{ topics.length }}）
            </button>
          </div>
          <template v-if="dataView === 'rows'">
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
            <label class="ctl">
              <input v-model="showMeaning" type="checkbox" @change="onMeaningChange" />
              显示中文含义
            </label>
            <span v-if="rowTopic" class="muted">
              共 {{ rowTotal.toLocaleString() }} 条记录 · {{ rowColumnsLabels.length }} 列
            </span>
          </template>
          <template v-else>
            <n-input
              v-model:value="topicQuery"
              size="small"
              clearable
              placeholder="搜索 topic 名称 / ID / 字段名 / 中文说明"
              class="search-input"
            />
            <span class="muted">共 {{ filteredTopics.length }} / {{ topics.length }} 个 topic，点击主题名称查看数据</span>
          </template>
        </div>

        <template v-if="dataView === 'topics'">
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
        </template>
        <template v-else>
          <div v-if="activeTopicId == null" class="placeholder">请选择要查看的 topic</div>
          <template v-else>
            <div v-if="rowTopic" class="topic-detail">
              <div class="topic-detail-head">
                <span class="badge">{{ rowTopic.id_hex }}</span>
                <b>{{ rowTopic.name }}</b>
                <span v-if="rowTopic.topic_title" class="muted">{{ rowTopic.topic_title }}</span>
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
        </template>
      </div>

      <!-- 高级分析 -->
      <div v-show="tab === 'analysis'" class="panel">
        <div class="card analysis-bar">
          <div class="panel-tools">
            <n-select
              v-model:value="anPreset"
              size="small"
              clearable
              class="an-preset"
              placeholder="检测预设（可选）"
              :options="analysisPresetOptions"
              @update:value="onPresetChange"
            />
            <n-select
              v-model:value="anFieldKey"
              size="small"
              filterable
              virtual-scroll
              class="an-field"
              :loading="fieldsLoading"
              :options="analysisFieldOptions"
              placeholder="选择分析字段（支持中文说明搜索）"
              @update:value="onFieldChange"
            />
          </div>
          <div class="panel-tools">
            <n-select
              v-model:value="anFunc"
              size="small"
              class="an-func"
              :options="AN_FUNC_OPTIONS"
              @update:value="onFuncChange"
            />
            <template v-if="anFunc !== '数据统计'">
              <span class="muted">阈值</span>
              <n-input-number
                v-model:value="anThreshold"
                size="small"
                :min="0"
                :step="100"
                class="an-num"
              />
            </template>
            <template v-if="anFunc === '积分过流'">
              <span class="muted">采样间隔 (s)</span>
              <n-input-number
                v-model:value="anInterval"
                size="small"
                :min="0.001"
                :step="0.01"
                class="an-num"
              />
            </template>
            <n-button
              size="small"
              type="primary"
              :loading="analysisLoading"
              :disabled="!anFieldKey"
              @click="runAnalysis"
            >
              开始分析
            </n-button>
            <span v-if="analysisFieldTip" class="muted">{{ analysisFieldTip }}</span>
          </div>
        </div>
        <div v-if="fieldsError" class="diag-state error">
          <span>{{ fieldsError }}</span>
          <n-button size="tiny" secondary @click="loadFieldCatalog(true)">重试</n-button>
        </div>
        <div v-else-if="analysisError" class="diag-state error">
          <span>{{ analysisError }}</span>
        </div>
        <div v-else-if="analysis" class="card analysis-result">
          <div class="analysis-headline" :class="{ warn: analysisHeadline.warn }">
            {{ analysisHeadline.title }}
          </div>
          <div class="analysis-detail">{{ analysisHeadline.detail }}</div>
          <div v-if="analysisHeadline.first" class="analysis-first">首次：{{ analysisHeadline.first }}</div>
          <div v-if="analysisHeadline.peak" class="analysis-first">峰值：{{ analysisHeadline.peak }}</div>
          <div class="ov-actions">
            <n-button size="small" secondary type="primary" @click="viewAnalysisFieldInChart">
              在图表中查看该字段
            </n-button>
          </div>
          <details class="tech-details">
            <summary>详细数据</summary>
            <div class="kv-grid">
              <div><span class="k">字段说明</span><span class="v">{{ analysis.field.tip || analysis.field.title }}</span></div>
              <div><span class="k">宽表列名</span><span class="v mono">{{ analysis.field.title }}</span></div>
              <div>
                <span class="k">Topic</span>
                <span class="v">{{ analysis.field.topic_name }} · <span class="badge">{{ analysis.field.topic_id_hex }}</span> · {{ analysis.field.label }}</span>
              </div>
              <div><span class="k">采样点数</span><span class="v">{{ analysis.field.count.toLocaleString() }}</span></div>
            </div>
            <div class="stat-grid analysis-stats">
              <div class="stat-card"><div class="stat-label">样本数</div><div class="stat-value">{{ analysis.stats.count.toLocaleString() }}</div></div>
              <div class="stat-card"><div class="stat-label">总和</div><div class="stat-value mono">{{ formatValue(analysis.stats.total) }}</div></div>
              <div class="stat-card"><div class="stat-label">最小值</div><div class="stat-value mono">{{ formatValue(analysis.stats.minimum) }}</div></div>
              <div class="stat-card"><div class="stat-label">最大值</div><div class="stat-value mono">{{ formatValue(analysis.stats.maximum) }}</div></div>
              <div class="stat-card"><div class="stat-label">平均值</div><div class="stat-value mono">{{ formatValue(analysis.stats.average) }}</div></div>
            </div>
          </details>
        </div>
        <div v-else class="placeholder">
          {{ fieldsLoading ? '正在加载字段目录…' : '选择检测预设或字段后点击「开始分析」' }}
        </div>
      </div>
    </template>

    <n-modal
      v-model:show="customPresetModal"
      preset="card"
      class="custom-preset-modal"
      :mask-closable="true"
      style="width: min(620px, 94vw)"
      title="自定义图表预设"
    >
      <div class="cp-form">
        <div class="cp-tip muted">
          选择 X、Y 字段保存为预设；X 选「时间戳(time_ts)」时绘制时间曲线，选其他字段时绘制 XY 轨迹图（支持滚轮缩放、拖拽平移）。可在下方列表中对已有预设点「编辑」修改。
        </div>
        <div class="cp-tip muted">
          提示：系统时戳字段（time_ts）会在时间曲线中自动作为 X 轴使用。
        </div>
        <div v-if="customEditingId" class="cp-editing">
          正在编辑：<b>{{ customEditingName }}</b>
        </div>
        <div class="cp-row">
          <label class="cp-label">预设名称</label>
          <n-input
            v-model:value="customForm.name"
            size="small"
            maxlength="40"
            placeholder="例如：实际位置 vs 扫码位置"
          />
        </div>
        <div class="cp-row">
          <label class="cp-label">X 字段</label>
          <n-select
            v-model:value="customForm.x"
            size="small"
            filterable
            :options="customXOptions"
            placeholder="选择 X 字段或时间戳"
          />
        </div>
        <div class="cp-row">
          <label class="cp-label">Y 字段</label>
          <n-select
            v-model:value="customForm.y"
            size="small"
            multiple
            filterable
            :options="customYOptions"
            :max-tag-count="4"
            placeholder="选择一个或多个 Y 字段"
          />
        </div>
        <div class="cp-actions">
          <n-button v-if="customEditingId" size="small" secondary @click="cancelCustomEdit">
            取消编辑
          </n-button>
          <n-button size="small" secondary @click="closeCustomPresetModal">关闭</n-button>
          <n-button size="small" type="primary" @click="saveCustomPreset">
            {{ customEditingId ? '更新预设' : '保存预设' }}
          </n-button>
        </div>
        <div class="cp-list-title">已保存的自定义预设（{{ customPresets.length }}）</div>
        <div v-if="customPresets.length" class="cp-list">
          <div
            v-for="p in customPresets"
            :key="p.id"
            class="cp-item"
            :class="{ editing: customEditingId === p.id }"
          >
            <div class="cp-item-main">
              <div class="cp-item-name">{{ p.name }}</div>
              <div class="cp-item-desc muted">{{ customPresetSummary(p) }}</div>
            </div>
            <div class="cp-item-actions">
              <n-button size="tiny" secondary @click="startEditCustomPreset(p)">
                编辑
              </n-button>
              <n-button size="tiny" secondary type="primary" @click="applyCustomPresetFromModal(p)">
                应用
              </n-button>
              <n-button size="tiny" secondary type="error" @click="removeCustomPreset(p.id)">
                删除
              </n-button>
            </div>
          </div>
        </div>
        <div v-else class="cp-empty muted">还没有自定义预设，填写上方内容后点击「保存预设」。</div>
      </div>
    </n-modal>

    <div v-if="draggingOver" class="drop-mask">
      <div class="drop-mask-inner">松开上传 RCD 日志</div>
    </div>
  </div>
</template>

<script setup>
import axios from 'axios'
import {
  NButton,
  NDataTable,
  NInput,
  NInputNumber,
  NModal,
  NPopconfirm,
  NSelect,
  NSpin,
  NTag,
  useMessage,
} from 'naive-ui'
import { computed, h, onMounted, ref, watch } from 'vue'
import {
  deleteRcdFile,
  loadRcdFiles,
  rcdFiles,
  rcdFilesLoading,
  uploadRcdFile,
} from '@/composables/rcdFiles'
import RcdLineChart from '@/components/RcdLineChart.vue'
import RcdTimeline from '@/components/RcdTimeline.vue'
import RcdXyChart from '@/components/RcdXyChart.vue'
import { formatBytes } from '@/composables/hkMapCanvas'

const props = defineProps({
  requestedFileId: { type: String, default: '' },
})

const TABS = [
  { key: 'timeline', label: '状态时间线' },
  { key: 'checks', label: '设备检查' },
  { key: 'overview', label: '概览' },
  { key: 'chart', label: '图表分析' },
  { key: 'data', label: '数据浏览' },
  { key: 'analysis', label: '高级分析' },
]

const TL_LEVEL_FILTERS = [
  { label: '全部', value: 'all' },
  { label: '仅告警/错误', value: 'alert' },
  { label: '仅告警', value: 'alarm' },
  { label: '仅错误', value: 'error' },
]
const AN_FUNC_OPTIONS = [
  { label: '数据统计', value: '数据统计' },
  { label: '过载检测', value: '过载检测' },
  { label: '积分过流', value: '积分过流' },
]

const message = useMessage()

const currentId = ref(null)
const selectedId = ref(null)
const uploading = ref(false)
const deleting = ref(false)
const draggingOver = ref(false)
const fileInput = ref(null)
const filesLoading = rcdFilesLoading

const tab = ref('timeline')
const info = ref(null)
const infoLoading = ref(false)
const infoError = ref('')
const topics = ref([])
const topicQuery = ref('')
const topicPage = ref(1)
const topicPageSize = ref(15)
const dataView = ref('rows')

const activeTopicId = ref(null)
const rowOrder = ref('asc')
const rowTopic = ref(null)
const rowColumnsLabels = ref([])
const rowColumnInfo = ref([])
const showMeaning = ref(true)
const rowData = ref([])
const rowTotal = ref(0)
const rowPage = ref(1)
const rowPageSize = ref(50)
const rowsLoading = ref(false)

const emptyTimeline = () => ({
  lanes: [],
  alerts: [],
  alert_groups: [],
  modules: [],
  alert_summary: { total: 0, error: 0, alarm: 0 },
  duration: 0,
  lanes_total: 0,
  alerts_total: 0,
  alert_groups_total: 0,
  all_total: 0,
  levels: [],
})
const tlLevelFilter = ref('all')
const tlModule = ref(null)
const tlKeyword = ref('')
const timelineData = ref(emptyTimeline())
const timelineLoading = ref(false)
const timelineError = ref('')
const timelineLoaded = ref(false)
const tlOnlyAlertLanes = ref(false)
const tlShowAllLanes = ref(false)
const tlLaneLimit = 24
const tlFocus = ref(null)
const tlSelected = ref(null)
let timelineLoadedId = null
let timelineKeywordTimer = null

const checksData = ref(null)
const checksLoading = ref(false)
const checksError = ref('')
let checksToken = 0
let checksLoadedId = null

const catalog = ref({
  fields: [],
  modules: [],
  presets: [],
  chart_groups: [],
  control_charts: [],
})
const catalogLoadedId = ref(null)
const fieldsLoading = ref(false)
const fieldsError = ref('')
const chartPreset = ref(null)
const chartControlPreset = ref(null)
const chartControlMeta = ref({})
const chartFieldKeys = ref([])
const chartAxisMap = ref({})
const chartRequests = ref({})
const chartSeries = ref([])
const chartMode = ref('fields')
const chartXyGroup = ref(null)
const chartXySeries = ref([])
const chartXyPairs = ref([])
const chartCustomId = ref(null)
const chartLoading = ref(false)
const chartError = ref('')
let chartDrawTimer = null

const CUSTOM_PRESET_KEY = 'agvmon_rcd_custom_chart_presets_v1'
const customPresetModal = ref(false)
const customPresets = ref([])
const customForm = ref({ name: '', x: 'time_ts', y: [] })
const customEditingId = ref(null)

const anPreset = ref(null)
const anFieldKey = ref(null)
const anFunc = ref('数据统计')
const anThreshold = ref(2000)
const anInterval = ref(0.01)
const analysis = ref(null)
const analysisLoading = ref(false)
const analysisError = ref('')

let infoToken = 0
let rowsToken = 0
let timelineToken = 0
let fieldsToken = 0
let analysisToken = 0
let chartToken = 0

const fileOptions = computed(() =>
  rcdFiles.value.map((f) => ({
    label: `${f.name}（${formatBytes(f.size)}${f.source_label ? ' · ' + f.source_label : ''}）`,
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

const checksMetricsJson = computed(() => {
  const sections = checksData.value?.sections || []
  return JSON.stringify(
    sections
      .filter((s) => s.available)
      .map((s) => ({ 模块: s.title, 摘要: s.summary, 指标: s.metrics })),
    null,
    2,
  )
})

const fieldMappingSummary = computed(() => {
  let labeled = 0
  let mapped = 0
  let total = 0
  let events = 0
  for (const t of topics.value) {
    const fi = t.field_info || []
    total += fi.length
    for (const f of fi) {
      if (f.tip) labeled++
      if (f.mapped) mapped++
      if (f.event) events++
    }
  }
  if (!total) return '—'
  return `${labeled} / ${total} 个字段有中文说明（RCU 映射 ${mapped} 个），${events} 个进入时间线`
})

const filteredTopics = computed(() => {
  const q = topicQuery.value.trim().toLowerCase()
  if (!q) return topics.value
  return topics.value.filter((t) => {
    const fi = (t.field_info || [])
      .map((f) => `${f.label} ${f.title || ''} ${f.tip || ''} ${f.module || ''}`)
      .join(' ')
    const hay = `${t.name} ${t.topic_title || ''} ${t.id_hex} ${t.layout} ${t.fields.join(',')} ${t.labels.join(',')} ${fi}`.toLowerCase()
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
    label: `${t.id_hex}  ${t.name}${t.topic_title ? ` · ${t.topic_title}` : ''}  (${t.count})`,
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
    width: 220,
    ellipsis: { tooltip: true },
    render: (row) =>
      h('div', { class: 'topic-name-cell' }, [
        h(
          'span',
          {
            class: 'topic-link',
            onClick: () => openTopic(row),
          },
          row.name,
        ),
        row.topic_title ? h('div', { class: 'topic-title-sub' }, row.topic_title) : null,
      ]),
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
    title: '字段说明',
    key: 'labeled_count',
    width: 104,
    render: (row) => {
      const total = (row.field_info || []).length
      const n = row.labeled_count ?? row.mapped_count ?? 0
      if (!n) return h('span', { class: 'muted' }, '—')
      return h(
        NTag,
        {
          size: 'tiny',
          type: 'success',
          bordered: false,
          title: `中文说明 ${n}/${total}，其中 RCU 分析映射 ${row.mapped_count || 0} 个`,
        },
        { default: () => `${n}/${total}` },
      )
    },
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
    const ci = rowColumnInfo.value[i]
    const tip = ci?.tip || ''
    cols.push({
      title: () =>
        h('div', { class: 'col-head', title: ci?.title || label }, [
          h('div', { class: 'col-tip' }, tip || label),
          tip ? h('div', { class: 'col-label' }, label) : null,
        ]),
      key: 'c' + i,
      minWidth: Math.max(104, Math.min(240, (tip || label).length * 11)),
      render: (row) => {
        const raw = row['c' + i]
        const tr = row.__tr && row.__tr[i]
        if (showMeaning.value && tr) {
          return h('div', { class: 'cell-tr' }, [
            h('div', { class: 'cell-tr-main' }, tr),
            raw !== tr ? h('div', { class: 'cell-tr-raw' }, raw) : null,
          ])
        }
        return raw
      },
    })
  })
  return cols
})

const timelineModuleOptions = computed(() =>
  (timelineData.value.modules || []).map((m) => ({
    label: `${m.module}${m.alerts ? `（${m.alerts} 条告警）` : ''}`,
    value: m.module,
  })),
)

const timelineDuration = computed(() => {
  const d = Number(timelineData.value.duration)
  return Number.isFinite(d) && d > 0 ? d : Number(info.value?.duration) || 0
})

const timelineSummary = computed(() => {
  const groups = timelineData.value.alert_groups || []
  let errorGroups = 0
  let alarmGroups = 0
  let errorCount = 0
  let alarmCount = 0
  for (const g of groups) {
    if (g.level === 'error') {
      errorGroups++
      errorCount += g.count || 0
    } else if (g.level === 'alarm') {
      alarmGroups++
      alarmCount += g.count || 0
    }
  }
  return { groups: groups.length, errorGroups, alarmGroups, errorCount, alarmCount }
})

const filteredAlertGroups = computed(() => {
  const groups = timelineData.value.alert_groups || []
  const f = tlLevelFilter.value
  if (f === 'all' || f === 'alert') return groups
  return groups.filter((g) => g.level === f)
})

const visibleTimelineLanes = computed(() => {
  const lanes = timelineData.value.lanes || []
  const f = tlLevelFilter.value
  const onlyAlert = tlOnlyAlertLanes.value
  return lanes.filter((lane) => {
    if (onlyAlert && !lane.has_alert) return false
    if (f === 'all') return true
    if (f === 'alert') return lane.has_alert
    return (lane.segments || []).some((seg) => seg.level === f)
  })
})

const displayTimelineLanes = computed(() => {
  const list = visibleTimelineLanes.value
  if (tlShowAllLanes.value || list.length <= tlLaneLimit) return list
  return list.slice(0, tlLaneLimit)
})

const analysisField = computed(() => {
  const key = anFieldKey.value
  if (!key) return null
  const pos = String(key).indexOf(':')
  if (pos < 0) return null
  const tid = Number(key.slice(0, pos))
  const label = key.slice(pos + 1)
  return catalog.value.fields.find((f) => f.topic_id === tid && f.label === label) || null
})

const analysisFieldTip = computed(() => analysisField.value?.tip || '')

const analysisHeadline = computed(() => {
  const a = analysis.value
  if (!a) return { title: '', detail: '', first: '', peak: '', warn: false }
  const f = a.field || {}
  const name = f.tip || f.title || '所选字段'
  const stats = a.stats || {}
  const func = a.func_norm
  const fmt = (v) => (v == null ? '—' : formatValue(v))
  if (func === 'over') {
    const r = a.result || {}
    if ((r.count || 0) > 0) {
      return {
        title: `检测到 ${r.count} 个采样超过阈值 ${fmt(r.threshold)}`,
        detail: `${name} 共 ${Number(stats.count || 0).toLocaleString()} 个采样，最大值 ${fmt(stats.maximum)}，平均 ${fmt(stats.average)}`,
        first: r.first
          ? `${fmtRelTime(r.first.t)}（${fmtWallOffset(r.first.t) || '墙钟未知'}），值 ${fmt(r.first.value)}`
          : '',
        peak: r.max ? `${fmtRelTime(r.max.t)}，值 ${fmt(r.max.value)}` : '',
        warn: true,
      }
    }
    return {
      title: `未检测到超过阈值 ${fmt(r.threshold)} 的采样`,
      detail: `${name} 共 ${Number(stats.count || 0).toLocaleString()} 个采样，最大值 ${fmt(stats.maximum)}，平均 ${fmt(stats.average)}`,
      first: '',
      peak: '',
      warn: false,
    }
  }
  if (func === 'integral') {
    const r = a.result || {}
    if (r.first) {
      return {
        title: `累计积分 ${fmt(r.integral_total)}，首次越限阈值 ${fmt(r.threshold)}`,
        detail: `${name} 采样间隔 ${r.sample_interval} s，共 ${Number(stats.count || 0).toLocaleString()} 个采样`,
        first: `${fmtRelTime(r.first.t)}（${fmtWallOffset(r.first.t) || '墙钟未知'}），值 ${fmt(r.first.value)}，积分 ${fmt(r.first.integral)}`,
        peak: '',
        warn: true,
      }
    }
    return {
      title: `未检测到积分越限（阈值 ${fmt(r.threshold)}，累计积分 ${fmt(r.integral_total)}）`,
      detail: `${name} 采样间隔 ${r.sample_interval} s，共 ${Number(stats.count || 0).toLocaleString()} 个采样`,
      first: '',
      peak: '',
      warn: false,
    }
  }
  return {
    title: `${name}：共 ${Number(stats.count || 0).toLocaleString()} 个采样`,
    detail: `数值范围 ${fmt(stats.minimum)} ~ ${fmt(stats.maximum)}，平均 ${fmt(stats.average)}，总和 ${fmt(stats.total)}`,
    first: '',
    peak: '',
    warn: false,
  }
})

const analysisFieldOptions = computed(() =>
  catalog.value.fields.map((f) => ({
    value: `${f.topic_id}:${f.label}`,
    label: `${f.tip || f.title}  ·  ${f.title}`,
  })),
)

const analysisPresetOptions = computed(() =>
  catalog.value.presets
    .filter((p) => p.available)
    .map((p) => ({ label: p.name, value: p.name })),
)

const availableChartGroups = computed(() =>
  (catalog.value.chart_groups || []).filter((g) => g.available),
)
const availableControlCharts = computed(() =>
  (catalog.value.control_charts || []).filter((g) => g.available && !g.empty),
)
const chartGroupOptions = computed(() =>
  availableChartGroups.value.map((g) => ({
    label: g.missing && g.missing.length ? `${g.name}（部分字段缺失）` : g.name,
    value: g.name,
  })),
)
const controlChartOptions = computed(() => {
  const builtin = availableControlCharts.value.map((g) => ({
    label: g.xy ? `${g.name} · XY 轨迹` : g.name,
    value: g.name,
  }))
  if (!customPresets.value.length) return builtin
  return [
    {
      type: 'group',
      label: '自定义预设',
      key: 'custom-presets',
      children: customPresets.value.map((p) => ({
        label: `${p.name} · 自定义`,
        value: `custom:${p.id}`,
      })),
    },
    ...builtin,
  ]
})
const customFieldOptions = computed(() =>
  (catalog.value.fields || []).map((f) => ({
    value: `${f.topic_id}:${f.label}`,
    label: `${f.tip || f.title}  ·  ${f.title}`,
  })),
)
const customXOptions = computed(() => [
  { label: '时间戳(time_ts) · 时间曲线', value: 'time_ts' },
  ...customFieldOptions.value.filter((o) => !isTimeAxisKey(o.value)),
])
const customYOptions = computed(() => customFieldOptions.value)
const customEditingName = computed(() => {
  if (!customEditingId.value) return ''
  const p = customPresets.value.find((item) => item.id === customEditingId.value)
  return p?.name || ''
})
const activeChartHint = computed(() => {
  if (chartCustomId.value) {
    const p = customPresets.value.find((item) => item.id === chartCustomId.value)
    if (!p) return null
    const timeAxis = isTimeAxisKey(p.x)
    const xLabel = customFieldLabel(p.x)
    const yLabels = (p.y || []).map((key) => customFieldLabel(key)).join('、')
    return {
      title: `自定义：${p.name}`,
      text: timeAxis
        ? `X：时间轴；Y：${yLabels}。曲线图可用滚轮缩放、拖拽平移，可点「自定义预设」编辑。`
        : `X：${xLabel}；Y：${yLabels}。XY 轨迹图可用滚轮缩放、拖拽平移、双击重置，可点「自定义预设」编辑。`,
    }
  }
  if (chartControlPreset.value) {
    const g = (catalog.value.control_charts || []).find((item) => item.name === chartControlPreset.value)
    if (g && g.description) return { title: g.name, text: g.description }
  }
  if (chartPreset.value) {
    const g = (catalog.value.chart_groups || []).find((item) => item.name === chartPreset.value)
    if (g) return { title: g.name, text: '主字段显示在左轴、副字段显示在右轴（RCD 分析预设）。' }
  }
  return null
})
const customPresetSummary = (p) => {
  const timeAxis = isTimeAxisKey(p.x)
  const x = customFieldLabel(p.x)
  const ys = (p.y || []).map((key) => customFieldLabel(key)).join('、')
  return `${timeAxis ? '时间轴' : x} → ${ys || '—'}`
}
const hiddenPresetNote = computed(() => {
  const hiddenGroups = (catalog.value.chart_groups || []).filter((g) => !g.available).length
  const hiddenControl = (catalog.value.control_charts || []).filter(
    (g) => !g.available || g.empty,
  ).length
  const total = hiddenGroups + hiddenControl
  return total ? `已隐藏 ${total} 个当前日志不适用的图表预设` : ''
})
const chartSeriesSummary = computed(() => {
  if (chartMode.value === 'xy') {
    const list = chartXySeries.value
    const shown = list.reduce((n, s) => n + (s.points?.length || 0), 0)
    return `${list.length} 条轨迹 · 共 ${shown.toLocaleString()} 点`
  }
  const list = chartSeries.value
  const shown = list.reduce((n, s) => n + (s.points?.length || 0), 0)
  const raw = list.reduce((n, s) => n + (s.total || 0), 0)
  return `${list.length} 条曲线 · 显示 ${shown.toLocaleString()} 点${
    raw > shown ? `（原始 ${raw.toLocaleString()} 点，已降采样）` : ''
  }`
})

function fmtDuration(sec) {
  const v = Number(sec) || 0
  if (v < 1) return `${Math.round(v * 1000)} ms`
  if (v < 60) return `${v.toFixed(v < 10 ? 2 : 1)} s`
  const m = Math.floor(v / 60)
  const r = v - m * 60
  if (m < 60) return `${m} 分 ${r.toFixed(0)} 秒`
  const h = Math.floor(m / 60)
  return `${h} 小时 ${m % 60} 分`
}

function fmtRelTime(t) {
  if (t == null || !Number.isFinite(Number(t))) return '—'
  const v = Math.max(0, Number(t))
  if (v < 60) return `+${v.toFixed(v < 10 ? 2 : 1)}s`
  const m = Math.floor(v / 60)
  const sec = v - m * 60
  return `+${m}:${sec.toFixed(0).padStart(2, '0')}`
}

function alertGroupKey(g) {
  return `${g.lane_key}|${g.level}|${g.text}`
}

function focusAlertGroup(g, occurrence) {
  const occ =
    occurrence ||
    (g.occurrences && g.occurrences[0]) || { t: g.first_t, end: g.last_end || g.first_t }
  tlLevelFilter.value = 'all'
  tlOnlyAlertLanes.value = false
  tlShowAllLanes.value = true
  tlFocus.value = {
    key: alertGroupKey(g),
    lane_key: g.lane_key,
    start: occ.t,
    end: occ.end != null ? occ.end : occ.t,
  }
  tlSelected.value = null
}

function focusAlertOccurrence(g, o) {
  focusAlertGroup(g, o)
}

function jumpToAlert(g) {
  tab.value = 'timeline'
  focusAlertGroup(g)
}

function onTimelineLevelFilter(value) {
  tlLevelFilter.value = value
  tlFocus.value = null
  tlSelected.value = null
}

function onTimelineSelect({ lane, seg }) {
  tlFocus.value = { lane_key: lane.key, start: seg.start, end: seg.end }
  tlSelected.value = {
    lane,
    seg,
    lane_key: lane.key,
    start: seg.start,
    end: seg.end,
  }
}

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
  if (key === 'timeline') {
    if (timelineLoaded.value || timelineLoading.value) return
    loadTimeline(true)
  } else if (key === 'checks') {
    if (checksLoadedId === currentId.value && checksData.value) return
    loadChecks(true)
  } else if (key === 'analysis') {
    loadFieldCatalog()
  } else if (key === 'chart') {
    loadFieldCatalog().then((ok) => {
      if (ok && tab.value === 'chart') autoSelectChartPreset()
    })
  }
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
        loadFileById(data.id)
      } catch (e) {
        message.error(`上传失败 ${file.name}：${e.response?.data?.detail || e.message}`)
      }
    }
  } finally {
    uploading.value = false
  }
}

function loadFileById(id) {
  if (!id) return
  selectedId.value = id
  if (currentId.value === id) {
    loadCurrent(id)
  } else {
    currentId.value = id
  }
}

function loadSelected() {
  loadFileById(selectedId.value)
}

async function refreshFiles() {
  try {
    await loadRcdFiles()
    const exist = new Set(rcdFiles.value.map((f) => f.id))
    if (currentId.value && !exist.has(currentId.value)) currentId.value = null
    if (selectedId.value && !exist.has(selectedId.value)) selectedId.value = null
    if (!selectedId.value && currentId.value) selectedId.value = currentId.value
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
    selectedId.value = null
    await loadRcdFiles()
  } catch (e) {
    message.error(`删除失败：${e.response?.data?.detail || e.message}`)
  } finally {
    deleting.value = false
  }
}

function resetDetail() {
  infoToken++
  rowsToken++
  timelineToken++
  checksToken++
  fieldsToken++
  analysisToken++
  chartToken++
  if (timelineKeywordTimer) {
    clearTimeout(timelineKeywordTimer)
    timelineKeywordTimer = null
  }
  if (chartDrawTimer) {
    clearTimeout(chartDrawTimer)
    chartDrawTimer = null
  }
  info.value = null
  infoError.value = ''
  infoLoading.value = false
  topics.value = []
  topicQuery.value = ''
  topicPage.value = 1
  dataView.value = 'rows'
  activeTopicId.value = null
  rowOrder.value = 'asc'
  rowTopic.value = null
  rowColumnsLabels.value = []
  rowColumnInfo.value = []
  rowData.value = []
  rowTotal.value = 0
  rowPage.value = 1
  rowsLoading.value = false
  tlLevelFilter.value = 'all'
  tlModule.value = null
  tlKeyword.value = ''
  timelineData.value = emptyTimeline()
  timelineLoaded.value = false
  timelineLoading.value = false
  timelineError.value = ''
  tlOnlyAlertLanes.value = false
  tlShowAllLanes.value = false
  tlFocus.value = null
  tlSelected.value = null
  timelineLoadedId = null
  checksData.value = null
  checksLoading.value = false
  checksError.value = ''
  checksLoadedId = null
  catalog.value = {
    fields: [],
    modules: [],
    presets: [],
    chart_groups: [],
    control_charts: [],
  }
  catalogLoadedId.value = null
  fieldsLoading.value = false
  fieldsError.value = ''
  chartPreset.value = null
  chartControlPreset.value = null
  chartCustomId.value = null
  chartControlMeta.value = {}
  chartFieldKeys.value = []
  chartAxisMap.value = {}
  chartRequests.value = {}
  chartSeries.value = []
  chartMode.value = 'fields'
  chartXyGroup.value = null
  chartXySeries.value = []
  chartXyPairs.value = []
  chartLoading.value = false
  chartError.value = ''
  anPreset.value = null
  anFieldKey.value = null
  anFunc.value = '数据统计'
  anThreshold.value = 2000
  anInterval.value = 0.01
  analysis.value = null
  analysisLoading.value = false
  analysisError.value = ''
}

async function loadCurrent(id) {
  resetDetail()
  if (!id) {
    info.value = null
    infoError.value = ''
    infoLoading.value = false
    return
  }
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
    if (tab.value === 'timeline') loadTimeline(true)
    else if (tab.value === 'checks') loadChecks(true)
    else if (tab.value === 'analysis') loadFieldCatalog(true)
    else if (tab.value === 'chart') {
      loadFieldCatalog(true).then((ok) => {
        if (ok && tab.value === 'chart') autoSelectChartPreset()
      })
    } else if (tab.value === 'overview') {
      loadTimeline(true)
    }
  } catch (e) {
    if (token !== infoToken) return
    infoError.value = e.response?.data?.detail || `加载失败：${e.message}`
    infoLoading.value = false
  }
}

function openTopic(topic) {
  activeTopicId.value = topic.id
  dataView.value = 'rows'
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

function onMeaningChange() {
  if (tab.value === 'data') loadRows()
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
    rowColumnInfo.value = []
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
          translate: showMeaning.value,
        },
      },
    )
    if (token !== rowsToken) return
    rowTopic.value = data.topic
    rowColumnsLabels.value = data.columns || []
    rowColumnInfo.value = data.column_info || data.topic?.field_info || []
    rowTotal.value = data.total || 0
    const hasWall = info.value?.wall_start_ms != null
    rowData.value = (data.rows || []).map((r, idx) => {
      const obj = {
        __key: `${r.index}-${idx}`,
        __index: r.index,
        __t: r.t == null ? '' : r.t.toFixed(3),
        __wall: hasWall && r.t != null ? fmtWallOffset(r.t) : '',
        __tr: r.translated || [],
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

function onTimelineFilterChange() {
  tlFocus.value = null
  tlSelected.value = null
  loadTimeline(true)
}

async function loadTimeline(force = false) {
  const id = currentId.value
  if (!id) {
    timelineData.value = emptyTimeline()
    timelineLoaded.value = false
    return
  }
  if (!force && timelineLoadedId === id && timelineLoaded.value) return
  const token = ++timelineToken
  timelineLoading.value = true
  timelineError.value = ''
  try {
    const params = {}
    if (tlModule.value) params.module = tlModule.value
    const kw = tlKeyword.value.trim()
    if (kw) params.keyword = kw
    const { data } = await axios.get(`/rcd/${encodeURIComponent(id)}/timeline`, {
      params,
      timeout: 0,
    })
    if (token !== timelineToken) return
    timelineData.value = {
      lanes: data.lanes || [],
      alerts: data.alerts || [],
      alert_groups: data.alert_groups || [],
      modules: data.modules || [],
      alert_summary: data.alert_summary || { total: 0, error: 0, alarm: 0 },
      duration: data.duration || 0,
      lanes_total: data.lanes_total || 0,
      alerts_total: data.alerts_total || 0,
      alert_groups_total: data.alert_groups_total || 0,
      all_total: data.all_total || 0,
      levels: data.levels || [],
    }
    timelineLoaded.value = true
    timelineLoadedId = id
    tlFocus.value = null
    tlSelected.value = null
  } catch (e) {
    if (token !== timelineToken) return
    timelineError.value = e.response?.data?.detail || `加载时间线失败：${e.message}`
    timelineData.value = emptyTimeline()
    timelineLoaded.value = false
  } finally {
    if (token === timelineToken) timelineLoading.value = false
  }
}

async function loadChecks(force = false) {
  const id = currentId.value
  if (!id) {
    checksData.value = null
    checksLoadedId = null
    return
  }
  if (!force && checksLoadedId === id && checksData.value) return
  const token = ++checksToken
  checksLoading.value = true
  checksError.value = ''
  try {
    const { data } = await axios.get(`/rcd/${encodeURIComponent(id)}/checks`, { timeout: 0 })
    if (token !== checksToken) return
    checksData.value = data || { sections: [], findings: [], summary: {} }
    checksLoadedId = id
  } catch (e) {
    if (token !== checksToken) return
    checksError.value = e.response?.data?.detail || `执行自检失败：${e.message}`
    checksData.value = null
  } finally {
    if (token === checksToken) checksLoading.value = false
  }
}

function openTimelineTopic(row) {
  if (row.topic_id == null) return
  activeTopicId.value = row.topic_id
  dataView.value = 'rows'
  tab.value = 'data'
  rowPage.value = 1
  loadRows()
}

watch(tlKeyword, () => {
  if (tab.value !== 'timeline') return
  if (timelineKeywordTimer) clearTimeout(timelineKeywordTimer)
  timelineKeywordTimer = setTimeout(() => {
    timelineKeywordTimer = null
    loadTimeline(true)
  }, 250)
})

async function loadFieldCatalog(force = false) {
  const id = currentId.value
  if (!id) return false
  if (!force && catalogLoadedId.value === id) return true
  const token = ++fieldsToken
  fieldsLoading.value = true
  fieldsError.value = ''
  try {
    const { data } = await axios.get(`/rcd/${encodeURIComponent(id)}/fields`, {
      params: { numeric_only: true },
      timeout: 0,
    })
    if (token !== fieldsToken) return false
    catalog.value = {
      fields: data.fields || [],
      modules: data.modules || [],
      presets: data.presets || [],
      chart_groups: data.chart_groups || [],
      control_charts: data.control_charts || [],
    }
    catalogLoadedId.value = id
    return true
  } catch (e) {
    if (token !== fieldsToken) return false
    fieldsError.value = e.response?.data?.detail || `加载字段目录失败：${e.message}`
    return false
  } finally {
    if (token === fieldsToken) fieldsLoading.value = false
  }
}

function autoSelectChartPreset() {
  if (chartFieldKeys.value.length || chartXyGroup.value || chartControlPreset.value) return
  const defaultControl = availableControlCharts.value.find((g) => g.name === '地码位置偏差')
  if (defaultControl) {
    onControlChartChange(defaultControl.name)
    return
  }
  const groups = availableChartGroups.value
  if (groups.length) {
    const preferred =
      groups.find((g) => g.name.includes('ctu伸缩状态')) ||
      groups.find((g) => g.name.includes('ctu举升状态')) ||
      groups.find((g) => !g.missing || !g.missing.length) ||
      groups[0]
    if (preferred) onChartPresetChange(preferred.name)
    return
  }
  const control = availableControlCharts.value.find((g) => !g.xy)
  if (control) onControlChartChange(control.name)
}

function parseFieldKey(key) {
  const pos = String(key).indexOf(':')
  if (pos < 0) return null
  const topic_id = Number(key.slice(0, pos))
  const label = key.slice(pos + 1)
  if (!Number.isFinite(topic_id) || !label) return null
  return { topic_id, label }
}

function customFieldLabel(key) {
  if (!key) return ''
  if (key === 'time_ts') return '时间戳(time_ts)'
  const f = (catalog.value.fields || []).find(
    (item) => `${item.topic_id}:${item.label}` === key,
  )
  if (!f) return key
  return f.tip ? `${f.tip} · ${f.title}` : f.title
}

function isTimeAxisKey(key) {
  if (!key || key === 'time_ts') return true
  const f = (catalog.value.fields || []).find(
    (item) => `${item.topic_id}:${item.label}` === key,
  )
  if (!f) return false
  return f.title === 'time_ts' || f.topic_name === 'time' || f.topic_name === 'time_ts'
}

function onChartPresetChange(name) {
  chartPreset.value = name || null
  chartCustomId.value = null
  chartXyPairs.value = []
  if (!name) return
  chartControlPreset.value = null
  chartControlMeta.value = {}
  chartXyGroup.value = null
  chartXySeries.value = []
  chartMode.value = 'fields'
  const group = (catalog.value.chart_groups || []).find((g) => g.name === name)
  if (!group || !group.available) {
    message.warning('该图表预设字段在当前日志中不存在')
    return
  }
  const hideTitles = new Set(
    (group.hide || []).filter((x) => x.available).map((x) => x.title),
  )
  const keys = []
  const axes = {}
  const reqs = {}
  const addGroup = (items, axis) => {
    for (const item of items || []) {
      if (!item.available || hideTitles.has(item.title)) continue
      const key = `${item.topic_id}:${item.label}`
      if (axes[key]) continue
      keys.push(key)
      axes[key] = axis
      reqs[key] = { topic_id: item.topic_id, label: item.label, key }
    }
  }
  addGroup(group.major, 'left')
  addGroup(group.vice, 'right')
  chartFieldKeys.value = keys
  chartAxisMap.value = axes
  chartRequests.value = reqs
  chartError.value = ''
  if (keys.length) drawChart()
  else message.warning('该图表预设在当前日志中没有可用字段')
}

function buildControlChartPairs(group) {
  const pairs = []
  for (const s of group?.series || []) {
    if (!s.available) continue
    let x
    let y
    if (s.x_obv && s.x_field) {
      x = { obv: s.x_obv, label: s.x_field, title: s.x_title }
    } else if (s.x_topic_id != null && s.x_label != null) {
      x = { topic_id: s.x_topic_id, label: s.x_label }
    } else {
      continue
    }
    if (s.y_obv && s.y_field) {
      y = { obv: s.y_obv, label: s.y_field, title: s.title }
    } else if (s.topic_id != null && s.label != null) {
      y = { topic_id: s.topic_id, label: s.label }
    } else {
      continue
    }
    pairs.push({
      x,
      y,
      name: s.meaningY || s.tip || s.title,
      unit: s.unitY || s.unitX || '',
      unit_x: s.unitX || '',
      unit_y: s.unitY || '',
    })
  }
  return pairs
}

function applyCustomPreset(p) {
  if (!p) return
  chartPreset.value = null
  chartControlPreset.value = `custom:${p.id}`
  chartCustomId.value = p.id
  chartError.value = ''
  const xKey = p.x || 'time_ts'
  const timeAxis = isTimeAxisKey(xKey)
  const yKeys = Array.isArray(p.y) ? p.y.filter((k) => typeof k === 'string') : []
  if (!yKeys.length) {
    message.warning('该自定义预设没有 Y 字段')
    return
  }
  const availableY = yKeys.filter((key) =>
    (catalog.value.fields || []).some((item) => `${item.topic_id}:${item.label}` === key),
  )
  const missingCount = yKeys.length - availableY.length + (!timeAxis && !parseFieldKey(xKey) ? 1 : 0)
  if (!availableY.length) {
    message.warning('自定义预设字段在当前日志中不存在')
    return
  }
  if (missingCount > 0) message.warning(`部分自定义预设字段在当前日志中不存在，已忽略 ${missingCount} 个`)
  if (timeAxis) {
    chartMode.value = 'fields'
    chartXyGroup.value = null
    chartXySeries.value = []
    chartXyPairs.value = []
    const keys = availableY.slice(0, 12)
    const axes = {}
    const meta = {}
    const reqs = {}
    for (const key of keys) {
      const spec = parseFieldKey(key)
      if (!spec) continue
      const f = (catalog.value.fields || []).find(
        (item) => `${item.topic_id}:${item.label}` === key,
      )
      axes[key] = 'left'
      reqs[key] = { ...spec, key }
      meta[key] = {
        scale: 1,
        offset: 0,
        name: f ? f.tip || f.title : key,
        unit: f?.unit || '',
        lineWidth: 1.5,
      }
    }
    chartFieldKeys.value = keys
    chartAxisMap.value = axes
    chartControlMeta.value = meta
    chartRequests.value = reqs
    drawChart()
    return
  }
  const xSpec = parseFieldKey(xKey)
  if (!xSpec) {
    message.warning('自定义预设的 X 字段无效')
    return
  }
  chartMode.value = 'xy'
  chartXyGroup.value = `自定义：${p.name}`
  chartFieldKeys.value = []
  chartAxisMap.value = {}
  chartControlMeta.value = {}
  chartRequests.value = {}
  chartSeries.value = []
  chartXySeries.value = []
  chartXyPairs.value = availableY.slice(0, 6).map((key) => {
    const ySpec = parseFieldKey(key) || xSpec
    const f = (catalog.value.fields || []).find(
      (item) => `${item.topic_id}:${item.label}` === key,
    )
    return {
      x: { ...xSpec },
      y: { ...ySpec },
      name: f ? f.tip || f.title : key,
      unit: f?.unit || '',
      unit_x: '',
      unit_y: f?.unit || '',
    }
  })
  drawChart()
}

function onControlChartChange(name) {
  chartControlPreset.value = name || null
  chartCustomId.value = null
  chartXyPairs.value = []
  if (!name) {
    chartControlMeta.value = {}
    chartRequests.value = {}
    return
  }
  const nameStr = String(name)
  if (nameStr.startsWith('custom:')) {
    const p = customPresets.value.find((item) => item.id === nameStr.slice(7))
    if (p) applyCustomPreset(p)
    else message.warning('该自定义预设不存在，可能已被删除')
    return
  }
  const group = (catalog.value.control_charts || []).find((g) => g.name === name)
  if (!group || !group.available) {
    message.warning('该控制图表在当前日志中不可用')
    return
  }
  chartPreset.value = null
  chartError.value = ''
  if (group.xy) {
    chartMode.value = 'xy'
    chartXyGroup.value = name
    chartFieldKeys.value = []
    chartAxisMap.value = {}
    chartRequests.value = {}
    chartControlMeta.value = {}
    chartSeries.value = []
    chartXySeries.value = []
    const pairs = buildControlChartPairs(group)
    chartXyPairs.value = pairs
    if (!pairs.length) {
      message.warning('该控制图表在当前日志中没有可用曲线')
      return
    }
    drawChart()
    return
  }
  chartMode.value = 'fields'
  chartXyGroup.value = null
  chartXySeries.value = []
  chartXyPairs.value = []
  const keys = []
  const axes = {}
  const meta = {}
  const reqs = {}
  const fallbackUnit =
    (group.series || []).map((s) => s.unitY).find((u) => !!u) || ''
  for (const s of group.series || []) {
    if (!s.available) continue
    const key = s.key || `${s.topic_id}:${s.label}`
    if (keys.includes(key)) continue
    let req
    if (s.y_obv && s.y_field) {
      req = { obv: s.y_obv, label: s.y_field, title: s.title, key }
    } else if (s.topic_id != null && s.label != null) {
      req = { topic_id: s.topic_id, label: s.label, key }
    } else {
      continue
    }
    keys.push(key)
    axes[key] = 'left'
    reqs[key] = req
    meta[key] = {
      scale: Number.isFinite(Number(s.zoomY)) ? Number(s.zoomY) : 1,
      offset: Number.isFinite(Number(s.translationY)) ? Number(s.translationY) : 0,
      name: s.meaningY || s.tip || s.title,
      unit: s.unitY || fallbackUnit,
      lineWidth: Math.max(1, Math.min(3, Number(s.penWidth) || 1.5)),
    }
  }
  chartFieldKeys.value = keys
  chartAxisMap.value = axes
  chartControlMeta.value = meta
  chartRequests.value = reqs
  if (keys.length) drawChart()
  else message.warning('该控制图表在当前日志中没有可用曲线')
}

function onChartFieldsChange(keys) {
  chartPreset.value = null
  chartControlPreset.value = null
  chartCustomId.value = null
  chartControlMeta.value = {}
  chartMode.value = 'fields'
  chartXyGroup.value = null
  chartXySeries.value = []
  chartXyPairs.value = []
  const axes = {}
  const reqs = {}
  for (const key of keys || []) {
    axes[key] = 'left'
    const spec = parseFieldKey(key)
    if (spec) reqs[key] = { ...spec, key }
  }
  chartAxisMap.value = axes
  chartRequests.value = reqs
  chartError.value = ''
  if (chartDrawTimer) clearTimeout(chartDrawTimer)
  chartDrawTimer = setTimeout(() => {
    chartDrawTimer = null
    drawChart()
  }, 250)
}

async function drawChart() {
  const id = currentId.value
  if (!id) return
  if (chartMode.value === 'xy') {
    const pairs = chartXyPairs.value || []
    if (!pairs.length) {
      chartError.value = '该 XY 轨迹在当前日志中没有可用字段'
      chartXySeries.value = []
      return
    }
    const token = ++chartToken
    chartLoading.value = true
    chartError.value = ''
    try {
      const { data } = await axios.post(
        `/rcd/${encodeURIComponent(id)}/chart`,
        { xy: pairs, max_points: 3000 },
        { timeout: 0 },
      )
      if (token !== chartToken) return
      chartXySeries.value = data.series || []
      chartSeries.value = []
    } catch (e) {
      if (token !== chartToken) return
      chartXySeries.value = []
      chartError.value = e.response?.data?.detail || `加载轨迹数据失败：${e.message}`
    } finally {
      if (token === chartToken) chartLoading.value = false
    }
    return
  }
  const fields = []
  for (const key of chartFieldKeys.value || []) {
    const req = chartRequests.value?.[key]
    if (req) {
      fields.push(req)
      continue
    }
    const spec = parseFieldKey(key)
    if (spec) fields.push({ ...spec, key })
  }
  if (!fields.length) {
    chartSeries.value = []
    chartXySeries.value = []
    chartError.value = ''
    return
  }
  const token = ++chartToken
  chartLoading.value = true
  chartError.value = ''
  try {
    const { data } = await axios.post(
      `/rcd/${encodeURIComponent(id)}/chart`,
      { fields, max_points: 3000 },
      { timeout: 0 },
    )
    if (token !== chartToken) return
    chartXySeries.value = []
    const cmeta = chartControlMeta.value || {}
    chartSeries.value = (data.series || []).map((s) => {
      const key = s.key || `${s.topic_id}:${s.label}`
      const axis = chartAxisMap.value[key] || s.axis || 'left'
      const meta = cmeta[key]
      if (!meta) return { ...s, key, axis }
      const points = (s.points || []).map((pt) => [
        pt[0],
        Number(pt[1]) * meta.scale + meta.offset,
      ])
      let min = null
      let max = null
      for (const pt of points) {
        const v = pt[1]
        if (min == null || v < min) min = v
        if (max == null || v > max) max = v
      }
      return {
        ...s,
        key,
        axis,
        points,
        min,
        max,
        tip: meta.name || s.tip,
        unit: meta.unit || '',
        lineWidth: meta.lineWidth,
      }
    })
  } catch (e) {
    if (token !== chartToken) return
    chartSeries.value = []
    chartError.value = e.response?.data?.detail || `加载曲线数据失败：${e.message}`
  } finally {
    if (token === chartToken) chartLoading.value = false
  }
}

function loadCustomPresets() {
  try {
    const raw = JSON.parse(localStorage.getItem(CUSTOM_PRESET_KEY) || '[]')
    if (!Array.isArray(raw)) return []
    return raw
      .filter(
        (p) =>
          p &&
          typeof p.id === 'string' &&
          typeof p.name === 'string' &&
          typeof p.x === 'string' &&
          Array.isArray(p.y),
      )
      .map((p) => ({
        id: p.id,
        name: p.name,
        x: p.x,
        y: p.y.filter((k) => typeof k === 'string'),
      }))
  } catch {
    return []
  }
}

function persistCustomPresets() {
  try {
    localStorage.setItem(CUSTOM_PRESET_KEY, JSON.stringify(customPresets.value))
  } catch {
    /* ignore */
  }
}

function openCustomPresetModal() {
  loadFieldCatalog()
  customEditingId.value = null
  customForm.value = { name: '', x: 'time_ts', y: [] }
  customPresetModal.value = true
}

function closeCustomPresetModal() {
  customPresetModal.value = false
  cancelCustomEdit()
}

function startEditCustomPreset(preset) {
  if (!preset) return
  customEditingId.value = preset.id
  customForm.value = {
    name: preset.name,
    x: isTimeAxisKey(preset.x) ? 'time_ts' : preset.x,
    y: [...(preset.y || [])],
  }
}

function cancelCustomEdit() {
  customEditingId.value = null
  customForm.value = { name: '', x: 'time_ts', y: [] }
}

function saveCustomPreset() {
  const name = String(customForm.value.name || '').trim()
  if (!name) {
    message.warning('请填写预设名称')
    return
  }
  const rawX = customForm.value.x || 'time_ts'
  const timeAxis = isTimeAxisKey(rawX)
  const x = timeAxis ? 'time_ts' : rawX
  const y = [...new Set((customForm.value.y || []).filter(Boolean))]
  if (!y.length) {
    message.warning('请至少选择一个 Y 字段')
    return
  }
  const limit = timeAxis ? 12 : 6
  if (y.length > limit) {
    message.warning(timeAxis ? '时间曲线最多选择 12 个 Y 字段' : 'XY 轨迹最多选择 6 个 Y 字段')
    return
  }
  const editingId = customEditingId.value
  const preset = {
    id: editingId || `cp_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
    name,
    x,
    y,
  }
  if (editingId) {
    customPresets.value = customPresets.value.map((item) =>
      item.id === editingId ? preset : item,
    )
  } else {
    customPresets.value = [preset, ...customPresets.value.filter((item) => item.name !== name)]
  }
  persistCustomPresets()
  const wasApplied = chartCustomId.value === preset.id
  customEditingId.value = null
  customForm.value = { name: '', x: 'time_ts', y: [] }
  if (wasApplied) applyCustomPreset(preset)
  message.success(`${editingId ? '已更新' : '已保存'}自定义预设：${name}`)
}

function removeCustomPreset(id) {
  customPresets.value = customPresets.value.filter((item) => item.id !== id)
  persistCustomPresets()
  if (customEditingId.value === id) cancelCustomEdit()
  if (chartCustomId.value === id) {
    chartCustomId.value = null
    chartControlPreset.value = null
    chartMode.value = 'fields'
    chartSeries.value = []
    chartXySeries.value = []
    chartXyPairs.value = []
    chartFieldKeys.value = []
    chartRequests.value = {}
  }
}

function applyCustomPresetFromModal(preset) {
  customPresetModal.value = false
  applyCustomPreset(preset)
}

function onPresetChange(name) {
  if (!name) return
  const p = catalog.value.presets.find((item) => item.name === name)
  if (!p || !p.available) {
    message.warning('该预设字段在当前日志中不存在')
    return
  }
  anFieldKey.value = `${p.topic_id}:${p.label}`
  anFunc.value = p.default_func || '过载检测'
  if (p.kwargs && p.kwargs.threshold != null) anThreshold.value = Number(p.kwargs.threshold)
  if (p.kwargs && p.kwargs.sample_interval != null) {
    anInterval.value = Number(p.kwargs.sample_interval)
  }
  analysisError.value = ''
  runAnalysis()
}

function onFieldChange() {
  anPreset.value = null
  analysisError.value = ''
}

function onFuncChange(value) {
  if (value === '过载检测' && anThreshold.value == null) anThreshold.value = 2000
  if (value === '积分过流') {
    if (anThreshold.value == null) anThreshold.value = 2000
    if (anInterval.value == null) anInterval.value = 0.01
  }
  analysisError.value = ''
}

async function runAnalysis() {
  const id = currentId.value
  const field = analysisField.value
  if (!id || !field) {
    message.warning('请先选择分析字段')
    return
  }
  const token = ++analysisToken
  analysisLoading.value = true
  analysisError.value = ''
  try {
    const params = {
      func: anFunc.value,
      topic_id: field.topic_id,
      label: field.label,
    }
    if (anFunc.value !== '数据统计' && anThreshold.value != null) {
      params.threshold = anThreshold.value
    }
    if (anFunc.value === '积分过流' && anInterval.value != null) {
      params.interval = anInterval.value
    }
    const { data } = await axios.get(`/rcd/${encodeURIComponent(id)}/analysis`, {
      params,
      timeout: 0,
    })
    if (token !== analysisToken) return
    analysis.value = data
  } catch (e) {
    if (token !== analysisToken) return
    analysis.value = null
    analysisError.value = e.response?.data?.detail || `分析失败：${e.message}`
  } finally {
    if (token === analysisToken) analysisLoading.value = false
  }
}

function viewAnalysisFieldInChart() {
  const f = analysis.value?.field
  if (!f) return
  const key = `${f.topic_id}:${f.label}`
  chartMode.value = 'fields'
  chartPreset.value = null
  chartControlPreset.value = null
  chartCustomId.value = null
  chartControlMeta.value = {}
  chartXyGroup.value = null
  chartXySeries.value = []
  chartXyPairs.value = []
  chartFieldKeys.value = [key]
  chartAxisMap.value = { [key]: 'left' }
  chartRequests.value = { [key]: { topic_id: f.topic_id, label: f.label, key } }
  chartError.value = ''
  tab.value = 'chart'
  loadFieldCatalog().then(() => drawChart())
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
    if (selectedId.value !== id) selectedId.value = id
  }
  loadCurrent(id)
})

watch(
  () => props.requestedFileId,
  async (id) => {
    if (!id) return
    try {
      await loadRcdFiles()
      if (rcdFiles.value.some((f) => f.id === id)) {
        loadFileById(id)
      } else {
        message.warning('目标 RCD 文件不在日志列表中')
      }
    } catch {
      /* ignore */
    }
  },
  { immediate: true },
)

onMounted(() => {
  customPresets.value = loadCustomPresets()
  refreshFiles()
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
  --rcd-border: rgba(255, 255, 255, 0.14);
  --rcd-muted: rgba(255, 255, 255, 0.72);
  --rcd-card: #1c2029;
  --rcd-sub: #232833;
  --rcd-accent: #4ade80;
}

.manual-check-section {
  margin-top: 14px;
}

.manual-check-summary {
  margin-left: 8px;
  font-weight: 400;
  font-size: 12px;
}

.manual-check-list {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.manual-check-item {
  border: 1px solid var(--rcd-border);
  border-radius: 8px;
  padding: 8px 10px;
  background: var(--rcd-sub);
}

.manual-check-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.manual-check-msg {
  margin-top: 4px;
  line-height: 1.5;
  word-break: break-word;
}

.manual-metrics {
  max-height: 360px;
  overflow: auto;
  margin: 8px 0 0;
  padding: 10px;
  border-radius: 6px;
  background: var(--rcd-sub);
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
}
[data-theme='dark'] .rcd-view .link-btn,
[data-theme='dark'] .rcd-view .topic-link,
[data-theme='dark'] .rcd-view .occ-chip:hover {
  color: #60a5fa;
}
[data-theme='dark'] .rcd-view .sev-tag {
  color: #fbbf24;
}
[data-theme='dark'] .rcd-view .sev-tag.error {
  color: #fca5a5;
}
[data-theme='dark'] .rcd-view .sel-text.lv-alarm {
  color: #fbbf24;
}
[data-theme='dark'] .rcd-view .sel-text.lv-error {
  color: #fca5a5;
}
[data-theme='dark'] .rcd-view .sel-text.lv-normal {
  color: #86efac;
}
[data-theme='dark'] .rcd-view .ok-text {
  color: #4ade80;
}
[data-theme='dark'] .rcd-view .sev-text.error {
  color: #fca5a5;
}
[data-theme='dark'] .rcd-view .sev-text.alarm,
[data-theme='dark'] .rcd-view .mini-table td.warn,
[data-theme='dark'] .rcd-view .chip.warn,
[data-theme='dark'] .rcd-view .analysis-headline.warn {
  color: #fbbf24;
}
[data-theme='dark'] .rcd-view .tl-all-clear {
  color: #86efac;
}
[data-theme='dark'] .rcd-view .rcd-empty.error .empty-title,
[data-theme='dark'] .rcd-view .diag-state.error,
[data-theme='dark'] .rcd-view .occ-dur.pending {
  color: #fca5a5;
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
  white-space: normal;
  overflow: visible;
  min-width: 0;
}

.quick-pick {
  width: min(640px, 100%);
  text-align: left;
  border: 1px solid var(--rcd-border);
  border-radius: 10px;
  background: var(--rcd-sub);
  padding: 10px 12px;
  margin: 4px 0;
}
.quick-pick-title {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 7px;
}
.quick-pick-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 220px;
  overflow: auto;
}
.quick-pick-item {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 10px;
  width: 100%;
  text-align: left;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font-family: inherit;
  font-size: 12px;
  padding: 4px 6px;
  cursor: pointer;
}
.quick-pick-item:hover {
  border-color: rgba(37, 99, 235, 0.45);
  background: rgba(37, 99, 235, 0.08);
}
.quick-pick-name {
  word-break: break-all;
}
.quick-pick-meta {
  color: var(--rcd-muted);
  font-size: 11px;
  white-space: nowrap;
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
  flex-wrap: wrap;
  gap: 2px 8px;
  min-width: 0;
  overflow: visible;
}

.summary-name {
  font-size: 13px;
  font-weight: 600;
  white-space: normal;
  overflow: visible;
  max-width: none;
  word-break: break-all;
}

.summary-meta {
  color: var(--rcd-muted);
  font-size: 12px;
  white-space: normal;
  overflow: visible;
  word-break: break-word;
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
  white-space: normal;
  overflow: visible;
  word-break: break-all;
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

.tl-select {
  width: 136px;
}

.tl-module {
  width: 168px;
}

.chart-preset {
  width: 200px;
}

.chart-control {
  width: 225px;
}

.chart-fields {
  width: 380px;
  max-width: 100%;
}

.chart-card {
  padding: 10px 12px;
}

.chart-preset-hint {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 7px;
  border: 1px solid var(--rcd-border);
  background: var(--rcd-sub);
  font-size: 12px;
  line-height: 1.5;
}

.chart-preset-hint-title {
  flex-shrink: 0;
  font-weight: 600;
  color: var(--rcd-accent);
}

.chart-preset-hint-text {
  color: inherit;
  word-break: break-word;
}

.cp-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.cp-tip {
  font-size: 12px;
  line-height: 1.5;
}

.cp-editing {
  padding: 5px 9px;
  border-radius: 6px;
  background: rgba(24, 160, 88, 0.12);
  color: var(--rcd-accent);
  font-size: 12px;
}

.cp-item.editing {
  border-color: var(--rcd-accent);
  box-shadow: 0 0 0 1px rgba(24, 160, 88, 0.25);
}

.cp-row {
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr);
  align-items: center;
  gap: 8px;
}

.cp-label {
  font-size: 12.5px;
  color: var(--rcd-muted);
}

.cp-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.cp-list-title {
  margin-top: 4px;
  font-size: 12.5px;
  font-weight: 600;
}

.cp-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 240px;
  overflow-y: auto;
}

.cp-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 9px;
  border: 1px solid var(--rcd-border);
  border-radius: 7px;
  background: var(--rcd-sub);
}

.cp-item-main {
  min-width: 0;
  flex: 1;
}

.cp-item-name {
  font-size: 12.5px;
  font-weight: 600;
}

.cp-item-desc {
  font-size: 11.5px;
  line-height: 1.4;
  word-break: break-word;
}

.cp-item-actions {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}

.cp-empty {
  font-size: 12px;
  padding: 6px 0;
}

.an-preset {
  width: 218px;
}

.an-field {
  width: 420px;
  max-width: 100%;
}

.an-func {
  width: 132px;
}

.an-num {
  width: 128px;
}

.analysis-bar {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.result-block {
  margin-top: 12px;
}

.result-note {
  margin-top: 10px;
}

.col-head {
  line-height: 1.3;
}

.col-tip {
  font-weight: 600;
  white-space: normal;
  word-break: break-all;
}

.col-label {
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Consolas, 'Liberation Mono', monospace;
  color: var(--rcd-muted);
  font-weight: 400;
  white-space: normal;
  overflow: visible;
  word-break: break-word;
}

.cell-tr {
  line-height: 1.35;
}

.cell-tr-main {
  word-break: break-all;
}

.cell-tr-raw {
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Consolas, 'Liberation Mono', monospace;
  color: var(--rcd-muted);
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

.topic-name-cell {
  line-height: 1.3;
}

.topic-title-sub {
  font-size: 11px;
  color: var(--rcd-muted);
  white-space: normal;
  overflow: visible;
  word-break: break-word;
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
  .data-topic-select,
  .an-field,
  .an-preset,
  .chart-preset,
  .chart-control,
  .chart-fields,
  .tl-select,
  .tl-module {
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

<style scoped>
.card-head-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 8px;
}

.card-head-row .card-title {
  margin-bottom: 0;
}

.tl-overview-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 12px;
}

.tl-overview-main {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12.5px;
}

.tl-overview-item {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
}

.tl-overview-item b {
  font-size: 14px;
}

.ok-text {
  color: #16a34a;
  font-weight: 600;
}

.sev-text {
  font-weight: 600;
}

.sev-text.error {
  color: #dc2626;
}

.sev-text.alarm {
  color: #d97706;
}

.tl-all-clear {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 10px 12px;
  border-radius: 8px;
  background: rgba(34, 197, 94, 0.08);
  color: #15803d;
  font-size: 13px;
}

.ok-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #22c55e;
  display: inline-block;
  flex: 0 0 auto;
}

.alert-group-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 310px;
  overflow: auto;
  padding-right: 6px;
  overscroll-behavior: contain;
}

.alert-group-list::-webkit-scrollbar {
  width: 6px;
}

.alert-group-list::-webkit-scrollbar-thumb {
  background: rgba(100, 116, 139, 0.32);
  border-radius: 999px;
}

.alert-group {
  display: block;
  width: 100%;
  text-align: left;
  font-family: inherit;
  color: inherit;
  cursor: pointer;
  border: 1px solid var(--rcd-border);
  border-left: 3px solid #f59e0b;
  border-radius: 8px;
  background: var(--rcd-sub);
  padding: 8px 10px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.alert-group.lv-error {
  border-left-color: #ef4444;
}

.alert-group:hover,
.alert-group.active {
  border-color: rgba(37, 99, 235, 0.45);
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.12);
}

.ag-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  margin-bottom: 3px;
}

.sev-tag {
  display: inline-block;
  font-size: 11px;
  line-height: 18px;
  padding: 0 6px;
  border-radius: 4px;
  font-weight: 600;
  background: rgba(245, 158, 11, 0.16);
  color: #b45309;
}

.sev-tag.error {
  background: rgba(239, 68, 68, 0.14);
  color: #b91c1c;
}

.ag-time {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.ag-duration {
  color: var(--rcd-muted);
  font-size: 11.5px;
}

.ag-module {
  margin-left: auto;
  font-size: 11px;
  line-height: 17px;
  padding: 0 5px;
  border-radius: 4px;
  background: rgba(127, 127, 127, 0.14);
  color: var(--rcd-muted);
}

.ag-title {
  font-size: 13px;
  font-weight: 600;
}

.ag-desc {
  font-size: 12.5px;
  margin-top: 1px;
  word-break: break-word;
}

.ag-advice {
  margin-top: 5px;
  padding: 5px 8px;
  border-radius: 6px;
  background: rgba(37, 99, 235, 0.07);
  color: var(--rcd-muted);
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}

.ag-occs {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}

.occ-chip {
  font-size: 11px;
  line-height: 19px;
  padding: 0 6px;
  border-radius: 4px;
  background: rgba(127, 127, 127, 0.13);
  color: var(--rcd-muted);
  font-variant-numeric: tabular-nums;
}

.occ-chip:hover {
  background: rgba(37, 99, 235, 0.15);
  color: #2563eb;
}

.tl-legend {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-size: 11.5px;
  color: var(--rcd-muted);
}

.tl-legend span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.tl-legend .lg {
  width: 12px;
  height: 8px;
  border-radius: 2px;
  display: inline-block;
}

.tl-legend .lg.normal {
  background: rgba(34, 197, 94, 0.55);
}

.tl-legend .lg.alarm {
  background: rgba(245, 158, 11, 0.88);
}

.tl-legend .lg.error {
  background: rgba(239, 68, 68, 0.88);
}

.tl-lane-controls {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
}

.link-btn {
  border: none;
  background: transparent;
  color: #2563eb;
  cursor: pointer;
  font-family: inherit;
  font-size: 12px;
  padding: 0;
}

.link-btn:hover {
  text-decoration: underline;
}

.tl-selected {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  padding: 6px 9px;
  margin-bottom: 6px;
  border-radius: 7px;
  background: rgba(37, 99, 235, 0.07);
  font-size: 12.5px;
}

.sel-text.lv-alarm {
  color: #b45309;
  font-weight: 600;
}

.sel-text.lv-error {
  color: #b91c1c;
  font-weight: 600;
}

.sel-text.lv-normal {
  color: #15803d;
  font-weight: 600;
}

.seg-pills {
  display: inline-flex;
  padding: 2px;
  border-radius: 8px;
  border: 1px solid var(--rcd-border);
  background: var(--rcd-card);
  gap: 2px;
}

.seg-pills button {
  border: none;
  background: transparent;
  color: var(--rcd-muted);
  font-family: inherit;
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 6px;
  cursor: pointer;
  white-space: nowrap;
}

.seg-pills button:hover {
  color: var(--rcd-accent);
}

.seg-pills button.active {
  background: rgba(24, 160, 88, 0.14);
  color: var(--rcd-accent);
  font-weight: 600;
}

.ov-summary-line {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 8px;
}

.ov-alert-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 8px;
}

.ov-alert-item {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  text-align: left;
  border: 1px solid transparent;
  background: var(--rcd-sub);
  color: inherit;
  font-family: inherit;
  font-size: 12px;
  padding: 4px 8px;
  border-radius: 6px;
  cursor: pointer;
}

.ov-alert-item:hover {
  border-color: rgba(37, 99, 235, 0.35);
}

.ov-alert-text {
  flex: 1 1 auto;
  min-width: 0;
  white-space: normal;
  overflow: visible;
  word-break: break-word;
  line-height: 1.4;
}

.ov-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 8px 0 4px;
}

.ov-field-summary {
  line-height: 1.6;
  margin-bottom: 4px;
}

.tech-details {
  margin-top: 10px;
  font-size: 12px;
}

.tech-details > summary {
  cursor: pointer;
  color: var(--rcd-muted);
  user-select: none;
  padding: 3px 0;
}

.tech-details > summary:hover {
  color: var(--rcd-accent);
}

.tech-details[open] > summary {
  margin-bottom: 6px;
}

.analysis-bar {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.chart-hidden-note {
  font-size: 11.5px;
}

.chart-caption {
  font-size: 12.5px;
  font-weight: 600;
  margin-bottom: 4px;
}

.analysis-result {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.analysis-headline {
  font-size: 15px;
  font-weight: 600;
}

.analysis-headline.warn {
  color: #b45309;
}

.analysis-detail {
  font-size: 13px;
  color: var(--rcd-muted);
}

.analysis-first {
  font-size: 12.5px;
}

.analysis-stats {
  margin-top: 8px;
  grid-template-columns: repeat(5, minmax(0, 1fr));
}
</style>
