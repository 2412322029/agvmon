<template>
  <div class="shell-page" :class="{ dark: darkMode }">
    <div class="shell-panel">
      <header class="shell-head">
        <div class="head-icon">
          <NIcon :component="TerminalOutline" :size="20" />
        </div>
        <div class="head-text">
          <div class="head-line">
            <h1>终端管理</h1>
            <span class="head-tag">仅本机</span>
          </div>
          <p class="head-sub">{{ summary }}</p>
        </div>
        <NButton
          v-if="store.enabled.value"
          class="head-btn"
          size="small"
          type="primary"
          @click="onCreate"
        >
          <template #icon><AddOutline /></template>
          新建终端
        </NButton>
      </header>

      <div v-if="!store.enabled.value" class="disabled-note">
        <NIcon :component="AlertCircleOutline" :size="18" />
        <span>{{ unavailableText }}</span>
      </div>

      <template v-else>
        <div v-if="groups.length === 0" class="empty-state">
          <div class="empty-icon">
            <NIcon :component="TerminalOutline" :size="30" />
          </div>
          <div class="empty-title">还没有终端会话</div>
          <div class="empty-desc">
            新建后可在其他页面通过右下角入口继续使用；连接断开后 10 秒内重新打开仍可恢复。
          </div>
          <NButton type="primary" @click="onCreate">新建终端</NButton>
        </div>

        <section v-for="g in groups" :key="g.key" class="group">
          <div class="group-head">
            <span class="group-name">{{ g.label }}</span>
            <span class="group-count">{{ g.list.length }}</span>
          </div>
          <div class="session-list">
            <div
              v-for="s in g.list"
              :key="s.id"
              class="session-row"
              :class="{ active: s.id === store.activeId.value }"
              role="button"
              tabindex="0"
              @click="store.activate(s.id)"
              @keydown.enter.prevent="store.activate(s.id)"
            >
              <span class="status-dot" :class="dotClass(s)"></span>
              <div class="session-main">
                <div class="session-title">
                  <span class="session-name">{{ s.name }}</span>
                  <span class="status-pill" :class="statusClass(s)">{{ statusText(s) }}</span>
                </div>
                <div class="session-meta">
                  <code>#{{ s.id.slice(0, 8) }}</code>
                  <span v-if="s.pid">PID {{ s.pid }}</span>
                  <span v-if="s.created">{{ uptime(s.created) }}</span>
                  <span v-if="s.client" class="client">{{ s.client }}</span>
                </div>
              </div>
              <div class="session-actions" @click.stop>
                <NButton
                  class="open-btn"
                  size="small"
                  secondary
                  type="primary"
                  @click="store.activate(s.id)"
                >打开</NButton>
                <NButton
                  class="del-btn"
                  size="small"
                  quaternary
                  type="error"
                  :title="`删除 ${s.name}`"
                  @click="confirmRemove(s)"
                >
                  <template #icon><NIcon :component="TrashOutline" /></template>
                  <span class="del-text">删除</span>
                </NButton>
              </div>
              <span class="row-chevron">
                <NIcon :component="ChevronForwardOutline" :size="16" />
              </span>
            </div>
          </div>
        </section>
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue';
import { NButton, NIcon, useDialog, useMessage } from 'naive-ui';
import { AddOutline, AlertCircleOutline, ChevronForwardOutline, TerminalOutline, TrashOutline } from '@vicons/ionicons5';
import { useShellStore } from '@/composables/useShellStore';

const store = useShellStore();
const message = useMessage();
const dialog = useDialog();
const darkMode = inject('darkMode', ref(false));

// 运行时长每 30 秒刷新一次
const now = ref(Date.now() / 1000);
let timer = null;
onMounted(() => {
  timer = setInterval(() => { now.value = Date.now() / 1000; }, 30000);
});
onBeforeUnmount(() => {
  if (timer) clearInterval(timer);
});

const unavailableText = computed(() => store.allowed.value
  ? 'Web Shell 当前不可用：仅 Windows 服务端支持，且需在设置中开启「启用 Web Shell」。'
  : 'Web Shell 仅允许在服务器本机访问，当前设备不在允许访问的 IP 名单内。');

const summary = computed(() => {
  if (!store.enabled.value) return 'Web Shell 在当前设备不可用';
  const all = store.sessions.value;
  if (all.length === 0) return '暂无终端会话';
  const connected = all.filter(s => s.connected).length;
  return `${all.length} 个会话 · ${connected} 个已连接`;
});

// 本窗口会话 / 其他窗口会话；名称按全局顺序编号
const groups = computed(() => {
  const mine = [];
  const others = [];
  let n = 0;
  for (const s of store.sessions.value) {
    n += 1;
    const item = { ...s, name: `终端 ${n}` };
    (s._win === store.winId ? mine : others).push(item);
  }
  const out = [];
  if (mine.length) out.push({ key: 'mine', label: '本窗口', list: mine });
  if (others.length) out.push({ key: 'others', label: '其他窗口', list: others });
  return out;
});

function statusText(s) {
  return s.connected ? '已连接' : (s.alive ? '进程存活' : '已断开');
}
function statusClass(s) {
  return s.connected ? 'on' : (s.alive ? 'alive' : 'off');
}
function dotClass(s) {
  return statusClass(s);
}

function uptime(created) {
  if (!created) return '';
  const sec = Math.max(0, now.value - created);
  if (sec < 60) return '刚刚启动';
  if (sec < 3600) return `运行 ${Math.floor(sec / 60)} 分钟`;
  if (sec < 86400) {
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    return `运行 ${h} 小时${m ? ` ${m} 分` : ''}`;
  }
  return `运行 ${Math.floor(sec / 86400)} 天`;
}

async function onCreate() {
  const sid = await store.create();
  if (!sid) message.error(store.lastError.value || '创建终端失败');
  else message.success('已创建终端');
}

function confirmRemove(s) {
  dialog.warning({
    title: '删除终端',
    content: `将终止 ${s.name}（#${s.id.slice(0, 8)}）的进程，其他窗口中打开该终端的页面也会断开。`,
    positiveText: '删除',
    negativeText: '取消',
    onPositiveClick: () => store.remove(s.id),
  });
}

onMounted(() => {
  store.restore();
});
</script>

<style scoped>
.shell-page {
  --panel-bg: #ffffff;
  --panel-border: #e6e8ee;
  --panel-shadow: 0 14px 40px rgba(15, 23, 42, 0.08);
  --text: #1f2329;
  --muted: #6b7280;
  --dim: #9aa1ab;
  --line: #eef0f3;
  --row-hover: #f7f8fa;
  --row-active: rgba(24, 160, 88, 0.07);
  --green: #18a058;
  --amber: #d29922;
  --gray: #9aa1ab;
  --soft-green: rgba(24, 160, 88, 0.12);
  --soft-amber: rgba(210, 153, 34, 0.14);
  --soft-gray: rgba(128, 128, 128, 0.12);
  --code: #5b6470;
  padding: 16px 8px 48px;
  color: var(--text);
}
.shell-page.dark {
  --panel-bg: #161b22;
  --panel-border: #21262d;
  --panel-shadow: 0 14px 40px rgba(0, 0, 0, 0.45);
  --text: #e6edf3;
  --muted: #8b949e;
  --dim: #6e7681;
  --line: #21262d;
  --row-hover: #1c2128;
  --row-active: rgba(88, 166, 255, 0.08);
  --green: #3fb950;
  --amber: #d29922;
  --gray: #6e7681;
  --soft-green: rgba(63, 185, 80, 0.14);
  --soft-amber: rgba(210, 153, 34, 0.16);
  --soft-gray: rgba(110, 118, 129, 0.16);
  --code: #8b949e;
}

.shell-panel {
  box-sizing: border-box;
  max-width: 960px;
  margin: 0 auto;
  padding: 20px 22px 24px;
  background: var(--panel-bg);
  border: 1px solid var(--panel-border);
  border-radius: 16px;
  box-shadow: var(--panel-shadow);
}

/* ── 头部 ── */
.shell-head {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}
.head-icon {
  display: grid;
  place-items: center;
  width: 38px;
  height: 38px;
  flex-shrink: 0;
  border-radius: 11px;
  color: var(--green);
  background: var(--soft-green);
}
.head-text { flex: 1; min-width: 0; }
.head-line { display: flex; align-items: center; gap: 8px; }
.head-line h1 {
  margin: 0;
  font-size: 18px;
  font-weight: 650;
  letter-spacing: 0.2px;
  color: var(--text);
  white-space: nowrap;
}
.head-tag {
  padding: 1px 8px;
  font-size: 11px;
  color: var(--muted);
  background: var(--row-hover);
  border: 1px solid var(--line);
  border-radius: 999px;
  white-space: nowrap;
}
.head-sub {
  margin: 3px 0 0;
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.head-btn { flex-shrink: 0; }

/* ── 不可用提示 ── */
.disabled-note {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-top: 18px;
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--soft-amber);
  color: #8a6100;
  font-size: 12.5px;
  line-height: 1.6;
}
.shell-page.dark .disabled-note { color: #e3b341; }
.disabled-note .n-icon { margin-top: 2px; flex-shrink: 0; }

/* ── 分组 ── */
.group { margin-top: 18px; }
.group-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 2px 8px;
  font-size: 12px;
  color: var(--muted);
}
.group-name { font-weight: 600; letter-spacing: 0.3px; }
.group-count {
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 9px;
  background: var(--row-hover);
  border: 1px solid var(--line);
  font-size: 11px;
  line-height: 16px;
  text-align: center;
}

/* ── 会话行 ── */
.session-list { display: flex; flex-direction: column; gap: 8px; }
.session-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 14px;
  background: var(--panel-bg);
  border: 1px solid var(--line);
  border-radius: 12px;
  cursor: pointer;
  outline: none;
  transition: border-color 0.15s, background 0.15s, box-shadow 0.15s;
}
.session-row:hover,
.session-row:focus-visible {
  background: var(--row-hover);
  border-color: var(--panel-border);
}
.session-row.active {
  border-color: rgba(24, 160, 88, 0.5);
  background: var(--row-active);
  box-shadow: inset 0 0 0 1px rgba(24, 160, 88, 0.12);
}
.shell-page.dark .session-row.active {
  border-color: rgba(88, 166, 255, 0.55);
  background: var(--row-active);
  box-shadow: inset 0 0 0 1px rgba(88, 166, 255, 0.14);
}

.status-dot {
  width: 8px;
  height: 8px;
  flex-shrink: 0;
  border-radius: 50%;
}
.status-dot.on { background: var(--green); box-shadow: 0 0 0 4px var(--soft-green); }
.status-dot.alive { background: var(--amber); box-shadow: 0 0 0 4px var(--soft-amber); }
.status-dot.off { background: var(--gray); box-shadow: 0 0 0 4px var(--soft-gray); }

.session-main { flex: 1; min-width: 0; }
.session-title { display: flex; align-items: center; gap: 8px; }
.session-name { font-size: 14px; font-weight: 600; color: var(--text); }
.status-pill {
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11px;
  line-height: 1.5;
  white-space: nowrap;
}
.status-pill.on { color: var(--green); background: var(--soft-green); }
.status-pill.alive { color: var(--amber); background: var(--soft-amber); }
.status-pill.off { color: var(--gray); background: var(--soft-gray); }

.session-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 4px;
  font-size: 11.5px;
  color: var(--dim);
}
.session-meta code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  color: var(--code);
}
.session-meta .client {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 220px;
}

.session-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}
.row-chevron {
  display: none;
  color: var(--dim);
  flex-shrink: 0;
}

/* ── 空状态 ── */
.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 46px 16px 52px;
  text-align: center;
}
.empty-icon {
  display: grid;
  place-items: center;
  width: 64px;
  height: 64px;
  margin-bottom: 6px;
  border-radius: 20px;
  color: var(--muted);
  background: var(--row-hover);
  border: 1px solid var(--line);
}
.empty-title { font-size: 15px; font-weight: 600; color: var(--text); }
.empty-desc {
  max-width: 330px;
  margin-bottom: 8px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--muted);
}

/* ── 移动端 ── */
@media (max-width: 640px) {
  .shell-page { padding: 8px 4px 32px; }
  .shell-panel { padding: 14px 12px 16px; border-radius: 12px; }
  .shell-head { gap: 10px; }
  .head-icon { width: 34px; height: 34px; border-radius: 10px; }
  .head-line h1 { font-size: 16px; }
  .head-tag { font-size: 10.5px; }
  .head-sub { font-size: 11.5px; }
  .head-btn { padding: 0 10px; }
  .group { margin-top: 14px; }
  .session-row { gap: 10px; padding: 10px 10px 10px 12px; border-radius: 11px; }
  .session-name { font-size: 13.5px; }
  .session-meta { gap: 8px; font-size: 11px; }
  .session-meta .client { display: none; }
  .session-actions { gap: 0; }
  .open-btn { display: none; }
  .del-text { display: none; }
  .del-btn { padding: 0 6px; }
  .row-chevron { display: grid; place-items: center; }
  .empty-state { padding: 36px 12px 40px; }
  .empty-icon { width: 58px; height: 58px; border-radius: 18px; }
}
</style>