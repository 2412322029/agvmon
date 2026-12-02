<template>
  <!-- 浮动终端窗口 / 移动端全屏终端 -->
  <div
    v-show="store.panelOpen.value"
    class="shell-float"
    :class="{ mobile: isMobile }"
    :style="floatStyle"
  >
    <!-- 标题栏 -->
    <div class="float-bar" @pointerdown="startDrag">
      <span class="float-title">终端</span>
      <n-button size="tiny" quaternary @click.stop="store.create()" title="新建">
        <template #icon><AddOutline /></template>
      </n-button>
      <div class="float-tabs">
        <div v-for="s in mySessions" :key="s.id"
          class="float-tab" :class="{ active: s.id === store.activeId.value }"
          :title="s.client ? `${s.name} · ${s.client}` : s.name"
          @pointerdown.stop
          @click.stop="store.activate(s.id)">
          <span class="tab-dot" :class="s.connected ? 'on' : 'off'"></span>
          <span class="tab-name">{{ s.name }}</span>
          <span class="tab-x" @click.stop="confirmRemove(s)">&times;</span>
        </div>
      </div>
      <span style="flex:1"></span>
      <n-button size="tiny" quaternary @click.stop="store.close()" title="收起面板（会话保留）">
        <template #icon><ChevronDownOutline /></template>
      </n-button>
    </div>

    <!-- 终端体 — 全部保持连接，v-show 切换 -->
    <div class="float-body">
      <template v-for="s in mySessions" :key="s.id">
        <div v-show="s.id === store.activeId.value" class="float-term">
          <WebShell :sessionId="s.id" :embedded="true" :fitTrigger="fitCounter"
            @status-change="(e) => store.updateStatus(s.id, e)" />
        </div>
      </template>
      <div v-if="mySessions.length === 0" class="float-empty">
        <span>还没有终端会话</span>
        <n-button size="small" type="primary" secondary @click.stop="store.create()">新建终端</n-button>
      </div>
    </div>

    <!-- 右下角缩放（桌面端） -->
    <div v-if="!isMobile" class="float-resize" @pointerdown="startResize"></div>
  </div>

  <!-- 全局入口：面板收起时在右下角显示 -->
  <button v-if="showFab" type="button" class="shell-fab" title="打开终端 (Ctrl+`)" aria-label="打开终端"
    @click="store.toggle()">
    <NIcon :component="TerminalOutline" :size="22" />
    <span v-if="mySessions.length" class="shell-fab-badge">{{ mySessions.length }}</span>
  </button>
</template>

<script setup>
import WebShell from '@/components/WebShell.vue';
import { useShellStore } from '@/composables/useShellStore';
import { AddOutline, ChevronDownOutline, TerminalOutline } from '@vicons/ionicons5';
import { NButton, NIcon, useDialog, useMessage } from 'naive-ui';
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';

const store = useShellStore();
const message = useMessage();
const dialog = useDialog();

// ---- 窗口位置与尺寸（localStorage） ----
const _posKey = 'webshell_win_pos';
function _loadPos() {
  try { return JSON.parse(localStorage.getItem(_posKey)) || {}; } catch { return {}; }
}
const saved = _loadPos();
const isMobile = ref(window.innerWidth < 768);
const fitCounter = ref(0);

const w = ref(clampNum(saved.w || 880, 320, Math.max(320, window.innerWidth - 24)));
const h = ref(clampNum(saved.h || 480, 180, Math.max(180, window.innerHeight - 24)));
const x = ref(clampNum(saved.x ?? window.innerWidth - 900, 0, Math.max(0, window.innerWidth - 160)));
const y = ref(clampNum(saved.y ?? window.innerHeight - 520, 0, Math.max(0, window.innerHeight - 40)));

// 记住桌面端的尺寸，横竖屏切换回桌面布局时恢复
let deskW = Number(saved.w) || 880;
let deskH = Number(saved.h) || 480;
watch([w, h], () => {
  if (!isMobile.value) { deskW = w.value; deskH = h.value; }
});

function clampNum(v, min, max) {
  return Math.min(Math.max(Number(v) || 0, min), max);
}

const floatStyle = computed(() => isMobile.value ? {} : {
  left: `${x.value}px`,
  top: `${y.value}px`,
  width: `${w.value}px`,
  height: `${h.value}px`,
});

function _savePos() {
  if (isMobile.value) return;
  try {
    localStorage.setItem(_posKey, JSON.stringify({ x: x.value, y: y.value, w: w.value, h: h.value }));
  } catch { /* */ }
}
watch([x, y, w, h], _savePos);

function _clampToViewport() {
  const maxW = Math.max(320, window.innerWidth - 24);
  const maxH = Math.max(180, window.innerHeight - 24);
  w.value = clampNum(w.value, 320, maxW);
  h.value = clampNum(h.value, 180, maxH);
  x.value = clampNum(x.value, 0, Math.max(0, window.innerWidth - 160));
  y.value = clampNum(y.value, 0, Math.max(0, window.innerHeight - 40));
}

// ---- 窗口自适应 ----
const mobileMq = window.matchMedia('(max-width: 767px)');

function onMqChange(e) {
  isMobile.value = e.matches;
  if (!e.matches) {
    w.value = deskW;
    h.value = deskH;
    _clampToViewport();
  }
  fitCounter.value++;
}

function onWinResize() {
  // 用媒体查询而不是可能滞后一拍的 isMobile，避免切到手机布局时把桌面窗口尺寸压小
  if (!mobileMq.matches) _clampToViewport();
  fitCounter.value++;
}

onMounted(() => {
  mobileMq.addEventListener('change', onMqChange);
  window.addEventListener('resize', onWinResize);
  store.restore();
});
onBeforeUnmount(() => {
  mobileMq.removeEventListener('change', onMqChange);
  window.removeEventListener('resize', onWinResize);
});

// ---- 面板显隐/切换 tab 时重新适配终端 ----
function _refit() {
  if (!store.panelOpen.value) return;
  fitCounter.value++;
  nextTick(() => { fitCounter.value++; });
}
watch(() => store.activeId.value, _refit);
watch(() => store.panelOpen.value, _refit);
watch(isMobile, _refit);

// ---- 创建失败等错误统一提示（浮窗/快捷键入口） ----
watch(() => store.lastError.value, (err) => {
  if (!err) return;
  message.error(err);
  store.clearError();
});

// 浮窗只显示本窗口关联的会话；名称与管理页一致（按全局顺序编号）
const mySessions = computed(() => store.sessions.value
  .map((s, i) => ({ ...s, name: `终端 ${i + 1}` }))
  .filter(s => s._win === store.winId));
const showFab = computed(() => store.enabled.value && !store.panelOpen.value);

function confirmRemove(s) {
  dialog.warning({
    title: '关闭终端',
    content: `将终止 ${s.name} 的进程，其他窗口中打开该终端的页面也会断开。`,
    positiveText: '关闭并删除',
    negativeText: '取消',
    onPositiveClick: () => store.remove(s.id),
  });
}

function toggle() { store.toggle(); }
defineExpose({ toggle });

// ---- 拖拽移动（指针事件，兼容触摸） ----
let drag = null;
function startDrag(e) {
  if (isMobile.value) return;
  if (e.button !== 0) return;
  if (e.target.closest('.float-tab') || e.target.closest('button')) return;
  e.preventDefault();
  drag = { px: e.clientX, py: e.clientY, x: x.value, y: y.value };
  window.addEventListener('pointermove', onDrag);
  window.addEventListener('pointerup', stopDrag, { once: true });
  window.addEventListener('pointercancel', stopDrag, { once: true });
}
function onDrag(e) {
  if (!drag) return;
  x.value = clampNum(drag.x + e.clientX - drag.px, 0, Math.max(0, window.innerWidth - 160));
  y.value = clampNum(drag.y + e.clientY - drag.py, 0, Math.max(0, window.innerHeight - 40));
}
function stopDrag() {
  drag = null;
  window.removeEventListener('pointermove', onDrag);
  window.removeEventListener('pointerup', stopDrag);
  window.removeEventListener('pointercancel', stopDrag);
}

// ---- 缩放（指针事件，兼容触摸） ----
let sizing = null;
function startResize(e) {
  if (isMobile.value) return;
  if (e.button !== 0) return;
  e.preventDefault();
  e.stopPropagation();
  sizing = { px: e.clientX, py: e.clientY, w: w.value, h: h.value };
  window.addEventListener('pointermove', onSizing);
  window.addEventListener('pointerup', stopSizing, { once: true });
  window.addEventListener('pointercancel', stopSizing, { once: true });
}
function onSizing(e) {
  if (!sizing) return;
  w.value = clampNum(sizing.w + e.clientX - sizing.px, 320, Math.max(320, window.innerWidth - 8));
  h.value = clampNum(sizing.h + e.clientY - sizing.py, 180, Math.max(180, window.innerHeight - 8));
  fitCounter.value++;
}
function stopSizing() {
  sizing = null;
  window.removeEventListener('pointermove', onSizing);
  window.removeEventListener('pointerup', stopSizing);
  window.removeEventListener('pointercancel', stopSizing);
}
</script>

<style scoped>
/* 浮动窗口 */
.shell-float {
  position: fixed; z-index: 1500;
  background: #0d1117; border: 1px solid #30363d;
  border-radius: 8px; display: flex; flex-direction: column;
  box-shadow: 0 8px 32px rgba(0,0,0,.5);
  overflow: hidden; min-width: 320px; min-height: 180px;
}
.float-bar {
  display: flex; align-items: center; gap: 4px;
  height: 34px; padding: 0 4px; flex-shrink: 0;
  background: #161b22; border-bottom: 1px solid #21262d;
  cursor: move; user-select: none;
  touch-action: none;
}
.float-title { font-size: 12px; color: #8b949e; margin-right: 4px; flex-shrink: 0; }
.float-tabs { display: flex; gap: 2px; overflow-x: auto; flex: 1; min-width: 0; }
.float-tabs::-webkit-scrollbar { height: 2px; }
.float-tab {
  display: flex; align-items: center; gap: 4px;
  padding: 2px 8px; height: 22px; font-size: 11px;
  color: #8b949e; cursor: pointer; border-radius: 4px;
  white-space: nowrap; user-select: none; transition: background .12s;
  border: 1px solid transparent;
}
.float-tab:hover { background: #21262d; color: #c9d1d9; }
.float-tab.active { background: #0d1117; color: #e6edf3; border-color: #21262d; }
.tab-dot { width: 5px; height: 5px; border-radius: 50%; flex-shrink: 0; }
.tab-dot.on  { background: #3fb950; }
.tab-dot.off { background: #6e7681; }
.tab-name { max-width: 80px; overflow: hidden; text-overflow: ellipsis; }
.tab-x { width: 14px; height: 14px; line-height: 12px; text-align: center; border-radius: 2px; font-size: 13px; opacity: 0; }
.float-tab:hover .tab-x, .float-tab.active .tab-x { opacity: .6; }
.tab-x:hover { opacity: 1; background: #f8514940; color: #f85149; }

.float-body { flex: 1; min-height: 0; overflow: hidden; display: flex; flex-direction: column; }
.float-term { flex: 1; min-height: 0; overflow: hidden; display: flex; flex-direction: column; }
.float-empty {
  flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 10px; color: #484f58; font-size: 13px;
}

.float-resize {
  position: absolute; bottom: 0; right: 0;
  width: 18px; height: 18px; cursor: nwse-resize;
  touch-action: none;
}
.float-resize::after {
  content: ''; position: absolute; bottom: 2px; right: 2px;
  width: 8px; height: 8px;
  border-right: 2px solid #484f58; border-bottom: 2px solid #484f58;
}

/* ── 移动端：全屏终端 ── */
.shell-float.mobile {
  inset: 0;
  left: 0 !important; top: 0 !important;
  width: 100vw !important; height: 100dvh !important;
  min-width: 0; min-height: 0;
  border: none; border-radius: 0; z-index: 1700;
}
.shell-float.mobile .float-bar {
  height: calc(44px + env(safe-area-inset-top, 0px));
  padding-top: env(safe-area-inset-top, 0px);
  cursor: default;
}
.shell-float.mobile .float-title { font-size: 13px; }
.shell-float.mobile .float-tab { height: 30px; padding: 2px 10px; }
.shell-float.mobile .tab-x { width: 22px; height: 22px; line-height: 20px; font-size: 17px; opacity: .8; }
.shell-float.mobile .float-bar :deep(.n-button) { width: 36px; height: 36px; }
.shell-float.mobile .float-body {
  padding-bottom: env(safe-area-inset-bottom, 0px);
}

/* 全局入口按钮 — 位于 AI 悬浮球上方 */
.shell-fab {
  position: fixed; z-index: 1550;
  right: calc(22px + env(safe-area-inset-right, 0px));
  bottom: calc(88px + env(safe-area-inset-bottom, 0px));
  display: grid; place-items: center;
  width: 46px; height: 46px;
  border: none; border-radius: 50%;
  color: #fff; cursor: pointer;
  background: linear-gradient(135deg, #1f6feb, #39c2d3);
  box-shadow: 0 8px 22px rgba(31, 111, 235, 0.35);
  transition: transform .16s ease, box-shadow .16s ease;
}
.shell-fab:hover { transform: translateY(-2px) scale(1.03); box-shadow: 0 12px 28px rgba(31, 111, 235, 0.45); }
.shell-fab-badge {
  position: absolute; top: -4px; right: -4px;
  min-width: 18px; height: 18px; padding: 0 5px;
  border-radius: 9px; background: #3fb950; color: #08130a;
  font-size: 11px; font-weight: 700; line-height: 18px; text-align: center;
}

@media (max-width: 768px) {
  .shell-fab {
    right: calc(14px + env(safe-area-inset-right, 0px));
    bottom: calc(76px + env(safe-area-inset-bottom, 0px));
    width: 44px; height: 44px;
  }
}
</style>