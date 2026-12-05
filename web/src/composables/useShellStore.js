/**
 * 全局终端会话状态
 * - 管理页 (/shell): 显示全部会话
 * - 浮窗 (ShellPanel): 只显示本窗口创建的会话
 *
 * 窗口归属：每个 tab 生成唯一 winId，创建的会话记录在 sessionStorage
 * 刷新页面后 winId 不变（同一 tab），可认领自己的会话
 */
import { ref } from 'vue';

// 窗口唯一 ID — 同一 tab 内刷新保持不变（sessionStorage）
const _storKey = 'webshell_win_id';
let _winId = sessionStorage.getItem(_storKey);
if (!_winId) {
  _winId = Math.random().toString(36).slice(2, 8);
  sessionStorage.setItem(_storKey, _winId);
}

// 本窗口关联的会话 ID 集合（刷新后从 sessionStorage 恢复）
const _myIdsKey = 'webshell_my_ids';
function _loadMyIds() {
  try { return new Set(JSON.parse(sessionStorage.getItem(_myIdsKey)) || []); } catch { return new Set(); }
}
function _saveMyIds() {
  try { sessionStorage.setItem(_myIdsKey, JSON.stringify([..._myIds])); } catch { /* */ }
}
const _myIds = _loadMyIds();

// 模块级状态 — 所有组件共享同一份
const sessions = ref([]);
const activeId = ref(null);
const panelOpen = ref(false);
const enabled = ref(true);
const allowed = ref(true);  // 当前设备是否在 webshell.allowed_hosts 内
const lastError = ref('');
let _creating = false;
let _monitorWs = null;
let _statusChecked = false;
let _restorePromise = null;
let _restoredAt = 0;
let _reconnectTimer = null;
let _reconnectDelay = 1000;  // 指数退避
const MAX_RECONNECT_DELAY = 15000;

function _filterMine(list) {
  return list.filter(s => _myIds.has(s.id));
}

/** 当前选中会话失效时，回退到本窗口第一个会话 */
function _ensureActive() {
  const mine = _filterMine(sessions.value);
  if (!activeId.value || !mine.some(s => s.id === activeId.value)) {
    activeId.value = mine.length > 0 ? mine[0].id : null;
  }
}

function _mapSession(s, oldMap) {
  return {
    id: s.session_id,
    connected: s.connected || false,
    alive: s.alive,
    client: s.client || '',
    created: s.created || null,
    pid: s.pid || null,
    _win: oldMap[s.session_id]?._win || (_myIds.has(s.session_id) ? _winId : ''),
  };
}

export function useShellStore() {
  // ---- 监控 WebSocket — 指数退避重连 ----
  function _connectMonitor() {
    if (!enabled.value) return;
    if (_monitorWs && (_monitorWs.readyState === WebSocket.OPEN || _monitorWs.readyState === WebSocket.CONNECTING)) return;
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    _monitorWs = new WebSocket(`${proto}://${location.host}/ws/shell-monitor`);
    _monitorWs.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type !== 'sessions') return;
        const oldMap = {};
        for (const s of sessions.value) oldMap[s.id] = s;
        const newList = (msg.sessions || []).map(s => _mapSession(s, oldMap));
        // 补回本地已创建但后端广播还没来得及包含的
        for (const sid of _myIds) {
          if (!newList.find(s => s.id === sid) && oldMap[sid]) {
            newList.push({ ...oldMap[sid], connected: false });
          }
        }
        sessions.value = newList;
        _ensureActive();
      } catch { /* 忽略非 JSON 消息 */ }
    };
    _monitorWs.onopen = () => {
      _reconnectDelay = 1000;
    };
    _monitorWs.onclose = () => {
      _monitorWs = null;
      if (!enabled.value) return;
      if (_reconnectTimer) clearTimeout(_reconnectTimer);
      _reconnectTimer = setTimeout(() => {
        _connectMonitor();
        _reconnectDelay = Math.min(_reconnectDelay * 1.5, MAX_RECONNECT_DELAY);
      }, _reconnectDelay);
    };
  }

  async function checkEnabled() {
    if (_statusChecked) return;
    try {
      const resp = await fetch('/api/shell/status');
      const data = await resp.json();
      // allowed 缺失时（旧后端）按允许处理
      allowed.value = data.allowed !== false;
      enabled.value = data.enabled === true && allowed.value;
    } catch {
      enabled.value = false;
    }
    _statusChecked = true;
  }

  async function restore(force = false) {
    if (!enabled.value) return;
    if (_restorePromise) return _restorePromise;
    if (!force && Date.now() - _restoredAt < 1000) return;

    _restorePromise = (async () => {
      // 从后端获取全量会话，仅用于显示，不篡改别人的 _myIds
      try {
        const resp = await fetch('/api/shell/sessions');
        if (!resp.ok) return;
        const data = await resp.json();
        const oldMap = {};
        for (const s of sessions.value) oldMap[s.id] = s;
        sessions.value = (data.sessions || []).map(s => _mapSession(s, oldMap));
        // 清理本地无主会话：_myIds 中的 ID 若在后端已不存在，移除
        const serverIds = new Set((data.sessions || []).map(s => s.session_id));
        let changed = false;
        for (const sid of [..._myIds]) {
          if (!serverIds.has(sid)) { _myIds.delete(sid); changed = true; }
        }
        if (changed) { _saveMyIds(); _ensureActive(); }
      } catch { /* 离线时保留现有列表 */ }
      _restoredAt = Date.now();
      _connectMonitor();
    })();

    try {
      await _restorePromise;
    } finally {
      _restorePromise = null;
    }
  }

  // ---- 创建（标记为本窗口所有，持久化到 sessionStorage） ----
  async function create() {
    if (!enabled.value || _creating) return null;
    _creating = true;
    try {
      const resp = await fetch('/api/shell/sessions', { method: 'POST' });
      if (!resp.ok) {
        let detail = '';
        try { detail = (await resp.json()).detail || ''; } catch { /* 非 JSON */ }
        lastError.value = detail || `创建终端失败（HTTP ${resp.status}）`;
        return null;
      }
      const data = await resp.json();
      _myIds.add(data.session_id);
      _saveMyIds();
      // 监控广播可能先于这里到达，此时列表里已有该会话但 _win 为空，需要补上归属
      const existing = sessions.value.find(x => x.id === data.session_id);
      if (existing) {
        existing._win = _winId;
        existing.alive = true;
      } else {
        sessions.value.push({
          id: data.session_id, connected: false, alive: true, client: '',
          created: Date.now() / 1000, pid: null, _win: _winId,
        });
      }
      activeId.value = data.session_id;
      panelOpen.value = true;
      _connectMonitor();
      return data.session_id;
    } catch {
      lastError.value = '创建终端失败：无法连接后端';
      return null;
    } finally { _creating = false; }
  }

  // ---- 删除（终止服务端 PTY，所有窗口都会断开） ----
  async function remove(sid) {
    sessions.value = sessions.value.filter(s => s.id !== sid);
    _myIds.delete(sid);
    _saveMyIds();
    if (activeId.value === sid) {
      const mine = _filterMine(sessions.value);
      activeId.value = mine.length > 0 ? mine[0].id : null;
    }
    fetch(`/api/shell/sessions/${sid}`, { method: 'DELETE' }).catch(() => {});
  }

  /** 打开并聚焦某个会话；非本窗口的会话会被收编到当前窗口 */
  function activate(sid) {
    if (!_myIds.has(sid)) {
      _myIds.add(sid);
      _saveMyIds();
    }
    const s = sessions.value.find(x => x.id === sid);
    if (s) s._win = _winId;
    activeId.value = sid;
    panelOpen.value = true;
    _connectMonitor();
  }

  function updateStatus(sid, status) {
    const s = sessions.value.find(s => s.id === sid);
    if (s) s.connected = status.connected && !status.denied;
  }

  function open() {
    panelOpen.value = true;
    _ensureActive();
    _connectMonitor();
  }

  function close() {
    panelOpen.value = false;
  }

  async function toggle() {
    if (!panelOpen.value) {
      open();
      let mine = _filterMine(sessions.value);
      if (mine.length === 0 && !_creating) {
        await create();
        mine = _filterMine(sessions.value);
      }
      if (mine.length > 0 && !mine.some(s => s.id === activeId.value)) {
        activeId.value = mine[0].id;
      }
    } else {
      close();
    }
  }

  function clearError() { lastError.value = ''; }

  return {
    sessions, activeId, panelOpen, enabled, allowed, lastError,
    winId: _winId,
    restore, checkEnabled, create, remove, activate, updateStatus,
    open, close, toggle, clearError,
  };
}