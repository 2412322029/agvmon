<template>
  <div :class="['agvctl-page', { 'agvctl-embedded': embedded, 'agvctl-connected': isConnected }]">
    <!-- 顶部说明 -->
    <n-card size="small" :bordered="false" class="head-card">
      <div class="head" :class="{ compact: embedded }">
        <div v-if="!embedded" class="head-text">
          <h2 class="title">AGV 控制</h2>
          <p class="desc">
            RoboLink 协议直连控制（新协议 TLS 9002 / 旧协议 9000+8060），默认账号读取
            <code>[agv_control]</code>，状态、心跳与指令应答实时反馈。
          </p>
        </div>
        <n-space align="center" size="small" :class="{ 'embedded-tags': embedded }">
          <n-tag :type="wsTagType" size="small" :bordered="false">{{ wsLabel }}</n-tag>
          <n-tag v-if="activeSession" :type="stateTagType" size="small" :bordered="false">
            {{ stateLabel }}
          </n-tag>
          <n-button size="small" :loading="loadingSessions" @click="loadSessions">刷新会话</n-button>
        </n-space>
      </div>
      <div class="safety-strip" :class="{ compact: embedded }" title="请确认急停触手可及，空载低速调试；松开/失焦/断网会自动停止运动">
        <span class="safety-mark">!</span>
        <span class="safety-text">
          安全提示：急停可达，空载低速调试；松开/失焦/断网自动停止运动。
        </span>
      </div>
    </n-card>

    <!-- 连接状态横幅（断开/重连/失败/心跳延迟/二次确认） -->
    <div
      v-if="stateBanner"
      :class="['state-strip', `state-strip-${stateBanner.type}`]"
      :title="`${stateBanner.title}${stateBanner.text ? ' · ' + stateBanner.text : ''}`"
    >
      <span class="strip-dot"></span>
      <span class="strip-title">{{ stateBanner.title }}</span>
      <span v-if="stateBanner.text" class="strip-text">{{ stateBanner.text }}</span>
      <span v-if="stateBanner.countdown !== ''" class="strip-countdown">{{ stateBanner.countdown }}</span>
      <n-button
        v-if="stateBanner.action"
        size="tiny"
        :type="stateBanner.type === 'error' ? 'warning' : 'primary'"
        :loading="reconnecting"
        class="strip-action"
        @click="reconnectActive"
      >
        {{ stateBanner.action }}
      </n-button>
    </div>

    <div class="layout" :class="{ 'layout-connected': isConnected }">
      <!-- 左栏：连接、会话、设备信息 -->
      <div class="col-left">
        <n-card size="small" title="连接小车" :bordered="false" :class="['conn-card', panelCardClass('conn')]">
          <template #header-extra>
            <div class="header-extra-row">
              <n-text depth="3" class="hint">输入 IP 直接连接</n-text>
              <button type="button" class="panel-toggle" @click="togglePanel('conn')">
                {{ collapsedPanels.conn ? '展开' : '收起' }}<span class="toggle-arrow">{{ collapsedPanels.conn ? '▾' : '▴' }}</span>
              </button>
            </div>
          </template>
          <n-form class="conn-form" label-placement="left" label-width="76" size="small" :show-feedback="false">
            <n-form-item v-if="vehicleOptions.length" label="选择小车">
              <n-select
                v-model:value="selectedVehicleKey"
                :options="vehicleOptions"
                placeholder="按车号选择（自动填入 IP 与连接名称）"
                @update:value="applyVehicleSelect"
              />
            </n-form-item>
            <n-form-item label="IP 地址">
              <n-input
                v-model:value="form.host"
                placeholder="例如 192.168.1.50"
                clearable
                @keyup.enter="connectNew"
              />
            </n-form-item>
            <n-form-item label="连接名称">
              <n-input v-model:value="form.name" placeholder="车号 / 名称（默认使用 IP）" clearable />
            </n-form-item>
            <n-form-item label="协议">
              <n-select v-model:value="form.protocol" :options="protocolOptions" />
            </n-form-item>
            <n-form-item label="自动重连">
              <div class="switch-row">
                <n-switch v-model:value="form.autoReconnect" size="small" />
                <n-text depth="3" class="hint">断线后指数退避自动重连</n-text>
              </div>
            </n-form-item>
            <n-form-item label="账号">
              <n-button text size="tiny" type="primary" @click="showAdvanced = !showAdvanced">
                {{ showAdvanced ? '收起自定义账号' : '使用配置文件默认账号（可展开自定义）' }}
              </n-button>
            </n-form-item>
            <template v-if="showAdvanced">
              <n-form-item label="用户名">
                <n-input
                  v-model:value="form.username"
                  :placeholder="`留空使用默认（${backendConfig?.default_username || 'admin'}）`"
                  clearable
                />
              </n-form-item>
              <n-form-item label="密码">
                <n-input
                  v-model:value="form.password"
                  type="password"
                  show-password-on="click"
                  placeholder="留空使用配置文件默认密码"
                  clearable
                />
              </n-form-item>
            </template>
          </n-form>

          <div class="conn-actions">
            <n-button
              type="primary"
              size="small"
              block
              :loading="creating"
              :disabled="probing"
              @click="connectNew"
            >
              连接小车
            </n-button>
            <n-button
              size="small"
              block
              :loading="probing"
              :disabled="creating"
              @click="probeHost"
            >
              只读探测
            </n-button>
          </div>

          <div v-if="probeResult" class="probe-result">
            <n-tag :type="probeResult.protocol === 'new' ? 'success' : 'info'" size="tiny" :bordered="false">
              {{ probeResult.protocol === 'new' ? '新协议 (TLS)' : '旧协议 (TCP)' }}
            </n-tag>
            <span class="probe-meta">
              版本 {{ probeResult.retVal }} · {{ probeResult.elapsed_ms }} ms · res2={{ probeResult.res2 }}
            </span>
          </div>

          <div v-if="history.length" class="history">
            <n-text depth="3" class="hint">最近连接：</n-text>
            <n-tag
              v-for="item in history"
              :key="item"
              size="small"
              :bordered="false"
              class="history-tag"
              @click="applyHistory(item)"
            >
              {{ item }}
            </n-tag>
          </div>

          <n-text v-if="backendConfig && !backendConfig.certs_ready" type="warning" class="certs-warn">
            未找到 TLS 客户端证书（{{ backendConfig.cert_dir }}），新协议将无法连接。
          </n-text>
        </n-card>

        <n-card size="small" :title="`会话（${sessions.length}）`" :bordered="false" :class="['sessions-card', panelCardClass('sessions')]">
          <template #header-extra>
            <button type="button" class="panel-toggle" @click="togglePanel('sessions')">
              {{ collapsedPanels.sessions ? '展开' : '收起' }}<span class="toggle-arrow">{{ collapsedPanels.sessions ? '▾' : '▴' }}</span>
            </button>
          </template>
          <n-empty v-if="!sessions.length" description="暂无会话" size="small" style="margin: 10px 0" />
          <div
            v-for="s in sessions"
            :key="s.id"
            :class="['session', s.id === activeId ? 'session-active' : '']"
            @click="selectSession(s.id)"
          >
            <div class="session-row">
              <n-tag :type="stateType(s.state)" size="tiny" :bordered="false">{{ stateLabelOf(s.state) }}</n-tag>
              <span class="session-name" :title="s.host">{{ s.name || s.host }}</span>
              <n-button text size="tiny" type="error" @click.stop="deleteSession(s)">删除</n-button>
            </div>
            <div class="session-meta">
              <span>{{ s.host }}</span>
              <span v-if="s.protocol">{{ s.protocol === 'new' ? '新协议' : '旧协议' }}</span>
              <span v-if="s.info?.robot_id">robot {{ s.info.robot_id }}</span>
              <span v-if="s.auto_reconnect" class="auto-on">自动重连</span>
            </div>
            <div class="session-actions" @click.stop>
              <n-button
                size="tiny"
                :disabled="s.state === 'connected' || s.state === 'connecting'"
                :loading="connectingId === s.id"
                @click="connectSession(s)"
              >
                连接
              </n-button>
              <n-button
                size="tiny"
                :disabled="s.state !== 'connected' && s.state !== 'connecting' && s.state !== 'reconnecting'"
                @click="disconnectSession(s)"
              >
                断开
              </n-button>
            </div>
          </div>
        </n-card>

        <n-card v-if="activeSession" size="small" title="小车信息" :bordered="false" :class="['info-card', panelCardClass('info')]">
          <template #header-extra>
            <button type="button" class="panel-toggle" @click="togglePanel('info')">
              {{ collapsedPanels.info ? '展开' : '收起' }}<span class="toggle-arrow">{{ collapsedPanels.info ? '▾' : '▴' }}</span>
            </button>
          </template>
          <div class="kv-grid">
            <div v-for="row in infoRows" :key="row[0]" class="kv-row">
              <span class="kv-key">{{ row[0] }}</span>
              <span class="kv-val" :title="String(row[1])">{{ row[1] }}</span>
            </div>
          </div>
        </n-card>
      </div>

      <!-- 右栏：控制 + 遥测 + 日志 -->
      <div class="col-right">
        <n-card size="small" :bordered="false" :class="['panel-card', 'control-card', panelCardClass('control')]">
          <template #header>
            <div class="panel-head">
              <span class="panel-name">{{ activeSession ? activeSession.name : '控制面板' }}</span>
              <span class="panel-meta">
                <template v-if="activeSession">
                  {{ activeSession.protocol_label || activeSession.phase }}
                  <template v-if="activeSession.connected_at"> · 连接于 {{ shortTime(activeSession.connected_at) }}</template>
                </template>
                <template v-else>请先在左侧连接小车</template>
              </span>
            </div>
          </template>
          <template #header-extra>
            <div class="header-extra-row">
              <n-space size="small" align="center">
                <n-tag
                  v-if="isConnected"
                  :type="stale ? 'warning' : 'success'"
                  size="small"
                  :bordered="false"
                >
                  心跳{{ heartbeatText }}
                </n-tag>
                <n-tag :type="motionActive ? 'success' : 'default'" size="small" :bordered="false">
                  {{ motionActive ? '运动中' : '静止' }}
                </n-tag>
              </n-space>
              <button type="button" class="panel-toggle" @click="togglePanel('control')">
                {{ collapsedPanels.control ? '展开' : '收起' }}<span class="toggle-arrow">{{ collapsedPanels.control ? '▾' : '▴' }}</span>
              </button>
            </div>
          </template>

          <div :class="['control-body', { 'control-disabled': !isConnected }]">
            <!-- 速度 -->
            <div class="speed-row">
              <span class="section-label">速度比例</span>
              <n-slider
                v-model:value="speedPercent"
                :min="10"
                :max="100"
                :step="5"
                :disabled="!isConnected"
                class="speed-slider"
              />
              <span class="speed-value">
                {{ speedPercent }}% · 平移 {{ linearSpeed }} mm/s · 旋转 {{ rotSpeed }}
              </span>
            </div>

            <!-- 急停 / 停止 -->
            <div class="stop-row">
              <n-popconfirm
                positive-text="确认急停"
                negative-text="取消"
                @positive-click="doEstop"
              >
                <template #trigger>
                  <n-button
                    type="error"
                    size="large"
                    class="estop-btn"
                    :disabled="!isConnected"
                    :loading="busy.estop"
                  >
                    急停
                  </n-button>
                </template>
                确认发送急停指令？
              </n-popconfirm>
              <n-button
                size="large"
                class="stop-btn"
                :disabled="!isConnected"
                :loading="busy.stop"
                @click="doStop"
              >
                停止
              </n-button>
              <span class="stop-hint">
                {{ activeSession?.protocol === 'old' ? '旧协议急停为运动停止帧' : '急停：PARAM_EMERGE_STOP (msgType 4)' }}
              </span>
            </div>

            <!-- 摇杆 + 旋转 -->
            <div class="drive-area drive-panel">
              <div class="joystick-wrap">
                <div
                  ref="joyBase"
                  :class="['joystick', { 'joy-active': joyActive, 'joy-disabled': !isConnected }]"
                  @pointerdown="onJoyDown"
                  @pointermove="onJoyMove"
                  @pointerup="onJoyUp"
                  @pointercancel="onJoyUp"
                  @lostpointercapture="onJoyUp"
                >
                  <div class="joy-ring"></div>
                  <div class="joy-cross-h"></div>
                  <div class="joy-cross-v"></div>
                  <div
                    class="joy-knob"
                    :style="{ transform: `translate(${joyPos.x}px, ${joyPos.y}px)` }"
                  ></div>
                  <span class="joy-label top">前进</span>
                  <span class="joy-label bottom">后退</span>
                  <span class="joy-label left">左移</span>
                  <span class="joy-label right">右移</span>
                </div>
                <div class="joy-hint">按住拖动控制平移，松开自动停止</div>
              </div>

              <div class="rotate-area">
                <span class="section-label">原地旋转</span>
                <div class="rotate-buttons">
                  <n-button
                    size="large"
                    class="rot-btn"
                    :disabled="!isConnected"
                    @pointerdown="onRotateDown(-1, $event)"
                    @pointerup="onRotateEnd"
                    @pointerleave="onRotateEnd"
                    @pointercancel="onRotateEnd"
                    @contextmenu.prevent
                  >
                    ⟲ 左转
                  </n-button>
                  <n-button
                    size="large"
                    class="rot-btn"
                    :disabled="!isConnected"
                    @pointerdown="onRotateDown(1, $event)"
                    @pointerup="onRotateEnd"
                    @pointerleave="onRotateEnd"
                    @pointercancel="onRotateEnd"
                    @contextmenu.prevent
                  >
                    右转 ⟳
                  </n-button>
                </div>
                <div class="joy-hint">按住旋转，松开停止</div>
              </div>
            </div>

            <n-divider style="margin: 10px 0" />

            <!-- 动作按钮 -->
            <div class="actions-area">
              <span class="section-label">动作控制</span>
              <div class="action-grid">
                <n-button
                  v-for="act in actionButtons"
                  :key="act.action"
                  size="small"
                  secondary
                  :type="act.type"
                  :disabled="!isConnected"
                  :loading="busy[act.action]"
                  @click="runAction(act.action)"
                >
                  {{ act.label }}
                </n-button>
              </div>
            </div>

            <!-- 最近指令反馈 -->
            <div v-if="lastCommand" :class="['last-cmd', lastCommand.ok === false ? 'last-cmd-fail' : lastCommand.ok ? 'last-cmd-ok' : '']">
              <span class="last-cmd-label">最近指令</span>
              <span class="last-cmd-main">{{ lastCommand.label }}</span>
              <n-tag
                size="tiny"
                :type="lastCommand.status === 'running' ? 'info' : lastCommand.ok ? 'success' : 'error'"
                :bordered="false"
              >
                {{ lastCommand.status === 'running' ? '执行中' : lastCommand.ok ? '成功' : '失败' }}
              </n-tag>
              <span class="last-cmd-detail" :title="lastCommand.detail">
                {{ lastCommand.detail || lastCommand.errinfo || '' }}
                <template v-if="lastCommand.code">（code={{ lastCommand.code }}）</template>
              </span>
              <span class="last-cmd-time">{{ shortTime(lastCommand.finished_at) }}</span>
            </div>
          </div>
        </n-card>

        <!-- 遥测数据 -->
        <n-card size="small" title="状态与遥测" :bordered="false" :class="['telemetry-card', panelCardClass('telemetry')]">
          <template #header-extra>
            <div class="header-extra-row">
              <n-text depth="3" class="hint">
                {{ activeSession ? `最近接收 ${activeSession.last_rx_age != null ? activeSession.last_rx_age.toFixed(1) + 's 前' : '—'}` : '未连接' }}
              </n-text>
              <button type="button" class="panel-toggle" @click="togglePanel('telemetry')">
                {{ collapsedPanels.telemetry ? '展开' : '收起' }}<span class="toggle-arrow">{{ collapsedPanels.telemetry ? '▾' : '▴' }}</span>
              </button>
            </div>
          </template>
          <n-empty v-if="!telemetryPanels.length" description="暂无设备数据" size="small" style="margin: 10px 0" />
          <div v-else class="telemetry-grid">
            <div v-for="panel in telemetryPanels" :key="panel.title" class="telemetry-panel">
              <div class="telemetry-title">{{ panel.title }}</div>
              <pre class="telemetry-json">{{ pretty(panel.data) }}</pre>
            </div>
          </div>
        </n-card>

        <!-- 高级调试（折叠并排在最后） -->
        <n-card size="small" title="高级调试" :bordered="false" :class="['advanced-card', panelCardClass('advanced')]">
          <template #header-extra>
            <div class="header-extra-row">
              <n-text depth="3" class="hint">已折叠 · 调试用</n-text>
              <button type="button" class="panel-toggle" @click="togglePanel('advanced')">
                {{ collapsedPanels.advanced ? '展开' : '收起' }}<span class="toggle-arrow">{{ collapsedPanels.advanced ? '▾' : '▴' }}</span>
              </button>
            </div>
          </template>
          <n-collapse :default-expanded-names="[]">
            <n-collapse-item title="能力指令（新协议 msgType 3）" name="cap">
              <n-form label-placement="left" label-width="72" size="small" :show-feedback="false">
                <n-form-item label="cmd_type">
                  <n-input v-model:value="capForm.cmd_type" placeholder="如 PARAM_EXECUTE_LIFT_UP" />
                </n-form-item>
                <n-form-item label="参数">
                  <n-input
                    v-model:value="capForm.paramsText"
                    type="textarea"
                    :rows="2"
                    placeholder="每行一个 key=value，如&#10;opt_type=1"
                  />
                </n-form-item>
                <n-form-item label="重复">
                  <n-space size="small" align="center">
                    <n-input-number v-model:value="capForm.repeat" :min="1" :max="100" size="small" style="width: 90px" />
                    <span class="hint">次，间隔</span>
                    <n-input-number v-model:value="capForm.interval" :min="0" :max="5" :step="0.05" :precision="2" size="small" style="width: 90px" />
                    <span class="hint">秒</span>
                  </n-space>
                </n-form-item>
              </n-form>
              <n-button
                size="small"
                type="primary"
                :disabled="!isConnected || activeSession?.protocol !== 'new'"
                :loading="busy.capability"
                @click="sendCapability"
              >
                发送能力指令
              </n-button>
              <span v-if="activeSession?.protocol === 'old'" class="hint inline">仅新协议可用</span>
            </n-collapse-item>

            <n-collapse-item title="执行器（旧协议 0x520..0x524）" name="act">
              <n-form label-placement="left" label-width="72" size="small" :show-feedback="false">
                <n-form-item label="执行器">
                  <n-select v-model:value="actForm.code" :options="actuatorOptions" size="small" />
                </n-form-item>
                <n-form-item label="value">
                  <n-input-number v-model:value="actForm.value" :min="0" :max="255" size="small" style="width: 110px" />
                </n-form-item>
                <n-form-item label="时长">
                  <n-space size="small" align="center">
                    <n-input-number
                      v-model:value="actForm.duration"
                      :min="0"
                      :max="10"
                      :step="0.1"
                      :precision="1"
                      :disabled="actForm.hold"
                      size="small"
                      style="width: 110px"
                    />
                    <span class="hint">秒（按住期间每 75ms 发送）</span>
                  </n-space>
                </n-form-item>
              </n-form>
              <n-space size="small">
                <n-button
                  size="small"
                  type="primary"
                  :disabled="!isConnected || activeSession?.protocol !== 'old'"
                  :loading="busy.actuator"
                  @click="sendActuatorClick"
                >
                  发送
                </n-button>
                <n-button
                  size="small"
                  :disabled="!isConnected || activeSession?.protocol !== 'old'"
                  @pointerdown.prevent="startActuatorHold"
                  @pointerup="stopActuatorHold"
                  @pointerleave="stopActuatorHold"
                  @pointercancel="stopActuatorHold"
                >
                  按住执行
                </n-button>
              </n-space>
              <span v-if="activeSession?.protocol === 'new'" class="hint inline">仅旧协议可用</span>
            </n-collapse-item>

            <n-collapse-item title="原始帧" name="raw">
              <n-form label-placement="left" label-width="72" size="small" :show-feedback="false">
                <n-form-item label="msgType">
                  <n-input-number v-model:value="rawForm.msg_type" :min="0" :show-button="false" size="small" style="width: 150px" />
                </n-form-item>
                <n-form-item v-if="activeSession?.protocol === 'new'" label="JSON">
                  <n-input v-model:value="rawForm.json" type="textarea" :rows="3" placeholder='{"robot_id":"1001","msg_param":[]}' />
                </n-form-item>
                <n-form-item v-else label="value">
                  <n-input-number v-model:value="rawForm.value" :min="0" :max="255" size="small" style="width: 110px" />
                </n-form-item>
              </n-form>
              <n-button
                size="small"
                :disabled="!isConnected"
                :loading="busy.raw"
                @click="sendRaw"
              >
                发送原始帧
              </n-button>
            </n-collapse-item>
          </n-collapse>
        </n-card>

        <!-- 日志 -->
        <n-card size="small" :title="`事件日志（${filteredLogs.length}）`" :bordered="false" :class="['log-card', panelCardClass('log')]">
          <template #header-extra>
            <div class="log-tools">
              <n-checkbox v-model:checked="showSys" size="small">系统消息</n-checkbox>
              <n-checkbox v-model:checked="autoScroll" size="small">自动滚动</n-checkbox>
              <n-button size="small" :disabled="!activeId" @click="clearLog">清空</n-button>
              <button type="button" class="panel-toggle log-toggle" @click="togglePanel('log')">
                {{ collapsedPanels.log ? '展开' : '收起' }}<span class="toggle-arrow">{{ collapsedPanels.log ? '▾' : '▴' }}</span>
              </button>
            </div>
          </template>
          <div ref="logBox" class="log-box">
            <n-empty v-if="!filteredLogs.length" description="暂无事件" size="small" style="margin-top: 40px" />
            <div
              v-for="entry in filteredLogs"
              :key="entry.seq"
              :class="['log-entry', `log-level-${entry.level || 'info'}`, `log-dir-${entry.direction}`]"
            >
              <span class="log-ts">{{ entry.ts }}</span>
              <span class="log-dir">{{ dirLabel(entry.direction) }}</span>
              <span class="log-label">{{ entry.label }}</span>
              <span class="log-text" :title="entry.text">{{ entry.text }}</span>
            </div>
          </div>
        </n-card>
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  NAlert,
  NButton,
  NCard,
  NCheckbox,
  NCollapse,
  NCollapseItem,
  NDivider,
  NEmpty,
  NForm,
  NFormItem,
  NInput,
  NInputNumber,
  NPopconfirm,
  NSelect,
  NSlider,
  NSpace,
  NSwitch,
  NTag,
  NText,
  useMessage,
} from 'naive-ui'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'

const message = useMessage()

const props = defineProps({
  embedded: { type: Boolean, default: false },
  initialHost: { type: String, default: '' },
  initialName: { type: String, default: '' },
  vehicles: { type: Array, default: () => [] },
  autoConnect: { type: Boolean, default: false },
})
const emit = defineEmits(['close'])

// ── 常量 ──
const HISTORY_KEY = 'agv-control:history'
const MAX_LOG_ENTRIES = 500

const protocolOptions = [
  { label: '自动探测（推荐）', value: 'auto' },
  { label: '新协议 TLS 9002', value: 'new' },
  { label: '旧协议 9000 + 8060', value: 'old' },
]

const actionButtons = [
  { action: 'lift_up', label: '举升上升', type: 'info' },
  { action: 'lift_down', label: '举升下降', type: 'info' },
  { action: 'pod_light_on', label: '上补光灯开', type: 'warning' },
  { action: 'pod_light_off', label: '上补光灯关', type: 'warning' },
  { action: 'ground_light_on', label: '下补光灯开', type: 'warning' },
  { action: 'ground_light_off', label: '下补光灯关', type: 'warning' },
  { action: 'charge_start', label: '开始充电', type: 'success' },
  { action: 'charge_stop', label: '停止充电', type: 'success' },
  { action: 'avd_on', label: '避障开', type: 'primary' },
  { action: 'avd_off', label: '避障关', type: 'primary' },
]

const actuatorOptions = [
  { label: '0x520 前后伸缩', value: 0x520 },
  { label: '0x521 左右伸缩', value: 0x521 },
  { label: '0x522 举升', value: 0x522 },
  { label: '0x523 侧移', value: 0x523 },
  { label: '0x524 旋转', value: 0x524 },
]

// ── 状态 ──
const backendConfig = ref(null)
const sessions = ref([])
const activeId = ref('')
const snapshot = ref(null)
const logs = ref([])
const probeResult = ref(null)
const loadingSessions = ref(false)
const creating = ref(false)
const probing = ref(false)
const connectingId = ref('')
const reconnecting = ref(false)
const showAdvanced = ref(false)
const speedPercent = ref(30)
const showSys = ref(true)
const autoScroll = ref(true)
const lastCommand = ref(null)
const nowTick = ref(Date.now())
const mobilePanels = ref(false)
let mobileMedia = null
const collapsedPanels = reactive({
  conn: false,
  sessions: true,
  info: true,
  control: true,
  telemetry: true,
  log: true,
  advanced: true,
})

function panelCardClass(key) {
  return mobilePanels.value && collapsedPanels[key] ? 'panel-collapsed' : ''
}

function togglePanel(key) {
  collapsedPanels[key] = !collapsedPanels[key]
}

function applyMobilePanelDefaults(connected) {
  collapsedPanels.conn = connected
  collapsedPanels.control = !connected
}

function onMobileMediaChange(e) {
  mobilePanels.value = e.matches
  if (e.matches) applyMobilePanelDefaults(isConnected.value)
}

const form = reactive({
  host: '',
  name: '',
  protocol: 'auto',
  autoReconnect: true,
  username: '',
  password: '',
})
const selectedVehicleKey = ref('')
const history = ref(loadHistory())

const vehicleOptions = computed(() => {
  const seen = new Set()
  const out = []
  for (const robot of props.vehicles || []) {
    const id = String(robot?.id ?? robot?.RobotId ?? '').trim()
    const ip = String(robot?.ip || '').trim()
    if (!id || seen.has(id)) continue
    seen.add(id)
    const status = robot?.display_status || robot?.status || (robot?.online === 0 || robot?.online === '0' ? '离线' : '')
    out.push({
      label: `${id}${ip ? ' · ' + ip : ' · 无 IP'}${status ? ' · ' + status : ''}`,
      value: id,
      disabled: !ip,
    })
  }
  return out
})

const capForm = reactive({
  cmd_type: 'PARAM_EXECUTE_LIFT_UP',
  paramsText: 'opt_type=1',
  repeat: 1,
  interval: 0.1,
})
const actForm = reactive({
  code: 0x522,
  value: 1,
  duration: 0.5,
  hold: false,
})
const rawForm = reactive({
  msg_type: 3,
  json: '{"robot_id":"","msg_param":[]}',
  value: 0,
})

const busy = reactive({})

// 本地按住/摇杆状态
const joyBase = ref(null)
const joyActive = ref(false)
const joyPos = reactive({ x: 0, y: 0 })
const joyVec = reactive({ x: 0, y: 0 })
let joyPointerId = null
let joySendTimer = null
let joyMoving = false
let lastJoySend = 0

let holdTimer = null
let holdMode = ''
let holdPayload = null
let holdSending = false

let actuatorHoldTimer = null
let actuatorHoldSending = false

const logBox = ref(null)

// WebSocket / 轮询
const wsState = ref('closed') // closed | connecting | open | gone
const wsAttempts = ref(0)
let ws = null
let wsTimer = null
let stopWs = false
let pollTimer = null
const alertedCommandIds = new Map()

// 每秒刷新倒计时/心跳时间显示
let uiTimer = null

// ── 计算属性 ──
const activeSession = computed(() => snapshot.value)
const isConnected = computed(
  () => snapshot.value?.state === 'connected' && wsState.value !== 'occupied'
)
const stale = computed(() => !!snapshot.value?.stale)
const motion = computed(() => snapshot.value?.motion || null)
const motionActive = computed(() => !!motion.value?.active)
const linearSpeed = computed(() => {
  const maxLinear = Number(snapshot.value?.info?.max_speed) || Number(snapshot.value?.limits?.max_linear) || 1000
  return Math.max(1, Math.round((maxLinear * speedPercent.value) / 100))
})
const rotSpeed = computed(() => {
  const maxRot = Number(snapshot.value?.limits?.max_rot) || 200
  return Math.max(1, Math.round((maxRot * speedPercent.value) / 100))
})

const stateLabel = computed(() => stateLabelOf(snapshot.value?.state))
const stateTagType = computed(() => stateType(snapshot.value?.state))

const wsLabel = computed(() => {
  if (!activeId.value) return '未选择会话'
  return {
    open: '实时通道已连接',
    connecting: '实时通道连接中',
    closed: '实时通道断开（轮询中）',
    gone: '会话不存在',
    occupied: '会话被其他客户端占用',
  }[wsState.value]
})
const wsTagType = computed(
  () =>
    ({ open: 'success', connecting: 'info', closed: 'warning', gone: 'error', occupied: 'error' })[
      wsState.value
    ] || 'default',
)

const heartbeatText = computed(() => {
  const s = snapshot.value
  if (!s || s.state !== 'connected') return '未连接'
  const age = s.last_rx_age
  if (age == null) return '等待数据'
  if (s.stale) return `延迟 ${Number(age).toFixed(1)}s`
  return `正常 ${Number(age).toFixed(1)}s`
})

const stateBanner = computed(() => {
  if (wsState.value === 'occupied') {
    return {
      type: 'error',
      title: '会话被其他客户端占用',
      text: '同一会话同时只允许一个客户端控制，请关闭另一端后重试',
      countdown: '',
      action: '重试接入',
    }
  }
  const s = snapshot.value
  if (!s) return null
  const age = s.last_rx_age
  if (s.state === 'connecting') {
    return {
      type: 'info',
      title: '正在连接小车',
      text: `${s.phase || '连接中'}${s.note ? ' · ' + s.note : ''}`,
      countdown: '',
      action: '',
    }
  }
  if (s.state === 'reconnecting') {
    const retryIn = s.next_retry_in
    const cd = retryIn != null ? `${Math.max(0, Math.ceil(retryIn))} 秒后重试` : ''
    const limit = s.reconnect_max_attempts ? `/${s.reconnect_max_attempts}` : ''
    return {
      type: 'warning',
      title: `连接已断开，正在自动重连（第 ${s.reconnect_attempt}${limit} 次）`,
      text: s.last_error || s.note || '等待重连',
      countdown: cd,
      action: '立即重试',
    }
  }
  if (s.state === 'error') {
    const exhausted = s.reconnect_max_attempts && (s.note || '').includes('自动重连')
    return {
      type: 'error',
      title: exhausted ? '自动重连已停止' : '连接失败',
      text: s.last_error || s.note || '请检查 IP、网络、账号与证书配置',
      countdown: '',
      action: '重试连接',
    }
  }
  if (s.state === 'disconnected' && s.note && s.note !== '已主动断开连接') {
    return {
      type: 'warning',
      title: '连接已断开',
      text: [s.last_error, s.note].filter(Boolean).join(' · '),
      countdown: '',
      action: '重新连接',
    }
  }
  if (s.state === 'connected') {
    const tel = s.telemetry || {}
    if (String(tel.secondary_confirm) === '0' && tel.secondary_confirm_at) {
      const remain = Math.max(0, 30 - Math.floor((nowTick.value - tel.secondary_confirm_at * 1000) / 1000))
      return {
        type: 'warning',
        title: '设备请求二次确认',
        text: remain > 0 ? '请在倒计时内确认，否则设备可能退出控制' : '二次确认已超时',
        countdown: `${remain}s`,
        action: '',
      }
    }
    if (String(tel.secondary_confirm) === '2') {
      return {
        type: 'error',
        title: '设备要求退出控制',
        text: '设备下发 secondary_confirm=2，控制连接将断开',
        countdown: '',
        action: '',
      }
    }
    if (s.stale) {
      return {
        type: 'warning',
        title: '链路可能不畅',
        text: `已 ${age != null ? Number(age).toFixed(1) : '?'}s 未收到设备数据（超过 ${
          s.stale_limit || '阈值'
        }s 将判定断线并重连）`,
        countdown: '',
        action: '',
      }
    }
  }
  return null
})

const infoRows = computed(() => {
  const s = snapshot.value
  if (!s) return []
  const rows = []
  rows.push(['主机', s.host])
  rows.push(['协议', s.protocol_label || '未协商'])
  rows.push(['状态', `${stateLabelOf(s.state)}${s.phase ? ' · ' + s.phase : ''}`])
  rows.push(['登录用户', s.username || '默认'])
  if (s.info?.local_ip) rows.push(['本机 IP', s.info.local_ip])
  if (s.info?.usr_id != null) rows.push(['usrId', s.info.usr_id])
  if (s.info?.robot_id) rows.push(['robot_id', s.info.robot_id])
  if (s.info?.agv_type) rows.push(['agv_type', s.info.agv_type])
  if (s.info?.car_type != null) rows.push(['carType', s.info.car_type])
  if (s.info?.max_speed) rows.push(['最大速度', `${s.info.max_speed} mm/s`])
  if (s.connected_at) rows.push(['连接时间', s.connected_at])
  if (s.last_rx_at) rows.push(['最近接收', `${s.last_rx_at}${s.last_rx_age != null ? `（${Number(s.last_rx_age).toFixed(1)}s 前）` : ''}`])
  if (s.stats) {
    rows.push(['收发统计', `TX ${s.stats.tx_count} 帧 / RX ${s.stats.rx_count} 帧`])
    rows.push(['指令统计', `发 ${s.stats.commands_sent} · 成功 ${s.stats.commands_ok} · 失败 ${s.stats.commands_fail}`])
    if (s.stats.reconnects) rows.push(['重连次数', s.stats.reconnects])
  }
  if (s.last_error) rows.push(['最近错误', s.last_error])
  return rows
})

const telemetryPanels = computed(() => {
  const s = snapshot.value
  const tel = s?.telemetry
  if (!tel) return []
  const panels = []
  if (s.protocol === 'new') {
    if (tel.capability) panels.push({ title: '能力模板 (msgType 2)', data: tel.capability })
    if (tel.status) panels.push({ title: '状态 (msgType 7)', data: tel.status })
    if (tel.last_heartbeat) panels.push({ title: '心跳 (msgType 1)', data: tel.last_heartbeat })
    if (tel.car_info) panels.push({ title: '小车信息 (65552)', data: tel.car_info })
  } else {
    if (tel.vehicle) panels.push({ title: '车辆类型', data: tel.vehicle })
    if (tel.heartbeat) panels.push({ title: '实时心跳', data: tel.heartbeat })
    if (tel.actuator) panels.push({ title: '执行器信息', data: tel.actuator })
    if (tel.version) panels.push({ title: '版本信息', data: tel.version })
    if (tel.config) panels.push({ title: '配置信息', data: tel.config })
    if (tel.maintain) panels.push({ title: '维护信息', data: tel.maintain })
    if (tel.detail) panels.push({ title: '设备详情', data: tel.detail })
  }
  return panels
})

const filteredLogs = computed(() => (showSys.value ? logs.value : logs.value.filter((e) => e.direction !== 'sys')))

// ── 工具函数 ──
function stateLabelOf(state) {
  return (
    {
      idle: '未连接',
      connecting: '连接中',
      connected: '已连接',
      reconnecting: '重连中',
      disconnected: '已断开',
      error: '错误',
      closed: '已关闭',
    }[state] || state || '未连接'
  )
}

function stateType(state) {
  return (
    {
      connected: 'success',
      connecting: 'info',
      reconnecting: 'warning',
      disconnected: 'default',
      idle: 'default',
      error: 'error',
      closed: 'default',
    }[state] || 'default'
  )
}

function dirLabel(direction) {
  return { tx: '发送 →', rx: '接收 ←', sys: '系统', cmd: '指令' }[direction] || direction
}

function shortTime(value) {
  if (!value) return ''
  let d
  if (typeof value === 'number') d = new Date(value * 1000)
  else d = new Date(String(value).replace(' ', 'T'))
  if (Number.isNaN(d.getTime())) return String(value).slice(-8)
  const pad = (n) => String(n).padStart(2, '0')
  const now = new Date()
  const sameDay = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()
  const hms = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
  return sameDay ? hms : `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hms}`
}

function pretty(data) {
  try {
    return JSON.stringify(data, null, 2)
  } catch {
    return String(data)
  }
}

function loadHistory() {
  try {
    const raw = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]')
    return Array.isArray(raw) ? raw.slice(0, 8) : []
  } catch {
    return []
  }
}

function pushHistory(host) {
  history.value = [host, ...history.value.filter((h) => h !== host)].slice(0, 8)
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(history.value))
  } catch {
    /* ignore */
  }
}

function applyHistory(host) {
  form.host = host
}

async function api(path, options = {}) {
  const resp = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  let body = null
  try {
    body = await resp.json()
  } catch {
    body = null
  }
  if (!resp.ok) {
    throw new Error(body?.detail || body?.error || `请求失败（HTTP ${resp.status}）`)
  }
  return body
}

// ── 快照合并 ──
function applySnapshot(data) {
  if (!data) return
  snapshot.value = data
  if (data.last_command && !lastCommand.value) lastCommand.value = data.last_command
}

function patchSnapshot(patch) {
  if (!snapshot.value) return
  snapshot.value = { ...snapshot.value, ...patch }
}

function mergeSession(snap) {
  if (!snap?.id) return
  const idx = sessions.value.findIndex((s) => s.id === snap.id)
  if (idx === -1) sessions.value.unshift(snap)
  else sessions.value[idx] = { ...sessions.value[idx], ...snap }
}

// ── 加载配置 / 会话 ──
function applyVehicleSelect(id) {
  const robot = (props.vehicles || []).find(
    (r) => String(r?.id ?? r?.RobotId ?? '').trim() === String(id)
  )
  if (!robot) return
  const ip = String(robot.ip || '').trim()
  if (!ip) {
    message.warning(`小车 ${id} 暂无 IP 地址，请手动填写`)
    return
  }
  form.host = ip
  form.name = String(robot.id ?? robot.RobotId ?? id).trim()
}

function initInitialForm() {
  form.host = String(props.initialHost || '').trim()
  form.name = String(props.initialName || '').trim()
  const vehicles = props.vehicles || []
  if (form.host) {
    const matched = vehicles.find(
      (r) =>
        String(r?.ip || '').trim() === form.host ||
        (form.name && String(r?.id ?? r?.RobotId ?? '').trim() === form.name)
    )
    if (matched) selectedVehicleKey.value = String(matched.id ?? matched.RobotId ?? '').trim()
    return
  }
  if (!vehicles.length) return
  // 从首页侧边栏打开弹窗且未指定车辆时：默认选一台有 IP 的在线车，填入 IP + 车号名称
  const withIp = vehicles.filter((r) => String(r?.ip || '').trim())
  const preferred =
    withIp.find((r) => r?.online !== 0 && r?.online !== '0' && r?.online !== false) || withIp[0]
  if (preferred) {
    selectedVehicleKey.value = String(preferred.id ?? preferred.RobotId ?? '').trim()
    applyVehicleSelect(selectedVehicleKey.value)
  }
}

async function loadConfig() {
  try {
    const data = await api('/api/agv-control/config')
    backendConfig.value = data.config
    if (data.config) {
      if (!form.protocol || form.protocol === 'auto') form.protocol = data.config.protocol || 'auto'
      form.autoReconnect = data.config.auto_reconnect_default !== false
    }
  } catch {
    /* 配置接口失败时使用页面默认值 */
  }
}

async function loadSessions() {
  loadingSessions.value = true
  try {
    const data = await api('/api/agv-control/sessions')
    sessions.value = data.sessions || []
    if (activeId.value && !sessions.value.some((s) => s.id === activeId.value)) {
      activeId.value = ''
      snapshot.value = null
      logs.value = []
      closeWs()
    }
    if (!activeId.value && sessions.value.length) {
      let target = null
      if (props.embedded) {
        const wantedHost = (props.initialHost || '').trim()
        const wantedName = (props.initialName || '').trim()
        if (wantedHost) {
          target =
            sessions.value.find(
              (s) => s.host === wantedHost && (s.name || s.host) === (wantedName || wantedHost)
            ) || sessions.value.find((s) => s.host === wantedHost)
        }
      } else {
        target = sessions.value[0]
      }
      if (target) await selectSession(target.id)
    }
  } catch (err) {
    message.error(err.message)
  } finally {
    loadingSessions.value = false
  }
}

async function probeHost() {
  const host = (form.host || '').trim()
  if (!host) return message.warning('请填写小车 IP 地址')
  probing.value = true
  probeResult.value = null
  try {
    const data = await api('/api/agv-control/probe', {
      method: 'POST',
      body: JSON.stringify({ host }),
    })
    probeResult.value = data.probe
    message.success(
      `探测成功：${data.probe.protocol === 'new' ? '新协议（TLS）' : '旧协议（TCP）'}，版本 ${data.probe.retVal}`
    )
  } catch (err) {
    message.error(err.message)
  } finally {
    probing.value = false
  }
}

async function connectNew() {
  const host = (form.host || '').trim()
  if (!host) return message.warning('请填写小车 IP 地址')
  if (/\s/.test(host)) return message.warning('IP 地址不能包含空格')
  const wantedName = (form.name || '').trim()
  const existing = sessions.value.find(
    (s) => s.host === host && (s.name || s.host) === (wantedName || host)
  )
  if (existing) {
    pushHistory(host)
    activeId.value = existing.id
    if (existing.state === 'connected') {
      applySnapshot(existing)
      openWs()
      message.info(`已切换到现有会话：${existing.name || existing.host}`)
      return
    }
    creating.value = true
    try {
      await connectSession(existing)
    } finally {
      creating.value = false
    }
    return
  }
  creating.value = true
  stopLocalHold()
  try {
    const data = await api('/api/agv-control/sessions', {
      method: 'POST',
      body: JSON.stringify({
        host,
        name: wantedName || null,
        username: form.username || null,
        password: form.password || null,
        protocol: form.protocol,
        auto_reconnect: form.autoReconnect,
        connect: true,
      }),
    })
    pushHistory(host)
    const snap = data.session
    mergeSession(snap)
    activeId.value = snap.id
    applySnapshot(snap)
    logs.value = data.log || []
    lastCommand.value = snap.last_command || null
    scrollLogBottom()
    openWs()
    if (data.success) message.success(`已连接 ${host}（${snap.protocol_label}）`)
    else message.error(data.error || '连接失败，正在查看状态')
  } catch (err) {
    message.error(err.message)
  } finally {
    creating.value = false
  }
}

async function connectSession(s) {
  stopLocalHold()
  connectingId.value = s.id
  try {
    const data = await api(`/api/agv-control/sessions/${s.id}/connect`, { method: 'POST' })
    mergeSession(data.session)
    if (s.id === activeId.value) {
      applySnapshot(data.session)
      openWs()
    }
    if (data.success) message.success(`已连接 ${s.host}`)
    else message.error(data.error || '连接失败')
  } catch (err) {
    message.error(err.message)
  } finally {
    connectingId.value = ''
  }
}

async function disconnectSession(s) {
  if (s.id === activeId.value) stopLocalHold()
  try {
    const data = await api(`/api/agv-control/sessions/${s.id}/disconnect`, { method: 'POST' })
    mergeSession(data.session)
    if (s.id === activeId.value) applySnapshot(data.session)
    message.info('已断开连接')
  } catch (err) {
    message.error(err.message)
  }
}

async function deleteSession(s) {
  if (s.id === activeId.value) {
    stopLocalHold()
    closeWs()
  }
  try {
    await api(`/api/agv-control/sessions/${s.id}`, { method: 'DELETE' })
    message.success('会话已删除')
    if (s.id === activeId.value) {
      activeId.value = ''
      snapshot.value = null
      logs.value = []
      lastCommand.value = null
    }
    await loadSessions()
  } catch (err) {
    message.error(err.message)
  }
}

async function selectSession(id) {
  if (activeId.value === id && snapshot.value) return
  stopLocalHold()
  activeId.value = id
  snapshot.value = null
  logs.value = []
  lastCommand.value = null
  openWs()
  try {
    const data = await api(`/api/agv-control/sessions/${id}`)
    applySnapshot(data.session)
    const logData = await api(`/api/agv-control/sessions/${id}/log?after_seq=0&limit=300`)
    if (activeId.value === id) {
      logs.value = logData.log || []
      scrollLogBottom()
    }
  } catch (err) {
    message.error(err.message)
  }
}

async function reconnectActive() {
  if (!activeId.value) return
  const s = sessions.value.find((x) => x.id === activeId.value)
  if (s) {
    await connectSession(s)
  }
}

// ── WebSocket 实时通道 ──
function openWs() {
  closeWs()
  const id = activeId.value
  if (!id) return
  stopWs = false
  wsState.value = 'connecting'
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  ws = new WebSocket(`${proto}://${location.host}/ws/agv-control/${id}`)
  ws.onopen = () => {
    wsAttempts.value = 0
    wsState.value = 'open'
    stopPolling()
  }
  ws.onmessage = (event) => {
    let msg
    try {
      msg = JSON.parse(event.data)
    } catch {
      return
    }
    handleWsMessage(msg, id)
  }
  ws.onclose = (event) => {
    ws = null
    if (stopWs) return
    if (event.code === 4404) {
      wsState.value = 'gone'
      message.error('该会话已不存在，请刷新列表')
      return
    }
    if (event.code === 4409) {
      wsState.value = 'occupied'
      stopPolling()
      notifyError('该会话已被其他客户端连接，无法同时控制')
      return
    }
    wsState.value = 'closed'
    startPolling()
    const delay = Math.min(12000, 1000 * 2 ** wsAttempts.value)
    wsAttempts.value += 1
    wsTimer = setTimeout(() => {
      if (!stopWs && activeId.value === id) openWs()
    }, delay)
  }
  ws.onerror = () => {
    /* onclose 处理重连 */
  }
}

function closeWs() {
  if (wsTimer) {
    clearTimeout(wsTimer)
    wsTimer = null
  }
  stopPolling()
  if (ws) {
    const socket = ws
    ws = null
    socket.onopen = socket.onmessage = socket.onerror = socket.onclose = null
    try {
      socket.close()
    } catch {
      /* ignore */
    }
  }
}

function startPolling() {
  stopPolling()
  const id = activeId.value
  if (!id) return
  pollTimer = setInterval(async () => {
    if (activeId.value !== id || wsState.value === 'open') return
    try {
      const data = await api(`/api/agv-control/sessions/${id}`)
      if (activeId.value === id) applySnapshot(data.session)
      const lastSeq = logs.value.length ? logs.value[logs.value.length - 1].seq : 0
      const logData = await api(`/api/agv-control/sessions/${id}/log?after_seq=${lastSeq}&limit=200`)
      if (activeId.value === id && logData.log?.length) {
        logs.value.push(...logData.log)
        trimLogs()
        scrollLogBottom()
      }
    } catch {
      /* 轮询失败等下一次 */
    }
  }, 2000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function handleWsMessage(msg, id) {
  if (activeId.value !== id) return
  switch (msg.type) {
    case 'snapshot':
      applySnapshot(msg.data)
      mergeSession(msg.data)
      logs.value = msg.log || []
      scrollLogBottom()
      break
    case 'state':
      applySnapshot(msg.data)
      mergeSession(msg.data)
      break
    case 'log':
      logs.value.push(msg.entry)
      trimLogs()
      scrollLogBottom()
      break
    case 'telemetry':
      if (snapshot.value) {
        snapshot.value = { ...snapshot.value, telemetry: msg.data }
      }
      break
    case 'command': {
      const cmd = msg.command
      if (!cmd) break
      lastCommand.value = cmd
      notifyCommand(cmd)
      break
    }
    case 'motion': {
      const wasActive = !!snapshot.value?.motion?.active
      const m = msg.motion || null
      if (snapshot.value) {
        snapshot.value = { ...snapshot.value, motion: m }
      }
      if (wasActive && !m?.active) {
        // 后端自动停止（租约到期/设备拒绝/断开）时同步释放前端按住状态
        cancelLocalHold()
        if (msg.reason && /到期|拒绝|断开|失败/.test(msg.reason)) {
          message.warning(msg.reason)
        }
      }
      break
    }
    case 'actuator_hold':
      if (snapshot.value) {
        snapshot.value = { ...snapshot.value, actuator_hold: msg.hold || null }
      }
      if (msg.active === false && msg.reason && /到期|失败|断开/.test(msg.reason)) {
        message.warning(msg.reason)
      }
      break
    case 'tick': {
      const d = msg.data || {}
      if (!snapshot.value) break
      const patch = {}
      for (const key of ['last_rx_age', 'last_rx_at', 'stale', 'stale_limit', 'next_retry_in', 'reconnect_attempt', 'reconnect_max_attempts', 'stats']) {
        if (key in d) patch[key] = d[key]
      }
      if ('motion' in d && !joyActive.value && !holdTimer) patch.motion = d.motion
      if ('actuator_hold' in d && !actForm.hold) patch.actuator_hold = d.actuator_hold
      snapshot.value = { ...snapshot.value, ...patch }
      break
    }
    case 'alert':
      notifyAlert(msg.level, msg.message)
      break
    case 'error':
      notifyError(msg.message)
      break
    case 'cleared':
      logs.value = []
      break
    case 'heartbeat':
    case 'pong':
      break
    default:
      break
  }
}

function trimLogs() {
  if (logs.value.length > MAX_LOG_ENTRIES) logs.value.splice(0, logs.value.length - MAX_LOG_ENTRIES)
}

function scrollLogBottom() {
  if (!autoScroll.value) return
  nextTick(() => {
    const el = logBox.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

let lastErrorToast = 0
function notifyError(text) {
  const now = Date.now()
  if (now - lastErrorToast < 1500) return
  lastErrorToast = now
  message.error(text)
}

function notifyAlert(level, text) {
  if (!text) return
  if (level === 'success') message.success(text)
  else if (level === 'error') message.error(text)
  else if (level === 'warning') message.warning(text)
  else message.info(text)
}

function notifyCommand(cmd) {
  if (!cmd || cmd.status === 'running' || cmd.status === 'sent') return
  if (alertedCommandIds.has(cmd.id)) return
  alertedCommandIds.set(cmd.id, Date.now())
  if (alertedCommandIds.size > 100) {
    const first = alertedCommandIds.keys().next().value
    alertedCommandIds.delete(first)
  }
  const text = `${cmd.label || '指令'}：${cmd.detail || (cmd.ok ? '成功' : '失败')}`
  if (cmd.ok) message.success(text)
  else message.error(text)
}

// ── 指令调用 ──
function commandResult(data) {
  const cmd = data?.command
  if (cmd) {
    lastCommand.value = cmd
    notifyCommand(cmd)
  }
  if (data?.session) {
    applySnapshot(data.session)
    mergeSession(data.session)
  }
  return data
}

async function runAction(action) {
  if (!activeId.value || !isConnected.value) return message.warning('请先连接小车')
  busy[action] = true
  try {
    const data = await api(`/api/agv-control/sessions/${activeId.value}/action`, {
      method: 'POST',
      body: JSON.stringify({ action }),
    })
    commandResult(data)
  } catch (err) {
    message.error(err.message)
  } finally {
    busy[action] = false
  }
}

async function doStop() {
  if (!activeId.value || !isConnected.value) return
  stopLocalHold()
  busy.stop = true
  try {
    const data = await api(`/api/agv-control/sessions/${activeId.value}/stop`, { method: 'POST' })
    commandResult(data)
  } catch (err) {
    message.error(err.message)
  } finally {
    busy.stop = false
  }
}

async function doEstop() {
  if (!activeId.value || !isConnected.value) return
  stopLocalHold()
  busy.estop = true
  try {
    const data = await api(`/api/agv-control/sessions/${activeId.value}/estop`, { method: 'POST' })
    commandResult(data)
  } catch (err) {
    message.error(err.message)
  } finally {
    busy.estop = false
  }
}

// ── 运动：摇杆 / 旋转（按住 + 租约续发）──
function wsSend(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    try {
      ws.send(JSON.stringify(obj))
      return true
    } catch {
      return false
    }
  }
  return false
}

function sendMove(payload, { silent = false } = {}) {
  const body = { lease_ms: 900, ...payload }
  if (wsSend({ type: 'move', ...body })) return Promise.resolve()
  if (!activeId.value) return Promise.resolve()
  return api(`/api/agv-control/sessions/${activeId.value}/move`, {
    method: 'POST',
    body: JSON.stringify(body),
  }).catch((err) => {
    if (!silent) message.error(err.message)
    stopLocalHold()
  })
}

function sendRelease() {
  if (wsSend({ type: 'release_motion' })) {
    // 本地状态由后端 motion 事件回传
    return
  }
  if (!activeId.value) return
  api(`/api/agv-control/sessions/${activeId.value}/release`, { method: 'POST' }).catch(() => {})
}

function calcJoyVec(clientX, clientY) {
  const el = joyBase.value
  if (!el) return { x: 0, y: 0, f: 0, l: 0 }
  const rect = el.getBoundingClientRect()
  const cx = rect.left + rect.width / 2
  const cy = rect.top + rect.height / 2
  const maxR = Math.max(20, rect.width / 2 - 22)
  let dx = (clientX - cx) / maxR
  let dy = (clientY - cy) / maxR
  const mag = Math.hypot(dx, dy)
  if (mag > 1) {
    dx /= mag
    dy /= mag
  }
  // 死区
  const dead = 0.14
  if (mag < dead) return { x: dx, y: dy, f: 0, l: 0, mag }
  const scale = Math.min(1, (mag - dead) / (1 - dead) || 0)
  const nx = dx / mag
  const ny = dy / mag
  return { x: dx, y: dy, f: -ny * scale, l: -nx * scale, mag }
}

function onJoyDown(e) {
  if (!isConnected.value) return
  if (e.pointerType === 'mouse' && e.button !== 0) return
  if (motion.value?.active && motion.value?.rot) {
    // 先释放旋转，再开始平移
    stopHold()
  }
  joyActive.value = true
  joyPointerId = e.pointerId
  try {
    joyBase.value?.setPointerCapture?.(e.pointerId)
  } catch {
    /* ignore */
  }
  updateJoy(e.clientX, e.clientY, true)
  if (joySendTimer) clearInterval(joySendTimer)
  joySendTimer = setInterval(() => {
    if (joyActive.value) sendJoyNow(true)
  }, 200)
}

function onJoyMove(e) {
  if (!joyActive.value || e.pointerId !== joyPointerId) return
  updateJoy(e.clientX, e.clientY, false)
}

function updateJoy(clientX, clientY, force) {
  const v = calcJoyVec(clientX, clientY)
  const el = joyBase.value
  const rect = el?.getBoundingClientRect()
  const maxR = rect ? Math.max(20, rect.width / 2 - 22) : 60
  joyPos.x = v.x * maxR
  joyPos.y = v.y * maxR
  joyVec.x = v.f
  joyVec.y = v.l
  const now = Date.now()
  if (force || now - lastJoySend >= 120) {
    sendJoyNow(false)
  }
}

function sendJoyNow(silent) {
  if (!joyActive.value) return
  const f = joyVec.x
  const l = joyVec.y
  const mag = Math.hypot(f, l)
  if (mag < 0.02) {
    if (joyMoving) {
      joyMoving = false
      sendRelease()
    }
    return
  }
  joyMoving = true
  lastJoySend = Date.now()
  sendMove(
    {
      vx: Math.round(f * linearSpeed.value),
      vy: Math.round(l * linearSpeed.value),
      rot: 0,
    },
    { silent }
  )
}

function onJoyUp(e) {
  if (!joyActive.value) return
  if (e && joyPointerId != null && e.pointerId !== joyPointerId && e.type !== 'lostpointercapture') return
  joyActive.value = false
  joyPointerId = null
  joyPos.x = 0
  joyPos.y = 0
  joyVec.x = 0
  joyVec.y = 0
  if (joySendTimer) {
    clearInterval(joySendTimer)
    joySendTimer = null
  }
  if (joyMoving) {
    joyMoving = false
    sendRelease()
  }
}

function startRotate(dir) {
  if (!isConnected.value) return
  clearPendingRotate()
  if (motion.value?.active && !motion.value?.rot) {
    // 平移中先停止平移
    stopLocalHold()
  }
  const rot = dir * rotSpeed.value
  holdMode = 'rotate'
  holdPayload = { vx: 0, vy: 0, rot }
  if (holdTimer) clearInterval(holdTimer)
  sendMove(holdPayload, { silent: false })
  holdTimer = setInterval(() => {
    if (holdPayload) sendMove(holdPayload, { silent: true })
  }, 200)
}

let rotatePendingTimer = null
let rotatePendingDir = 0

function clearPendingRotate() {
  if (rotatePendingTimer) {
    clearTimeout(rotatePendingTimer)
    rotatePendingTimer = null
  }
  rotatePendingDir = 0
}

function onRotateDown(dir, e) {
  if (!isConnected.value) return
  if (e.pointerType === 'mouse') {
    if (e.button !== 0) return
    clearPendingRotate()
    startRotate(dir)
    return
  }
  // 触摸时稍作延迟：若手指开始滑动页面会触发 pointercancel，避免误触发旋转
  clearPendingRotate()
  rotatePendingDir = dir
  rotatePendingTimer = setTimeout(() => {
    const d = rotatePendingDir
    rotatePendingTimer = null
    rotatePendingDir = 0
    if (d) startRotate(d)
  }, 150)
}

function onRotateEnd() {
  clearPendingRotate()
  stopHold()
}

function stopHold() {
  if (holdMode !== 'rotate') return
  const wasHolding = !!holdPayload
  holdMode = ''
  holdPayload = null
  if (holdTimer) {
    clearInterval(holdTimer)
    holdTimer = null
  }
  if (wasHolding) sendRelease()
}

/** 清理本地所有按住状态（不发送 release，用于后端已停止/断开时的同步） */
function cancelLocalHold() {
  clearPendingRotate()
  joyActive.value = false
  joyPointerId = null
  joyPos.x = 0
  joyPos.y = 0
  joyVec.x = 0
  joyVec.y = 0
  joyMoving = false
  if (joySendTimer) {
    clearInterval(joySendTimer)
    joySendTimer = null
  }
  holdMode = ''
  holdPayload = null
  if (holdTimer) {
    clearInterval(holdTimer)
    holdTimer = null
  }
  stopActuatorHold(true)
}

/** 主动停止并发送 release */
function stopLocalHold() {
  const hadJoy = joyMoving
  const hadRotate = holdMode === 'rotate' && holdPayload
  cancelLocalHold()
  if (hadJoy || hadRotate) sendRelease()
}

// ── 执行器按住（旧协议）──
function startActuatorHold() {
  if (!isConnected.value || activeSession.value?.protocol !== 'old') return
  actForm.hold = true
  const payload = { type: 'actuator', code: actForm.code, value: actForm.value, lease_ms: 900 }
  wsSend(payload)
  if (actuatorHoldTimer) clearInterval(actuatorHoldTimer)
  actuatorHoldTimer = setInterval(() => {
    if (!actForm.hold) return
    if (!wsSend(payload)) {
      // WS 断开时退化为 REST 租约续发
      if (!actuatorHoldSending && activeId.value) {
        actuatorHoldSending = true
        api(`/api/agv-control/sessions/${activeId.value}/actuator`, {
          method: 'POST',
          body: JSON.stringify({ code: actForm.code, value: actForm.value, lease_ms: 900 }),
        })
          .catch(() => {})
          .finally(() => {
            actuatorHoldSending = false
          })
      }
    }
  }, 200)
}

function stopActuatorHold(silent = false) {
  if (!actForm.hold && !actuatorHoldTimer) return
  actForm.hold = false
  if (actuatorHoldTimer) {
    clearInterval(actuatorHoldTimer)
    actuatorHoldTimer = null
  }
  if (silent) return
  if (!wsSend({ type: 'release_actuator' }) && activeId.value) {
    api(`/api/agv-control/sessions/${activeId.value}/release-actuator`, { method: 'POST' }).catch(() => {})
  }
}

// ── 高级指令 ──
async function sendCapability() {
  if (!activeId.value || !isConnected.value) return
  const cmdType = (capForm.cmd_type || '').trim()
  if (!cmdType) return message.warning('请填写 cmd_type')
  const params = {}
  for (const line of (capForm.paramsText || '').split(/\r?\n/)) {
    const t = line.trim()
    if (!t) continue
    const i = t.indexOf('=')
    if (i <= 0) return message.warning(`参数格式应为 key=value：${t}`)
    params[t.slice(0, i).trim()] = t.slice(i + 1).trim()
  }
  busy.capability = true
  try {
    const data = await api(`/api/agv-control/sessions/${activeId.value}/capability`, {
      method: 'POST',
      body: JSON.stringify({
        cmd_type: cmdType,
        params,
        repeat: Number(capForm.repeat) || 1,
        interval: Number(capForm.interval) || 0,
      }),
    })
    commandResult(data)
  } catch (err) {
    message.error(err.message)
  } finally {
    busy.capability = false
  }
}

async function sendActuatorClick() {
  if (!activeId.value || !isConnected.value) return
  busy.actuator = true
  try {
    const data = await api(`/api/agv-control/sessions/${activeId.value}/actuator`, {
      method: 'POST',
      body: JSON.stringify({
        code: Number(actForm.code),
        value: Number(actForm.value),
        duration: Number(actForm.duration) || 0,
      }),
    })
    commandResult(data)
  } catch (err) {
    message.error(err.message)
  } finally {
    busy.actuator = false
  }
}

async function sendRaw() {
  if (!activeId.value || !isConnected.value) return
  if (activeSession.value?.protocol === 'new') {
    const text = (rawForm.json || '').trim()
    try {
      JSON.parse(text)
    } catch {
      return message.warning('JSON 格式不正确')
    }
  }
  busy.raw = true
  try {
    const data = await api(`/api/agv-control/sessions/${activeId.value}/raw`, {
      method: 'POST',
      body: JSON.stringify({
        msg_type: Number(rawForm.msg_type),
        json: rawForm.json || '{}',
        value: Number(rawForm.value) || 0,
      }),
    })
    commandResult(data)
  } catch (err) {
    message.error(err.message)
  } finally {
    busy.raw = false
  }
}

async function clearLog() {
  if (!activeId.value) return
  try {
    await api(`/api/agv-control/sessions/${activeId.value}/log`, { method: 'DELETE' })
    logs.value = []
  } catch (err) {
    message.error(err.message)
  }
}

// ── 页面生命周期/失焦保护 ──
function onVisibilityChange() {
  if (document.hidden) stopLocalHold()
}

function onWindowBlur() {
  stopLocalHold()
}

function onBeforeUnload() {
  stopLocalHold()
}

function scrollEmbeddedTop() {
  const root = document.querySelector('.agvctl-embedded')
  if (!root) return
  const modal = root.closest('.n-modal-body-wrapper')
  const scroller = modal?.querySelector('.n-scrollbar-container') || root.closest('.n-card__content')
  if (scroller) scroller.scrollTop = 0
}

onMounted(async () => {
  initInitialForm()
  mobileMedia = window.matchMedia('(max-width: 768px)')
  mobilePanels.value = mobileMedia.matches
  if (mobilePanels.value) applyMobilePanelDefaults(isConnected.value)
  mobileMedia.addEventListener?.('change', onMobileMediaChange)
  if (props.embedded) {
    nextTick(scrollEmbeddedTop)
  }
  await loadConfig()
  await loadSessions()
  uiTimer = setInterval(() => {
    nowTick.value = Date.now()
  }, 500)
  document.addEventListener('visibilitychange', onVisibilityChange)
  window.addEventListener('blur', onWindowBlur)
  window.addEventListener('beforeunload', onBeforeUnload)
  if (props.autoConnect && form.host) {
    setTimeout(() => {
      if (props.autoConnect && form.host && !creating.value) connectNew()
    }, 120)
  }
})

onUnmounted(() => {
  if (props.embedded && activeId.value && wsState.value !== 'occupied') {
    const id = activeId.value
    fetch(`/api/agv-control/sessions/${id}/disconnect`, { method: 'POST', keepalive: true }).catch(() => {})
  }
  stopWs = true
  closeWs()
  stopLocalHold()
  if (mobileMedia) {
    mobileMedia.removeEventListener?.('change', onMobileMediaChange)
    mobileMedia = null
  }
  if (uiTimer) {
    clearInterval(uiTimer)
    uiTimer = null
  }
  document.removeEventListener('visibilitychange', onVisibilityChange)
  window.removeEventListener('blur', onWindowBlur)
  window.removeEventListener('beforeunload', onBeforeUnload)
})

// 连接断开时清理按住状态；弹窗连接成功后布局会把控制区置顶，滚动回到顶部
watch(isConnected, (val, old) => {
  if (!val) cancelLocalHold()
  if (mobilePanels.value) applyMobilePanelDefaults(val)
  if (val && !old) {
    nextTick(() => {
      if (!props.embedded) return
      scrollEmbeddedTop()
    })
  }
})
</script>

<style scoped>
.agvctl-page {
  padding: 8px 4px 24px;
  --agv-accent: #18a058;
  --agv-blue: #2080f0;
}

.head-card {
  margin-bottom: 12px;
  border-radius: 14px;
  border: 1px solid rgba(128, 128, 128, 0.16);
  background: linear-gradient(135deg, rgba(24, 160, 88, 0.09), rgba(32, 128, 240, 0.05) 55%, transparent);
  box-shadow: 0 2px 12px rgba(15, 23, 42, 0.04);
}

.head-card :deep(.n-card__content) {
  padding: 12px 14px;
}

.head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.title {
  position: relative;
  margin: 0 0 4px;
  padding-left: 12px;
  font-size: 20px;
  font-weight: 700;
  letter-spacing: 0.2px;
}

.title::before {
  content: '';
  position: absolute;
  left: 0;
  top: 4px;
  bottom: 4px;
  width: 4px;
  border-radius: 2px;
  background: linear-gradient(180deg, var(--agv-accent), var(--agv-blue));
}

.desc {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.6;
  opacity: 0.7;
}

.desc code {
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(128, 128, 128, 0.16);
  font-size: 12px;
}

.safety-strip {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
  padding: 3px 8px;
  border-radius: 6px;
  background: rgba(240, 160, 32, 0.1);
  color: #a86400;
  font-size: 11.5px;
  line-height: 1.4;
  min-height: 22px;
}

.safety-mark {
  flex: 0 0 auto;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #f0a020;
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  line-height: 14px;
  text-align: center;
}

.safety-text {
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

[data-theme='dark'] .safety-strip {
  background: rgba(240, 160, 32, 0.16);
  color: #f0b357;
}

.state-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 34px;
  padding: 0 10px;
  margin-bottom: 8px;
  border-radius: 8px;
  border: 1px solid transparent;
  font-size: 12px;
  line-height: 1;
  overflow: hidden;
}

.state-strip-info {
  background: rgba(32, 128, 240, 0.1);
  border-color: rgba(32, 128, 240, 0.25);
  color: #1b6fd6;
}

.state-strip-warning {
  background: rgba(240, 160, 32, 0.12);
  border-color: rgba(240, 160, 32, 0.3);
  color: #b26a00;
}

.state-strip-error {
  background: rgba(208, 48, 80, 0.1);
  border-color: rgba(208, 48, 80, 0.28);
  color: #c22b4a;
}

.state-strip-success {
  background: rgba(24, 160, 88, 0.1);
  border-color: rgba(24, 160, 88, 0.25);
  color: #12834a;
}

[data-theme='dark'] .state-strip-info {
  color: #6fb1ff;
}

[data-theme='dark'] .state-strip-warning {
  color: #f0b357;
}

[data-theme='dark'] .state-strip-error {
  color: #ff8095;
}

[data-theme='dark'] .state-strip-success {
  color: #5fd694;
}

.strip-dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
}

.strip-title {
  flex: 0 1 auto;
  max-width: 55%;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.strip-text {
  flex: 1 1 auto;
  min-width: 0;
  opacity: 0.86;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.strip-countdown {
  flex: 0 0 auto;
  min-width: 76px;
  text-align: right;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.strip-action {
  flex: 0 0 auto;
}

.layout {
  display: grid;
  grid-template-columns: minmax(280px, 340px) minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}

.col-left,
.col-right {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.col-left :deep(.n-card),
.col-right :deep(.n-card) {
  border-radius: 14px;
  border: 1px solid rgba(128, 128, 128, 0.14);
  box-shadow: 0 2px 10px rgba(15, 23, 42, 0.035);
}

.col-left :deep(.n-card-header__main),
.col-right :deep(.n-card-header__main) {
  font-size: 14px;
  font-weight: 650;
}

.control-card :deep(.n-card__content) {
  padding-top: 10px;
}

.telemetry-card {
  order: 2;
}

.log-card {
  order: 3;
}

.advanced-card {
  order: 4;
  opacity: 0.96;
}

.advanced-card :deep(.n-card__content) {
  padding-top: 6px;
}

.conn-form :deep(.n-form-item) {
  margin-bottom: 8px;
}

.conn-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-top: 4px;
}

.switch-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.hint {
  font-size: 11.5px;
  line-height: 1.4;
}

.hint.inline {
  margin-left: 8px;
}

.probe-result {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 10px;
  padding: 6px 8px;
  border-radius: 8px;
  background: rgba(24, 160, 88, 0.08);
}

.probe-meta {
  font-size: 11.5px;
  opacity: 0.75;
}

.history {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.history-tag {
  cursor: pointer;
}

.certs-warn {
  display: block;
  margin-top: 10px;
  font-size: 11.5px;
}

.session {
  padding: 9px 10px;
  border-radius: 10px;
  border: 1px solid rgba(128, 128, 128, 0.16);
  background: rgba(128, 128, 128, 0.03);
  margin-bottom: 8px;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease, box-shadow 0.15s ease;
}

.session:last-child {
  margin-bottom: 0;
}

.session:hover {
  border-color: rgba(24, 160, 88, 0.45);
}

.session-active {
  border-color: rgba(24, 160, 88, 0.55);
  background: linear-gradient(90deg, rgba(24, 160, 88, 0.1), rgba(24, 160, 88, 0.03));
  box-shadow: inset 3px 0 0 rgba(24, 160, 88, 0.85);
}

.session-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.session-name {
  flex: 1;
  min-width: 0;
  font-weight: 600;
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.session-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
  font-size: 11.5px;
  opacity: 0.68;
}

.auto-on {
  color: #18a058;
  opacity: 1;
}

.session-actions {
  display: flex;
  gap: 6px;
  margin-top: 6px;
}

.kv-grid {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.kv-row {
  display: flex;
  gap: 8px;
  font-size: 12px;
  line-height: 1.5;
}

.kv-key {
  flex: 0 0 68px;
  opacity: 0.6;
}

.kv-val {
  flex: 1;
  min-width: 0;
  word-break: break-all;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.panel-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.panel-name {
  font-size: 16px;
  font-weight: 700;
  letter-spacing: 0.1px;
}

.panel-meta {
  font-size: 11.5px;
  opacity: 0.65;
}

.control-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.control-disabled .drive-area,
.control-disabled .actions-area,
.control-disabled .speed-row {
  opacity: 0.72;
}

.section-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 700;
  opacity: 0.86;
  white-space: nowrap;
  letter-spacing: 0.3px;
}

.section-label::before {
  content: '';
  width: 3px;
  height: 11px;
  border-radius: 2px;
  background: linear-gradient(180deg, var(--agv-accent), var(--agv-blue));
  opacity: 0.85;
}

.speed-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border-radius: 10px;
  background: rgba(128, 128, 128, 0.07);
  border: 1px solid rgba(128, 128, 128, 0.1);
}

.speed-slider {
  flex: 1;
  min-width: 120px;
}

.speed-value {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  opacity: 0.78;
  white-space: nowrap;
}

.stop-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.estop-btn {
  min-width: 96px;
  font-weight: 700;
  letter-spacing: 2px;
  background: linear-gradient(180deg, #ef5350, #d03050) !important;
  border: none !important;
  color: #fff !important;
  box-shadow: 0 4px 12px rgba(208, 48, 80, 0.28);
}

.estop-btn:hover:not(:disabled) {
  filter: brightness(1.04);
}

.stop-btn {
  min-width: 80px;
  font-weight: 600;
}

.stop-hint {
  font-size: 11.5px;
  opacity: 0.58;
}

.drive-area {
  display: flex;
  gap: 18px;
  align-items: center;
  flex-wrap: wrap;
}

.drive-panel {
  padding: 12px;
  border-radius: 12px;
  background: rgba(128, 128, 128, 0.055);
  border: 1px solid rgba(128, 128, 128, 0.11);
}

.joystick-wrap {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}

.joystick {
  position: relative;
  width: 190px;
  height: 190px;
  border-radius: 50%;
  border: 1px solid rgba(128, 128, 128, 0.28);
  background: radial-gradient(circle at 50% 50%, rgba(24, 160, 88, 0.08), rgba(128, 128, 128, 0.06) 70%);
  touch-action: none;
  user-select: none;
  cursor: grab;
}

.joystick.joy-active {
  cursor: grabbing;
  border-color: rgba(24, 160, 88, 0.7);
  box-shadow: 0 0 0 3px rgba(24, 160, 88, 0.12);
}

.joystick.joy-disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.joy-ring {
  position: absolute;
  inset: 26px;
  border-radius: 50%;
  border: 1px dashed rgba(128, 128, 128, 0.35);
  pointer-events: none;
}

.joy-cross-h,
.joy-cross-v {
  position: absolute;
  background: rgba(128, 128, 128, 0.18);
  pointer-events: none;
}

.joy-cross-h {
  left: 18px;
  right: 18px;
  top: 50%;
  height: 1px;
}

.joy-cross-v {
  top: 18px;
  bottom: 18px;
  left: 50%;
  width: 1px;
}

.joy-knob {
  position: absolute;
  left: 50%;
  top: 50%;
  width: 58px;
  height: 58px;
  margin-left: -29px;
  margin-top: -29px;
  border-radius: 50%;
  background: radial-gradient(circle at 35% 30%, #6fe0a3, #18a058 60%, #0f7a41);
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.25), inset 0 2px 4px rgba(255, 255, 255, 0.35);
  transition: transform 0.06s linear;
  pointer-events: none;
}

.joy-active .joy-knob {
  transition: none;
}

.joy-label {
  position: absolute;
  font-size: 11px;
  opacity: 0.55;
  pointer-events: none;
  letter-spacing: 1px;
}

.joy-label.top {
  top: 6px;
  left: 50%;
  transform: translateX(-50%);
}

.joy-label.bottom {
  bottom: 6px;
  left: 50%;
  transform: translateX(-50%);
}

.joy-label.left {
  left: 8px;
  top: 50%;
  transform: translateY(-50%);
  writing-mode: vertical-rl;
}

.joy-label.right {
  right: 8px;
  top: 50%;
  transform: translateY(-50%);
  writing-mode: vertical-rl;
}

.joy-hint {
  font-size: 11px;
  opacity: 0.58;
  text-align: center;
}

.rotate-area {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}

.rotate-buttons {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.rot-btn {
  min-width: 112px;
  touch-action: pan-y;
  user-select: none;
}

.actions-area {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.action-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(104px, 1fr));
  gap: 8px;
}

.last-cmd {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 7px 10px;
  border-radius: 8px;
  border-left: 3px solid rgba(128, 128, 128, 0.3);
  background: rgba(128, 128, 128, 0.08);
  font-size: 12px;
}

.last-cmd-ok {
  border-left-color: #18a058;
  background: rgba(24, 160, 88, 0.09);
}

.last-cmd-fail {
  border-left-color: #d03050;
  background: rgba(208, 48, 80, 0.09);
}

.last-cmd-label {
  opacity: 0.6;
}

.last-cmd-main {
  font-weight: 600;
}

.last-cmd-detail {
  flex: 1;
  min-width: 120px;
  opacity: 0.78;
  word-break: break-all;
}

.last-cmd-time {
  opacity: 0.55;
  font-variant-numeric: tabular-nums;
}

.telemetry-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px;
}

.telemetry-panel {
  border: 1px solid rgba(128, 128, 128, 0.16);
  border-radius: 10px;
  overflow: hidden;
  background: rgba(128, 128, 128, 0.03);
}

.telemetry-title {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 9px;
  font-size: 11.5px;
  font-weight: 650;
  background: rgba(128, 128, 128, 0.09);
}

.telemetry-title::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--agv-accent);
  opacity: 0.8;
}

.telemetry-json {
  margin: 0;
  padding: 8px;
  max-height: 180px;
  overflow: auto;
  font-size: 11.5px;
  line-height: 1.5;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  white-space: pre-wrap;
  word-break: break-all;
  opacity: 0.86;
}

.log-tools {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.log-box {
  height: 260px;
  overflow-y: auto;
  overflow-x: auto;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid rgba(128, 128, 128, 0.13);
  background: rgba(15, 23, 42, 0.035);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
  line-height: 1.65;
  scrollbar-width: thin;
  scrollbar-color: rgba(128, 128, 128, 0.45) transparent;
}

.log-box::-webkit-scrollbar {
  width: 6px;
}

.log-box::-webkit-scrollbar-track {
  background: transparent;
}

.log-box::-webkit-scrollbar-thumb {
  border-radius: 3px;
  background: rgba(128, 128, 128, 0.45);
}

.log-box::-webkit-scrollbar-thumb:hover {
  background: rgba(128, 128, 128, 0.65);
}

.panel-toggle {
  display: none;
}

.header-extra-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

[data-theme='dark'] .log-box {
  background: rgba(0, 0, 0, 0.22);
}

.log-entry {
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding: 2px 0;
  width: max-content;
  min-width: 100%;
  overflow: visible;
}

.log-ts {
  flex: 0 0 auto;
  opacity: 0.5;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.log-dir {
  flex: 0 0 42px;
  opacity: 0.65;
  font-size: 11px;
  white-space: nowrap;
}

.log-label {
  flex: 0 0 auto;
  min-width: 0;
  max-width: none;
  font-weight: 600;
  white-space: nowrap;
  overflow: visible;
  text-overflow: clip;
}

.log-text {
  flex: 0 0 auto;
  min-width: 0;
  opacity: 0.86;
  white-space: nowrap;
  overflow: visible;
  text-overflow: clip;
}

.log-dir-tx .log-label {
  color: #2080f0;
}

.log-dir-rx .log-label {
  color: #18a058;
}

.log-dir-cmd .log-label {
  color: #f0a020;
}

.log-level-success .log-label {
  color: #18a058;
}

.log-level-warn .log-label {
  color: #f0a020;
}

.log-level-error .log-label,
.log-level-error .log-text {
  color: #d03050;
}

[data-theme='dark'] .joy-knob {
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.55), inset 0 2px 4px rgba(255, 255, 255, 0.25);
}

/* ── 弹窗嵌入式布局 ── */
.agvctl-page.agvctl-embedded {
  padding: 0;
}

.head.compact {
  align-items: center;
  flex-wrap: nowrap;
  gap: 8px;
}

.head.compact .embedded-tags {
  width: 100%;
  justify-content: flex-start;
  flex-wrap: wrap;
}

.safety-strip.compact {
  margin-top: 4px;
  padding: 2px 6px;
  min-height: 18px;
  font-size: 11px;
}

/* 已连接时控制区置顶仅在移动端单列布局生效，桌面端保持左配置/右控制 */

@media (max-width: 992px) {
  .layout {
    grid-template-columns: 1fr;
  }

  .joystick {
    width: 168px;
    height: 168px;
  }

  .drive-area {
    justify-content: center;
  }

  .rotate-buttons {
    flex-direction: row;
  }

  .estop-btn {
    min-width: 110px;
  }
}

@media (max-width: 768px) {
  .agvctl-page {
    padding: 0 0 12px;
  }

  .head-card {
    margin-bottom: 8px;
    border-radius: 12px;
  }

  .head-card :deep(.n-card__content) {
    padding: 10px;
  }

  .head.compact .embedded-tags {
    width: 100%;
  }

  .title {
    padding-left: 10px;
    font-size: 18px;
  }

  .title::before {
    top: 2px;
    bottom: 2px;
  }

  .desc {
    font-size: 12px;
    line-height: 1.5;
  }

  .section-label {
    font-size: 11.5px;
  }

  .safety-strip {
    margin-top: 4px;
    padding: 2px 6px;
    min-height: 18px;
    font-size: 11px;
  }

  .state-strip {
    height: 32px;
    margin-bottom: 6px;
    padding: 0 8px;
    gap: 6px;
    font-size: 11.5px;
  }

  .strip-title {
    max-width: 50%;
  }

  .strip-countdown {
    min-width: 64px;
  }

  .layout {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }

  /* 移动端卡片直接参与排序：按使用频率排列，连接后控制面板置顶 */
  .col-left,
  .col-right {
    display: contents;
  }

  .conn-card {
    order: 1;
  }

  .control-card {
    order: 2;
  }

  .log-card {
    order: 3;
  }

  .telemetry-card {
    order: 4;
  }

  .sessions-card {
    order: 5;
  }

  .info-card {
    order: 6;
  }

  .advanced-card {
    order: 7;
  }

  .layout-connected .control-card {
    order: 1;
  }

  .layout-connected .log-card {
    order: 2;
  }

  .layout-connected .telemetry-card {
    order: 3;
  }

  .layout-connected .conn-card {
    order: 4;
  }

  .col-left :deep(.n-card),
  .col-right :deep(.n-card) {
    border-radius: 10px;
  }

  .col-left :deep(.n-card__content),
  .col-right :deep(.n-card__content) {
    padding: 10px;
  }

  .col-left :deep(.n-card-header),
  .col-right :deep(.n-card-header) {
    padding: 8px 10px;
  }

  .panel-card :deep(.n-card__header) {
    padding-bottom: 4px;
  }

  .panel-meta {
    font-size: 11px;
  }

  .control-body {
    gap: 8px;
  }

  .drive-panel {
    padding: 8px;
  }

  .speed-row {
    padding: 6px 8px;
    gap: 6px;
  }

  .speed-value {
    flex-basis: 100%;
    font-size: 11.5px;
  }

  .speed-slider {
    min-width: 0;
  }

  .stop-row {
    gap: 8px;
  }

  .estop-btn {
    flex: 1 1 0;
    min-width: 0;
    min-height: 48px;
    font-size: 16px;
  }

  .stop-btn {
    flex: 1 1 0;
    min-width: 0;
    min-height: 48px;
    font-size: 15px;
  }

  .stop-hint {
    flex-basis: 100%;
    font-size: 10.5px;
  }

  .drive-area {
    gap: 12px;
    justify-content: space-between;
    flex-wrap: nowrap;
    align-items: center;
    padding: 4px 0;
  }

  .joystick-wrap {
    flex: 0 0 auto;
  }

  .joystick {
    width: 158px;
    height: 158px;
  }

  .joy-knob {
    width: 52px;
    height: 52px;
    margin-left: -26px;
    margin-top: -26px;
  }

  .joy-ring {
    inset: 22px;
  }

  .joy-label {
    font-size: 10px;
  }

  .joy-hint {
    font-size: 10.5px;
    max-width: 160px;
  }

  .rotate-area {
    flex: 1 1 0;
    min-width: 0;
    gap: 6px;
  }

  .rotate-buttons {
    flex-direction: column;
    width: 100%;
    gap: 8px;
  }

  .rot-btn {
    width: 100%;
    min-width: 0;
    min-height: 48px;
    font-size: 15px;
  }

  .action-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px;
  }

  .action-grid :deep(.n-button) {
    min-height: 42px;
    height: auto;
    padding: 6px 8px;
    font-size: 13px;
    font-weight: 600;
  }

  .last-cmd {
    padding: 6px 8px;
    font-size: 11.5px;
    gap: 6px;
  }

  .last-cmd-detail {
    flex-basis: 100%;
    min-width: 0;
  }

  .telemetry-grid {
    grid-template-columns: 1fr;
    gap: 8px;
  }

  .telemetry-json {
    max-height: none;
    overflow: visible;
    font-size: 11px;
  }

  .log-box {
    height: 200px;
    max-height: 42vh;
    overflow-y: auto;
    overflow-x: auto;
    overscroll-behavior: contain;
    -webkit-overflow-scrolling: touch;
    font-size: 11px;
  }

  .panel-toggle {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    flex: 0 0 auto;
    min-height: 30px;
    padding: 2px 9px;
    border-radius: 999px;
    border: 1px solid rgba(128, 128, 128, 0.22);
    background: rgba(128, 128, 128, 0.06);
    color: inherit;
    font-size: 11px;
    line-height: 1;
    cursor: pointer;
    -webkit-tap-highlight-color: transparent;
  }

  .panel-toggle:active {
    background: rgba(128, 128, 128, 0.16);
  }

  .log-tools .panel-toggle {
    margin-left: auto;
  }

  .toggle-arrow {
    font-size: 10px;
    opacity: 0.7;
  }

  .header-extra-row .hint {
    display: none;
  }

  .panel-collapsed :deep(.n-card__content) {
    display: none;
  }

  .panel-collapsed :deep(.n-card-header) {
    border-bottom: none;
  }

  .log-card :deep(.n-card-header) {
    flex-wrap: wrap;
    row-gap: 4px;
  }

  .log-card :deep(.n-card-header__main) {
    flex: 1 1 100%;
    white-space: nowrap;
  }

  .log-card :deep(.n-card-header__extra) {
    flex: 1 1 100%;
    width: 100%;
    margin-left: 0;
  }

  .log-dir {
    flex-basis: 34px;
  }

  .log-label {
    max-width: none;
  }

  .log-tools {
    width: 100%;
    justify-content: flex-start;
    gap: 6px;
    flex-wrap: nowrap;
  }

  /* 弹窗内移动端：连接表单折叠式紧凑显示 */
  .agvctl-embedded .safety-strip.compact {
    display: none;
  }

  .agvctl-embedded .conn-form :deep(.n-form-item) {
    margin-bottom: 6px;
  }

  .agvctl-embedded .conn-actions {
    grid-template-columns: 1fr;
  }
}
</style>