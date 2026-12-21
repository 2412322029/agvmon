<template>
  <div ref="rootRef" class="storage-player">
    <div v-if="!steps.length" class="flow-empty">无储位变化记录</div>
    <template v-else>
      <div class="player-bar">
        <div class="player-controls">
          <button type="button" class="ctrl-btn" title="回到初始状态" :disabled="stepIndex === 0" @click="goTo(0)">⏮</button>
          <button type="button" class="ctrl-btn" :disabled="stepIndex === 0" @click="goTo(stepIndex - 1)">上一步</button>
          <button type="button" class="ctrl-btn primary" @click="togglePlay">
            {{ playing ? '⏸ 暂停' : '▶ 播放' }}
          </button>
          <button type="button" class="ctrl-btn" :disabled="stepIndex >= steps.length - 1" @click="goTo(stepIndex + 1)">下一步</button>
          <button type="button" class="ctrl-btn" title="跳到最新状态" :disabled="stepIndex >= steps.length - 1" @click="goTo(steps.length - 1)">⏭</button>
        </div>
        <div class="player-speed">
          <span class="speed-label">速度</span>
          <button
            v-for="opt in SPEED_OPTIONS"
            :key="opt.value"
            type="button"
            :class="['speed-btn', { on: speed === opt.value }]"
            @click="speed = opt.value"
          >{{ opt.label }}</button>
        </div>
        <div class="player-progress-text">第 {{ stepIndex + 1 }} / {{ steps.length }} 步</div>
      </div>

      <div class="player-stage">
        <div class="rack-grid">
          <div
            v-for="(idx, row) in layerOrder"
            :key="idx"
            :style="{ gridRow: row + 1 }"
            :data-place="'layer-' + idx"
            :class="['rack-cell', 'layer', cellMark(idx), {
              filled: current.layers[idx],
              arriving: hiddenPlaces.includes('layer-' + idx),
              landed: landedPlaces.includes('layer-' + idx),
            }]"
          >
            <span class="cell-label">层{{ idx }}</span>
            <span class="cell-bin">{{ current.layers[idx] || '空' }}</span>
          </div>
          <div class="carriage-track" :style="{ gridRow: `1 / span ${layerCount}` }">
            <div class="rail-line"></div>
            <div
              :class="['carriage', current.actMark, {
                filled: current.act || carriageRider,
                carrying: !!carriageRider,
                arriving: hiddenPlaces.includes('act') && !carriageRider,
                landed: landedPlaces.includes('act'),
                transferring,
              }]"
              :style="{ transform: `translateY(${carriageY}px)`, transitionDuration: `${travelMs}ms` }"
              data-place="act"
            >
              <span class="cell-label">执行机构</span>
              <span class="cell-bin">{{ carriageRider || current.act || '空' }}</span>
            </div>
          </div>
          <div class="outside-track" :style="{ gridRow: `1 / span ${layerCount}` }">
            <div class="outside-lane"></div>
            <div class="outside-label">外部</div>
          </div>
          <div class="fly-layer"></div>
        </div>

        <div class="stage-info">
          <div class="stage-time">
            <strong>{{ timeOf(current.time) }}</strong>
            <span class="stage-date">{{ dateOf(current.time) }}</span>
          </div>
          <div class="stage-block">
            <div class="stage-block-title">本步变化</div>
            <div v-if="current.moves.length" class="stage-moves">
              <div v-for="(m, mi) in current.moves" :key="mi" :class="['flow-change', m.type]">
                {{ m.label }}
              </div>
            </div>
            <div v-else class="flow-change init">初始状态</div>
          </div>
          <div class="stage-meta">
            <span>储位料箱 {{ filledCount }} 个</span>
            <span>执行机构 {{ current.act || '空' }}</span>
            <span>mask 0x{{ (current.mask ?? 0).toString(16) }}</span>
          </div>
        </div>
      </div>

      <div class="scrub-row">
        <input
          class="scrub-range"
          type="range"
          min="0"
          :max="steps.length - 1"
          step="1"
          :value="stepIndex"
          @input="onScrub($event)"
        />
      </div>

      <div ref="railRef" class="step-rail">
        <button
          v-for="(s, i) in steps"
          :key="i"
          type="button"
          :class="['rail-step', { active: i === stepIndex }]"
          @click="goTo(i)"
        >
          <span class="rail-idx">{{ i + 1 }}</span>
          <span class="rail-time">{{ timeOf(s.time) }}</span>
          <span class="rail-desc">{{ s.moves.length ? s.moves.map((m) => m.label).join('；') : '初始状态' }}</span>
        </button>
      </div>

      <div class="flow-legend">
        <span class="legend-item added">新增/放入</span>
        <span class="legend-item removed">移出/取走</span>
        <span class="legend-item changed">料箱变化</span>
        <span class="flow-tip">点击步骤卡片或拖动进度条可跳到任意状态</span>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';

const props = defineProps({
  events: { type: Array, default: () => [] },
});

const SPEED_OPTIONS = [
  { label: '慢', value: 2600 },
  { label: '中', value: 1600 },
  { label: '快', value: 800 },
];

const stepIndex = ref(0);
const playing = ref(false);
const speed = ref(1600);
const railRef = ref(null);
const rootRef = ref(null);
const hiddenPlaces = ref([]);
const landedPlaces = ref([]);
const transferring = ref(false);
const carriageRider = ref('');
const carriageLayerOverride = ref(null);
let timer = null;
let animSeq = 0;
let skipAnimate = false;
let activeTokens = [];
let prevCarriageLayerForAnim = 0;

const ROW_STEP = 34;
const TOKEN_W = 76;
const TOKEN_H = 24;

function timeOf(t) {
  return (t || '').slice(11) || '--:--:--';
}
function dateOf(t) {
  return (t || '').slice(0, 10);
}

const layerCount = computed(() => {
  let max = 7;
  for (const e of props.events || []) {
    for (const it of e.material_info || []) {
      if (it && Number.isInteger(it.index) && it.index > max) max = it.index;
    }
  }
  return max + 1;
});

const layerOrder = computed(() => {
  const arr = [];
  for (let i = layerCount.value - 1; i >= 0; i--) arr.push(i);
  return arr;
});

function layersOf(grid) {
  const n = layerCount.value;
  const arr = Array.from({ length: n }, () => '');
  for (const it of grid?.material_info || []) {
    if (it && Number.isInteger(it.index) && it.index >= 0 && it.index < n && it.value) {
      arr[it.index] = String(it.value);
    }
  }
  return arr;
}

function actOf(grid) {
  if (!grid || !grid.act_exist) return '';
  return grid.act_material_id ? String(grid.act_material_id) : '有料箱';
}

function placeLabel(place) {
  return place.kind === 'act' ? '执行机构' : `层${place.idx}`;
}

function diffStates(prev, cur) {
  const n = layerCount.value;
  const layerMarks = Array.from({ length: n }, () => '');
  let actMark = '';
  const moves = [];
  if (!prev) return { moves, layerMarks, actMark };
  const added = [];
  const removed = [];
  for (let i = 0; i < n; i++) {
    const before = prev.layers[i] || '';
    const after = cur.layers[i] || '';
    if (before === after) continue;
    if (before) {
      removed.push({ kind: 'layer', idx: i, id: before });
      layerMarks[i] = after ? 'changed' : 'removed';
    }
    if (after) {
      added.push({ kind: 'layer', idx: i, id: after });
      if (!before) layerMarks[i] = 'added';
    }
  }
  if (prev.act !== cur.act) {
    if (prev.act) removed.push({ kind: 'act', idx: -1, id: prev.act });
    if (cur.act) added.push({ kind: 'act', idx: -1, id: cur.act });
    actMark = prev.act && cur.act ? 'changed' : cur.act ? 'added' : 'removed';
  }
  const usedRemoved = new Set();
  for (const a of added) {
    const ri = removed.findIndex((r, j) => !usedRemoved.has(j) && r.id === a.id);
    if (ri >= 0) {
      usedRemoved.add(ri);
      const r = removed[ri];
      moves.push({
        type: 'move',
        id: a.id,
        from: { kind: r.kind, idx: r.idx },
        to: { kind: a.kind, idx: a.idx },
        label: `${placeLabel(r)} ${a.id} → ${placeLabel(a)}`,
      });
    } else {
      moves.push({
        type: 'add',
        id: a.id,
        to: { kind: a.kind, idx: a.idx },
        label: `${placeLabel(a)} 新增 ${a.id}`,
      });
    }
  }
  removed.forEach((r, j) => {
    if (!usedRemoved.has(j)) {
      moves.push({
        type: 'remove',
        id: r.id,
        from: { kind: r.kind, idx: r.idx },
        label: `${placeLabel(r)} ${r.id} 移出`,
      });
    }
  });
  return { moves, layerMarks, actMark };
}

const steps = computed(() => {
  const evs = props.events || [];
  const out = [];
  let prev = null;
  let actLayer = 0;
  evs.forEach((e) => {
    const layers = layersOf(e);
    const act = actOf(e);
    const diff = diffStates(prev, { layers, act });
    const moves = diff.moves;
    const layerMarks = diff.layerMarks;
    const actMark = diff.actMark;
    if (prev) {
      const layerMove =
        moves.find((m) => m.to && m.to.kind === 'layer') ||
        moves.find((m) => m.from && m.from.kind === 'layer');
      if (layerMove) {
        actLayer = layerMove.to && layerMove.to.kind === 'layer'
          ? layerMove.to.idx
          : layerMove.from.idx;
      }
    }
    out.push({
      time: e.time,
      layers,
      act,
      layerMarks,
      actMark,
      moves,
      mask: e.material_exist_mask,
      actLayer,
    });
    prev = { layers, act };
  });
  return out;
});

const current = computed(() => steps.value[stepIndex.value] || steps.value[0] || {
  time: '', layers: [], act: '', layerMarks: [], actMark: '', moves: [], mask: 0, actLayer: 0,
});

const carriageLayer = computed(
  () => carriageLayerOverride.value ?? current.value.actLayer ?? 0,
);
const carriageY = computed(
  () => (layerCount.value - 1 - carriageLayer.value) * ROW_STEP,
);
const travelMs = computed(() => (speed.value >= 1600 ? 400 : 280));

function cellMark(idx) {
  return current.value.layerMarks?.[idx] || '';
}

const filledCount = computed(
  () => (current.value.layers || []).filter((v) => v).length,
);

function stopTimer() {
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
}

function startTimer() {
  stopTimer();
  timer = setInterval(() => {
    if (stepIndex.value >= steps.value.length - 1) {
      playing.value = false;
      stopTimer();
      return;
    }
    stepIndex.value += 1;
  }, speed.value);
}

function togglePlay() {
  if (!steps.value.length) return;
  if (playing.value) {
    playing.value = false;
    return;
  }
  if (stepIndex.value >= steps.value.length - 1) stepIndex.value = 0;
  playing.value = true;
}

function goTo(idx) {
  if (!steps.value.length) return;
  playing.value = false;
  stepIndex.value = Math.min(Math.max(idx, 0), steps.value.length - 1);
}

function onScrub(ev) {
  const val = Number(ev?.target?.value);
  if (Number.isFinite(val)) goTo(val);
}

function placeKey(place) {
  return place.kind === 'act' ? 'act' : `layer-${place.idx}`;
}

function addHidden(key) {
  if (!hiddenPlaces.value.includes(key)) hiddenPlaces.value = [...hiddenPlaces.value, key];
}

function removeHidden(key) {
  hiddenPlaces.value = hiddenPlaces.value.filter((k) => k !== key);
}

function markLanded(key) {
  if (!landedPlaces.value.includes(key)) landedPlaces.value = [...landedPlaces.value, key];
  setTimeout(() => {
    landedPlaces.value = landedPlaces.value.filter((k) => k !== key);
  }, 650);
}

function placeCenter(rootEl, place) {
  const flyLayer = rootEl.querySelector('.fly-layer');
  if (!flyLayer) return null;
  const flyRect = flyLayer.getBoundingClientRect();
  if (place.kind === 'act') {
    const track = rootEl.querySelector('.carriage-track');
    if (!track) return null;
    const trackRect = track.getBoundingClientRect();
    const layerIdx = carriageLayer.value;
    const cell = rootEl.querySelector(`[data-place="layer-${layerIdx}"]`);
    if (!cell) return null;
    const cellRect = cell.getBoundingClientRect();
    return {
      x: trackRect.left - flyRect.left + trackRect.width / 2,
      y: cellRect.top - flyRect.top + cellRect.height / 2,
    };
  }
  const cell = rootEl.querySelector(`[data-place="layer-${place.idx}"]`);
  if (!cell) return null;
  const r = cell.getBoundingClientRect();
  return { x: r.left - flyRect.left + r.width / 2, y: r.top - flyRect.top + r.height / 2 };
}

function outsideCenter(rootEl, layerIdx) {
  const flyLayer = rootEl.querySelector('.fly-layer');
  if (!flyLayer) return null;
  const flyRect = flyLayer.getBoundingClientRect();
  const track = rootEl.querySelector('.outside-track');
  const cell = rootEl.querySelector(`[data-place="layer-${layerIdx}"]`);
  if (!track || !cell) return null;
  const trackRect = track.getBoundingClientRect();
  const cellRect = cell.getBoundingClientRect();
  return {
    x: trackRect.left - flyRect.left + trackRect.width / 2,
    y: cellRect.top - flyRect.top + cellRect.height / 2,
  };
}

function createTokenEl(flyLayer, bin, pt, cls) {
  const el = document.createElement('div');
  for (const attr of flyLayer.attributes) {
    if (attr.name.startsWith('data-v')) el.setAttribute(attr.name, attr.value);
  }
  el.className = `flying-bin ${cls}`;
  el.textContent = bin;
  el.style.left = `${pt.x - TOKEN_W / 2}px`;
  el.style.top = `${pt.y - TOKEN_H / 2}px`;
  flyLayer.appendChild(el);
  return el;
}

function animateTokenEl(el, fromPt, toPt, dur, mode) {
  const dx = toPt.x - fromPt.x;
  const dy = toPt.y - fromPt.y;
  const mid = `translate(${dx * 0.55}px, ${dy * 0.55 - 14}px)`;
  const end = `translate(${dx}px, ${dy}px)`;
  let keyframes;
  if (mode === 'enter') {
    keyframes = [
      { transform: 'translate(0, 0) scale(0.85)', opacity: 0.25, offset: 0 },
      { transform: `${mid} scale(1.08)`, opacity: 1, offset: 0.55 },
      { transform: `${end} scale(1)`, opacity: 1, offset: 1 },
    ];
  } else if (mode === 'exit') {
    keyframes = [
      { transform: 'translate(0, 0) scale(1)', opacity: 1, offset: 0 },
      { transform: `${mid} scale(1.05)`, opacity: 0.95, offset: 0.55 },
      { transform: `${end} scale(0.85)`, opacity: 0.15, offset: 1 },
    ];
  } else {
    keyframes = [
      { transform: 'translate(0, 0) scale(1)', opacity: 1, offset: 0 },
      { transform: `${mid} scale(1.08)`, opacity: 1, offset: 0.55 },
      { transform: `${end} scale(1)`, opacity: 1, offset: 1 },
    ];
  }
  const anim = el.animate(keyframes, {
    duration: dur,
    easing: 'cubic-bezier(.4,0,.2,1)',
    fill: 'both',
  });
  activeTokens.push({ anim, el });
  return anim.finished
    .catch(() => {})
    .then(() => {
      el.remove();
    });
}

function cancelActiveTokens() {
  for (const { anim, el } of activeTokens) {
    try {
      anim.cancel();
    } catch {
      /* ignore */
    }
    el.remove();
  }
  activeTokens = [];
}

async function animateStep(oldIdx, newIdx) {
  const rootEl = rootRef.value;
  if (!rootEl) return;
  const fromState = steps.value[oldIdx];
  const toState = steps.value[newIdx];
  if (!fromState || !toState) return;
  if (Math.abs(newIdx - oldIdx) !== 1) {
    carriageLayerOverride.value = null;
    return;
  }
  const diff = diffStates(fromState, toState);
  if (!diff.moves.length) {
    carriageLayerOverride.value = null;
    return;
  }
  const flyLayer = rootEl.querySelector('.fly-layer');
  if (!flyLayer) return;
  const seq = ++animSeq;
  cancelActiveTokens();
  hiddenPlaces.value = [];
  landedPlaces.value = [];
  transferring.value = false;
  carriageRider.value = '';
  const prevLayer = prevCarriageLayerForAnim;
  const targetLayer = carriageLayerOverride.value ?? toState.actLayer ?? 0;
  const movedCarriage = prevLayer !== targetLayer;
  const base = speed.value >= 1600 ? 1 : 0.7;
  const travel = travelMs.value;
  const slide = Math.round(440 * base);
  const external = Math.round(540 * base);
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const guard = () => seq === animSeq;

  const jobs = diff.moves.map(async (m, idx) => {
    if (idx > 0) await wait(idx * 100);
    if (!guard()) return;

    if (m.type === 'move' && m.from.kind === 'act' && m.to.kind === 'layer') {
      // 执行机构托着料箱移动到目标层，再推入储位
      addHidden(placeKey(m.to));
      carriageRider.value = m.id;
      transferring.value = true;
      await wait(movedCarriage ? travel : 120);
      if (!guard()) return;
      const fromPt = placeCenter(rootEl, m.from);
      const toPt = placeCenter(rootEl, m.to);
      if (fromPt && toPt) {
        const el = createTokenEl(flyLayer, m.id, fromPt, 'fly');
        carriageRider.value = '';
        await animateTokenEl(el, fromPt, toPt, slide, 'fly');
      }
      if (guard()) {
        carriageRider.value = '';
        removeHidden(placeKey(m.to));
        markLanded(placeKey(m.to));
        transferring.value = false;
      }
      return;
    }

    if (m.type === 'move' && m.from.kind === 'layer' && m.to.kind === 'act') {
      // 执行机构移动到目标层，从储位取走料箱托住
      addHidden('act');
      transferring.value = true;
      const fromPt = placeCenter(rootEl, m.from);
      const toPt = placeCenter(rootEl, m.to);
      let parked = null;
      if (fromPt) parked = createTokenEl(flyLayer, m.id, fromPt, 'parked');
      await wait(movedCarriage ? travel : 120);
      if (!guard()) {
        parked?.remove();
        return;
      }
      if (parked && fromPt && toPt) {
        await animateTokenEl(parked, fromPt, toPt, slide, 'fly');
      } else {
        parked?.remove();
      }
      if (guard()) {
        removeHidden('act');
        markLanded('act');
        transferring.value = false;
      }
      return;
    }

    if (m.type === 'move') {
      // 储位层之间移动
      addHidden(placeKey(m.to));
      const fromPt = placeCenter(rootEl, m.from);
      const toPt = placeCenter(rootEl, m.to);
      if (fromPt && toPt) {
        const el = createTokenEl(flyLayer, m.id, fromPt, 'fly');
        await animateTokenEl(el, fromPt, toPt, slide, 'fly');
      }
      if (guard()) {
        removeHidden(placeKey(m.to));
        markLanded(placeKey(m.to));
      }
      return;
    }

    if (m.type === 'add') {
      // 外部料箱移入（从右侧外部通道进入）
      const destKey = placeKey(m.to);
      const rowLayer = m.to.kind === 'act' ? (toState.actLayer ?? 0) : m.to.idx;
      const fromPt = outsideCenter(rootEl, rowLayer);
      const toPt = placeCenter(rootEl, m.to);
      addHidden(destKey);
      if (fromPt && toPt) {
        const el = createTokenEl(flyLayer, m.id, fromPt, 'enter');
        await animateTokenEl(el, fromPt, toPt, external, 'enter');
      }
      if (guard()) {
        removeHidden(destKey);
        markLanded(destKey);
      }
      return;
    }

    if (m.type === 'remove') {
      // 外部料箱移出（从当前位置移向右侧外部通道）
      const rowLayer = m.from.kind === 'act' ? (fromState.actLayer ?? 0) : m.from.idx;
      const fromPt = placeCenter(rootEl, m.from);
      const toPt = outsideCenter(rootEl, rowLayer);
      if (fromPt && toPt) {
        const el = createTokenEl(flyLayer, m.id, fromPt, 'exit');
        await animateTokenEl(el, fromPt, toPt, external, 'exit');
      }
    }
  });

  await Promise.all(jobs);
  if (seq === animSeq) {
    transferring.value = false;
    carriageRider.value = '';
  }
}

watch(playing, (v) => {
  if (v) startTimer();
  else stopTimer();
});
watch(speed, () => {
  if (playing.value) startTimer();
});
watch(
  () => props.events,
  () => {
    playing.value = false;
    stopTimer();
    if (stepIndex.value !== 0) {
      skipAnimate = true;
      setTimeout(() => { skipAnimate = false; }, 0);
    }
    stepIndex.value = 0;
    cancelActiveTokens();
    hiddenPlaces.value = [];
    landedPlaces.value = [];
    transferring.value = false;
    carriageRider.value = '';
    carriageLayerOverride.value = null;
  },
);
function backwardLayerOverride(oldIdx, newIdx) {
  if (newIdx > oldIdx) return null;
  const fromState = steps.value[oldIdx];
  const toState = steps.value[newIdx];
  if (!fromState || !toState || Math.abs(newIdx - oldIdx) !== 1) return null;
  const diff = diffStates(fromState, toState);
  const actMove = diff.moves.find(
    (m) => m.type === 'move' && (m.from.kind === 'act' || m.to.kind === 'act'),
  );
  if (!actMove) return null;
  const layerPlace = actMove.from.kind === 'layer'
    ? actMove.from
    : actMove.to.kind === 'layer'
      ? actMove.to
      : null;
  return layerPlace ? layerPlace.idx : null;
}

watch(
  stepIndex,
  (newIdx, oldIdx) => {
    if (skipAnimate || newIdx === oldIdx) return;
    prevCarriageLayerForAnim = carriageLayerOverride.value ?? steps.value[oldIdx]?.actLayer ?? 0;
    carriageLayerOverride.value = backwardLayerOverride(oldIdx, newIdx);
  },
  { flush: 'sync' },
);
watch(
  stepIndex,
  async (newIdx, oldIdx) => {
    await nextTick();
    const rail = railRef.value;
    if (rail) {
      const active = rail.querySelector('.rail-step.active');
      if (active && active.scrollIntoView) {
        active.scrollIntoView({ block: 'nearest', inline: 'center', behavior: 'smooth' });
      }
    }
    if (skipAnimate) {
      skipAnimate = false;
      return;
    }
    if (newIdx === oldIdx) return;
    animateStep(oldIdx, newIdx);
  },
  { flush: 'post' },
);
onBeforeUnmount(() => {
  stopTimer();
  cancelActiveTokens();
  animSeq += 1;
});
</script>

<style scoped>
.storage-player {
  margin-top: 4px;
}
.flow-empty {
  font-size: 13px;
  color: var(--n-text-color-3);
}
.player-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.player-controls {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}
.ctrl-btn {
  height: 28px;
  padding: 0 10px;
  border-radius: 4px;
  border: 1px solid var(--n-border-color, #e0e0e0);
  background: var(--n-color-embedded);
  color: var(--n-text-color-2, inherit);
  font-size: 12px;
  cursor: pointer;
  transition: border-color 0.2s, background 0.2s;
}
.ctrl-btn:hover:not(:disabled) {
  border-color: #2080f0;
  color: #2080f0;
}
.ctrl-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.ctrl-btn.primary {
  border-color: #2080f0;
  background: #2080f0;
  color: #fff;
  min-width: 74px;
}
.ctrl-btn.primary:hover {
  border-color: #3a8ee6;
  background: #3a8ee6;
  color: #fff;
}
.player-speed {
  display: flex;
  align-items: center;
  gap: 4px;
}
.speed-label {
  font-size: 12px;
  color: var(--n-text-color-3);
}
.speed-btn {
  height: 24px;
  padding: 0 8px;
  border-radius: 4px;
  border: 1px solid var(--n-border-color, #e0e0e0);
  background: transparent;
  color: var(--n-text-color-2, inherit);
  font-size: 12px;
  cursor: pointer;
}
.speed-btn.on {
  border-color: #2080f0;
  color: #2080f0;
  background: rgba(32, 128, 240, 0.08);
}
.player-progress-text {
  margin-left: auto;
  font-size: 12px;
  color: var(--n-text-color-3);
  font-variant-numeric: tabular-nums;
}
.player-stage {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
  padding: 12px;
  border: 1px solid var(--n-border-color, #e0e0e0);
  border-radius: 8px;
  background: var(--n-color-embedded);
}
.rack-grid {
  position: relative;
  display: grid;
  grid-template-columns: 200px 140px 64px;
  grid-auto-rows: 30px;
  row-gap: 4px;
  column-gap: 12px;
  flex-shrink: 0;
}
.rack-cell {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  height: 30px;
  padding: 0 8px;
  border-radius: 4px;
  border: 1px dashed var(--n-border-color, #e0e0e0);
  font-size: 12px;
  line-height: 1;
  background: transparent;
  transition: border-color 0.25s, background 0.25s;
  box-sizing: border-box;
}
.carriage-track {
  grid-column: 2;
  position: relative;
}
.outside-track {
  grid-column: 3;
  position: relative;
}
.outside-lane {
  position: absolute;
  inset: 5px 4px;
  border: 1px dashed var(--n-border-color, #d8d8d8);
  border-radius: 6px;
  background: repeating-linear-gradient(
    -45deg,
    rgba(128, 128, 128, 0.05) 0 6px,
    transparent 6px 12px
  );
}
.outside-label {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  writing-mode: vertical-rl;
  letter-spacing: 6px;
  font-size: 12px;
  color: var(--n-text-color-3);
  user-select: none;
}
.rail-line {
  position: absolute;
  top: 2px;
  bottom: 2px;
  left: 50%;
  width: 2px;
  margin-left: -1px;
  border-radius: 1px;
  background: repeating-linear-gradient(
    to bottom,
    var(--n-border-color, #d8d8d8) 0 4px,
    transparent 4px 8px
  );
  opacity: 0.8;
}
.carriage {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  height: 30px;
  padding: 0 8px;
  border-radius: 4px;
  border: 1px solid #2080f0;
  background: var(--n-color-embedded, #fff);
  font-size: 12px;
  line-height: 1;
  box-sizing: border-box;
  z-index: 2;
  box-shadow: 0 2px 6px rgba(32, 128, 240, 0.18);
  transition: transform 0.45s cubic-bezier(.4, 0, .2, 1), box-shadow 0.25s, background 0.25s, border-color 0.25s;
}
.carriage .cell-label {
  color: var(--n-text-color-3);
  flex-shrink: 0;
}
.carriage .cell-bin {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  color: var(--n-text-color-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.carriage.filled {
  border-color: #2080f0;
  background: rgba(32, 128, 240, 0.08);
}
.carriage.filled .cell-bin {
  color: var(--n-text-color-1, var(--n-text-color));
  font-weight: 600;
}
.carriage.added {
  border-color: #18a058;
  background: rgba(24, 160, 88, 0.14);
}
.carriage.removed {
  border-color: #d03050;
  border-style: dashed;
  background: rgba(208, 48, 80, 0.1);
}
.carriage.changed {
  border-color: #f0a020;
  background: rgba(240, 160, 32, 0.14);
}
.carriage.carrying {
  border-style: solid;
  border-color: #2080f0;
  background: rgba(32, 128, 240, 0.1);
  box-shadow: 0 0 0 4px rgba(32, 128, 240, 0.16), 0 2px 8px rgba(32, 128, 240, 0.25);
}
.carriage.transferring {
  box-shadow: 0 0 0 4px rgba(32, 128, 240, 0.18), 0 2px 8px rgba(32, 128, 240, 0.25);
}
.carriage.arriving .cell-bin {
  opacity: 0;
}
.rack-cell.arriving .cell-bin {
  opacity: 0;
}
.rack-cell.landed,
.carriage.landed {
  animation: storage-land 0.6s ease;
}
@keyframes storage-land {
  0% {
    box-shadow: 0 0 0 0 rgba(24, 160, 88, 0.55);
  }
  100% {
    box-shadow: 0 0 0 10px rgba(24, 160, 88, 0);
  }
}
.fly-layer {
  position: absolute;
  inset: 0;
  z-index: 4;
  pointer-events: none;
}
.flying-bin {
  position: absolute;
  width: 76px;
  height: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 5px;
  border: 1px solid #2080f0;
  background: #2080f0;
  color: #fff;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  box-shadow: 0 4px 12px rgba(32, 128, 240, 0.35);
  will-change: transform, opacity;
}
.flying-bin.enter {
  background: #18a058;
  border-color: #18a058;
  box-shadow: 0 4px 12px rgba(24, 160, 88, 0.35);
}
.flying-bin.exit {
  background: #d03050;
  border-color: #d03050;
  box-shadow: 0 4px 12px rgba(208, 48, 80, 0.35);
}
.flying-bin.parked {
  background: rgba(32, 128, 240, 0.14);
  border-color: #2080f0;
  color: #2080f0;
  box-shadow: 0 0 0 3px rgba(32, 128, 240, 0.12);
}
.rack-cell .cell-label {
  color: var(--n-text-color-3);
  flex-shrink: 0;
}
.rack-cell .cell-bin {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  color: var(--n-text-color-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rack-cell.filled {
  border-style: solid;
  border-color: #2080f0;
  background: rgba(32, 128, 240, 0.08);
}
.rack-cell.filled .cell-bin {
  color: var(--n-text-color-1, var(--n-text-color));
  font-weight: 600;
}
.rack-cell.added {
  border-color: #18a058;
  background: rgba(24, 160, 88, 0.16);
}
.rack-cell.removed {
  border-color: #d03050;
  border-style: dashed;
  background: rgba(208, 48, 80, 0.12);
}
.rack-cell.changed {
  border-color: #f0a020;
  background: rgba(240, 160, 32, 0.16);
}
.stage-info {
  flex: 1;
  min-width: 220px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.stage-time {
  display: flex;
  align-items: baseline;
  gap: 8px;
}
.stage-time strong {
  font-size: 20px;
  font-variant-numeric: tabular-nums;
}
.stage-date {
  font-size: 12px;
  color: var(--n-text-color-3);
}
.stage-block-title {
  font-size: 12px;
  color: var(--n-text-color-3);
  margin-bottom: 4px;
}
.stage-moves {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}
.flow-change {
  font-size: 13px;
  line-height: 1.4;
  padding: 3px 8px;
  border-radius: 4px;
  word-break: break-all;
}
.flow-change.move {
  color: #2080f0;
  background: rgba(32, 128, 240, 0.1);
}
.flow-change.add {
  color: #18a058;
  background: rgba(24, 160, 88, 0.12);
}
.flow-change.remove {
  color: #d03050;
  background: rgba(208, 48, 80, 0.1);
}
.flow-change.init {
  color: var(--n-text-color-3);
  padding-left: 0;
}
.stage-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: var(--n-text-color-3);
}
.scrub-row {
  display: flex;
  align-items: center;
  margin-top: 12px;
}
.scrub-range {
  width: 100%;
  accent-color: #2080f0;
  cursor: pointer;
}
.step-rail {
  display: flex;
  gap: 6px;
  overflow-x: auto;
  padding: 4px 0 6px;
}
.rail-step {
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  min-width: 96px;
  max-width: 170px;
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid var(--n-border-color, #e0e0e0);
  background: var(--n-color-embedded);
  color: var(--n-text-color-2, inherit);
  text-align: left;
  font-size: 11px;
  cursor: pointer;
  transition: border-color 0.2s, background 0.2s;
}
.rail-step:hover {
  border-color: #2080f0;
}
.rail-step.active {
  border-color: #2080f0;
  background: rgba(32, 128, 240, 0.1);
}
.rail-idx {
  font-size: 10px;
  color: var(--n-text-color-3);
}
.rail-time {
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.rail-desc {
  color: var(--n-text-color-3);
  line-height: 1.35;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.rail-step.active .rail-desc {
  color: var(--n-text-color-2, inherit);
}
.flow-legend {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 4px;
  font-size: 12px;
  color: var(--n-text-color-3);
}
.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.legend-item::before {
  content: '';
  width: 10px;
  height: 10px;
  border-radius: 2px;
  border: 1px solid transparent;
}
.legend-item.added::before {
  border-color: #18a058;
  background: rgba(24, 160, 88, 0.16);
}
.legend-item.removed::before {
  border-color: #d03050;
  border-style: dashed;
  background: rgba(208, 48, 80, 0.12);
}
.legend-item.changed::before {
  border-color: #f0a020;
  background: rgba(240, 160, 32, 0.16);
}
.flow-tip {
  margin-left: auto;
}
</style>