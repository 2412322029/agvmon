<template>
  <div class="diag-panel">
    <div v-if="issues && issues.length" class="diag-list">
      <div
        v-for="(it, i) in issues"
        :key="i"
        :class="['diag-card', it.level || 'info']"
      >
        <div class="diag-head">
          <span :class="['diag-badge', it.level || 'info']">{{ levelLabel(it.level) }}</span>
          <span v-if="showSection && it.section_label" class="diag-section">{{ it.section_label }}</span>
          <strong class="diag-title">{{ it.title }}</strong>
          <span v-if="it.time" class="diag-time">
            {{ it.time }}<template v-if="it.time_end && it.time_end !== it.time"> ~ {{ it.time_end }}</template>
          </span>
        </div>
        <div v-if="it.detail" class="diag-detail">{{ it.detail }}</div>
        <div v-if="it.solution" class="diag-solution">处理建议：{{ it.solution }}</div>
      </div>
    </div>
    <div v-else class="diag-empty">{{ emptyText }}</div>
  </div>
</template>

<script setup>
defineProps({
  issues: { type: Array, default: () => [] },
  emptyText: { type: String, default: '未发现异常' },
  showSection: { type: Boolean, default: false },
});

function levelLabel(level) {
  if (level === 'error') return '故障';
  if (level === 'warning') return '异常';
  return '提示';
}
</script>

<style scoped>
.diag-panel {
  margin: 4px 0 8px;
}
.diag-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.diag-card {
  border: 1px solid var(--n-border-color, #e0e0e0);
  border-left: 3px solid #2080f0;
  border-radius: 6px;
  background: var(--n-color-embedded);
  padding: 9px 12px;
}
.diag-card.error {
  border-left-color: #d03050;
}
.diag-card.warning {
  border-left-color: #f0a020;
}
.diag-card.info {
  border-left-color: #2080f0;
}
.diag-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.diag-badge {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 3px;
  font-size: 12px;
  line-height: 1;
  color: #fff;
  background: #2080f0;
  flex-shrink: 0;
}
.diag-badge.error {
  background: #d03050;
}
.diag-badge.warning {
  background: #f0a020;
}
.diag-section {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 6px;
  border-radius: 3px;
  font-size: 12px;
  color: var(--n-text-color-2);
  background: var(--n-action-color, rgba(128, 128, 128, 0.12));
  flex-shrink: 0;
}
.diag-title {
  font-size: 13px;
  font-weight: 600;
}
.diag-time {
  font-size: 12px;
  color: var(--n-text-color-3);
  margin-left: auto;
  white-space: nowrap;
}
.diag-detail {
  margin-top: 5px;
  font-size: 12px;
  line-height: 1.55;
  color: var(--n-text-color-2);
  word-break: break-word;
}
.diag-solution {
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.5;
  color: #18a058;
  word-break: break-word;
}
.diag-empty {
  font-size: 13px;
  color: #18a058;
}
</style>