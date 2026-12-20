<template>
  <div
    class="es-view"
    @dragover.prevent="onDragOver"
    @dragleave.prevent="onDragLeave"
    @drop.prevent="onDrop"
  >
    <div class="es-toolbar">
      <n-select
        v-model:value="selectedId"
        class="bundle-select"
        size="small"
        filterable
        :options="bundleOptions"
        :loading="bundlesLoading"
        placeholder="选择诊断包（EVT + SENS）"
      />
      <n-button
        size="small"
        type="primary"
        :disabled="!selectedId"
        @click="loadSelectedBundle"
      >
        加载
      </n-button>
      <n-button size="small" secondary :loading="uploading" @click="pickNewDir">
        上传日志目录
      </n-button>
      <n-button size="small" secondary :loading="uploading" @click="pickNewFiles">
        选择文件
      </n-button>
      <n-button size="small" secondary @click="openLibraryModal('new')">
        从现有文件创建
      </n-button>
      <n-button
        v-if="currentId && selectedId === currentId"
        size="small"
        secondary
        :loading="uploading"
        @click="pickAppendFiles"
      >
        追加文件
      </n-button>
      <n-button size="small" secondary :loading="bundlesLoading" @click="refreshBundles()">
        刷新
      </n-button>
      <n-popconfirm
        v-if="currentId && selectedId === currentId"
        @positive-click="removeBundle"
      >
        <template #trigger>
          <n-button size="small" secondary type="error" :loading="deleting">
            删除诊断包
          </n-button>
        </template>
        确定删除整个诊断包及其中的日志文件吗？
      </n-popconfirm>
      <span class="toolbar-hint">
        选择诊断包后点击「加载」查看；上传日志目录会自动索引其中的 EVT / SENS / RCD / 激光日志
      </span>
      <input
        ref="fileInput"
        type="file"
        accept=".hiklog"
        multiple
        style="display: none"
        @change="onFilePicked"
      />
      <input
        ref="dirInput"
        type="file"
        webkitdirectory
        multiple
        style="display: none"
        @change="onDirPicked"
      />
    </div>

    <div v-if="draggingOver" class="drop-mask">
      <div class="drop-mask-inner">
        <div class="drop-title">松开鼠标上传日志目录</div>
        <div class="drop-sub">支持一次拖入 EVT / SENS / RCD / 激光日志，自动创建诊断包索引并按时间对齐</div>
      </div>
    </div>

    <!-- 空状态 -->
    <div v-if="!currentId && !bundlesLoading" class="es-empty">
      <div class="empty-title">EVT / SENS / RCD / 激光 联合诊断</div>
      <div class="empty-sub">
        选择已有诊断包后点击「加载」查看，或上传一次故障现场的日志目录：
        目录内的 EVT 事件、SENS 感知、RCD 状态与激光日志会自动建立索引并对齐到同一条时间线。
      </div>
      <div v-if="evtSensBundles.length" class="quick-bundles">
        <div class="quick-bundles-title">已有诊断包（点击加载）</div>
        <div class="quick-bundles-list">
          <button
            v-for="b in evtSensBundles"
            :key="b.id"
            type="button"
            class="quick-bundle"
            @click="loadBundleFromList(b.id)"
          >
            <span class="quick-bundle-name">{{ b.name || b.id }}</span>
            <span class="quick-bundle-meta">{{ bundleMetaText(b) }}</span>
          </button>
        </div>
      </div>
      <div v-else class="feature-grid">
        <div class="feature-card">
          <div class="feature-tag evt">EVT 事件日志</div>
          <div class="feature-name">任务 · 告警 · 决策状态</div>
          <div class="feature-desc">
            自动把事件码翻译成中文，合并重复状态跳转，配对告警起止时间计算持续时长，
            并给出排查建议。
          </div>
        </div>
        <div class="feature-card">
          <div class="feature-tag sens">SENS 感知日志</div>
          <div class="feature-name">耗时 · 障碍距离 · 轨迹</div>
          <div class="feature-desc">
            统计逐帧感知处理耗时、四向最近障碍距离、障碍物数量，绘制车体轨迹与障碍物
            观测点分布。
          </div>
        </div>
        <div class="feature-card">
          <div class="feature-tag rcd">RCD 状态日志</div>
          <div class="feature-name">定位 · 控制 · 状态告警</div>
          <div class="feature-desc">
            把 RCD 状态时间线与事件、感知日志叠加到同一时间轴，定位问题时刻涉及的
            RCD 日志文件，并可一键跳转到完整 RCD 查看器。
          </div>
        </div>
        <div class="feature-card">
          <div class="feature-tag laser">激光轮廓 + 统一回放</div>
          <div class="feature-name">总时间轴 · 轮廓 · 感知障碍物</div>
          <div class="feature-desc">
            激光日志按位姿还原周边轮廓，与感知日志记录的障碍物位置同时显示，
            在一条总时间轴上看任意时刻的现场轮廓。
          </div>
        </div>
      </div>
      <div class="empty-actions">
        <n-button type="primary" :loading="uploading" @click="pickNewDir">
          选择日志目录
        </n-button>
        <n-button secondary :loading="uploading" @click="pickNewFiles">
          选择单个 / 多个文件
        </n-button>
        <n-button secondary @click="openLibraryModal('new')">
          从现有文件创建
        </n-button>
      </div>
      <div class="empty-hint">
        也可以直接把日志目录或日志文件拖到本页面；诊断包只保存文件索引，相同内容不会重复保存。
      </div>
    </div>

    <div v-else-if="!currentId && bundlesLoading" class="es-state">
      <n-spin size="large" />
      <span>正在加载诊断包列表…</span>
    </div>

    <div v-else-if="overviewLoading && !overview" class="es-state">
      <n-spin size="large" />
      <span>正在解析并合并 EVT / SENS 日志…</span>
    </div>

    <div v-else-if="overviewError" class="es-empty error">
      <div class="empty-title">解析诊断包失败</div>
      <div class="empty-sub">{{ overviewError }}</div>
      <n-button size="small" @click="reloadCurrent">重试</n-button>
    </div>

    <template v-else-if="overview">
      <!-- 诊断包头部 -->
      <div class="card bundle-head">
        <div class="bundle-head-main">
          <div class="bundle-title-row">
            <span class="bundle-name">{{ overview.name }}</span>
            <span v-if="overview.robot_id" class="robot-chip">AGV {{ overview.robot_id }}</span>
            <span class="bundle-time">
              {{ fmtDateTime(overview.start_ms) }} ~ {{ fmtClock(overview.end_ms) }}
              · 共 {{ fmtDurSec(overview.duration) }}
            </span>
          </div>
          <div class="bundle-meta-line">
            <span v-if="fileCounts.evt" class="file-count-badge evt">EVT {{ fileCounts.evt }} 个</span>
            <span v-if="fileCounts.sens" class="file-count-badge sens">SENS {{ fileCounts.sens }} 个</span>
            <span v-if="fileCounts.rcd" class="file-count-badge rcd">RCD {{ fileCounts.rcd }} 个</span>
            <span v-if="fileCounts.laser" class="file-count-badge laser">LASER {{ fileCounts.laser }} 个</span>
            <span class="muted small">共 {{ fmtSize(fileCounts.size) }}</span>
            <button class="link-btn" type="button" @click="showFiles = !showFiles">
              {{ showFiles ? '收起文件' : `查看文件（${overview.files.length}）` }}
            </button>
          </div>
          <div v-if="showFiles" class="bundle-files">
            <span
              v-for="f in overview.files"
              :key="f.name"
              class="file-chip"
              :class="f.type"
              :title="fileTooltip(f)"
            >
              <b>{{ (f.type || '?').toUpperCase() }}</b>
              <span class="file-chip-name">{{ f.name }}</span>
              <span class="muted">{{ fmtSize(f.size) }}</span>
              <n-popconfirm v-if="f.type !== 'error'" @positive-click="removeFile(f.name)">
                <template #trigger>
                  <button class="file-x" type="button" title="从诊断包移除">×</button>
                </template>
                从诊断包移除 {{ f.name }}？
              </n-popconfirm>
              <span v-else class="file-error" :title="f.error">解析失败</span>
            </span>
          </div>
        </div>
      </div>

      <div class="es-tabs">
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
        <div class="tab-extra">
          <span v-if="overviewLoading" class="muted">正在更新…</span>
          <span v-else class="muted">
            {{ overview.files.filter((f) => f.type === 'evt').length }} 个 EVT ·
            {{ overview.files.filter((f) => f.type === 'sens').length }} 个 SENS
            <template v-if="overview.files.filter((f) => f.type === 'rcd').length">
              · {{ overview.files.filter((f) => f.type === 'rcd').length }} 个 RCD
            </template>
            <template v-if="overview.files.filter((f) => f.type === 'laser').length">
              · {{ overview.files.filter((f) => f.type === 'laser').length }} 个激光
            </template>
          </span>
        </div>
      </div>

      <!-- ═════════ 总览 ═════════ -->
      <div v-show="tab === 'overview'" class="panel">
        <div class="stat-grid">
          <div class="stat-card clickable" @click="setTab('evt')">
            <div class="stat-label">EVT 事件 / 告警</div>
            <div class="stat-value">
              {{ stats.evt_events.toLocaleString() }}
              <span class="stat-unit">事件</span>
            </div>
            <div class="stat-sub">
              <span v-if="stats.evt_alarm_groups" class="sev-text alarm">
                {{ stats.evt_alarm_groups }} 类告警 · {{ stats.evt_alarms }} 条记录
              </span>
              <span v-else class="ok-text">未发现告警事件</span>
            </div>
          </div>
          <div class="stat-card clickable" @click="setTab('evt')">
            <div class="stat-label">决策状态</div>
            <div class="stat-value">
              {{ fmtDurMs(stats.decision_waiting_ms) }}
              <span class="stat-unit">等待恢复</span>
            </div>
            <div class="stat-sub">决策状态切换 {{ stats.decision_changes }} 次</div>
          </div>
          <div class="stat-card clickable" @click="setTab('sens')">
            <div class="stat-label">SENS 感知处理</div>
            <div class="stat-value">
              {{ stats.sens_frames.toLocaleString() }}
              <span class="stat-unit">帧</span>
            </div>
            <div class="stat-sub" v-if="overview.sens">
              平均 {{ overview.sens.cost.avg ?? '—' }} ms ·
              P95 {{ overview.sens.cost.p95 ?? '—' }} ms ·
              最大 {{ overview.sens.cost.max ?? '—' }} ms
            </div>
            <div class="stat-sub" v-else>未包含 SENS 日志</div>
          </div>
          <div class="stat-card clickable" @click="setTab('sens')">
            <div class="stat-label">最近障碍距离</div>
            <div class="stat-value">
              {{ overview.sens?.distance?.nearest ? Math.round(overview.sens.distance.nearest.mm) : '—' }}
              <span class="stat-unit">mm</span>
            </div>
            <div class="stat-sub" v-if="overview.sens?.distance?.nearest">
              {{ overview.sens.distance.nearest.name }} ·
              {{ fmtClock(overview.sens.distance.nearest.wall_ms) }}
            </div>
            <div class="stat-sub" v-else>无 SENS 障碍距离数据</div>
          </div>
          <div class="stat-card clickable" @click="setTab('sens')">
            <div class="stat-label">障碍物数量</div>
            <div class="stat-value">
              {{ stats.sens_obs_max ?? '—' }}
              <span class="stat-unit">个峰值</span>
            </div>
            <div class="stat-sub" v-if="overview.sens">
              平均 {{ overview.sens.obstacles.avg ?? '—' }} 个/帧 ·
              累计观测 {{ overview.sens.obstacles.total_observations.toLocaleString() }} 次
            </div>
            <div class="stat-sub" v-else>—</div>
          </div>
          <div class="stat-card clickable" @click="setTab('sens')">
            <div class="stat-label">感知错误 / 告警码</div>
            <div class="stat-value">
              <span :class="stats.sens_error_count || stats.sens_warning_count ? 'sev-text error' : 'ok-text'">
                {{ stats.sens_error_count + stats.sens_warning_count ? '异常' : '正常' }}
              </span>
            </div>
            <div class="stat-sub">
              错误 {{ stats.sens_error_count }} · 告警 {{ stats.sens_warning_count }}
            </div>
          </div>
          <div class="stat-card clickable" @click="setTab('rcd')">
            <div class="stat-label">RCD 状态告警</div>
            <div class="stat-value">
              {{ stats.rcd_alerts ?? 0 }}
              <span class="stat-unit">条</span>
            </div>
            <div class="stat-sub" v-if="stats.rcd_files">
              {{ stats.rcd_groups }} 类 · {{ stats.rcd_files }} 个 RCD 文件
            </div>
            <div class="stat-sub" v-else>未关联 RCD 日志</div>
          </div>
        </div>

        <!-- 诊断结论 -->
        <div class="card findings-card">
          <div class="card-head-row">
            <div class="card-title">诊断结论</div>
            <div class="muted small">按严重程度自动汇总 EVT 告警、决策状态、感知耗时与障碍距离</div>
          </div>
          <div v-if="!overview.findings.length" class="empty-line">暂无诊断发现</div>
          <div v-else class="finding-list">
            <div
              v-for="(f, i) in overview.findings"
              :key="i"
              class="finding"
              :class="'lv-' + f.level"
            >
              <div class="finding-head">
                <span class="lv-dot"></span>
                <span class="finding-title">{{ f.title }}</span>
                <span class="finding-src">{{ sourceLabel(f.source) }}</span>
                <span v-if="f.wall_ms" class="finding-time">{{ fmtClock(f.wall_ms) }}</span>
                <button
                  v-if="f.wall_ms"
                  class="link-btn finding-loc"
                  type="button"
                  @click="openCorrelation(f.wall_ms)"
                >
                  关联定位 →
                </button>
              </div>
              <div class="finding-detail">{{ f.detail }}</div>
              <div v-if="f.advice" class="finding-advice">排查建议：{{ f.advice }}</div>
            </div>
          </div>
        </div>

        <!-- 时间分布 -->
        <div class="card density-card">
          <div class="card-head-row">
            <div class="card-title">时间分布</div>
            <div class="density-legend">
              <span><i class="lg evt"></i>EVT 事件</span>
              <span><i class="lg alarm"></i>EVT 告警</span>
              <span><i class="lg wait"></i>决策等待</span>
              <span><i class="lg cost"></i>SENS 耗时</span>
              <span><i class="lg obs"></i>障碍数量</span>
              <span><i class="lg rcd"></i>RCD 告警</span>
            </div>
          </div>
          <div v-if="overview.bins.length" class="density-wrap">
            <svg
              class="density-svg"
              viewBox="0 0 1000 122"
              preserveAspectRatio="none"
              @mouseleave="binHover = null"
            >
              <line x1="0" x2="1000" y1="38" y2="38" class="d-grid" />
              <line x1="0" x2="1000" y1="68" y2="68" class="d-grid" />
              <line x1="0" x2="1000" y1="98" y2="98" class="d-grid" />
              <g v-for="b in densityBars" :key="b.i">
                <rect :x="b.x" :y="38 - b.evtH" :width="b.w" :height="b.evtH" class="d-evt" />
                <rect
                  v-if="b.alarmH"
                  :x="b.x"
                  :y="38 - b.alarmH"
                  :width="b.w"
                  :height="b.alarmH"
                  class="d-alarm"
                />
                <rect
                  v-if="b.evt_waiting"
                  :x="b.x"
                  y="44"
                  :width="b.w"
                  height="8"
                  class="d-wait"
                />
                <rect
                  v-if="b.costH"
                  :x="b.x"
                  :y="68 - b.costH"
                  :width="b.w"
                  :height="b.costH"
                  class="d-cost"
                />
                <rect
                  v-if="b.obsH"
                  :x="b.x"
                  :y="98 - b.obsH"
                  :width="b.w"
                  :height="b.obsH"
                  class="d-obs"
                />
                <rect
                  v-if="b.rcdH"
                  :x="b.x"
                  :y="116 - b.rcdH"
                  :width="b.w"
                  :height="b.rcdH"
                  class="d-rcd"
                />
                <rect
                  :x="b.x"
                  y="0"
                  :width="b.w"
                  height="118"
                  fill="transparent"
                  @mouseenter="binHover = b.i"
                />
              </g>
            </svg>
            <div class="density-axis">
              <span v-for="p in [0, 25, 50, 75, 100]" :key="p" :style="{ left: p + '%' }">
                {{ fmtRel((overview.duration * p) / 100) }}
              </span>
            </div>
            <div v-if="hoverBin" class="bin-hover">
              <b>{{ fmtRel(hoverBin.t0) }} ~ {{ fmtRel(hoverBin.t1) }}</b>
              <span>EVT 事件 {{ hoverBin.evt_events }} 条</span>
              <span v-if="hoverBin.evt_alarms" class="sev-text alarm">
                告警 {{ hoverBin.evt_alarms }} 条
              </span>
              <span v-if="hoverBin.evt_waiting" class="sev-text alarm">决策等待中</span>
              <span v-if="hoverBin.sens_cost != null">感知耗时均值 {{ hoverBin.sens_cost }} ms</span>
              <span v-if="hoverBin.sens_obs != null">障碍物 {{ hoverBin.sens_obs }} 个</span>
              <span v-if="hoverBin.dist_min != null">最近障碍 {{ hoverBin.dist_min }} mm</span>
              <span v-if="hoverBin.rcd_alarms" class="sev-text alarm">
                RCD 告警 {{ hoverBin.rcd_alarms }} 条
              </span>
            </div>
            <div v-else class="bin-hover muted">
              悬停可查看该时间片的 EVT 事件、告警、决策等待与 SENS 感知统计
            </div>
          </div>
          <div v-else class="empty-line">日志时长不足，无法绘制时间分布</div>
        </div>

        <!-- 联合时间线 -->
        <div class="card timeline-card">
          <div class="card-head-row">
            <div class="card-title">联合状态时间线</div>
            <div class="muted small">
              EVT 状态告警 / 决策状态 / 任务状态，与 SENS 障碍距离、感知状态、RCD 状态告警对齐到同一时间轴，点击色块查看详情
            </div>
          </div>
          <div v-if="!overview.lanes.length" class="empty-line">暂无可展示的状态时间线</div>
          <RcdTimeline
            v-else
            :lanes="overview.lanes"
            :duration="overview.duration"
            :wall-start-ms="overview.start_ms"
            :selected="selectedLaneSeg?.seg"
            @select="onLaneSelect"
          />
          <div
            v-if="selectedLaneSeg"
            class="selected-seg"
            :class="'lv-' + selectedLaneSeg.seg.level"
          >
            <div class="selected-seg-head">
              <span class="seg-mod">{{ selectedLaneSeg.lane.module }}</span>
              <b>{{ selectedLaneSeg.lane.tip }}</b>
              <span class="seg-time">
                {{ fmtClock(overview.start_ms + selectedLaneSeg.seg.start * 1000) }} ~
                {{ fmtClock(overview.start_ms + selectedLaneSeg.seg.end * 1000) }}
                · 持续 {{ fmtDurSec(selectedLaneSeg.seg.end - selectedLaneSeg.seg.start) }}
              </span>
              <button class="link-btn" type="button" @click="selectedLaneSeg = null">关闭</button>
            </div>
            <div class="selected-seg-text">{{ selectedLaneSeg.seg.text }}</div>
            <div v-if="selectedLaneSeg.seg.advice" class="selected-seg-advice">
              排查建议：{{ selectedLaneSeg.seg.advice }}
            </div>
          </div>
        </div>
      </div>

      <!-- ═════════ 统一回放 ═════════ -->
      <div v-show="tab === 'replay'" class="panel">
        <UnifiedReplayPanel
          :bundle-id="currentId"
          :dist-threshold="distThreshold"
          :active="tab === 'replay'"
          @changed="onReplayChanged"
        />
      </div>

      <!-- ═════════ 关联定位 ═════════ -->
      <div v-show="tab === 'focus'" class="panel">
        <div class="card">
          <div class="card-head-row">
            <div class="card-title">问题时间点</div>
            <div class="focus-controls">
              <span class="muted small">前后关联窗口</span>
              <n-select
                v-model:value="corrWindow"
                size="small"
                :options="CORR_WINDOWS"
                style="width: 104px"
              />
              <span v-if="corrLoading" class="muted small">正在关联…</span>
            </div>
          </div>
          <div class="muted small focus-hint">
            来自 EVT 事件日志的告警与决策等待时段；点击时间点后，自动取出该时段前后的
            EVT 事件、SENS 感知与 RCD 状态并叠加到同一时间窗。
          </div>
          <div v-if="!focusPoints.length" class="empty-line">
            该诊断包没有 EVT 告警或决策等待记录，无法从事件日志定位问题；也可以在 EVT 事件明细中展开任意事件后点击「关联定位」。
          </div>
          <div v-else class="focus-chips">
            <button
              v-for="fp in focusPoints"
              :key="fp.key"
              type="button"
              class="focus-chip"
              :class="['lv-' + fp.level, { active: focusKey === fp.key, custom: false }]"
              @click="pickFocus(fp)"
            >
              <span class="lv-dot"></span>
              <span class="focus-time mono">{{ fmtClock(fp.wall_ms) }}</span>
              <span class="focus-title">{{ fp.title }}</span>
              <span class="focus-sub">{{ fp.subtitle }}</span>
              <span class="focus-src">{{ fp.source }}</span>
            </button>
            <button
              v-if="corrCustomLabel"
              type="button"
              class="focus-chip custom active"
            >
              <span class="focus-time mono">{{ fmtClock(corrCenterMs) }}</span>
              <span class="focus-title">{{ corrCustomLabel }}</span>
            </button>
          </div>
        </div>

        <div v-if="corrError" class="es-empty error small-state">
          <div class="empty-sub">{{ corrError }}</div>
          <n-button size="small" @click="correlateCurrent">重试</n-button>
        </div>
        <div v-else-if="corrData" class="corr-body">
          <div class="card">
            <div class="card-head-row">
              <div class="card-title">
                时间窗重叠对齐：{{ fmtClock(corrData.window_start_ms) }} ~
                {{ fmtClock(corrData.window_end_ms) }}
              </div>
              <div class="muted small">
                中心 {{ fmtClock(corrData.center_ms) }} · 前后 ±{{ corrWindow / 1000 }} s
              </div>
            </div>
            <div v-if="!corrData.lanes.length" class="empty-line">该时间窗内没有状态事件</div>
            <RcdTimeline
              v-else
              :lanes="corrData.lanes"
              :duration="corrData.duration"
              :wall-start-ms="corrData.window_start_ms"
              :selected="corrSelectedLane?.seg"
              @select="onCorrLaneSelect"
            />
            <div
              v-if="corrSelectedLane"
              class="selected-seg"
              :class="'lv-' + corrSelectedLane.seg.level"
            >
              <div class="selected-seg-head">
                <span class="seg-mod">{{ corrSelectedLane.lane.module }}</span>
                <b>{{ corrSelectedLane.lane.tip }}</b>
                <span class="seg-time">
                  {{ fmtClock(corrData.window_start_ms + corrSelectedLane.seg.start * 1000) }} ~
                  {{ fmtClock(corrData.window_start_ms + corrSelectedLane.seg.end * 1000) }}
                </span>
                <button class="link-btn" type="button" @click="corrSelectedLane = null">关闭</button>
              </div>
              <div class="selected-seg-text">{{ corrSelectedLane.seg.text }}</div>
              <div v-if="corrSelectedLane.seg.advice" class="selected-seg-advice">
                排查建议：{{ corrSelectedLane.seg.advice }}
              </div>
            </div>
          </div>

          <div class="corr-grid">
            <div class="card corr-col">
              <div class="card-head-row">
                <div class="card-title">EVT 事件</div>
                <div class="muted small">{{ corrData.evt_total }} 条（事件日志定位）</div>
              </div>
              <div v-if="!corrData.evt.length" class="empty-line">该时间窗内没有 EVT 事件</div>
              <div v-else class="corr-list">
                <div
                  v-for="e in corrData.evt"
                  :key="e.seq"
                  class="corr-item"
                  :class="['lv-' + e.level, { near: Math.abs(e.wall_ms - corrData.center_ms) < 120 }]"
                >
                  <div class="corr-item-head">
                    <span class="mono corr-time">{{ fmtClock(e.wall_ms) }}</span>
                    <span class="event-cat" :class="'kind-' + e.kind">{{ e.category }}</span>
                    <span v-if="e.level !== 'normal'" class="level-dot" :class="'lv-' + e.level"></span>
                    <span v-if="Math.abs(e.wall_ms - corrData.center_ms) < 120" class="tag">问题时刻</span>
                  </div>
                  <div class="corr-item-text">{{ e.summary }}</div>
                </div>
                <div v-if="corrData.evt_total > corrData.evt.length" class="muted small">
                  仅显示前 {{ corrData.evt.length }} 条
                </div>
              </div>
            </div>

            <div class="card corr-col">
              <div class="card-head-row">
                <div class="card-title">SENS 感知</div>
                <button class="link-btn" type="button" @click="setTab('sens')">去 SENS 感知查看 →</button>
              </div>
              <div v-if="!corrData.sens.has_data" class="empty-line">
                该时间窗内没有 SENS 感知日志覆盖（可能日志未包含该时段）
              </div>
              <template v-else>
                <div class="corr-files">
                  <span v-for="fn in corrData.sens.covering_files" :key="fn" class="tag">{{ fn }}</span>
                </div>
                <div class="corr-metrics">
                  <div class="corr-metric">
                    <span class="muted">处理耗时</span>
                    <b>{{ corrData.sens.cost.avg ?? '—' }} ms</b>
                    <span class="muted small">均值 / 最大 {{ corrData.sens.cost.max ?? '—' }} ms</span>
                  </div>
                  <div class="corr-metric">
                    <span class="muted">障碍物峰值</span>
                    <b>{{ corrData.sens.obs_max ?? '—' }}</b>
                    <span class="muted small">个</span>
                  </div>
                  <div class="corr-metric">
                    <span class="muted">最近障碍</span>
                    <b>
                      {{ corrData.sens.nearest ? Math.round(corrData.sens.nearest.mm) + ' mm' : '—' }}
                    </b>
                    <span class="muted small">
                      {{ corrData.sens.nearest ? corrData.sens.nearest.name : '无近距离障碍' }}
                    </span>
                  </div>
                  <div class="corr-metric">
                    <span class="muted">轨迹位移</span>
                    <b>{{ corrData.sens.traj.travel_m }} m</b>
                    <span class="muted small">{{ corrData.sens.traj.count }} 个位姿点</span>
                  </div>
                </div>
                <div v-if="corrDirMinList.length" class="corr-subblock">
                  <div class="corr-subtitle">四向最近距离（mm）</div>
                  <div class="corr-dir-list">
                    <span v-for="d in corrDirMinList" :key="d.key" class="tag">
                      {{ d.name }} {{ Math.round(d.mm) }} mm
                    </span>
                  </div>
                </div>
                <div v-if="corrData.sens.alerts.length" class="corr-subblock">
                  <div class="corr-subtitle">障碍距离告警</div>
                  <div
                    v-for="(a, i) in corrData.sens.alerts"
                    :key="i"
                    class="corr-alert"
                    :class="'lv-' + a.level"
                  >
                    <span class="lv-dot"></span>
                    <span>{{ a.text }}</span>
                    <span class="muted">{{ fmtClock(a.start_ms) }} 起 · {{ fmtDurMs(a.duration_ms) }}</span>
                  </div>
                </div>
                <div v-if="corrData.sens.errors.length" class="corr-subblock">
                  <div class="corr-subtitle">感知错误 / 告警码</div>
                  <div
                    v-for="er in corrData.sens.errors"
                    :key="er.kind + er.value"
                    class="corr-alert"
                    :class="'lv-' + er.level"
                  >
                    <span class="lv-dot"></span>
                    <span>{{ er.title }} {{ er.value }}：{{ er.name }}</span>
                    <span class="muted">{{ er.count }} 帧</span>
                  </div>
                </div>
                <div v-if="corrTrajSeries.length" class="corr-mini-chart">
                  <div class="corr-subtitle">该时间窗车体轨迹（mm）</div>
                  <RcdXyChart :series="corrTrajSeries" :height="210" />
                </div>
              </template>
            </div>

            <div class="card corr-col">
              <div class="card-head-row">
                <div class="card-title">RCD 状态</div>
                <button class="link-btn" type="button" @click="setTab('rcd')">去 RCD 日志查看 →</button>
              </div>
              <div v-if="!corrData.rcd.covering_files.length" class="empty-line">
                该时间窗内没有 RCD 日志覆盖
                <div class="corr-empty-actions">
                  <n-button size="tiny" secondary @click="openRcdPicker">关联已有 RCD 日志</n-button>
                  <n-button size="tiny" secondary @click="pickAppendFiles">追加 RCD 文件</n-button>
                </div>
              </div>
              <template v-else>
                <div class="corr-files">
                  <span
                    v-for="f in corrData.rcd.covering_files"
                    :key="f.name"
                    class="tag"
                    :title="f.note || f.error || ''"
                  >
                    {{ f.name }}
                  </span>
                </div>
                <div v-for="f in corrData.rcd.covering_files" :key="'open-' + f.name" class="rcd-open-row">
                  <span class="muted small">{{ f.record_count.toLocaleString() }} 条记录</span>
                  <n-button
                    v-if="!f.error"
                    size="tiny"
                    secondary
                    :loading="openingRcd === f.name"
                    @click="openRcdViewer(f.name)"
                  >
                    打开 RCD 查看器
                  </n-button>
                </div>
                <div v-if="!corrData.rcd.groups.length" class="empty-line">该时间窗内 RCD 无状态告警</div>
                <div v-else class="corr-subblock">
                  <div class="corr-subtitle">时间窗内 RCD 状态告警（{{ corrData.rcd.alerts_total }} 条）</div>
                  <div
                    v-for="(g, i) in corrData.rcd.groups"
                    :key="i"
                    class="corr-rcd-group"
                    :class="'lv-' + g.level"
                  >
                    <div class="corr-item-head">
                      <span class="lv-dot"></span>
                      <b>{{ g.text }}</b>
                      <span class="tag">{{ g.module }}</span>
                    </div>
                    <div class="muted small">{{ g.tip }}</div>
                    <div class="muted small">
                      {{ g.count }} 次 · 累计 {{ fmtDurMs(g.total_duration_ms) }}
                    </div>
                    <div v-if="g.advice" class="alarm-advice">{{ g.advice }}</div>
                  </div>
                </div>
              </template>
            </div>
          </div>
        </div>
      </div>

      <!-- ═════════ RCD 日志 ═════════ -->
      <div v-show="tab === 'rcd'" class="panel">
        <div v-if="rcdLoading && !rcdData" class="es-state small-state">
          <n-spin />
          <span>正在加载 RCD 状态…</span>
        </div>
        <div v-else-if="rcdError" class="es-empty error small-state">
          <div class="empty-sub">{{ rcdError }}</div>
          <n-button size="small" @click="loadRcd">重试</n-button>
        </div>
        <div v-else-if="!rcdData || rcdData.empty" class="es-empty small-state">
          <div class="empty-title">该诊断包未包含 RCD 日志</div>
          <div class="empty-sub">
            可直接上传 rcd_*.hiklog，或把已在「RCD 日志」里的文件关联进诊断包，用于与事件、感知日志重合分析。
          </div>
          <div class="empty-actions">
            <n-button type="primary" size="small" @click="openRcdPicker">关联已有 RCD 日志</n-button>
            <n-button size="small" secondary @click="pickAppendFiles">追加文件</n-button>
          </div>
        </div>
        <template v-else>
          <div class="stat-grid compact">
            <div class="stat-card">
              <div class="stat-label">RCD 文件</div>
              <div class="stat-value">{{ rcdData.summary.files }}</div>
              <div class="stat-sub">
                {{ rcdData.summary.records.toLocaleString() }} 条记录
                <template v-if="rcdData.summary.missing_time_files">
                  · {{ rcdData.summary.missing_time_files }} 个缺少时间轴
                </template>
              </div>
            </div>
            <div class="stat-card">
              <div class="stat-label">状态告警</div>
              <div class="stat-value">{{ rcdData.summary.alerts }}</div>
              <div class="stat-sub">{{ rcdData.summary.groups }} 类状态告警</div>
            </div>
            <div class="stat-card">
              <div class="stat-label">时间覆盖</div>
              <div class="stat-value small-value">
                {{ fmtClock(rcdData.summary.start_ms) }}
              </div>
              <div class="stat-sub">
                至 {{ fmtClock(rcdData.summary.end_ms) }} · 共
                {{ fmtDurSec(rcdData.summary.end_ms && rcdData.summary.start_ms ? (rcdData.summary.end_ms - rcdData.summary.start_ms) / 1000 : 0) }}
              </div>
            </div>
            <div class="stat-card">
              <div class="stat-label">关联操作</div>
              <div class="rcd-actions">
                <n-button size="small" secondary @click="openRcdPicker">关联已有 RCD</n-button>
                <n-button size="small" secondary @click="pickAppendFiles">追加文件</n-button>
              </div>
            </div>
          </div>

          <div v-if="showRcdPicker" class="card rcd-picker">
            <div class="card-head-row">
              <div class="card-title">从 RCD 文件库关联日志</div>
              <button class="link-btn" type="button" @click="showRcdPicker = false">收起</button>
            </div>
            <div class="muted small picker-hint">
              选择已经上传/从 AGV 下载到「RCD 日志」中的文件，复制到当前诊断包参与联合时间线。
            </div>
            <div class="picker-row">
              <n-select
                v-model:value="rcdAttachIds"
                multiple
                filterable
                size="small"
                :options="rcdLibraryOptions"
                :loading="rcdLibraryLoading"
                placeholder="选择要关联的 RCD 日志文件"
                style="min-width: 260px; flex: 1"
              />
              <n-button size="small" secondary :loading="rcdLibraryLoading" @click="loadRcdLibrary">
                刷新列表
              </n-button>
              <n-button
                size="small"
                type="primary"
                :loading="rcdAttaching"
                :disabled="!rcdAttachIds.length"
                @click="attachSelectedRcd"
              >
                关联到诊断包
              </n-button>
            </div>
            <div v-if="!rcdLibraryLoading && !rcdLibraryOptions.length" class="muted small picker-hint">
              暂无已上传的 RCD 日志，可先在「RCD 日志」页签上传，或使用「追加文件」直接选择。
            </div>
          </div>

          <div class="card">
            <div class="card-head-row">
              <div class="card-title">RCD 状态时间线</div>
              <div class="muted small">与 EVT / SENS 使用同一时间轴，便于重叠查看</div>
            </div>
            <div v-if="!rcdLaneSegments.length" class="empty-line">暂无可展示的 RCD 状态告警</div>
            <RcdTimeline
              v-else
              :lanes="rcdLanes"
              :duration="overview.duration"
              :wall-start-ms="overview.start_ms"
              :selected="selectedRcdSeg?.seg"
              @select="(p) => (selectedRcdSeg = p)"
            />
            <div
              v-if="selectedRcdSeg"
              class="selected-seg"
              :class="'lv-' + selectedRcdSeg.seg.level"
            >
              <div class="selected-seg-head">
                <span class="seg-mod">{{ selectedRcdSeg.lane.module }}</span>
                <b>{{ selectedRcdSeg.lane.tip }}</b>
                <span class="seg-time">
                  {{ fmtClock(overview.start_ms + selectedRcdSeg.seg.start * 1000) }} ~
                  {{ fmtClock(overview.start_ms + selectedRcdSeg.seg.end * 1000) }}
                </span>
                <button class="link-btn" type="button" @click="selectedRcdSeg = null">关闭</button>
              </div>
              <div class="selected-seg-text">{{ selectedRcdSeg.seg.text }}</div>
              <div v-if="selectedRcdSeg.seg.advice" class="selected-seg-advice">
                排查建议：{{ selectedRcdSeg.seg.advice }}
              </div>
            </div>
          </div>

          <div class="card">
            <div class="card-head-row">
              <div class="card-title">RCD 状态告警分组</div>
              <div class="muted small">按模块 / 字段 / 状态归并，并标注涉及的时间段</div>
            </div>
            <div v-if="!rcdData.groups.length" class="ok-card">RCD 时间线中未发现状态告警</div>
            <div v-else class="alarm-grid">
              <div
                v-for="(g, gi) in rcdData.groups"
                :key="gi"
                class="alarm-card"
                :class="'lv-' + g.level"
              >
                <div class="alarm-head">
                  <span class="lv-dot"></span>
                  <span class="alarm-title">{{ g.text }}</span>
                  <span class="tag">{{ g.module }}</span>
                  <span class="alarm-tags">
                    <span class="tag mono">{{ g.tip }}</span>
                    <span v-if="g.initial" class="tag">初始状态</span>
                  </span>
                </div>
                <div class="alarm-stats">
                  <span><b>{{ g.count }}</b> 次</span>
                  <span>累计 <b>{{ fmtDurMs(g.total_duration_ms) }}</b></span>
                  <span v-if="g.first_ms">首次 {{ fmtClock(g.first_ms) }}</span>
                  <span>{{ g.files.length }} 个文件</span>
                </div>
                <div v-if="g.advice" class="alarm-advice">排查建议：{{ g.advice }}</div>
              </div>
            </div>
          </div>

          <div class="card">
            <div class="card-head-row">
              <div class="card-title">RCD 日志文件</div>
              <div class="muted small">可把任意文件导入 RCD 文件库并在完整 RCD 查看器中打开</div>
            </div>
            <div class="rcd-file-list">
              <div v-for="f in rcdData.files" :key="f.name" class="rcd-file-row">
                <div class="rcd-file-main">
                  <span class="file-count-badge rcd">RCD</span>
                  <span class="rcd-file-name">{{ f.name }}</span>
                  <span class="muted small">
                    {{ f.start_ms ? `${fmtClock(f.start_ms)} ~ ${fmtClock(f.end_ms)}` : '无时间轴' }}
                  </span>
                  <span class="muted small">
                    {{ (f.record_count || 0).toLocaleString() }} 条 · 告警 {{ f.alerts_total || 0 }}
                  </span>
                </div>
                <div class="rcd-file-actions">
                  <span v-if="f.error" class="sev-text error small">{{ f.error }}</span>
                  <span v-else-if="f.note" class="muted small">{{ f.note }}</span>
                  <n-button
                    v-if="!f.error"
                    size="tiny"
                    type="primary"
                    secondary
                    :loading="openingRcd === f.name"
                    @click="openRcdViewer(f.name)"
                  >
                    打开 RCD 查看器
                  </n-button>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>

      <!-- ═════════ EVT 事件 ═════════ -->
      <div v-show="tab === 'evt'" class="panel">
        <div v-if="evtLoading && !evtData" class="es-state small-state">
          <n-spin />
          <span>正在解析 EVT 事件…</span>
        </div>
        <div v-else-if="evtError" class="es-empty error small-state">
          <div class="empty-sub">{{ evtError }}</div>
          <n-button size="small" @click="loadEvt">重试</n-button>
        </div>
        <div v-else-if="!evtData || !evtData.summary" class="es-empty small-state">
          <div class="empty-title">该诊断包未包含 EVT 事件日志</div>
          <div class="empty-sub">可通过顶部「追加文件」上传 evt_*.hiklog 事件日志</div>
        </div>
        <template v-else>
          <div class="stat-grid compact">
            <div class="stat-card">
              <div class="stat-label">事件总数</div>
              <div class="stat-value">{{ evtData.summary.total.toLocaleString() }}</div>
              <div class="stat-sub">
                告警 {{ evtData.summary.alarms }} · 决策 {{ evtData.summary.decisions }} ·
                任务 {{ evtData.summary.task_events }}
              </div>
            </div>
            <div class="stat-card">
              <div class="stat-label">告警种类</div>
              <div class="stat-value">{{ evtData.alarms.length }}</div>
              <div class="stat-sub">
                {{ evtData.alarms.reduce((s, g) => s + g.count, 0) }} 次触发
              </div>
            </div>
            <div class="stat-card">
              <div class="stat-label">决策等待恢复</div>
              <div class="stat-value">{{ fmtDurMs(evtData.decisions.waiting_ms) }}</div>
              <div class="stat-sub">状态切换 {{ evtData.decisions.changes }} 次</div>
            </div>
            <div class="stat-card">
              <div class="stat-label">任务编号</div>
              <div class="stat-value">{{ evtData.tasks.tasks.length }}</div>
              <div class="stat-sub">
                动作下发 {{ evtData.tasks.action_count }} 次 · 状态切换
                {{ evtData.tasks.switches.length }} 次
              </div>
            </div>
          </div>

          <!-- 告警卡片 -->
          <div class="section-head">
            <h3>告警与持续时长</h3>
            <span class="muted small">按 (m, s) 配对触发/恢复事件，自动计算每次持续时长</span>
          </div>
          <div v-if="!evtData.alarms.length" class="card ok-card">
            未发现 EVT 告警事件
          </div>
          <div v-else class="alarm-grid">
            <div
              v-for="g in evtData.alarms"
              :key="g.key"
              class="alarm-card"
              :class="'lv-' + g.level"
            >
              <div class="alarm-head">
                <span class="lv-dot"></span>
                <span class="alarm-title">{{ g.title }}</span>
                <span v-if="g.table_name" class="muted small">{{ g.table_name }}</span>
                <span class="alarm-tags">
                  <span class="tag">{{ g.severity }}</span>
                  <span class="tag mono">m{{ g.m }} / s{{ g.s }}</span>
                  <span v-if="g.codes?.length" class="tag mono">code {{ g.codes.join(', ') }}</span>
                </span>
              </div>
              <div class="alarm-stats">
                <span><b>{{ g.count }}</b> 次</span>
                <span v-if="g.total_duration_ms">累计 <b>{{ fmtDurMs(g.total_duration_ms) }}</b></span>
                <span v-if="g.ongoing" class="sev-text error">有未恢复记录</span>
                <span v-if="g.decs_values?.length" class="alarm-decs">{{ g.decs_values.join('；') }}</span>
              </div>
              <div v-if="g.meaning" class="alarm-meaning">含义：{{ g.meaning }}</div>
              <div v-if="g.advice" class="alarm-advice">排查建议：{{ g.advice }}</div>
              <div class="occ-list">
                <button
                  v-for="(o, oi) in g.occurrences"
                  :key="oi"
                  type="button"
                  class="occ-chip"
                  :title="`${fmtClock(o.start_ms)}${o.duration_ms != null ? ' · 持续 ' + fmtDurMs(o.duration_ms) : ' · 未恢复'}${o.x != null ? ` · (${o.x}, ${o.y})` : ''}`"
                  @click="filterByAlarm(g)"
                >
                  <span class="occ-time">{{ fmtClock(o.start_ms) }}</span>
                  <span v-if="o.duration_ms != null" class="occ-dur">{{ fmtDurMs(o.duration_ms) }}</span>
                  <span v-else class="occ-dur pending">未恢复</span>
                  <span v-if="o.x != null" class="occ-pos">({{ o.x }}, {{ o.y }})</span>
                </button>
                <span v-if="g.occurrences_truncated" class="muted small">…还有更多</span>
                <button
                  v-if="g.occurrences.length"
                  type="button"
                  class="link-btn occ-loc"
                  @click="openCorrelation(g.occurrences[0].start_ms)"
                >
                  → 关联定位 RCD / SENS
                </button>
              </div>
            </div>
          </div>

          <!-- 决策与任务 -->
          <div class="two-col">
            <div class="card">
              <div class="card-head-row">
                <div class="card-title">决策状态</div>
                <div class="muted small">决策进入等待恢复时标橙，故障标红</div>
              </div>
              <div class="state-chips">
                <div
                  v-for="c in evtData.decisions.counts"
                  :key="c.state"
                  class="state-chip"
                  :class="'lv-' + c.level"
                >
                  <span class="state-name">{{ c.state }}</span>
                  <span class="state-meta">{{ c.count }} 次 · {{ fmtDurMs(c.duration_ms) }}</span>
                </div>
              </div>
              <div v-if="evtDecisionLane.length" class="mini-timeline">
                <RcdTimeline
                  :lanes="evtDecisionLane"
                  :duration="evtData.duration"
                  :wall-start-ms="evtData.wall_start_ms"
                />
              </div>
              <div v-else class="empty-line">无决策状态记录</div>
            </div>

            <div class="card">
              <div class="card-head-row">
                <div class="card-title">任务</div>
                <div class="muted small">按任务编号归并「新任务」事件</div>
              </div>
              <div v-if="!evtData.tasks.tasks.length" class="empty-line">无任务记录</div>
              <div v-else class="task-list">
                <div v-for="t in evtData.tasks.tasks" :key="t.tid" class="task-card">
                  <div class="task-head">
                    <span class="task-tid">#{{ t.tid }}</span>
                    <span class="tag">{{ t.task_src || '未知来源' }}</span>
                    <span class="tag">{{ t.task_type || '—' }}</span>
                    <span class="muted small">{{ t.mission_type }}</span>
                  </div>
                  <div class="task-line">
                    <span>移动方式：{{ (t.move_types || []).join('、') || '—' }}</span>
                    <span v-if="t.target">目标 ({{ t.target[0] }}, {{ t.target[1] }})</span>
                    <span>记录 {{ t.count }} 条</span>
                    <span>{{ fmtClock(t.first_ms) }} ~ {{ fmtClock(t.last_ms) }}</span>
                  </div>
                </div>
              </div>
              <div v-if="evtData.tasks.switches.length" class="switch-list">
                <div class="switch-title">最近状态切换</div>
                <div
                  v-for="(sw, i) in evtData.tasks.switches.slice(-6)"
                  :key="i"
                  class="switch-row"
                >
                  <span class="muted mono">{{ fmtClock(sw.wall_ms) }}</span>
                  <span>{{ sw.from }} → {{ sw.to }}</span>
                </div>
                <div v-if="evtData.tasks.switches.length > 6" class="muted small">
                  共 {{ evtData.tasks.switches.length }} 次切换，仅显示最近 6 次
                </div>
              </div>
            </div>
          </div>

          <!-- 事件轨迹 -->
          <div v-if="evtTrajectorySeries.length" class="card">
            <div class="card-head-row">
              <div class="card-title">事件位置轨迹</div>
              <div class="muted small">取每条事件携带的车体位姿 (x, y) 连成轨迹，单位 mm</div>
            </div>
            <RcdXyChart :series="evtTrajectorySeries" :height="340" />
          </div>

          <!-- 事件列表 -->
          <div class="card events-card">
            <div class="card-head-row">
              <div class="card-title">事件明细</div>
              <div class="muted small">
                共 {{ evtData.events_total.toLocaleString() }} 条
                <span v-if="evtLoading">· 正在加载…</span>
              </div>
            </div>
            <div class="filter-row">
              <div class="seg-pills">
                <button
                  v-for="k in KIND_FILTERS"
                  :key="k.value"
                  type="button"
                  :class="{ active: evtKind === k.value }"
                  @click="applyEvtFilter({ kind: k.value })"
                >
                  {{ k.label }}
                </button>
              </div>
              <n-input
                v-model:value="evtKeyword"
                size="small"
                clearable
                placeholder="搜索事件内容，如：定位 / 取消 / 急停"
                style="max-width: 300px"
              />
              <span v-if="evtKind !== 'all' || evtKeyword" class="muted small">
                已筛选
                <button class="link-btn" type="button" @click="clearEvtFilter">清空条件</button>
              </span>
            </div>
            <div v-if="!evtEvents.length" class="empty-line">没有符合条件的事件</div>
            <div v-else class="event-list">
              <div
                v-for="e in evtEvents"
                :key="e.seq"
                class="event-row"
                :class="['lv-' + e.level, { expanded: expandedSeq === e.seq }]"
                @click="toggleEvent(e.seq)"
              >
                <div class="event-main">
                  <span class="event-time mono">{{ fmtClock(e.wall_ms) }}</span>
                  <span class="event-rel mono muted">+{{ e.rel.toFixed(2) }}s</span>
                  <span class="event-cat" :class="'kind-' + e.kind">{{ e.category }}</span>
                  <span v-if="e.level !== 'normal'" class="level-dot" :class="'lv-' + e.level"></span>
                  <span class="event-summary">{{ e.summary }}</span>
                  <span v-if="e.has_pos" class="event-pos mono muted">
                    ({{ e.x }}, {{ e.y }}, {{ e.theta }}°)
                  </span>
                  <span class="event-expand">{{ expandedSeq === e.seq ? '收起' : '详情' }}</span>
                </div>
                <div v-if="expandedSeq === e.seq" class="event-detail" @click.stop>
                  <div class="detail-grid">
                    <div><span class="muted">事件类型</span>{{ e.mname }} / {{ e.sname }}</div>
                    <div><span class="muted">码值</span>mcode={{ e.mcode }} · scode={{ e.scode }}</div>
                    <div><span class="muted">绝对时间</span>{{ fmtDateTime(e.wall_ms) }}</div>
                    <div v-if="e.has_pos">
                      <span class="muted">位置 / 朝向</span>({{ e.x }}, {{ e.y }}) · {{ e.theta }}°
                    </div>
                  </div>
                  <div v-if="e.alarm" class="detail-alarm">
                    <div>
                      <span class="muted">告警</span>{{ e.alarm.name }}
                      （m{{ e.alarm.m }} / s{{ e.alarm.s }} / code {{ e.alarm.code }}）
                    </div>
                    <div v-if="e.alarm.decs"><span class="muted">描述</span>{{ e.alarm.decs }}</div>
                    <div v-if="e.alarm.meaning"><span class="muted">含义</span>{{ e.alarm.meaning }}</div>
                    <div v-if="e.alarm.advice"><span class="muted">建议</span>{{ e.alarm.advice }}</div>
                  </div>
                  <div v-if="e.task && Object.keys(e.task).length" class="detail-alarm">
                    <div v-for="(val, key) in e.task" :key="key">
                      <span class="muted">{{ key }}</span>{{ Array.isArray(val) ? val.join(', ') : val }}
                    </div>
                  </div>
                  <pre v-if="e.text" class="event-text">{{ e.text }}</pre>
                  <div v-if="e.params && e.params.some((p) => p !== 0)" class="muted small mono">
                    params: {{ e.params.join(', ') }}
                  </div>
                  <div class="detail-actions">
                    <button class="link-btn" type="button" @click="openCorrelation(e.wall_ms)">
                      → 以该事件时间点关联定位 RCD / SENS
                    </button>
                  </div>
                </div>
              </div>
            </div>
            <div v-if="evtData.events_total > evtPageSize" class="pager">
              <n-button size="small" secondary :disabled="evtPage <= 1" @click="goEvtPage(evtPage - 1)">
                上一页
              </n-button>
              <span class="muted small">第 {{ evtPage }} / {{ evtTotalPages }} 页</span>
              <n-button
                size="small"
                secondary
                :disabled="evtPage >= evtTotalPages"
                @click="goEvtPage(evtPage + 1)"
              >
                下一页
              </n-button>
            </div>
          </div>
        </template>
      </div>

      <!-- ═════════ SENS 感知 ═════════ -->
      <div v-show="tab === 'sens'" class="panel">
        <div v-if="sensLoading && !sensData" class="es-state small-state">
          <n-spin />
          <span>正在解析 SENS 感知日志…</span>
        </div>
        <div v-else-if="sensError" class="es-empty error small-state">
          <div class="empty-sub">{{ sensError }}</div>
          <n-button size="small" @click="loadSens">重试</n-button>
        </div>
        <div v-else-if="!sensData || sensData.empty" class="es-empty small-state">
          <div class="empty-title">该诊断包未包含 SENS 感知日志</div>
          <div class="empty-sub">可通过顶部「追加文件」上传 SENS_*.hiklog 感知日志</div>
        </div>
        <template v-else>
          <div class="sens-toolbar">
            <span class="muted small">
              SENS 覆盖 {{ fmtClock(sensData.wall_start_ms) }} ~ {{ fmtClock(sensData.end_ms) }}
              · {{ fmtDurSec(sensData.duration) }}
            </span>
            <span class="threshold-box">
              <span class="muted small">障碍距离告警阈值</span>
              <input
                v-model.number="distThreshold"
                class="threshold-input"
                type="number"
                min="100"
                max="9000"
                step="100"
              />
              <span class="muted small">mm</span>
            </span>
            <span v-if="sensLoading" class="muted small">正在更新…</span>
          </div>

          <div class="stat-grid">
            <div class="stat-card">
              <div class="stat-label">感知帧数 / 记录</div>
              <div class="stat-value">{{ sensData.summary.frames.toLocaleString() }}</div>
              <div class="stat-sub">
                {{ sensData.summary.records.toLocaleString() }} 条记录 · {{ sensData.summary.files }} 个文件
              </div>
            </div>
            <div class="stat-card">
              <div class="stat-label">感知处理耗时</div>
              <div class="stat-value">
                {{ sensData.summary.cost.avg ?? '—' }}
                <span class="stat-unit">ms 平均</span>
              </div>
              <div class="stat-sub">
                P95 {{ sensData.summary.cost.p95 ?? '—' }} ms · 最大
                {{ sensData.summary.cost.max ?? '—' }} ms
                <template v-if="sensData.summary.cost.max_wall_ms">
                  （{{ fmtClock(sensData.summary.cost.max_wall_ms) }}）
                </template>
                · ≥10 ms {{ sensData.summary.cost.slow_count }} 帧
              </div>
            </div>
            <div class="stat-card">
              <div class="stat-label">障碍物数量</div>
              <div class="stat-value">
                {{ sensData.summary.obstacles.max ?? '—' }}
                <span class="stat-unit">个峰值</span>
              </div>
              <div class="stat-sub">
                平均 {{ sensData.summary.obstacles.avg ?? '—' }} 个/帧 · 累计观测
                {{ sensData.summary.obstacles.total_observations.toLocaleString() }} 次
              </div>
            </div>
            <div class="stat-card">
              <div class="stat-label">最近障碍距离</div>
              <div class="stat-value">
                {{ sensData.summary.distance.nearest ? Math.round(sensData.summary.distance.nearest.mm) : '—' }}
                <span class="stat-unit">mm</span>
              </div>
              <div class="stat-sub" v-if="sensData.summary.distance.nearest">
                {{ sensData.summary.distance.nearest.name }} ·
                {{ fmtClock(sensData.summary.distance.nearest.wall_ms) }}
              </div>
              <div class="stat-sub" v-else>无近距离障碍记录</div>
            </div>
            <div class="stat-card">
              <div class="stat-label">车体轨迹</div>
              <div class="stat-value">
                {{ sensData.trajectory.travel_m }}
                <span class="stat-unit">m</span>
              </div>
              <div class="stat-sub">
                {{ sensData.trajectory.total_points.toLocaleString() }} 个位姿点
              </div>
            </div>
            <div class="stat-card">
              <div class="stat-label">感知错误 / 告警码</div>
              <div class="stat-value">
                <span :class="sensData.summary.error_count || sensData.summary.warning_count ? 'sev-text error' : 'ok-text'">
                  {{ sensData.summary.error_count + sensData.summary.warning_count ? '异常' : '正常' }}
                </span>
              </div>
              <div class="stat-sub">
                错误 {{ sensData.summary.error_count }} 帧 · 告警
                {{ sensData.summary.warning_count }} 帧
              </div>
            </div>
          </div>

          <!-- 感知状态时间线 -->
          <div class="card">
            <div class="card-head-row">
              <div class="card-title">感知状态时间线</div>
              <div class="muted small">
                感知错误 / 告警码状态与四向障碍距离过近时段（阈值 {{ distThreshold }} mm）
              </div>
            </div>
            <div v-if="!sensLanes.length" class="empty-line">暂无可展示的感知状态</div>
            <RcdTimeline
              v-else
              :lanes="sensLanes"
              :duration="sensData.duration"
              :wall-start-ms="sensData.wall_start_ms"
              :selected="selectedSensSeg?.seg"
              @select="onSensLaneSelect"
            />
            <div
              v-if="selectedSensSeg"
              class="selected-seg"
              :class="'lv-' + selectedSensSeg.seg.level"
            >
              <div class="selected-seg-head">
                <span class="seg-mod">{{ selectedSensSeg.lane.module }}</span>
                <b>{{ selectedSensSeg.lane.tip }}</b>
                <span class="seg-time">
                  {{ fmtClock(sensData.wall_start_ms + selectedSensSeg.seg.start * 1000) }} ~
                  {{ fmtClock(sensData.wall_start_ms + selectedSensSeg.seg.end * 1000) }}
                  · 持续 {{ fmtDurSec(selectedSensSeg.seg.end - selectedSensSeg.seg.start) }}
                </span>
                <button class="link-btn" type="button" @click="selectedSensSeg = null">关闭</button>
              </div>
              <div class="selected-seg-text">{{ selectedSensSeg.seg.text }}</div>
              <div v-if="selectedSensSeg.seg.advice" class="selected-seg-advice">
                排查建议：{{ selectedSensSeg.seg.advice }}
              </div>
            </div>
          </div>

          <!-- 图表 -->
          <div class="chart-grid">
            <div class="card">
              <div class="card-head-row">
                <div class="card-title">感知处理耗时</div>
                <div class="muted small">
                  <template v-if="sensData.series.cost_downsampled">按区间显示均值与峰值 · </template>
                  单位 ms
                </div>
              </div>
              <div v-if="sensData.summary.cost.count" class="chart-box">
                <RcdLineChart
                  :series="costSeries"
                  :wall-start-ms="sensData.series.wall_start_ms"
                  :height="250"
                />
              </div>
              <div v-else class="empty-line">无 cost_ms 数据</div>
            </div>

            <div class="card">
              <div class="card-head-row">
                <div class="card-title">障碍物数量</div>
                <div class="muted small">每帧输出障碍物数量，单位：个</div>
              </div>
              <div v-if="sensData.series.obs_count.length" class="chart-box">
                <RcdLineChart
                  :series="obsSeries"
                  :wall-start-ms="sensData.series.wall_start_ms"
                  :height="250"
                />
              </div>
              <div v-else class="empty-line">无 outp_obs_num 数据</div>
            </div>

            <div class="card span-2">
              <div class="card-head-row">
                <div class="card-title">四向障碍距离</div>
                <div class="muted small">单位 mm；10000 表示该方向未检测到障碍物（无遮挡）</div>
              </div>
              <div v-if="sensData.series.distances.right.length" class="chart-box">
                <RcdLineChart
                  :series="distanceSeries"
                  :wall-start-ms="sensData.series.wall_start_ms"
                  :height="270"
                />
              </div>
              <div v-else class="empty-line">无 sens_outp_extra_info 障碍距离数据</div>
            </div>

            <div class="card span-2">
              <div class="card-head-row">
                <div class="card-title">车体轨迹</div>
                <n-checkbox v-model:checked="showObstacles" size="small">
                  叠加障碍物观测点（轨迹周边抽样）
                </n-checkbox>
              </div>
              <div v-if="sensData.trajectory.points.length" class="chart-box">
                <RcdXyChart :series="trajectorySeries" :height="420" />
              </div>
              <div v-else class="empty-line">无 tag_outp 车体位姿数据</div>
              <div class="chart-note muted small">
                轨迹来自 tag_outp 车体位姿，共 {{ sensData.trajectory.total_points.toLocaleString() }} 点，
                行驶距离约 {{ sensData.trajectory.travel_m }} m；障碍物观测共
                {{ sensData.obstacles.total_observations.toLocaleString() }} 条记录，图中为去重抽样。
              </div>
              <div v-if="headingSeries.length" class="mini-chart">
                <div class="card-head-row">
                  <div class="card-title small-title">车体朝向变化</div>
                  <div class="muted small">单位：度</div>
                </div>
                <RcdLineChart
                  :series="headingSeries"
                  :wall-start-ms="sensData.series.wall_start_ms"
                  :height="190"
                />
              </div>
            </div>
          </div>

          <!-- 障碍距离告警 & 感知错误 -->
          <div class="two-col">
            <div class="card">
              <div class="card-head-row">
                <div class="card-title">障碍距离告警</div>
                <div class="muted small">阈值 {{ distThreshold }} mm 内持续时段</div>
              </div>
              <div v-if="!sensData.distance_alert_groups.length" class="ok-card">
                阈值 {{ distThreshold }} mm 内未出现障碍距离告警
              </div>
              <div v-else class="alarm-grid single">
                <div
                  v-for="g in sensData.distance_alert_groups"
                  :key="g.direction"
                  class="alarm-card"
                  :class="'lv-' + g.level"
                >
                  <div class="alarm-head">
                    <span class="lv-dot"></span>
                    <span class="alarm-title">{{ g.direction_name }}</span>
                    <span class="tag mono">最近 {{ Math.round(g.min_mm) }} mm</span>
                    <span class="tag">阈值 {{ Math.round(g.threshold) }} mm</span>
                  </div>
                  <div class="alarm-stats">
                    <span><b>{{ g.count }}</b> 段</span>
                    <span>累计 <b>{{ fmtDurMs(g.total_duration_ms) }}</b></span>
                    <span>首次 {{ fmtClock(g.first_ms) }}</span>
                  </div>
                  <div class="alarm-advice">排查建议：{{ g.advice }}</div>
                </div>
              </div>
            </div>

            <div class="card">
              <div class="card-head-row">
                <div class="card-title">感知错误 / 告警码</div>
                <div class="muted small">来自 sens_outp（mrasens_error / mrasens_warning）</div>
              </div>
              <div v-if="!sensData.errors.length" class="ok-card">
                感知库错误码与告警码全程为 0，未发现感知库输出异常
              </div>
              <div v-else class="alarm-grid single">
                <div
                  v-for="g in sensData.errors"
                  :key="g.kind + g.value"
                  class="alarm-card"
                  :class="'lv-' + g.level"
                >
                  <div class="alarm-head">
                    <span class="lv-dot"></span>
                    <span class="alarm-title">{{ g.title }} {{ g.value }}</span>
                    <span class="tag">{{ g.name }}</span>
                  </div>
                  <div class="alarm-stats">
                    <span><b>{{ g.count }}</b> 帧</span>
                    <span>首次 {{ fmtClock(g.first_ms) }}</span>
                  </div>
                  <div v-if="g.meaning" class="alarm-meaning">含义：{{ g.meaning }}</div>
                  <div v-if="g.advice" class="alarm-advice">排查建议：{{ g.advice }}</div>
                </div>
              </div>
            </div>
          </div>

          <!-- 技术细节 -->
          <details class="tech-details">
            <summary>
              日志文件与 Topic 结构（{{ sensData.files.length }} 个文件 ·
              {{ sensData.topics.length }} 个 topic）
            </summary>
            <div class="tech-body">
              <div class="tech-section-title">SENS 文件</div>
              <table class="tech-table">
                <thead>
                  <tr>
                    <th>文件名</th>
                    <th>时间范围</th>
                    <th>帧数</th>
                    <th>记录数</th>
                    <th>耗时记录</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="f in sensData.files" :key="f.name">
                    <td>{{ f.name }}</td>
                    <td class="mono">
                      {{ f.start_ms ? fmtClock(f.start_ms) : '—' }} ~
                      {{ f.end_ms ? fmtClock(f.end_ms) : '—' }}
                    </td>
                    <td>{{ f.frame_count }}</td>
                    <td>{{ f.record_count }}</td>
                    <td>{{ f.cost_count }}</td>
                  </tr>
                </tbody>
              </table>

              <div class="tech-section-title">Topic 列表</div>
              <div class="topic-table-wrap">
                <table class="tech-table">
                  <thead>
                    <tr>
                      <th>Topic</th>
                      <th>ID</th>
                      <th>记录数</th>
                      <th>字段</th>
                      <th>首条样例</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="t in sensData.topics" :key="t.id_hex + t.fields[0]">
                      <td>
                        {{ t.name }}
                        <span v-if="t.variants > 1" class="muted small">×{{ t.variants }}</span>
                      </td>
                      <td class="mono">{{ t.id_hex }}</td>
                      <td>{{ t.count.toLocaleString() }}</td>
                      <td class="fields-cell" :title="t.fields.join(', ')">
                        {{ t.fields && t.fields.length ? t.fields.slice(0, 8).join(', ') : '—' }}
                        <span v-if="t.fields && t.fields.length > 8" class="muted">…</span>
                      </td>
                      <td class="mono sample-cell" :title="t.sample ? JSON.stringify(t.sample) : ''">
                        {{ t.sample ? JSON.stringify(t.sample) : '—' }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div v-if="sensData.pod_changes?.length" class="tech-section-title">
                载具 / 货架状态变化（{{ sensData.pod_changes.length }} 次）
              </div>
              <div v-if="sensData.pod_changes?.length" class="pod-list">
                <span v-for="(p, i) in sensData.pod_changes" :key="i" class="tag mono">
                  {{ fmtClock(p.wall_ms) }} · {{ p.value }}
                </span>
              </div>
            </div>
          </details>
        </template>
      </div>
    </template>

    <n-modal
      v-model:show="showLibraryModal"
      preset="card"
      title="从现有日志文件创建诊断包"
      :bordered="false"
      style="width: 780px; max-width: 96vw"
    >
      <div class="lib-modal">
        <div class="lib-top">
          <n-input
            v-model:value="librarySearch"
            size="small"
            clearable
            placeholder="搜索文件名"
          />
          <n-input
            v-if="libraryMode === 'new'"
            v-model:value="libraryName"
            size="small"
            placeholder="诊断包名称（可选，默认自动生成）"
          />
        </div>
        <div class="lib-modes">
          <template v-if="currentId && selectedId === currentId">
            <label class="lib-mode">
              <input v-model="libraryMode" type="radio" value="new" /> 新建诊断包
            </label>
            <label class="lib-mode">
              <input v-model="libraryMode" type="radio" value="append" /> 追加到当前诊断包
            </label>
          </template>
          <span class="lib-count muted small">
            已选 {{ librarySelected.length }} 个 · 共 {{ libraryFilesData.length }} 个现有文件
          </span>
          <span class="es-spacer" />
          <button type="button" class="link-btn" @click="selectAllLibraryFiltered">
            全选筛选结果
          </button>
          <button type="button" class="link-btn" @click="clearLibrarySelected">清空</button>
        </div>
        <div v-if="libraryLoading" class="lib-state">
          <n-spin size="small" />
          <span>正在扫描现有日志文件…</span>
        </div>
        <div v-else-if="libraryError" class="lib-state error">
          <span>{{ libraryError }}</span>
          <n-button size="tiny" secondary @click="loadLibraryFiles">重试</n-button>
        </div>
        <div v-else-if="!libraryFiltered.length" class="lib-state">
          <span>没有可选的现有日志文件</span>
        </div>
        <div v-else class="lib-list">
          <label
            v-for="f in libraryFiltered"
            :key="f.store"
            class="lib-item"
            :class="{ active: librarySelected.includes(f.store) }"
          >
            <input
              type="checkbox"
              :checked="librarySelected.includes(f.store)"
              @change="toggleLibraryFile(f.store, $event.target.checked)"
            />
            <span class="lib-type" :class="f.type">{{ libraryTypeLabel(f.type) }}</span>
            <span class="lib-name">{{ f.name }}</span>
            <span class="lib-meta">{{ fmtSize(f.size) }}</span>
          </label>
        </div>
        <div class="lib-actions">
          <span class="muted small">
            诊断包只保存文件索引，不会复制文件；同名或同内容文件会自动跳过
          </span>
          <span class="es-spacer" />
          <n-button size="small" @click="showLibraryModal = false">取消</n-button>
          <n-button
            size="small"
            type="primary"
            :loading="libraryCreating"
            :disabled="!librarySelected.length"
            @click="confirmLibraryCreate"
          >
            {{ libraryMode === 'append' ? '追加到诊断包' : '创建诊断包' }}
          </n-button>
        </div>
      </div>
    </n-modal>
  </div>
</template>

<script setup>
import {
  NButton,
  NCheckbox,
  NInput,
  NModal,
  NPopconfirm,
  NSelect,
  NSpin,
  useMessage,
} from 'naive-ui'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import RcdLineChart from '@/components/RcdLineChart.vue'
import RcdTimeline from '@/components/RcdTimeline.vue'
import RcdXyChart from '@/components/RcdXyChart.vue'
import UnifiedReplayPanel from '@/components/UnifiedReplayPanel.vue'
import {
  attachRcdToBundle,
  createEvtSensBundleFromExisting,
  deleteEvtSensBundle,
  deleteEvtSensFile,
  fetchEvtSensLibraryFiles,
  evtSensBundles,
  evtSensBundlesLoading,
  fetchEvtSensCorrelate,
  fetchEvtSensEvt,
  fetchEvtSensOverview,
  fetchEvtSensRcd,
  fetchEvtSensSens,
  loadEvtSensBundles,
  openRcdFromBundle,
  uploadEvtSensBundle,
} from '@/composables/evtSens'
import { loadRcdFiles, rcdFiles } from '@/composables/rcdFiles'

const TABS = [
  { key: 'overview', label: '总览' },
  { key: 'replay', label: '统一回放' },
  { key: 'focus', label: '关联定位' },
  { key: 'evt', label: 'EVT 事件' },
  { key: 'sens', label: 'SENS 感知' },
  { key: 'rcd', label: 'RCD 日志' },
]
const CORR_WINDOWS = [
  { label: '±2 秒', value: 2000 },
  { label: '±5 秒', value: 5000 },
  { label: '±10 秒', value: 10000 },
  { label: '±30 秒', value: 30000 },
]
const KIND_FILTERS = [
  { value: 'all', label: '全部事件' },
  { value: 'alarm', label: '告警' },
  { value: 'decision', label: '决策状态' },
  { value: 'task', label: '任务' },
]

const emit = defineEmits(['open-rcd'])
const message = useMessage()
const isDark = ref(false)
let themeObserver = null
function syncTheme() {
  isDark.value = document.documentElement.dataset.theme === 'dark'
}
const fileInput = ref(null)
const dirInput = ref(null)
const uploadMode = ref('new')
const uploading = ref(false)
const deleting = ref(false)
const draggingOver = ref(false)
const bundlesLoading = evtSensBundlesLoading
const currentId = ref(null)
const selectedId = ref(null)
const tab = ref('overview')

const showLibraryModal = ref(false)
const libraryFilesData = ref([])
const libraryLoading = ref(false)
const libraryError = ref('')
const librarySearch = ref('')
const libraryName = ref('')
const librarySelected = ref([])
const libraryMode = ref('new')
const libraryCreating = ref(false)
const LIBRARY_TYPE_LABELS = { evt: 'EVT', sens: 'SENS', rcd: 'RCD', laser: '激光' }

const libraryFiltered = computed(() => {
  const kw = librarySearch.value.trim().toLowerCase()
  const order = { evt: 0, sens: 1, rcd: 2, laser: 3 }
  return (libraryFilesData.value || [])
    .filter((f) => !kw || String(f.name || '').toLowerCase().includes(kw))
    .slice()
    .sort((a, b) => (order[a.type] ?? 9) - (order[b.type] ?? 9) || String(a.name).localeCompare(String(b.name)))
})
function libraryTypeLabel(t) {
  return LIBRARY_TYPE_LABELS[t] || t
}
async function loadLibraryFiles() {
  libraryLoading.value = true
  libraryError.value = ''
  try {
    const data = await fetchEvtSensLibraryFiles()
    libraryFilesData.value = data.files || []
  } catch (e) {
    libraryError.value = e.response?.data?.detail || e.message || '加载现有文件失败'
  } finally {
    libraryLoading.value = false
  }
}
function openLibraryModal(mode = 'new') {
  librarySearch.value = ''
  libraryName.value = ''
  librarySelected.value = []
  libraryMode.value =
    mode === 'append' && currentId.value && selectedId.value === currentId.value ? 'append' : 'new'
  showLibraryModal.value = true
  loadLibraryFiles()
}
function toggleLibraryFile(store, checked) {
  if (checked) {
    if (!librarySelected.value.includes(store)) librarySelected.value = [...librarySelected.value, store]
  } else {
    librarySelected.value = librarySelected.value.filter((x) => x !== store)
  }
}
function selectAllLibraryFiltered() {
  const set = new Set(librarySelected.value)
  for (const f of libraryFiltered.value) set.add(f.store)
  librarySelected.value = [...set]
}
function clearLibrarySelected() {
  librarySelected.value = []
}
async function confirmLibraryCreate() {
  if (!librarySelected.value.length) return
  libraryCreating.value = true
  try {
    const opts = {}
    if (libraryMode.value === 'append' && currentId.value) opts.bundleId = currentId.value
    else if (libraryName.value.trim()) opts.name = libraryName.value.trim()
    const res = await createEvtSensBundleFromExisting(librarySelected.value, opts)
    message.success(`已加入 ${res.accepted?.length || 0} 个现有文件到诊断包`)
    for (const s of (res.skipped || []).slice(0, 3)) {
      message.warning(`跳过 ${s.name || s.store}：${s.reason}`)
    }
    showLibraryModal.value = false
    await refreshBundles()
    loadBundle(res.id)
  } catch (e) {
    message.error('创建诊断包失败：' + (e.response?.data?.detail || e.message))
  } finally {
    libraryCreating.value = false
  }
}
const distThreshold = ref(800)

const overview = ref(null)
const overviewLoading = ref(false)
const overviewError = ref('')

const evtData = ref(null)
const evtLoading = ref(false)
const evtError = ref('')
const evtKind = ref('all')
const evtKeyword = ref('')
const evtPage = ref(1)
const evtPageSize = 30
const expandedSeq = ref(null)

const sensData = ref(null)
const sensLoading = ref(false)
const sensError = ref('')
const selectedLaneSeg = ref(null)
const selectedSensSeg = ref(null)
const binHover = ref(null)
const showObstacles = ref(false)
const showFiles = ref(false)

const focusKey = ref(null)
const corrCenterMs = ref(null)
const corrWindow = ref(5000)
const corrData = ref(null)
const corrLoading = ref(false)
const corrError = ref('')
const corrCustomLabel = ref('')
const corrSelectedLane = ref(null)

const rcdData = ref(null)
const rcdLoading = ref(false)
const rcdError = ref('')
const selectedRcdSeg = ref(null)
const showRcdPicker = ref(false)
const rcdAttachIds = ref([])
const rcdAttaching = ref(false)
const rcdLibraryLoading = ref(false)
const openingRcd = ref('')

let overviewToken = 0
let evtToken = 0
let sensToken = 0
let corrToken = 0
let rcdToken = 0
let evtFilterTimer = null
let thresholdTimer = null

const bundleOptions = computed(() =>
  evtSensBundles.value.map((b) => {
    const parts = []
    if (b.evt_files) parts.push(`${b.evt_files} EVT`)
    if (b.sens_files) parts.push(`${b.sens_files} SENS`)
    if (b.rcd_files) parts.push(`${b.rcd_files} RCD`)
    if (b.laser_files) parts.push(`${b.laser_files} 激光`)
    const alarm = b.stats?.evt_alarms
    return {
      label: `${b.name || b.id}${parts.length ? `（${parts.join(' + ')}${alarm ? ` · 告警 ${alarm}` : ''}）` : ''}`,
      value: b.id,
    }
  }),
)

const fileCounts = computed(() => {
  const files = overview.value?.files || []
  return {
    evt: files.filter((f) => f.type === 'evt').length,
    sens: files.filter((f) => f.type === 'sens').length,
    rcd: files.filter((f) => f.type === 'rcd').length,
    laser: files.filter((f) => f.type === 'laser').length,
    size: files.reduce((sum, f) => sum + (Number(f.size) || 0), 0),
  }
})

const stats = computed(
  () =>
    overview.value?.stats || {
      evt_events: 0,
      evt_alarms: 0,
      evt_alarm_groups: 0,
      decision_waiting_ms: 0,
      decision_changes: 0,
      tasks: 0,
      sens_frames: 0,
      sens_obs_max: null,
      sens_error_count: 0,
      sens_warning_count: 0,
    },
)

const densityBars = computed(() => {
  const bins = overview.value?.bins || []
  if (!bins.length) return []
  const maxEvt = Math.max(1, ...bins.map((b) => b.evt_events || 0))
  const maxAlarm = Math.max(1, ...bins.map((b) => b.evt_alarms || 0))
  const maxCost = Math.max(1, ...bins.map((b) => b.sens_cost || 0))
  const maxObs = Math.max(1, ...bins.map((b) => b.sens_obs || 0))
  const maxRcd = Math.max(1, ...bins.map((b) => b.rcd_alarms || 0))
  const n = bins.length
  const w = 1000 / n
  return bins.map((b, i) => ({
    ...b,
    i,
    x: i * w,
    w: Math.max(0.8, w - 1.2),
    evtH: b.evt_events ? Math.max(1.5, (b.evt_events / maxEvt) * 34) : 0,
    alarmH: b.evt_alarms ? Math.max(3, (b.evt_alarms / maxAlarm) * 34) : 0,
    costH: b.sens_cost != null ? Math.max(1, (b.sens_cost / maxCost) * 28) : 0,
    obsH: b.sens_obs != null ? Math.max(1, (b.sens_obs / maxObs) * 14) : 0,
    rcdH: b.rcd_alarms ? Math.max(2, (b.rcd_alarms / maxRcd) * 14) : 0,
  }))
})

const hoverBin = computed(() => {
  if (binHover.value == null) return null
  return overview.value?.bins?.[binHover.value] || null
})

const evtTrajectorySeries = computed(() => {
  const pts = evtData.value?.trajectory || []
  if (!pts.length) return []
  return [
    {
      name: '事件位置轨迹',
      points: pts,
      unit_x: '位置 x (mm)',
      unit_y: '位置 y (mm)',
      color: isDark.value ? '#60a5fa' : '#2563eb',
      lineWidth: 1.6,
    },
  ]
})

const evtDecisionLane = computed(() =>
  (overview.value?.lanes || []).filter((l) => l.key === 'evt-decision'),
)

const focusPoints = computed(() => {
  const ov = overview.value
  if (!ov) return []
  const pts = []
  for (const g of ov.alarms || []) {
    for (const [i, o] of (g.occurrences || []).entries()) {
      pts.push({
        key: `${g.key}:${i}`,
        wall_ms: o.start_ms,
        end_ms: o.end_ms,
        title: g.title,
        subtitle: o.decs || g.table_name || g.severity,
        level: g.level,
        source: 'EVT 告警',
        kind: 'alarm',
      })
    }
  }
  for (const lane of ov.lanes || []) {
    if (lane.key !== 'evt-decision') continue
    for (const seg of lane.segments || []) {
      if (seg.level === 'normal') continue
      pts.push({
        key: `dec:${seg.start}:${seg.text}`,
        wall_ms: ov.start_ms + seg.start * 1000,
        end_ms: ov.start_ms + seg.end * 1000,
        title: `决策进入「${seg.text}」`,
        subtitle: '决策状态',
        level: seg.level,
        source: 'EVT 决策',
        kind: 'decision',
      })
    }
  }
  pts.sort((a, b) => a.wall_ms - b.wall_ms)
  return pts
})

const corrDirMinList = computed(() => {
  const mins = corrData.value?.sens?.dir_mins
  if (!mins) return []
  const names = { left: '左侧', top: '前方', right: '右侧', bottom: '后方' }
  return Object.entries(mins)
    .filter(([, v]) => v != null)
    .map(([key, mm]) => ({ key, name: names[key] || key, mm }))
})

const corrTrajSeries = computed(() => {
  const pts = corrData.value?.sens?.traj?.points
  if (!pts || pts.length < 2) return []
  return [
    {
      name: '时间窗内车体轨迹',
      points: pts,
      unit_x: 'x (mm)',
      unit_y: 'y (mm)',
      color: isDark.value ? '#60a5fa' : '#2563eb',
      lineWidth: 2,
    },
  ]
})

const rcdLibraryOptions = computed(() =>
  (rcdFiles.value || []).map((f) => ({
    label: `${f.name}（${fmtSize(f.size)}${f.source_label ? ' · ' + f.source_label : ''}）`,
    value: f.id,
  })),
)

const rcdLanes = computed(() =>
  (overview.value?.lanes || []).filter((l) => l.key === 'rcd-alert'),
)
const rcdLaneSegments = computed(() => rcdLanes.value.flatMap((l) => l.segments || []))


const evtTotalPages = computed(() =>
  Math.max(1, Math.ceil((evtData.value?.events_total || 0) / evtPageSize)),
)
const evtEvents = computed(() => evtData.value?.events || [])

const sensLanes = computed(() => {
  const d = sensData.value
  if (!d || d.empty) return []
  const origin = d.wall_start_ms
  const rel = (ms) => Math.max(0, Math.round(Number(ms) - origin) / 1000)
  const lanes = []
  const advices = new Map((d.errors || []).map((g) => [g.value, g.advice || '']))
  if (d.distance_alerts?.length) {
    lanes.push({
      key: 'sens-dist',
      module: 'SENS',
      tip: '障碍距离',
      topic: 'sens_outp_extra_info',
      label: 'obs_dist',
      type: 'distance',
      segments: d.distance_alerts.map((a) => ({
        start: rel(a.start_ms),
        end: rel(Math.max(a.end_ms, a.start_ms)),
        level: a.level,
        text: a.text,
        value: a.min_mm,
        advice: a.advice || '',
        initial: false,
      })),
      alert_count: d.distance_alerts.length,
      has_alert: true,
    })
  }
  if (d.error_segments?.length) {
    lanes.push({
      key: 'sens-error',
      module: 'SENS',
      tip: '感知错误',
      topic: 'sens_outp(0x81b)',
      label: 'mrasens_error',
      type: 'error',
      segments: d.error_segments.map((sp) => ({
        start: rel(sp.start_ms),
        end: rel(Math.max(sp.end_ms, sp.start_ms)),
        level: sp.value ? 'error' : 'normal',
        text: sp.value ? `感知错误：${sp.text}` : '感知错误码：正常',
        value: sp.value,
        advice: advices.get(sp.value) || '',
        initial: true,
      })),
      has_alert: d.error_segments.some((sp) => !!sp.value),
    })
  }
  if (d.warning_segments?.some((sp) => !!sp.value)) {
    lanes.push({
      key: 'sens-warning',
      module: 'SENS',
      tip: '感知告警',
      topic: 'sens_outp(0x81c)',
      label: 'mrasens_warning',
      type: 'warning',
      segments: d.warning_segments.map((sp) => ({
        start: rel(sp.start_ms),
        end: rel(Math.max(sp.end_ms, sp.start_ms)),
        level: sp.value ? 'alarm' : 'normal',
        text: sp.value ? `感知告警：${sp.text}` : '感知告警码：正常',
        value: sp.value,
        advice: advices.get(sp.value) || '',
        initial: true,
      })),
      has_alert: d.warning_segments.some((sp) => !!sp.value),
    })
  }
  return lanes
})

const costSeries = computed(() => {
  const s = sensData.value?.series
  if (!s) return []
  const out = [
    {
      title: 'cost_ms',
      name: '感知耗时',
      tip: '感知处理耗时 (ms)',
      points: s.cost || [],
      unit: 'ms',
      color: isDark.value ? '#4ade80' : '#16a34a',
    },
  ]
  if (s.cost_max?.length) {
    out.push({
      title: 'cost_ms_max',
      name: '区间峰值',
      tip: '分箱峰值耗时 (ms)',
      points: s.cost_max,
      unit: 'ms',
      color: isDark.value ? '#fbbf24' : '#f59e0b',
    })
  }
  return out
})

const obsSeries = computed(() => {
  const s = sensData.value?.series
  if (!s) return []
  return [
    {
      title: 'outp_obs_num',
      name: '障碍物数量',
      tip: '每帧输出障碍物数量',
      points: s.obs_count || [],
      unit: '个',
      color: isDark.value ? '#60a5fa' : '#2563eb',
    },
  ]
})

const distanceSeries = computed(() => {
  const s = sensData.value?.series?.distances
  if (!s) return []
  const defs = isDark.value
    ? [
        ['left', '左侧距离', '#60a5fa'],
        ['top', '前方距离', '#4ade80'],
        ['right', '右侧距离', '#fbbf24'],
        ['bottom', '后方距离', '#c084fc'],
      ]
    : [
        ['left', '左侧距离', '#2563eb'],
        ['top', '前方距离', '#16a34a'],
        ['right', '右侧距离', '#f59e0b'],
        ['bottom', '后方距离', '#9333ea'],
      ]
  return defs
    .map(([k, name, color]) => ({
      title: `obs_dist.${k}`,
      name,
      tip: name,
      points: (s[k] || []).map(([t, v]) => [t, v >= 9999 ? null : v]),
      unit: 'mm',
      color,
    }))
    .filter((s2) => s2.points.some((p) => p[1] !== null))
})

const headingSeries = computed(() => {
  const s = sensData.value?.series?.heading
  if (!s || !s.length) return []
  return [
    {
      title: 'car_pos.theta',
      name: '车体朝向',
      tip: '车体朝向角 (度)',
      points: s,
      unit: '°',
      color: isDark.value ? '#2dd4bf' : '#0d9488',
    },
  ]
})

const trajectorySeries = computed(() => {
  const d = sensData.value
  if (!d || !d.trajectory) return []
  const pts = d.trajectory.points || []
  const out = []
  if (pts.length) {
    out.push({
      name: '车体轨迹',
      points: pts,
      unit_x: '位置 x (mm)',
      unit_y: '位置 y (mm)',
      color: isDark.value ? '#60a5fa' : '#2563eb',
      lineWidth: 2,
    })
  }
  if (showObstacles.value) {
    let raw = d.obstacles?.points || []
    if (pts.length && raw.length) {
      let xmin = Infinity
      let xmax = -Infinity
      let ymin = Infinity
      let ymax = -Infinity
      for (const [x, y] of pts) {
        if (x < xmin) xmin = x
        if (x > xmax) xmax = x
        if (y < ymin) ymin = y
        if (y > ymax) ymax = y
      }
      const margin = 8000
      raw = raw.filter(
        ([x, y]) =>
          x >= xmin - margin && x <= xmax + margin && y >= ymin - margin && y <= ymax + margin,
      )
    }
    if (raw.length) {
      out.push({
        name: `障碍物观测点（抽样 ${raw.length}）`,
        points: raw,
        scatter: true,
        color: isDark.value ? '#cbd5e1' : '#94a3b8',
        unit_x: '位置 x (mm)',
        unit_y: '位置 y (mm)',
      })
    }
  }
  return out
})

// ── 格式化 ──────────────────────────────────────────────────────────────
function fmtSize(n) {
  const v = Number(n) || 0
  if (v < 1024) return `${v} B`
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`
  if (v < 1024 * 1024 * 1024) return `${(v / 1024 / 1024).toFixed(2)} MB`
  return `${(v / 1024 / 1024 / 1024).toFixed(2)} GB`
}
function fmtDurSec(sec) {
  const s = Math.max(0, Number(sec) || 0)
  if (s < 1) return `${(s * 1000).toFixed(0)} ms`
  if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)} s`
  const m = Math.floor(s / 60)
  return `${m} 分 ${(s - m * 60).toFixed(0)} 秒`
}
function fmtDurMs(ms) {
  return fmtDurSec((Number(ms) || 0) / 1000)
}
function pad(n, w = 2) {
  return String(n).padStart(w, '0')
}
function fmtClock(ms) {
  if (ms == null || !Number.isFinite(Number(ms))) return '—'
  const d = new Date(Number(ms))
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`
}
function fmtDateTime(ms) {
  if (ms == null || !Number.isFinite(Number(ms))) return '—'
  const d = new Date(Number(ms))
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}
function fmtRel(sec) {
  const v = Math.max(0, Number(sec) || 0)
  if (v < 60) return `+${v.toFixed(v < 10 ? 1 : 0)}s`
  const m = Math.floor(v / 60)
  return `+${m}:${pad(Math.round(v - m * 60))}`
}
function sourceLabel(src) {
  return { evt: 'EVT', sens: 'SENS', rcd: 'RCD', bundle: '联合' }[src] || src || ''
}
function fileTooltip(f) {
  if (f.type === 'evt') {
    return `${f.name}\nEVT 事件 ${f.event_count ?? 0} 条 · 告警 ${f.alarm_count ?? 0} 条\n${f.start_ms ? fmtClock(f.start_ms) + ' ~ ' + fmtClock(f.end_ms) : ''}`
  }
  if (f.type === 'sens') {
    return `${f.name}\nSENS 记录 ${f.record_count ?? 0} 条 · ${f.frame_count ?? 0} 帧\n${f.start_ms ? fmtClock(f.start_ms) + ' ~ ' + fmtClock(f.end_ms) : ''}`
  }
  if (f.type === 'rcd') {
    return `${f.name}\nRCD 记录 ${f.record_count ?? 0} 条 · 状态告警 ${f.alerts_total ?? 0} 条\n${f.start_ms ? fmtClock(f.start_ms) + ' ~ ' + fmtClock(f.end_ms) : f.note || ''}${f.error ? '\n' + f.error : ''}`
  }
  if (f.type === 'laser') {
    return `${f.name}\n激光 ${f.frames ?? 0} 帧 × ${f.beams ?? 0} 束 · ${f.pose_valid ? '含位姿' : '无位姿'}\n${f.start_ms ? fmtClock(f.start_ms) + ' ~ ' + fmtClock(f.end_ms) : ''}${f.error ? '\n' + f.error : ''}`
  }
  return f.error || f.name
}

// ── 数据加载 ────────────────────────────────────────────────────────────
function bundleMetaText(b) {
  const parts = []
  if (b.evt_files) parts.push(`EVT ${b.evt_files}`)
  if (b.sens_files) parts.push(`SENS ${b.sens_files}`)
  if (b.rcd_files) parts.push(`RCD ${b.rcd_files}`)
  if (b.laser_files) parts.push(`激光 ${b.laser_files}`)
  if (b.duration) parts.push(fmtDurSec(b.duration))
  return parts.join(' · ') || `${b.file_count || 0} 个文件`
}

function loadBundle(id) {
  if (!id) return
  selectedId.value = id
  if (currentId.value === id) {
    resetBundleData()
    reloadCurrent()
  } else {
    currentId.value = id
  }
}

function loadSelectedBundle() {
  loadBundle(selectedId.value)
}

function loadBundleFromList(id) {
  loadBundle(id)
}

async function refreshBundles() {
  try {
    const list = await loadEvtSensBundles()
    const exist = new Set(list.map((b) => b.id))
    if (currentId.value && !exist.has(currentId.value)) currentId.value = null
    if (selectedId.value && !exist.has(selectedId.value)) selectedId.value = null
    if (!selectedId.value && currentId.value) selectedId.value = currentId.value
    if (!list.length) {
      overview.value = null
      evtData.value = null
      sensData.value = null
    }
  } catch (e) {
    message.error('加载诊断包列表失败：' + (e.response?.data?.detail || e.message))
  }
}

async function loadOverview() {
  const id = currentId.value
  if (!id) {
    overview.value = null
    return
  }
  const token = ++overviewToken
  overviewLoading.value = true
  overviewError.value = ''
  try {
    const data = await fetchEvtSensOverview(id, distThreshold.value)
    if (token !== overviewToken) return
    overview.value = data
  } catch (e) {
    if (token !== overviewToken) return
    overviewError.value = e.response?.data?.detail || e.message || '加载失败'
    overview.value = null
  } finally {
    if (token === overviewToken) overviewLoading.value = false
  }
}

async function loadEvt() {
  const id = currentId.value
  if (!id) return
  const token = ++evtToken
  evtLoading.value = true
  evtError.value = ''
  try {
    const params = {
      offset: (evtPage.value - 1) * evtPageSize,
      limit: evtPageSize,
    }
    if (evtKind.value !== 'all') params.kind = evtKind.value
    const kw = evtKeyword.value.trim()
    if (kw) params.keyword = kw
    const data = await fetchEvtSensEvt(id, params)
    if (token !== evtToken) return
    evtData.value = data
    if (evtPage.value > 1 && !data.events.length && data.events_total > 0) {
      evtPage.value = 1
      loadEvt()
    }
  } catch (e) {
    if (token !== evtToken) return
    evtError.value = e.response?.data?.detail || e.message || '加载失败'
  } finally {
    if (token === evtToken) evtLoading.value = false
  }
}

async function loadSens() {
  const id = currentId.value
  if (!id) return
  const token = ++sensToken
  sensLoading.value = true
  sensError.value = ''
  try {
    const data = await fetchEvtSensSens(id, { dist_threshold: distThreshold.value })
    if (token !== sensToken) return
    sensData.value = data
    selectedSensSeg.value = null
  } catch (e) {
    if (token !== sensToken) return
    sensError.value = e.response?.data?.detail || e.message || '加载失败'
  } finally {
    if (token === sensToken) sensLoading.value = false
  }
}


async function loadRcd() {
  const id = currentId.value
  if (!id) return
  const token = ++rcdToken
  rcdLoading.value = true
  rcdError.value = ''
  try {
    const data = await fetchEvtSensRcd(id)
    if (token !== rcdToken) return
    rcdData.value = data
    selectedRcdSeg.value = null
  } catch (e) {
    if (token !== rcdToken) return
    rcdError.value = e.response?.data?.detail || e.message || '加载失败'
  } finally {
    if (token === rcdToken) rcdLoading.value = false
  }
}

async function loadCorrelate(centerMs, windowMs) {
  const id = currentId.value
  if (!id || centerMs == null) return
  const token = ++corrToken
  corrLoading.value = true
  corrError.value = ''
  try {
    const data = await fetchEvtSensCorrelate(id, {
      wall_ms: centerMs,
      window_ms: windowMs,
      dist_threshold: distThreshold.value,
    })
    if (token !== corrToken) return
    corrData.value = data
    corrSelectedLane.value = null
  } catch (e) {
    if (token !== corrToken) return
    corrError.value = e.response?.data?.detail || e.message || '关联查询失败'
    corrData.value = null
  } finally {
    if (token === corrToken) corrLoading.value = false
  }
}

function pickFocus(fp) {
  focusKey.value = fp.key
  corrCenterMs.value = fp.wall_ms
  corrCustomLabel.value = ''
  loadCorrelate(fp.wall_ms, corrWindow.value)
}

function openCorrelation(ms) {
  if (ms == null) return
  tab.value = 'focus'
  corrCenterMs.value = ms
  const match = focusPoints.value.find((p) => Math.abs(p.wall_ms - ms) < 1)
  if (match) {
    focusKey.value = match.key
    corrCustomLabel.value = ''
  } else {
    focusKey.value = null
    corrCustomLabel.value = '自定义问题时间点'
  }
  loadCorrelate(ms, corrWindow.value)
}

function correlateCurrent() {
  if (corrCenterMs.value != null) loadCorrelate(corrCenterMs.value, corrWindow.value)
}

function ensureCorr() {
  if (!focusPoints.value.length) {
    corrData.value = null
    return
  }
  if (corrCenterMs.value != null) {
    const match = focusPoints.value.find((p) => Math.abs(p.wall_ms - corrCenterMs.value) < 1)
    if (match) focusKey.value = match.key
    loadCorrelate(corrCenterMs.value, corrWindow.value)
    return
  }
  const first = focusPoints.value.find((p) => p.kind === 'alarm') || focusPoints.value[0]
  pickFocus(first)
}

function onCorrLaneSelect(payload) {
  corrSelectedLane.value = payload || null
}

async function loadRcdLibrary() {
  rcdLibraryLoading.value = true
  try {
    await loadRcdFiles()
  } catch (e) {
    message.error('加载 RCD 文件列表失败：' + (e.response?.data?.detail || e.message))
  } finally {
    rcdLibraryLoading.value = false
  }
}

function openRcdPicker() {
  showRcdPicker.value = true
  if (tab.value !== 'rcd') tab.value = 'rcd'
  loadRcdLibrary()
}

async function attachSelectedRcd() {
  const id = currentId.value
  if (!id || !rcdAttachIds.value.length) return
  rcdAttaching.value = true
  try {
    const res = await attachRcdToBundle(id, rcdAttachIds.value)
    message.success(`已关联 ${res.added?.length || 0} 个 RCD 日志`)
    for (const s of res.skipped || []) message.warning(`跳过 ${s.name || s.id}：${s.reason}`)
    rcdAttachIds.value = []
    showRcdPicker.value = false
    await refreshBundles()
    resetBundleData()
    reloadCurrent()
  } catch (e) {
    message.error('关联失败：' + (e.response?.data?.detail || e.message))
  } finally {
    rcdAttaching.value = false
  }
}

async function openRcdViewer(filename) {
  const id = currentId.value
  if (!id) return
  openingRcd.value = filename
  try {
    const res = await openRcdFromBundle(id, filename)
    message.success('已打开 RCD 日志查看器')
    emit('open-rcd', { id: res.id, name: res.name, duplicated: res.duplicated })
  } catch (e) {
    message.error('打开 RCD 查看器失败：' + (e.response?.data?.detail || e.message))
  } finally {
    openingRcd.value = ''
  }
}

function resetBundleData() {
  overview.value = null
  overviewError.value = ''
  evtData.value = null
  evtError.value = ''
  sensData.value = null
  sensError.value = ''
  selectedLaneSeg.value = null
  selectedSensSeg.value = null
  expandedSeq.value = null
  binHover.value = null
  showFiles.value = false
  evtKind.value = 'all'
  evtKeyword.value = ''
  evtPage.value = 1
  focusKey.value = null
  corrCenterMs.value = null
  corrData.value = null
  corrError.value = ''
  corrCustomLabel.value = ''
  corrSelectedLane.value = null
  rcdData.value = null
  rcdError.value = ''
  selectedRcdSeg.value = null
  showRcdPicker.value = false
  rcdAttachIds.value = []
}

function reloadCurrent() {
  const id = currentId.value
  if (!id) return
  try {
    localStorage.setItem('evt_sens_sel_id', id)
  } catch {
    /* ignore */
  }
  if (tab.value === 'evt') {
    loadEvt()
  } else if (tab.value === 'sens') {
    loadSens()
  } else if (tab.value === 'rcd') {
    loadRcd()
  }
  loadOverview().then(() => {
    if (tab.value === 'focus') ensureCorr()
  })
}

watch(currentId, (id) => {
  resetBundleData()
  if (id) {
    if (selectedId.value !== id) selectedId.value = id
    reloadCurrent()
  }
})

function setTab(key) {
  tab.value = key
  if (!currentId.value) return
  if (key === 'evt' && !evtData.value) loadEvt()
  if (key === 'sens' && !sensData.value) loadSens()
  if (key === 'focus') ensureCorr()
  if (key === 'rcd') {
    if (!rcdData.value) loadRcd()
    if (!overview.value?.lanes?.some((l) => l.key === 'rcd-alert')) loadOverview()
  }
}

function onLaneSelect(payload) {
  selectedLaneSeg.value = payload || null
}

function onSensLaneSelect(payload) {
  selectedSensSeg.value = payload || null
}

watch(corrWindow, () => {
  if (tab.value !== 'focus' || corrCenterMs.value == null) return
  loadCorrelate(corrCenterMs.value, corrWindow.value)
})

watch(distThreshold, () => {
  if (!currentId.value) return
  clearTimeout(thresholdTimer)
  thresholdTimer = setTimeout(() => {
    loadOverview().then(() => {
      if (tab.value === 'focus' && corrCenterMs.value != null) {
        loadCorrelate(corrCenterMs.value, corrWindow.value)
      }
    })
    if (sensData.value || tab.value === 'sens') loadSens()
  }, 350)
})

// ── 上传 / 删除 ─────────────────────────────────────────────────────────
function pickNewFiles() {
  uploadMode.value = 'new'
  fileInput.value?.click()
}
function pickNewDir() {
  uploadMode.value = 'new'
  dirInput.value?.click()
}
function pickAppendFiles() {
  if (!currentId.value) return pickNewFiles()
  uploadMode.value = 'append'
  fileInput.value?.click()
}

async function onFilePicked(e) {
  const list = Array.from(e.target.files || [])
  e.target.value = ''
  if (list.length) await doUpload(list, uploadMode.value)
}

async function onDirPicked(e) {
  const list = Array.from(e.target.files || [])
  e.target.value = ''
  if (!list.length) return
  const paths = list.map((f) => f.webkitRelativePath || f.name)
  await doUpload(list, 'new', paths)
}

function onDragOver() {
  draggingOver.value = true
}
function onDragLeave(e) {
  if (!e.currentTarget?.contains(e.relatedTarget)) draggingOver.value = false
}
function onDrop(e) {
  draggingOver.value = false
  const list = Array.from(e.dataTransfer?.files || [])
  if (!list.length) return
  const paths = list.map((f) => f.webkitRelativePath || f.name)
  const hasDir = paths.some((p) => p.includes('/'))
  const mode = !hasDir && currentId.value ? 'append' : 'new'
  doUpload(list, mode, paths)
}

function onReplayChanged() {
  refreshBundles()
  loadOverview()
}

async function doUpload(list, mode, paths = null) {
  const files = list.filter((f) => f && f.name)
  if (!files.length) return
  uploading.value = true
  try {
    const opts = mode === 'append' && currentId.value ? { bundleId: currentId.value } : {}
    if (paths && paths.length) opts.paths = paths
    const res = await uploadEvtSensBundle(files, opts)
    const accepted = res.accepted || []
    const skipped = res.skipped || []
    if (accepted.length) {
      const evtN = accepted.filter((a) => a.type === 'evt').length
      const sensN = accepted.filter((a) => a.type === 'sens').length
      const rcdN = accepted.filter((a) => a.type === 'rcd').length
      const laserN = accepted.filter((a) => a.type === 'laser').length
      message.success(
        `已建立索引 ${accepted.length} 个文件（EVT ${evtN} · SENS ${sensN} · RCD ${rcdN} · 激光 ${laserN}）`,
      )
    }
    const skippedTotal = res.skipped_total ?? skipped.length
    if (skippedTotal) {
      const names = skipped.slice(0, 3).map((s) => s.name)
      const more = skippedTotal > names.length ? ` 等` : ''
      message.warning(
        `跳过 ${skippedTotal} 个文件：${names.join('、')}${more}（${skipped[0]?.reason || '未识别'}）`,
      )
    }
    await refreshBundles()
    loadBundle(res.id)
  } catch (e) {
    message.error('上传失败：' + (e.response?.data?.detail || e.message))
  } finally {
    uploading.value = false
  }
}

async function removeBundle() {
  const id = currentId.value
  if (!id) return
  deleting.value = true
  try {
    await deleteEvtSensBundle(id)
    message.success('已删除诊断包')
    currentId.value = null
    selectedId.value = null
    overview.value = null
    evtData.value = null
    sensData.value = null
    await refreshBundles()
  } catch (e) {
    message.error('删除失败：' + (e.response?.data?.detail || e.message))
  } finally {
    deleting.value = false
  }
}

async function removeFile(filename) {
  const id = currentId.value
  if (!id) return
  try {
    const res = await deleteEvtSensFile(id, filename)
    message.success('已移除文件')
    if (res.bundle_deleted) {
      currentId.value = null
      selectedId.value = null
      overview.value = null
      evtData.value = null
      sensData.value = null
      await refreshBundles()
    } else {
      await refreshBundles()
      resetBundleData()
      reloadCurrent()
    }
  } catch (e) {
    message.error('移除失败：' + (e.response?.data?.detail || e.message))
  }
}

// ── EVT 交互 ────────────────────────────────────────────────────────────
watch([evtKind, evtKeyword], () => {
  evtPage.value = 1
  if (tab.value !== 'evt' || !currentId.value) return
  clearTimeout(evtFilterTimer)
  evtFilterTimer = setTimeout(() => loadEvt(), 260)
})

function applyEvtFilter(patch) {
  const prevKind = evtKind.value
  const prevKw = evtKeyword.value
  if (patch.kind !== undefined) evtKind.value = patch.kind
  if (patch.keyword !== undefined) evtKeyword.value = patch.keyword
  evtPage.value = 1
  if (evtKind.value === prevKind && evtKeyword.value === prevKw && tab.value === 'evt') {
    clearTimeout(evtFilterTimer)
    loadEvt()
  }
}
function clearEvtFilter() {
  applyEvtFilter({ kind: 'all', keyword: '' })
}
function filterByAlarm(g) {
  tab.value = 'evt'
  applyEvtFilter({ kind: 'alarm', keyword: g.title })
}
function goEvtPage(p) {
  evtPage.value = Math.min(Math.max(1, p), evtTotalPages.value)
  expandedSeq.value = null
  loadEvt()
}
function toggleEvent(seq) {
  expandedSeq.value = expandedSeq.value === seq ? null : seq
}

onMounted(async () => {
  syncTheme()
  themeObserver = new MutationObserver(syncTheme)
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
  await refreshBundles()
})

onBeforeUnmount(() => {
  themeObserver?.disconnect()
  themeObserver = null
})
</script>

<style scoped>
.es-view {
  --es-border: #e3e6ec;
  --es-muted: #6b7280;
  --es-card: #ffffff;
  --es-sub: #f6f7f9;
  --es-accent: #18a058;
  --rcd-border: var(--es-border);
  --rcd-muted: var(--es-muted);
  --rcd-card: var(--es-card);
  --rcd-sub: var(--es-sub);
  --rcd-accent: var(--es-accent);
  position: relative;
  padding: 5px 6px 14px;
  color: inherit;
}

[data-theme='dark'] .es-view {
  --es-border: rgba(255, 255, 255, 0.14);
  --es-muted: rgba(255, 255, 255, 0.72);
  --es-card: #1c2029;
  --es-sub: #232833;
  --es-accent: #4ade80;
}
[data-theme='dark'] .es-view .link-btn,
[data-theme='dark'] .es-view .seg-pills button:hover,
[data-theme='dark'] .es-view .seg-pills button.active {
  color: #60a5fa;
}
[data-theme='dark'] .es-view .file-count-badge.evt,
[data-theme='dark'] .es-view .feature-tag.evt {
  color: #93c5fd;
  background: rgba(59, 130, 246, 0.2);
}
[data-theme='dark'] .es-view .file-count-badge.sens,
[data-theme='dark'] .es-view .feature-tag.sens {
  color: #5eead4;
  background: rgba(20, 184, 166, 0.2);
}
[data-theme='dark'] .es-view .file-count-badge.rcd,
[data-theme='dark'] .es-view .feature-tag.rcd {
  color: #c4b5fd;
  background: rgba(139, 92, 246, 0.2);
}
[data-theme='dark'] .es-view .file-count-badge.laser,
[data-theme='dark'] .es-view .feature-tag.laser {
  color: #7dd3fc;
  background: rgba(14, 165, 233, 0.2);
}
[data-theme='dark'] .es-view .ok-text,
[data-theme='dark'] .es-view .ok-card {
  color: #4ade80;
}
[data-theme='dark'] .es-view .sev-text.alarm,
[data-theme='dark'] .es-view .alarm-decs {
  color: #fbbf24;
}
[data-theme='dark'] .es-view .sev-text.error,
[data-theme='dark'] .es-view .occ-dur.pending {
  color: #fca5a5;
}
[data-theme='dark'] .es-view .finding-advice,
[data-theme='dark'] .es-view .alarm-advice {
  color: #5eead4;
}
[data-theme='dark'] .es-view .event-cat {
  color: #93c5fd;
}
[data-theme='dark'] .es-view .event-cat.kind-alarm {
  color: #fbbf24;
}
[data-theme='dark'] .es-view .event-cat.kind-decision {
  color: #5eead4;
}
[data-theme='dark'] .es-view .event-cat.kind-task {
  color: #c4b5fd;
}
[data-theme='dark'] .es-view .seg-pills button.active {
  background: rgba(59, 130, 246, 0.2);
}

.quick-bundles {
  width: min(680px, 100%);
  text-align: left;
  border: 1px solid var(--es-border);
  border-radius: 10px;
  background: var(--es-sub);
  padding: 10px 12px;
}
.quick-bundles-title {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 7px;
}
.quick-bundles-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 260px;
  overflow: auto;
}
.quick-bundle {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 10px;
  width: 100%;
  text-align: left;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: inherit;
  font-family: inherit;
  font-size: 12.5px;
  padding: 6px 8px;
  cursor: pointer;
}
.quick-bundle:hover {
  border-color: rgba(37, 99, 235, 0.45);
  background: rgba(37, 99, 235, 0.08);
}
.quick-bundle-name {
  font-weight: 600;
  word-break: break-word;
}
.quick-bundle-meta {
  color: var(--es-muted);
  font-size: 11.5px;
}

.es-spacer {
  flex: 1 1 auto;
}
.lib-modal {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.lib-top {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.lib-top > * {
  flex: 1 1 220px;
  min-width: 180px;
}
.lib-modes {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-size: 12px;
}
.lib-mode {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  user-select: none;
}
.lib-count {
  white-space: nowrap;
}
.lib-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 160px;
  color: var(--es-muted);
  font-size: 12.5px;
}
.lib-state.error {
  color: #dc2626;
}
.lib-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: min(52vh, 460px);
  overflow: auto;
  border: 1px solid var(--es-border);
  border-radius: 8px;
  padding: 4px;
  overscroll-behavior: contain;
}
.lib-item {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 4px 6px;
  border-radius: 6px;
  font-size: 12px;
  cursor: pointer;
}
.lib-item:hover {
  background: var(--es-sub);
}
.lib-item.active {
  background: rgba(37, 99, 235, 0.1);
}
.lib-item input {
  margin: 0;
  flex: 0 0 auto;
}
.lib-type {
  flex: 0 0 auto;
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  color: #fff;
  background: #64748b;
}
.lib-type.evt {
  background: #2563eb;
}
.lib-type.sens {
  background: #0d9488;
}
.lib-type.rcd {
  background: #7c3aed;
}
.lib-type.laser {
  background: #0284c7;
}
.lib-name {
  flex: 1 1 auto;
  min-width: 0;
  word-break: break-all;
}
.lib-meta {
  flex: 0 0 auto;
  color: var(--es-muted);
  font-size: 11px;
  white-space: nowrap;
}
.lib-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.es-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
}
.bundle-select {
  width: 400px;
  max-width: 100%;
}
.es-toolbar :deep(.n-button) {
  padding: 0 8px;
  font-size: 12.5px;
}
.toolbar-hint {
  color: var(--es-muted);
  font-size: 12px;
  white-space: normal;
  overflow: visible;
  min-width: 0;
}
.link-btn {
  border: none;
  background: transparent;
  color: #2563eb;
  cursor: pointer;
  font-size: 12px;
  padding: 0 2px;
  font-family: inherit;
}
.link-btn:hover {
  text-decoration: underline;
}

.drop-mask {
  position: absolute;
  inset: 0;
  z-index: 50;
  background: rgba(37, 99, 235, 0.12);
  border: 2px dashed #2563eb;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}
.drop-mask-inner {
  text-align: center;
  background: var(--es-card);
  padding: 18px 26px;
  border-radius: 12px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16);
}
.drop-title {
  font-size: 16px;
  font-weight: 600;
  color: #2563eb;
}
.drop-sub {
  font-size: 12px;
  color: var(--es-muted);
  margin-top: 4px;
}

.es-empty,
.es-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 420px;
  border: 1px dashed var(--es-border);
  border-radius: 12px;
  background: var(--es-card);
  color: var(--es-muted);
  text-align: center;
  padding: 24px;
}
.es-empty.error .empty-title {
  color: #e5484d;
}
.small-state {
  min-height: 220px;
}
.empty-title {
  font-size: 17px;
  font-weight: 600;
  color: var(--es-muted);
}
.es-empty .empty-title {
  color: inherit;
}
.empty-sub {
  font-size: 13px;
  max-width: 640px;
  line-height: 1.6;
  word-break: break-all;
}
.empty-hint {
  font-size: 12px;
  opacity: 0.8;
}
.feature-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 12px;
  margin: 8px 0 4px;
  width: min(720px, 100%);
  text-align: left;
}
.feature-card {
  border: 1px solid var(--es-border);
  border-radius: 10px;
  padding: 12px 14px;
  background: var(--es-sub);
}
.feature-tag {
  display: inline-block;
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  margin-bottom: 5px;
}
.feature-tag.evt {
  color: #2563eb;
  background: rgba(37, 99, 235, 0.12);
}
.feature-tag.sens {
  color: #0d9488;
  background: rgba(13, 148, 136, 0.12);
}
.feature-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--es-muted);
  color: inherit;
}
.feature-desc {
  font-size: 12px;
  color: var(--es-muted);
  line-height: 1.55;
  margin-top: 4px;
}

.card {
  border: 1px solid var(--es-border);
  border-radius: 10px;
  background: var(--es-card);
  padding: 12px 14px;
  margin-bottom: 10px;
}
.card-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.card-title {
  font-size: 14px;
  font-weight: 600;
}
.card-title.small-title {
  font-size: 13px;
}
.muted {
  color: var(--es-muted);
}
.small {
  font-size: 12px;
}
.mono {
  font-variant-numeric: tabular-nums;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.empty-line {
  color: var(--es-muted);
  font-size: 13px;
  padding: 10px 0;
}

.bundle-head {
  padding: 10px 14px;
}
.bundle-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.bundle-name {
  font-size: 15px;
  font-weight: 700;
}
.robot-chip {
  font-size: 11px;
  font-weight: 700;
  color: #2563eb;
  background: rgba(37, 99, 235, 0.12);
  padding: 1px 7px;
  border-radius: 999px;
}
.bundle-time {
  font-size: 12px;
  color: var(--es-muted);
}
.bundle-meta-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 5px;
}
.file-count-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 999px;
}
.file-count-badge.evt {
  color: #2563eb;
  background: rgba(37, 99, 235, 0.12);
}
.file-count-badge.sens {
  color: #0d9488;
  background: rgba(13, 148, 136, 0.12);
}
.bundle-files {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 7px;
  max-height: 150px;
  overflow: auto;
  padding-right: 4px;
  overscroll-behavior: contain;
}
.file-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  padding: 2px 6px;
  border-radius: 6px;
  border: 1px solid var(--es-border);
  background: var(--es-sub);
  max-width: 100%;
}
.file-chip b {
  font-size: 10px;
  letter-spacing: 0.02em;
  padding: 0 4px;
  border-radius: 4px;
}
.file-chip.evt b {
  color: #fff;
  background: #2563eb;
}
.file-chip.sens b {
  color: #fff;
  background: #0d9488;
}
.file-chip.error b {
  color: #fff;
  background: #dc2626;
}
.file-chip-name {
  max-width: none;
  overflow: visible;
  white-space: normal;
  word-break: break-all;
}
.file-chip .muted {
  font-size: 10.5px;
}
.file-x {
  border: none;
  background: transparent;
  color: var(--es-muted);
  cursor: pointer;
  font-size: 14px;
  line-height: 1;
  padding: 0 1px;
}
.file-x:hover {
  color: #dc2626;
}
.file-error {
  color: #dc2626;
  font-size: 11px;
}

.es-tabs {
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
  border: 1px solid var(--es-border);
  background: var(--es-card);
  gap: 2px;
}
.tab-btn {
  border: none;
  background: transparent;
  color: var(--es-muted);
  font-size: 12.5px;
  padding: 4px 12px;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
  font-family: inherit;
  white-space: nowrap;
}
.tab-btn:hover {
  color: var(--es-accent);
}
.tab-btn.active {
  background: rgba(24, 160, 88, 0.14);
  color: var(--es-accent);
  font-weight: 600;
}
.tab-extra {
  font-size: 12px;
}

.stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 8px;
  margin-bottom: 10px;
}
.stat-card {
  border: 1px solid var(--es-border);
  border-radius: 10px;
  background: var(--es-card);
  padding: 10px 12px;
  min-width: 0;
}
.stat-card.clickable {
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.stat-card.clickable:hover {
  border-color: rgba(37, 99, 235, 0.45);
  box-shadow: 0 2px 10px rgba(37, 99, 235, 0.08);
}
.stat-label {
  font-size: 11.5px;
  color: var(--es-muted);
  margin-bottom: 3px;
}
.stat-value {
  font-size: 20px;
  font-weight: 700;
  line-height: 1.25;
  font-variant-numeric: tabular-nums;
}
.stat-unit {
  font-size: 11.5px;
  font-weight: 400;
  color: var(--es-muted);
  margin-left: 2px;
}
.stat-sub {
  font-size: 11.5px;
  color: var(--es-muted);
  margin-top: 4px;
  line-height: 1.45;
}
.ok-text {
  color: #16a34a;
}
.sev-text.alarm {
  color: #d97706;
}
.sev-text.error {
  color: #dc2626;
}

.finding-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.finding {
  border: 1px solid var(--es-border);
  border-left: 3px solid #94a3b8;
  border-radius: 8px;
  padding: 8px 10px;
  background: var(--es-sub);
}
.finding.lv-error {
  border-left-color: #dc2626;
}
.finding.lv-alarm {
  border-left-color: #f59e0b;
}
.finding.lv-normal {
  border-left-color: #16a34a;
}
.finding.lv-info {
  border-left-color: #64748b;
}
.finding-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.lv-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
  flex: 0 0 auto;
  background: #94a3b8;
}
.lv-error > .lv-dot,
.lv-error .alarm-head .lv-dot,
.level-dot.lv-error {
  background: #dc2626;
}
.lv-alarm > .lv-dot,
.lv-alarm .alarm-head .lv-dot,
.level-dot.lv-alarm {
  background: #f59e0b;
}
.lv-normal > .lv-dot,
.lv-normal .alarm-head .lv-dot,
.level-dot.lv-normal {
  background: #16a34a;
}
.finding-title {
  font-size: 13px;
  font-weight: 600;
}
.finding-src {
  font-size: 10.5px;
  color: var(--es-muted);
  border: 1px solid var(--es-border);
  padding: 0 5px;
  border-radius: 999px;
}
.finding-time {
  font-size: 11.5px;
  color: var(--es-muted);
  margin-left: auto;
  font-variant-numeric: tabular-nums;
}
.finding-detail {
  font-size: 12px;
  color: var(--es-muted);
  margin-top: 3px;
  line-height: 1.55;
  word-break: break-word;
}
.finding-advice {
  font-size: 12px;
  margin-top: 4px;
  padding-top: 4px;
  border-top: 1px dashed var(--es-border);
  color: #0d9488;
  white-space: pre-wrap;
  line-height: 1.55;
}

.density-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 11.5px;
  color: var(--es-muted);
}
.density-legend span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.lg {
  width: 9px;
  height: 9px;
  border-radius: 2px;
  display: inline-block;
}
.lg.evt {
  background: rgba(37, 99, 235, 0.45);
}
.lg.alarm {
  background: #ef4444;
}
.lg.wait {
  background: rgba(245, 158, 11, 0.85);
}
.lg.cost {
  background: rgba(22, 163, 74, 0.6);
}
.lg.obs {
  background: rgba(99, 102, 241, 0.5);
}
.density-svg {
  width: 100%;
  height: 122px;
  display: block;
}
.d-grid {
  stroke: var(--es-border);
  stroke-width: 1;
  stroke-dasharray: 3 3;
  vector-effect: non-scaling-stroke;
}
.d-evt {
  fill: rgba(37, 99, 235, 0.35);
}
.d-alarm {
  fill: #ef4444;
}
.d-wait {
  fill: rgba(245, 158, 11, 0.85);
}
.d-cost {
  fill: rgba(22, 163, 74, 0.55);
}
.d-obs {
  fill: rgba(99, 102, 241, 0.45);
}
.density-axis {
  position: relative;
  height: 16px;
  font-size: 11px;
  color: var(--es-muted);
  margin-top: 2px;
}
.density-axis span {
  position: absolute;
  transform: translateX(-50%);
  white-space: nowrap;
}
.density-axis span:first-child {
  transform: none;
}
.density-axis span:last-child {
  transform: translateX(-100%);
}
.bin-hover {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  margin-top: 5px;
  min-height: 18px;
}

.selected-seg {
  margin-top: 8px;
  border: 1px solid var(--es-border);
  border-left: 3px solid #94a3b8;
  border-radius: 8px;
  padding: 8px 10px;
  background: var(--es-sub);
  font-size: 12.5px;
}
.selected-seg.lv-alarm {
  border-left-color: #f59e0b;
}
.selected-seg.lv-error {
  border-left-color: #dc2626;
}
.selected-seg.lv-normal {
  border-left-color: #16a34a;
}
.selected-seg-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.seg-mod {
  font-size: 10.5px;
  padding: 0 5px;
  border-radius: 4px;
  background: rgba(127, 127, 127, 0.14);
}
.seg-time {
  color: var(--es-muted);
  font-size: 11.5px;
  margin-left: auto;
}
.selected-seg-text {
  font-weight: 600;
  margin-top: 3px;
}
.selected-seg-advice {
  color: #0d9488;
  margin-top: 3px;
  white-space: pre-wrap;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 10px;
  align-items: start;
}
.two-col > .card {
  margin-bottom: 0;
}
.panel > .two-col {
  margin-bottom: 10px;
}

.section-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
  margin: 4px 0 8px;
}
.section-head h3 {
  margin: 0;
  font-size: 14px;
}
.alarm-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
  gap: 8px;
  margin-bottom: 10px;
}
.alarm-grid.single {
  grid-template-columns: 1fr;
  margin-bottom: 0;
}
.alarm-card {
  border: 1px solid var(--es-border);
  border-left: 3px solid #f59e0b;
  border-radius: 9px;
  padding: 9px 11px;
  background: var(--es-card);
}
.alarm-card.lv-error {
  border-left-color: #dc2626;
}
.alarm-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.alarm-title {
  font-size: 13.5px;
  font-weight: 700;
}
.alarm-tags {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-left: auto;
}
.tag {
  display: inline-block;
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(127, 127, 127, 0.14);
  color: var(--es-muted);
  white-space: nowrap;
}
.alarm-stats {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  margin-top: 5px;
  color: var(--es-muted);
}
.alarm-stats b {
  color: inherit;
  font-weight: 700;
}
.alarm-decs {
  color: #b45309;
  font-weight: 600;
}
.alarm-meaning,
.alarm-advice {
  font-size: 12px;
  line-height: 1.55;
  margin-top: 4px;
  color: var(--es-muted);
  white-space: pre-wrap;
}
.alarm-advice {
  color: #0d9488;
}
.occ-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 7px;
}
.occ-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 1px solid var(--es-border);
  background: var(--es-sub);
  border-radius: 6px;
  padding: 2px 6px;
  font-size: 11px;
  cursor: pointer;
  font-family: inherit;
  color: inherit;
}
.occ-chip:hover {
  border-color: rgba(37, 99, 235, 0.5);
}
.occ-time {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}
.occ-dur {
  color: var(--es-muted);
}
.occ-dur.pending {
  color: #dc2626;
}
.occ-pos {
  color: var(--es-muted);
  font-size: 10.5px;
}
.ok-card {
  font-size: 12.5px;
  color: #16a34a;
  padding: 8px 0 2px;
}

.state-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}
.state-chip {
  display: inline-flex;
  flex-direction: column;
  gap: 1px;
  font-size: 12px;
  border: 1px solid var(--es-border);
  border-radius: 8px;
  padding: 4px 8px;
  background: var(--es-sub);
}
.state-chip.lv-alarm {
  border-color: rgba(245, 158, 11, 0.55);
  background: rgba(245, 158, 11, 0.08);
}
.state-chip.lv-error {
  border-color: rgba(220, 38, 38, 0.55);
  background: rgba(220, 38, 38, 0.08);
}
.state-name {
  font-weight: 600;
}
.state-meta {
  font-size: 11px;
  color: var(--es-muted);
}
.mini-timeline {
  margin-top: 4px;
}

.task-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.task-card {
  border: 1px solid var(--es-border);
  border-radius: 8px;
  padding: 7px 9px;
  background: var(--es-sub);
}
.task-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}
.task-tid {
  font-weight: 700;
  font-size: 13px;
}
.task-line {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 11.5px;
  color: var(--es-muted);
  margin-top: 4px;
}
.switch-list {
  margin-top: 9px;
  border-top: 1px dashed var(--es-border);
  padding-top: 7px;
}
.switch-title {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 4px;
}
.switch-row {
  display: flex;
  gap: 8px;
  font-size: 11.5px;
  padding: 2px 0;
}

.filter-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.seg-pills {
  display: inline-flex;
  border: 1px solid var(--es-border);
  border-radius: 8px;
  padding: 2px;
  background: var(--es-sub);
  gap: 2px;
}
.seg-pills button {
  border: none;
  background: transparent;
  color: var(--es-muted);
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 5px;
  cursor: pointer;
  font-family: inherit;
}
.seg-pills button:hover {
  color: #2563eb;
}
.seg-pills button.active {
  background: rgba(37, 99, 235, 0.12);
  color: #2563eb;
  font-weight: 600;
}
.event-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 640px;
  overflow: auto;
  padding-right: 4px;
  overscroll-behavior: contain;
}
.event-row {
  border: 1px solid transparent;
  border-radius: 7px;
  padding: 5px 7px;
  cursor: pointer;
  transition: background 0.12s ease;
}
.event-row:hover {
  background: var(--es-sub);
}
.event-row.expanded {
  background: var(--es-sub);
  border-color: var(--es-border);
}
.event-main {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  font-size: 12.5px;
}
.event-time {
  flex: 0 0 auto;
  font-weight: 600;
}
.event-rel {
  flex: 0 0 auto;
  font-size: 11px;
  width: 62px;
}
.event-cat {
  flex: 0 0 auto;
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(37, 99, 235, 0.1);
  color: #2563eb;
  white-space: nowrap;
}
.event-cat.kind-alarm {
  background: rgba(245, 158, 11, 0.14);
  color: #b45309;
}
.event-cat.kind-decision {
  background: rgba(13, 148, 136, 0.12);
  color: #0d9488;
}
.event-cat.kind-task {
  background: rgba(99, 102, 241, 0.12);
  color: #4f46e5;
}
.level-dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  display: inline-block;
}
.event-summary {
  min-width: 0;
  white-space: normal;
  overflow: visible;
  line-height: 1.45;
  word-break: break-word;
}
.event-pos {
  flex: 0 0 auto;
  font-size: 11px;
}
.event-expand {
  flex: 0 0 auto;
  margin-left: auto;
  font-size: 11px;
  color: var(--es-muted);
}
.event-detail {
  margin-top: 7px;
  padding-top: 7px;
  border-top: 1px dashed var(--es-border);
  font-size: 12px;
  cursor: default;
}
.detail-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 4px 12px;
}
.detail-grid .muted,
.detail-alarm .muted {
  margin-right: 5px;
}
.detail-alarm {
  margin-top: 6px;
  color: var(--es-muted);
  line-height: 1.6;
}
.event-text {
  margin: 6px 0 0;
  padding: 7px 9px;
  border-radius: 7px;
  background: rgba(127, 127, 127, 0.12);
  font-size: 11.5px;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 220px;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  margin-top: 9px;
}

.sens-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
  margin-bottom: 8px;
}
.threshold-input {
  width: 84px;
  height: 26px;
  padding: 0 6px;
  border: 1px solid var(--es-border);
  border-radius: 6px;
  background: var(--es-card);
  color: inherit;
  font-size: 12px;
  font-family: inherit;
  outline: none;
  box-sizing: border-box;
}
.threshold-input:focus {
  border-color: #18a058;
}
.threshold-box {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 5px;
  margin-left: auto;
}
.chart-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 10px;
}
.chart-grid > .card {
  margin-bottom: 0;
  min-width: 0;
}
.chart-grid > .span-2 {
  grid-column: span 2;
}
.chart-box {
  min-width: 0;
}
.chart-note {
  margin-top: 6px;
  line-height: 1.5;
}
.mini-chart {
  margin-top: 12px;
  padding-top: 9px;
  border-top: 1px dashed var(--es-border);
}
.tech-details {
  border: 1px solid var(--es-border);
  border-radius: 10px;
  background: var(--es-card);
  padding: 9px 12px;
  font-size: 12.5px;
}
.tech-details summary {
  cursor: pointer;
  font-weight: 600;
  user-select: none;
}
.tech-body {
  margin-top: 10px;
}
.tech-section-title {
  font-size: 12.5px;
  font-weight: 600;
  margin: 12px 0 6px;
}
.tech-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
}
.tech-table th,
.tech-table td {
  border-bottom: 1px solid var(--es-border);
  padding: 4px 6px;
  text-align: left;
  vertical-align: top;
}
.tech-table th {
  color: var(--es-muted);
  font-weight: 500;
  white-space: nowrap;
}
.fields-cell,
.sample-cell {
  max-width: 320px;
  white-space: normal;
  overflow: visible;
  word-break: break-all;
}
.topic-table-wrap {
  max-height: 320px;
  overflow: auto;
  border: 1px solid var(--es-border);
  border-radius: 8px;
  overscroll-behavior: contain;
}
.pod-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}


.file-count-badge.rcd {
  color: #7c3aed;
  background: rgba(124, 58, 237, 0.12);
}
.file-chip.rcd b {
  color: #fff;
  background: #7c3aed;
}
.feature-tag.rcd {
  color: #7c3aed;
  background: rgba(124, 58, 237, 0.12);
}
.file-count-badge.laser {
  color: #0369a1;
  background: rgba(14, 165, 233, 0.16);
}
.file-chip.laser b {
  color: #fff;
  background: #0284c7;
}
.feature-tag.laser {
  color: #0369a1;
  background: rgba(14, 165, 233, 0.16);
}
.d-rcd {
  fill: #9333ea;
  opacity: 0.8;
}
.lg.rcd {
  background: #9333ea;
}
.finding-loc {
  flex: 0 0 auto;
}
.empty-actions,
.corr-empty-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
  justify-content: center;
}
.corr-empty-actions {
  justify-content: flex-start;
}
.focus-controls {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.focus-hint {
  margin-bottom: 8px;
  line-height: 1.55;
}
.focus-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  max-height: 190px;
  overflow: auto;
  padding-right: 4px;
  overscroll-behavior: contain;
}
.focus-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: 1px solid var(--es-border);
  background: var(--es-sub);
  border-radius: 8px;
  padding: 4px 8px;
  font-size: 11.5px;
  cursor: pointer;
  font-family: inherit;
  color: inherit;
  max-width: 100%;
  text-align: left;
}
.focus-chip:hover {
  border-color: rgba(37, 99, 235, 0.45);
}
.focus-chip.active {
  border-color: #2563eb;
  background: rgba(37, 99, 235, 0.1);
  box-shadow: 0 0 0 1px rgba(37, 99, 235, 0.25);
}
.focus-chip.lv-alarm .lv-dot {
  background: #f59e0b;
}
.focus-chip.lv-error .lv-dot {
  background: #dc2626;
}
.focus-time {
  font-weight: 600;
}
.focus-title {
  font-weight: 600;
}
.focus-sub {
  color: var(--es-muted);
  max-width: none;
  white-space: normal;
  word-break: break-word;
}
.focus-src {
  font-size: 10px;
  color: var(--es-muted);
  border: 1px solid var(--es-border);
  border-radius: 999px;
  padding: 0 5px;
}
.corr-body {
  display: flex;
  flex-direction: column;
}
.corr-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 10px;
  align-items: start;
}
.corr-grid > .card {
  margin-bottom: 0;
  min-width: 0;
}
.corr-col .card-head-row {
  margin-bottom: 7px;
}
.corr-files {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-bottom: 7px;
}
.corr-files .tag {
  max-width: 100%;
  overflow: visible;
  white-space: normal;
  word-break: break-all;
}
.corr-metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}
.corr-metric {
  border: 1px solid var(--es-border);
  border-radius: 8px;
  background: var(--es-sub);
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 1px;
  font-size: 11.5px;
  min-width: 0;
}
.corr-metric b {
  font-size: 14px;
  font-variant-numeric: tabular-nums;
}
.corr-subblock {
  margin-top: 9px;
  padding-top: 7px;
  border-top: 1px dashed var(--es-border);
}
.corr-subtitle {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 5px;
}
.corr-dir-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.corr-alert,
.corr-rcd-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  padding: 4px 0;
  line-height: 1.5;
}
.corr-rcd-group {
  flex-direction: column;
  align-items: flex-start;
  border-bottom: 1px dashed var(--es-border);
}
.corr-rcd-group:last-child {
  border-bottom: none;
}
.corr-rcd-group.lv-alarm .lv-dot {
  background: #f59e0b;
}
.corr-rcd-group.lv-error .lv-dot {
  background: #dc2626;
}
.corr-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 480px;
  overflow: auto;
  padding-right: 4px;
  overscroll-behavior: contain;
}
.corr-item {
  border: 1px solid var(--es-border);
  border-left: 3px solid transparent;
  border-radius: 7px;
  padding: 5px 7px;
  background: var(--es-sub);
  font-size: 12px;
}
.corr-item.lv-alarm {
  border-left-color: #f59e0b;
}
.corr-item.lv-error {
  border-left-color: #dc2626;
}
.corr-item.near {
  background: rgba(37, 99, 235, 0.1);
  border-color: rgba(37, 99, 235, 0.35);
}
.corr-item-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}
.corr-time {
  font-weight: 600;
}
.corr-item-text {
  margin-top: 2px;
  line-height: 1.45;
  word-break: break-word;
}
.corr-mini-chart {
  margin-top: 8px;
}
.rcd-open-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin: 4px 0;
}
.rcd-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 3px;
}
.rcd-picker {
  border-color: rgba(124, 58, 237, 0.4);
}
.picker-hint {
  margin-bottom: 7px;
  line-height: 1.5;
}
.picker-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.rcd-file-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.rcd-file-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  border: 1px solid var(--es-border);
  border-radius: 8px;
  padding: 6px 8px;
  background: var(--es-sub);
  font-size: 12px;
}
.rcd-file-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.rcd-file-name {
  font-weight: 600;
  word-break: break-all;
}
.rcd-file-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.detail-actions {
  margin-top: 6px;
}
.occ-loc {
  margin-left: 4px;
}
.stat-value.small-value {
  font-size: 15px;
}

@media (max-width: 900px) {
  .chart-grid {
    grid-template-columns: 1fr;
  }
  .chart-grid > .span-2 {
    grid-column: span 1;
  }
  .alarm-grid {
    grid-template-columns: 1fr;
  }
  .two-col {
    grid-template-columns: 1fr;
  }
  .event-rel,
  .event-pos {
    display: none;
  }
  .event-list {
    max-height: 520px;
  }
}
</style>