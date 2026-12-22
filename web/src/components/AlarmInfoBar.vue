<script setup>
/**
 * 告警信息条（对应 MonitorClient 地图下方告警信息条）
 *
 * 显示当前地图告警来源/载具/主副类型与参数、总数徽标、新告警/当前选中切换、
 * Show Alarm Center 入口与发布流量。
 */
import { NButton, NTag, NText } from 'naive-ui'
import { computed, ref } from 'vue'
import {
  alarmMatchesMap,
  alarmSourceText,
  alarmText,
  filterAlarmsByTip,
  formatBadgeCount,
  isSeriousAlarm,
} from '@/composables/alarms.js'

const props = defineProps({
  alarms: { type: Array, default: () => [] },
  mapCode: { type: String, default: '' },
  selectedAlarm: { type: Object, default: null },
  throughput: { type: [Number, String], default: null },
  alarmTip: { type: Number, default: 1 },
})

const emit = defineEmits(['open-center', 'select'])

const showMode = ref('new') // new | selected

const mapAlarms = computed(() => {
  const list = filterAlarmsByTip(props.alarms || [], props.alarmTip)
  return list
    .filter((item) => alarmMatchesMap(item, props.mapCode))
    .sort((a, b) => Number(b.start_ts || b.reach_time || 0) - Number(a.start_ts || a.reach_time || 0))
})

const badgeCount = computed(() => mapAlarms.value.length)

const currentAlarm = computed(() => {
  if (showMode.value === 'selected') return props.selectedAlarm || null
  return mapAlarms.value[0] || null
})

const currentText = computed(() => {
  const alarm = currentAlarm.value
  if (!alarm) {
    return showMode.value === 'selected' && !props.selectedAlarm
      ? '当前选中：未选择告警'
      : '当前地图无告警'
  }
  const parts = [`来源 ${alarmSourceText(alarm)}`]
  if (alarm.carrier_id) parts.push(`载具 ${alarm.carrier_id}`)
  parts.push(alarmText(alarm))
  return parts.join(' · ')
})

const hasSerious = computed(() => mapAlarms.value.some((item) => isSeriousAlarm(item)))

function onAlarmClick() {
  if (currentAlarm.value) emit('select', currentAlarm.value)
}

function setMode(mode) {
  showMode.value = mode
}
</script>

<template>
  <div class="alarm-bar" :class="{ 'has-alarm': badgeCount > 0, serious: hasSerious }">
    <div class="alarm-bar-main">
      <span class="alarm-indicator" :class="{ active: badgeCount > 0, serious: hasSerious }" />
      <button
        type="button"
        class="alarm-text-btn"
        :title="currentText"
        @click="onAlarmClick"
      >
        {{ currentText }}
      </button>
      <NTag
        size="small"
        round
        :bordered="false"
        :type="badgeCount > 0 ? 'error' : 'default'"
        class="alarm-badge"
      >
        {{ formatBadgeCount(badgeCount) }}
      </NTag>
    </div>
    <div class="alarm-bar-actions">
      <div class="mode-switch" role="group" aria-label="告警信息条模式">
        <button
          type="button"
          class="mode-btn"
          :class="{ active: showMode === 'new' }"
          @click="setMode('new')"
        >
          新告警
        </button>
        <button
          type="button"
          class="mode-btn"
          :class="{ active: showMode === 'selected' }"
          @click="setMode('selected')"
        >
          当前选中
        </button>
      </div>
      <NText v-if="throughput !== null && throughput !== undefined" depth="3" class="throughput">
        发布流量 {{ throughput }}
      </NText>
      <NButton size="tiny" type="error" secondary @click="emit('open-center')">
        告警中心
      </NButton>
    </div>
  </div>
</template>

<style scoped>
.alarm-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 6px 10px;
  border: 1px solid rgba(125, 125, 125, 0.28);
  border-radius: 8px;
  background: rgba(125, 125, 125, 0.06);
  font-size: 12px;
  min-height: 34px;
}

.alarm-bar.has-alarm {
  border-color: rgba(239, 68, 68, 0.4);
  background: rgba(239, 68, 68, 0.07);
}

.alarm-bar.serious {
  border-color: rgba(234, 31, 31, 0.65);
}

.alarm-bar-main {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1 1 auto;
}

.alarm-indicator {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #94a3b8;
}

.alarm-indicator.active {
  background: #f97316;
  animation: alarm-pulse 1.2s ease-in-out infinite;
}

.alarm-indicator.serious {
  background: #ea1f1f;
}

@keyframes alarm-pulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.35; transform: scale(0.8); }
}

.alarm-text-btn {
  min-width: 0;
  max-width: 100%;
  padding: 0;
  border: none;
  background: transparent;
  color: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.alarm-text-btn:hover {
  text-decoration: underline;
}

.alarm-badge {
  flex: 0 0 auto;
  font-weight: 600;
}

.alarm-bar-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mode-switch {
  display: inline-flex;
  border: 1px solid rgba(125, 125, 125, 0.28);
  border-radius: 6px;
  overflow: hidden;
}

.mode-btn {
  padding: 2px 7px;
  border: none;
  background: transparent;
  color: var(--n-text-color-3, #666);
  font-size: 11px;
  cursor: pointer;
}

.mode-btn.active {
  background: rgba(239, 68, 68, 0.16);
  color: #dc2626;
  font-weight: 600;
}

.throughput {
  font-size: 11px;
  white-space: nowrap;
}

@media (max-width: 768px) {
  .alarm-bar {
    flex-wrap: nowrap;
    gap: 4px;
    min-height: 28px;
    padding: 4px 6px;
    border-radius: 6px;
  }

  .alarm-bar-main {
    gap: 5px;
  }

  .alarm-text-btn {
    font-size: 11px;
  }

  .alarm-bar-actions {
    flex: 0 0 auto;
    flex-wrap: nowrap;
    gap: 4px;
  }

  .mode-btn {
    padding: 1px 4px;
    font-size: 10px;
  }

  .throughput {
    display: none;
  }

  .alarm-bar-actions :deep(.n-button) {
    min-height: 24px;
    padding: 0 6px;
    font-size: 11px;
  }
}
</style>
