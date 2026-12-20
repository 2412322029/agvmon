<script setup>
import {
  NAutoComplete, NButton, NCard, NCheckbox, NCollapse, NCollapseItem, NDataTable,
  NDivider, NForm, NFormItem, NInput,
  NModal, NPopconfirm, NPagination, NRadioButton, NRadioGroup, NSelect, NSpace, NSpin, NTabPane,
  NTabs, NTag, NText, useMessage
} from 'naive-ui';
import { computed, h, ref, shallowRef, watch } from 'vue';
import AGVProtocolParser from './AGVProtocolParser.js';
import RcdLogView from './RcdLogView.vue';
import EvtSensLogView from './EvtSensLogView.vue';
import WpaLogView from './WpaLogView.vue';
import HkMapView from './HkMapView.vue';
import {
  deleteLaserFile,
  deleteMapFile,
  laserFiles,
  loadLaserFiles,
  loadMapFiles,
  mapFiles,
  uploadLaserFile,
  uploadMapFile,
} from '@/composables/hkFiles';
import {
  deleteRcdFile,
  loadRcdFiles,
  rcdFiles,
  uploadRcdFile,
} from '@/composables/rcdFiles';

const message = useMessage();
const apiBase = '/api/log_parser';
const agvParser = new AGVProtocolParser();

// ── URL hash 同步（刷新保持当前 tab）─────────────────────────────────
import { useRoute, useRouter } from 'vue-router';
const route = useRoute();
const router = useRouter();

function parseHash() {
  const h = (route.hash || '#agv-download').replace('#', '');
  const [main, ...sub] = h.split('-');
  return { main: main || 'agv', sub: sub.join('-') || '' };
}
function updateHash(main, sub) {
  const h = sub ? `#${main}-${sub}` : `#${main}`;
  if (route.hash !== h) router.replace({ hash: h });
}

const { main: initMainRaw, sub: initSub } = parseHash();
const legacyWcsLogbak = initMainRaw === 'wcs' && initSub === 'logbak';
const initMain = initMainRaw === 'clean' ? 'files' : legacyWcsLogbak ? 'files' : initMainRaw;
const mainTab = ref(['agv', 'wcs', 'hk', 'files'].includes(initMain) ? initMain : 'agv');
const agvTab = ref(initMain === 'agv' && ['download', 'rcd', 'evt_sens', 'wpa'].includes(initSub) ? initSub : 'download');
const wcsTab = ref(initMain === 'wcs' && initSub === 'remote' ? 'remote' : 'local');
const wcsRemoteSubTab = ref(initMain === 'wcs' && initSub === 'logbak' ? 'logbak' : 'default');
const fileCategory = ref(
  legacyWcsLogbak ? 'logbak'
    : initSub === 'rcd' ? 'rcdlog'
      : ['agvlog', 'tdcl', 'evt', 'lidar', 'sens', 'slam_log', 'wpa',
         'wcslog', 'logbak', 'rcdlog', 'hkmap', 'hklaser'].includes(initSub) ? initSub : 'agvlog'
);

watch(mainTab, (v) => {
  if (v === 'agv') updateHash('agv', agvTab.value);
  else if (v === 'wcs') updateHash('wcs', wcsTab.value);
  else if (v === 'hk') updateHash('hk', '');
  else updateHash('files', fileCategory.value);
  if (v === 'files') loadFileManager();
});
watch(agvTab, (v) => { if (mainTab.value === 'agv') updateHash('agv', v); });
watch(wcsTab, (v) => { if (mainTab.value === 'wcs') updateHash('wcs', v); });
watch(fileCategory, (v) => { if (mainTab.value === 'files') updateHash('files', v); });

// ── AGV Logs state ────────────────────────────────────────────────────
const agvLocalFiles = ref([]);
const agvLocalLoading = ref(false);
const agvDownloading = ref(false);
const agvDownloadLogs = ref([]);
const agvDownloadFiles = ref([]);
const agvForm = ref({ ip_or_carid: '', log_type: 'agv' });
const agvRemoteFiles = ref([]);
const agvRemoteLoading = ref(false);
const agvSelectedFiles = ref([]);

// ── AGV 车载日志类型（远程目录 → 服务端类型目录）────────────────────────
const AGV_LOG_TYPE_FALLBACK = [
  { key: 'agv', label: 'AGV', desc: 'AGV任务执行流程日志（主控 carServer）', remote_dir: '/mnt/agv_log' },
  { key: 'tdcl', label: 'TDCL', desc: '上镜头不识别的图像信息', remote_dir: '/mnt/tdcl' },
  { key: 'evt', label: 'evt', desc: '事件日志（任务与告警事件）', remote_dir: '/mnt/evt' },
  { key: 'rcd', label: 'rcd', desc: '传感器、算法输入输出帧率日志与实时运行信息', remote_dir: '/mnt/rcd' },
  { key: 'lidar', label: 'lidar', desc: '轮廓激光、导航激光日志', remote_dir: '/mnt/lidar' },
  { key: 'sens', label: 'SENS', desc: '感知库、识别库输入输出日志', remote_dir: '/mnt/sens' },
  { key: 'slam_log', label: 'SLAM_LOG', desc: 'Slam 定位库日志', remote_dir: '/mnt/llc_log' },
  { key: 'wpa', label: 'WPA', desc: 'wifi 网络信息', remote_dir: '/mnt/wpa' },
];
const AGV_LOG_CATEGORY_TO_TYPE = {
  agvlog: 'agv', tdcl: 'tdcl', evt: 'evt',
  lidar: 'lidar', sens: 'sens', slam_log: 'slam_log', wpa: 'wpa',
};

function normalizeAgvLogTypes(list) {
  return (list || []).map((t) => ({
    file_count: 0,
    total_size: 0,
    total_size_str: '0.00 B',
    ...t,
    category: t.key === 'agv' ? 'agvlog' : t.key,
  }));
}

const agvLogTypes = ref(normalizeAgvLogTypes(AGV_LOG_TYPE_FALLBACK));
const currentAgvType = computed(
  () => agvLogTypes.value.find((t) => t.key === agvForm.value.log_type)
    || agvLogTypes.value.find((t) => t.key === 'agv')
);
const agvLogTypeSelectOptions = computed(() =>
  agvLogTypes.value.map((t) => ({ label: `${t.label}（${t.remote_dir}）`, value: t.key }))
);
const agvLocalTypeFiles = ref([]);
const agvLocalTypeLoading = ref(false);

async function loadAgvLogTypes() {
  try {
    const res = await fetch(`${apiBase}/agv_log_types`);
    if (!res.ok) throw new Error('请求失败');
    agvLogTypes.value = normalizeAgvLogTypes(await res.json());
  } catch (e) { /* 保留兜底列表 */ }
}

async function loadAgvLocalTypeFiles() {
  const logType = agvForm.value.log_type;
  agvLocalTypeLoading.value = true;
  try {
    const res = await fetch(`${apiBase}/agv_logs/types/${encodeURIComponent(logType)}/files`);
    if (!res.ok) throw new Error('请求失败');
    const data = await res.json();
    if (agvForm.value.log_type === logType) agvLocalTypeFiles.value = data || [];
  } catch (e) {
    message.error('加载服务器日志列表失败');
  } finally {
    agvLocalTypeLoading.value = false;
  }
}

function downloadAgvTypeFile(row) {
  const url = `${apiBase}/agv_logs/types/${encodeURIComponent(agvForm.value.log_type)}/download?filename=${encodeURIComponent(row.filename)}`;
  triggerBrowserDownload(url, row.filename);
}

function triggerBrowserDownload(url, filename) {
  const a = document.createElement('a');
  a.href = url;
  if (filename) a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

const agvTypeFileColumns = computed(() => [
  { title: '文件名', key: 'filename', ellipsis: { tooltip: true } },
  { title: '大小', key: 'size_str', width: 100 },
  { title: '修改时间', key: 'mtime', width: 180 },
  {
    title: '操作', key: 'actions', width: 80,
    render: (row) => h(NButton, {
      size: 'tiny', secondary: true, onClick: () => downloadAgvTypeFile(row),
    }, { default: () => '下载' }),
  },
]);

// ── PIO 分析 state ────────────────────────────────────────────────────
const pioResult = ref(null);
const pioLoading = ref(false);
const pioDetailModal = ref(false);
const pioCurrentGroup = ref(null);
const pioSource = ref('remote');
const pioInfoMap = ['正常状态', '上仓位', '下仓位', '上料请求', '下料请求', '滚动信号', '完成信号', 'tray盘大小'];

// ── WCS Logs state ────────────────────────────────────────────────────
const wcsFiles = ref([]);
const wcsFilesLoading = ref(false);
// 解析结果用浅响应式：日志动辄数万行，深层 proxy 会明显拖慢渲染
const wcsParseResult = shallowRef(null);
const wcsParsing = ref(false);
const wcsForm = ref({ filenames: [], shortcode: '', trayid: '', taskid: '', device_type: '' });
const deviceTypeOptions = ['Detector', 'Rotate', 'Pallet', 'Cargo', 'Lift', 'Door'];
const wcsDetailModal = ref(false);
const wcsDetailRow = ref(null);
const wcsDetailReq = ref(null);
const wcsDetailResp = ref(null);
const wcsDetailLiftReq = ref(null);   // Lift 电梯报文（AB66）请求解析
const wcsDetailLiftResp = ref(null);  // Lift 电梯报文（AB66）应答解析
const wcsDetailCollapse = ref(['resp']);
const wcsResultTab = ref('');

// ── WCS Remote state ───────────────────────────────────────────────────
const wcsRemoteFiles = ref([]);
const wcsRemoteLoading = ref(false);
const wcsRemotePage = ref(1);
const wcsRemotePageSize = ref(20);
const wcsRemoteTotal = ref(0);
const wcsRemoteSearch = ref('');
const wcsDownloading = ref(false);
const wcsDownloadLogs = ref([]);
const wcsDownloadFiles = ref([]);
const wcsSelectAll = ref(false);
const wcsProgress = ref({ filename: '', percentage: 0, downloaded_str: '', total_str: '' });

// log_bak remote (same download pipeline, separate list state)
const bakRemoteFiles = ref([]);
const bakRemoteLoading = ref(false);
const bakRemotePage = ref(1);
const bakRemotePageSize = ref(9);
const bakRemoteTotal = ref(0);
const bakRemoteSearch = ref('');
const bakSelectAll = ref(false);
const bakProgress = ref({ filename: '', percentage: 0, downloaded_str: '', total_str: '' });

// ── log_bak 本地解压 ─────────────────────────────────────────────────
const extractingFile = ref(null);       // currently extracting filename
const extractingLogs = ref([]);         // SSE log lines
const extractingProgress = ref({ current: 0, total: 0, percentage: 0 });

async function extractLogbak(filename) {
  extractingFile.value = filename;
  extractingLogs.value = [];
  extractingProgress.value = { current: 0, total: 0, percentage: 0 };
  const addLog = (text, type = 'info') => extractingLogs.value.push({ text, type, time: Date.now() });

  try {
    const res = await fetch(`${apiBase}/wcs_logs/logbak/extract`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(filename),
    });

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n\n');
      buffer = lines.pop();

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const event = JSON.parse(line.slice(6));
          if (event.type === 'status') {
            addLog(event.message);
            extractingProgress.value.total = event.total || 0;
          } else if (event.type === 'progress') {
            addLog(event.message, 'progress');
            extractingProgress.value = {
              current: event.current,
              total: event.total,
              percentage: event.percentage,
            };
          } else if (event.type === 'done') {
            addLog(event.message || `完成，共 ${event.count} 个文件`, 'success');
            message.success(`解压完成: ${event.count} 个文件 → wcslog/`);
            loadWcsFiles();
            loadCleanUsage();
            if (fileCategory.value === 'logbak') loadFileManager();
          } else if (event.type === 'error') {
            addLog(event.message, 'error');
            message.error(event.message);
          }
        } catch (e) { /* ignore parse errors */ }
      }
    }
  } catch (e) {
    message.error('解压请求失败: ' + e.message);
  } finally {
    extractingFile.value = null;
  }
}

// ── AGV Local ─────────────────────────────────────────────────────────
async function loadAgvLocalFiles() {
  agvLocalLoading.value = true;
  try {
    const res = await fetch(`${apiBase}/agv_logs`);
    agvLocalFiles.value = await res.json();
  } catch (e) {
    message.error('加载AGV日志列表失败');
  } finally {
    agvLocalLoading.value = false;
  }
}


// ── AGV Remote Files ─────────────────────────────────────────────────
async function loadAgvRemoteFiles() {
  if (!agvForm.value.ip_or_carid) {
    message.warning('请先输入AGV IP或carid');
    return;
  }
  agvRemoteLoading.value = true;
  agvSelectedFiles.value = [];
  try {
    const logType = encodeURIComponent(agvForm.value.log_type);
    const res = await fetch(`${apiBase}/agv_logs/remote_files?log_type=${logType}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(agvForm.value.ip_or_carid),
    });
    const data = await res.json();
    if (res.ok) {
      agvRemoteFiles.value = data.files || [];
      if (!agvRemoteFiles.value.length) message.warning('未找到远程文件');
    } else {
      message.error(data.detail || '获取远程文件列表失败');
    }
  } catch (e) {
    message.error('获取远程文件列表失败: ' + e.message);
  } finally {
    agvRemoteLoading.value = false;
  }
}

// ── AGV Download (SSE) ─────────────────────────────────────────────────
async function downloadAgvLogs() {
  if (!agvForm.value.ip_or_carid) {
    message.warning('请输入AGV IP或carid');
    return;
  }
  if (!agvSelectedFiles.value.length) {
    message.warning('请选择要下载的文件');
    return;
  }
  agvDownloading.value = true;
  agvDownloadLogs.value = [];
  agvDownloadFiles.value = [];

  const filenames = [...agvSelectedFiles.value];

  const addLog = (text, type = 'info') => agvDownloadLogs.value.push({ text, type, time: Date.now() });

  try {
    const res = await fetch(`${apiBase}/agv_logs/download`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ip_or_carid: agvForm.value.ip_or_carid,
        filenames,
        log_type: agvForm.value.log_type,
        count: filenames.length,
      }),
    });

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n\n');
      buffer = lines.pop();

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const event = JSON.parse(line.slice(6));
          if (event.type === 'status') {
            addLog(event.message);
          } else if (event.type === 'progress') {
            addLog(`${event.filename}: ${event.percentage}% (${event.downloaded_str}/${event.total_str})`, 'progress');
          } else if (event.type === 'done') {
            agvDownloadFiles.value = event.files || [];
            addLog(`完成，共下载 ${event.count} 个文件`, 'success');
            message.success(`下载完成: ${event.count} 个文件`);
          } else if (event.type === 'error') {
            addLog(event.message, 'error');
            message.error(event.message);
          }
        } catch (e) { /* ignore parse errors */ }
      }
    }
  } catch (e) {
    message.error('下载请求失败: ' + e.message);
  } finally {
    agvDownloading.value = false;
    await loadAgvLocalTypeFiles();
    await reloadLocalFileLists();
    if (mainTab.value === 'files') loadFileManager();
  }
}

// ── PIO 分析 (SSE) ────────────────────────────────────────────────────
async function runPioAnalysis() {
  if (!agvSelectedFiles.value.length) {
    message.warning('请选择要分析的文件');
    return;
  }
  if (!agvSelectedFiles.value.every(f => f.startsWith('AGV_'))) {
    message.warning('PIO 分析仅支持 AGV_ 开头的 AGV 日志文件');
    return;
  }
  pioLoading.value = true;
  pioResult.value = null;
  agvDownloadLogs.value = [];

  const filenames = [...agvSelectedFiles.value];

  const addLog = (text, type = 'info') => agvDownloadLogs.value.push({ text, type, time: Date.now() });

  const isLocal = pioSource.value === 'local';

  try {
    if (isLocal) {
      addLog('开始本地PIO分析 ...');
      const res = await fetch(`${apiBase}/agv_logs/pio_local`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(filenames),
      });
      const data = await res.json();
      if (res.ok) {
        if (data.pio_groups?.length) {
          pioResult.value = data.pio_groups;
          message.success(`PIO分析完成，共 ${data.count} 组`);
        }
        addLog(`分析完成，共 ${data.count} 组`, 'success');
      } else {
        message.error(data.detail || 'PIO分析失败');
        addLog(data.detail || 'PIO分析失败', 'error');
      }
    } else {
      const res = await fetch(`${apiBase}/agv_logs/pio`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ip_or_carid: agvForm.value.ip_or_carid,
          filenames,
          count: filenames.length,
        }),
      });

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n\n');
        buffer = lines.pop();

        for (const line of lines) {
          if (!line.startsWith('data: ')) continue;
          try {
            const event = JSON.parse(line.slice(6));
            if (event.type === 'status') {
              addLog(event.message);
            } else if (event.type === 'progress') {
              addLog(`${event.filename}: ${event.percentage}%`, 'progress');
            } else if (event.type === 'done') {
              if (event.pio_groups) {
                pioResult.value = event.pio_groups;
                message.success(`PIO分析完成，共 ${event.count} 组`);
              }
              addLog('分析完成', 'success');
            } else if (event.type === 'error') {
              addLog(event.message, 'error');
              message.error(event.message);
            }
          } catch (e) { /* ignore */ }
        }
      }
    }
  } catch (e) {
    message.error('PIO分析请求失败: ' + e.message);
  } finally {
    pioLoading.value = false;
    loadAgvLocalFiles();
  }
}

function formatSize(size) {
  if (!size && size !== 0) return '-';
  for (const unit of ['B', 'KB', 'MB', 'GB']) {
    if (size < 1024) return `${size.toFixed(1)} ${unit}`;
    size /= 1024;
  }
  return `${size.toFixed(1)} TB`;
}

function showPioDetail(group) {
  pioCurrentGroup.value = group;
  pioDetailModal.value = true;
}

function compareBits(resultBin, valueBin) {
  const r = resultBin.padStart(8, '0');
  const v = valueBin.padStart(8, '0');
  const rows = [];
  for (let i = 0; i < 8; i++) {
    const pos = 7 - i;
    rows.push({
      bit: pos,
      name: pioInfoMap[pos],
      result: r[i],
      value: v[i],
      match: r[i] === v[i],
    });
  }
  return rows.reverse();
}

// ── WCS ────────────────────────────────────────────────────────────────
async function loadWcsFiles() {
  wcsFilesLoading.value = true;
  try {
    const res = await fetch(`${apiBase}/wcs_logs/files`);
    if (!res.ok) throw new Error('请求失败');
    wcsFiles.value = await res.json();
  } catch (e) {
    message.error('加载WCS日志文件列表失败');
  } finally {
    wcsFilesLoading.value = false;
  }
}

async function parseWcsLog() {
  if (!wcsForm.value.filenames.length) {
    message.warning('请选择WCS日志文件');
    return;
  }
  wcsParsing.value = true;
  wcsParseResult.value = null;
  _parseCache.clear();
  excludedLines.value = new Set();
  try {
    const body = { filenames: wcsForm.value.filenames };
    if (wcsForm.value.shortcode) body.shortcode = wcsForm.value.shortcode;
    if (wcsForm.value.trayid) body.trayid = wcsForm.value.trayid;
    if (wcsForm.value.taskid) body.taskid = wcsForm.value.taskid;
    if (wcsForm.value.device_type) body.device_type = wcsForm.value.device_type;
    const res = await fetch(`${apiBase}/wcs_logs/batch_parse`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (res.ok) {
      const files = Object.keys(data.results || {});
      if (files.length) wcsResultTab.value = files[0];
      applyWcsResult(data);
      const total = Object.values(data.results || {}).reduce((s, r) => s + (r.count || 0), 0);
      message.success(`解析完成，${files.length} 个文件，共 ${total} 条记录`);
    } else {
      message.error(data.detail || '解析失败');
    }
  } catch (e) {
    message.error('解析请求失败');
  } finally {
    wcsParsing.value = false;
  }
}

// ── WCS Remote (paginated) ─────────────────────────────────────────────
async function loadWcsRemoteFiles() {
  wcsRemoteLoading.value = true;
  try {
    const params = new URLSearchParams({
      page: wcsRemotePage.value,
      page_size: wcsRemotePageSize.value,
    });
    if (wcsRemoteSearch.value) params.set('search', wcsRemoteSearch.value);
    const res = await fetch(`${apiBase}/wcs_logs/remote?${params}`);
    if (!res.ok) throw new Error((await res.json()).detail || '请求失败');
    const data = await res.json();
    wcsRemoteTotal.value = data.total;
    wcsRemoteFiles.value = (data.items || []).map((f, i) => ({ ...f, _checked: false, _idx: i }));
    wcsSelectAll.value = false;
  } catch (e) {
    message.error('加载远程WCS文件列表失败: ' + e.message);
  } finally {
    wcsRemoteLoading.value = false;
  }
}

async function loadBakRemoteFiles() {
  bakRemoteLoading.value = true;
  try {
    const params = new URLSearchParams({
      page: bakRemotePage.value,
      page_size: bakRemotePageSize.value,
    });
    if (bakRemoteSearch.value) params.set('search', bakRemoteSearch.value);
    const res = await fetch(`${apiBase}/wcs_logs/logbak/remote?${params}`);
    if (!res.ok) throw new Error((await res.json()).detail || '请求失败');
    const data = await res.json();
    bakRemoteTotal.value = data.total;
    bakRemoteFiles.value = (data.items || []).map((f, i) => ({ ...f, _checked: false, _idx: i }));
    bakSelectAll.value = false;
  } catch (e) {
    message.error('加载log_bak文件列表失败: ' + e.message);
  } finally {
    bakRemoteLoading.value = false;
  }
}

function toggleWcsSelectAll(val) {
  wcsRemoteFiles.value.forEach(f => f._checked = val);
}

function toggleBakSelectAll(val) {
  bakRemoteFiles.value.forEach(f => f._checked = val);
}

function onWcsCheckChange() {
  const checked = wcsRemoteFiles.value.filter(f => f._checked);
  wcsSelectAll.value = checked.length === wcsRemoteFiles.value.length && wcsRemoteFiles.value.length > 0;
}

function onBakCheckChange() {
  const checked = bakRemoteFiles.value.filter(f => f._checked);
  bakSelectAll.value = checked.length === bakRemoteFiles.value.length && bakRemoteFiles.value.length > 0;
}

function onWcsRemotePageChange(page) {
  wcsRemotePage.value = page;
  loadWcsRemoteFiles();
}

function onBakRemotePageChange(page) {
  bakRemotePage.value = page;
  loadBakRemoteFiles();
}

async function downloadWcsLogs() {
  const isBak = wcsRemoteSubTab.value === 'logbak';
  const files = isBak ? bakRemoteFiles.value : wcsRemoteFiles.value;
  const selected = files.filter(f => f._checked);
  if (!selected.length) {
    message.warning('请先选择要下载的文件');
    return;
  }
  wcsDownloading.value = true;
  wcsDownloadLogs.value = [];
  wcsDownloadFiles.value = [];

  const addLog = (text, type = 'info') => wcsDownloadLogs.value.push({ text, type, time: Date.now() });
  const filenames = selected.map(f => f.filename);
  const progressRef = isBak ? bakProgress : wcsProgress;
  progressRef.value = { filename: '', percentage: 0, downloaded_str: '', total_str: '' };

  try {
    const res = await fetch(`${apiBase}/wcs_logs/download`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(filenames),
    });

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n\n');
      buffer = lines.pop();

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const event = JSON.parse(line.slice(6));
          if (event.type === 'status') {
            addLog(event.message);
            progressRef.value.filename = event.filename || progressRef.value.filename;
          } else if (event.type === 'progress') {
            progressRef.value = {
              filename: progressRef.value.filename,
              percentage: event.percentage,
              downloaded_str: event.downloaded_str,
              total_str: event.total_str,
            };
          } else if (event.type === 'done') {
            wcsDownloadFiles.value = event.success || [];
            const msg = `完成，成功 ${event.success?.length || 0} 个`;
            addLog(event.failed?.length ? `${msg}，失败 ${event.failed.length} 个` : msg, 'success');
            message.success(msg);
          } else if (event.type === 'error') {
            addLog(event.message, 'error');
            message.error(event.message);
          }
        } catch (e) { /* ignore parse errors */ }
      }
    }
  } catch (e) {
    message.error('下载请求失败: ' + e.message);
  } finally {
    wcsDownloading.value = false;
    files.forEach(f => f._checked = false);
    if (isBak) {
      bakSelectAll.value = false;
      loadBakRemoteFiles();
    } else {
      wcsSelectAll.value = false;
      loadWcsRemoteFiles();
    }
    loadWcsFiles();
  }
}

// ── 解析缓存 + 共享 hover 提示 (避免 virtual-scroll + NPopover 冲突) ──
const _parseCache = new Map();
function cachedParseAGV(hex) {
  if (!hex) return null;
  if (_parseCache.has(hex)) return _parseCache.get(hex);
  const r = agvParser.parseAGVCommand(hex);
  _parseCache.set(hex, r);
  return r;
}
function cachedParseEQ(hex) {
  if (!hex) return null;
  const key = 'eq:' + hex;
  if (_parseCache.has(key)) return _parseCache.get(key);
  const r = agvParser.parseEQStatus(hex);
  _parseCache.set(key, r);
  return r;
}

// ── 电梯（Lift · AB66 纯轿厢式电梯/模式切换）报文解析 ──────────────
// request/response 中以 AB66 开头的报文按电梯协议解析，多帧粘连自动逐帧扫描
const LIFT_COLOR = '#9254de';

function looksLikeLiftFrame(raw) {
  return typeof raw === 'string' && raw.toUpperCase().includes('AB66');
}
function cachedParseLift(raw) {
  if (!raw) return null;
  const key = 'lift:' + raw;
  if (_parseCache.has(key)) return _parseCache.get(key);
  const r = agvParser.parseElevatorStream(raw);
  _parseCache.set(key, r);
  return r;
}
/** AB66 电梯报文解析结果；非电梯报文或解析失败返回 null */
function liftStream(raw) {
  if (!looksLikeLiftFrame(raw)) return null;
  const r = cachedParseLift(raw);
  return r?.isValid ? r : null;
}
/** 该行是否为 Lift（电梯）设备记录 */
function isLiftRow(row) {
  return /^Lift[_-]/i.test(row?.task_key || '')
    || looksLikeLiftFrame(row?.request) || looksLikeLiftFrame(row?.response);
}
function liftFrameNames(stream) {
  return (stream?.frames || []).map(f => f.command.name).join(' → ');
}
const wcsDetailLiftReqFrame = computed(() => wcsDetailLiftReq.value?.frames?.[0] || null);
const wcsDetailLiftRespFrame = computed(() => wcsDetailLiftResp.value?.frames?.[0] || null);
const liftFieldColumns = [
  { title: '字段', key: 'field', width: 180 },
  { title: '原始值', key: 'value', width: 110 },
  { title: '说明', key: 'note' },
];

// ── 报文行视图：把每个文件的 Request / Response 逐行列出并收集 ─────────
// 用于把多帧 AB66 电梯报文一次性送到「电梯报文工具」做多帧解析
// 性能要点：① 解析完成后一次性预建行索引（之后筛选只是取数组）
//          ② 行视图虚拟滚动，只渲染可视区的十几行
//          ③ 选择状态用 Set，避免逐行 includes 的 O(n²)
const LIFT_TOOL_PATH = '/lift-protocol';
const LIFT_HANDOFF_KEY = 'lift-protocol:frames';
const LIFT_HANDOFF_SRC = 'lift-protocol:source';

const LINE_META_H = 21;      // .frame-meta 高度 + 行分隔线
const LINE_ROW_H = 22;       // .frame-line 单行高度
const LINE_VIEW_H = 460;     // 可视区高度
const LINE_OVERSCAN = 8;     // 上下预渲染行数

const wcsResultView = ref('table');        // table: 表格视图 / lines: 报文行视图
const framesOnlyLift = ref(true);          // 仅收集 AB66 电梯报文
const collectScope = ref('file');          // file: 当前文件 / all: 全部文件
const excludedLines = ref(new Set());      // 手工取消选中的行 key
const lineScrollTop = ref(0);
const lineScrollRef = ref(null);

/** 一次遍历建立行索引：byFile[file] = { items, ab66Items, flat, flatAb66 } */
function buildLineIndex(data) {
  const byFile = {};
  const flat = [];
  const flatAb66 = [];
  for (const [file, entry] of Object.entries(data?.results || {})) {
    const items = [];
    const ab66Items = [];
    const fileFlat = [];
    const fileFlatAb66 = [];
    const rows = entry?.rows || [];
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      const lines = [];
      for (const kind of ['request', 'response']) {
        const raw = (row[kind] || '').trim();
        if (!raw) continue;
        const line = {
          kind, raw, file,
          key: `${file}#${i}#${kind}`,
          ab66: looksLikeLiftFrame(raw),
        };
        lines.push(line);
        fileFlat.push(line);
        if (line.ab66) fileFlatAb66.push(line);
      }
      if (!lines.length) continue;
      items.push({ i, row, lines });
      const ab66Lines = lines.length === 2 && lines[0].ab66 && lines[1].ab66
        ? lines : lines.filter(l => l.ab66);
      if (ab66Lines.length) ab66Items.push({ i, row, lines: ab66Lines });
    }
    byFile[file] = { items, ab66Items, flat: fileFlat, flatAb66: fileFlatAb66 };
    flat.push(...fileFlat);
    flatAb66.push(...fileFlatAb66);
  }
  return { byFile, flat, flatAb66 };
}
const wcsLineIndex = shallowRef(buildLineIndex(null));

/** 解析完成后统一更新结果 / 行索引 / 选择状态 */
function applyWcsResult(data) {
  wcsParseResult.value = data;
  wcsLineIndex.value = buildLineIndex(data);
  excludedLines.value = new Set();
  resetLineScroll();
  _parseCache.clear();
}

function lineKey(file, rowIdx, kind) {
  return `${file}#${rowIdx}#${kind}`;
}
function isLineExcluded(key) {
  return excludedLines.value.has(key);
}
function toggleLine(key) {
  const next = new Set(excludedLines.value);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  excludedLines.value = next;
}

/** 当前文件的可展示行（随「仅 AB66」切换，取预建索引，不做字符串处理） */
const activeLineRows = computed(() => {
  const entry = wcsLineIndex.value.byFile[wcsResultTab.value];
  if (!entry) return [];
  return framesOnlyLift.value ? entry.ab66Items : entry.items;
});

/** 待收集的全部候选行（按 当前文件 / 全部文件 + 仅 AB66 过滤） */
const candidateLines = computed(() => {
  const idx = wcsLineIndex.value;
  if (collectScope.value === 'all') return framesOnlyLift.value ? idx.flatAb66 : idx.flat;
  const entry = idx.byFile[wcsResultTab.value];
  if (!entry) return [];
  return framesOnlyLift.value ? entry.flatAb66 : entry.flat;
});

const selectedLines = computed(() => {
  const excluded = excludedLines.value;
  const lines = candidateLines.value;
  return excluded.size ? lines.filter(l => !excluded.has(l.key)) : lines;
});
const selectedText = computed(() => selectedLines.value.map(l => l.raw).join('\n'));

// WCS 明细表格列：提出到脚本里，避免每次渲染都重建列定义（大日志下开销明显）
const wcsRowColumns = [
  { title: '时间', key: 'time', width: 130 },
  { title: 'Task Key', key: 'task_key', width: 150, ellipsis: { tooltip: true } },
  { title: 'Action', key: 'action_type', width: 100 },
  { title: 'Step', key: 'task_step', width: 120 },
  { title: 'Request', key: 'request', width: 90, render: (r) => renderReqCell(r) },
  { title: 'Response', key: 'response', width: 90, render: (r) => renderRespCell(r) },
  {
    title: 'Result', key: 'result', width: 45,
    render: (r) => h(NTag, { type: r.result?.toLowerCase() === 'yes' ? 'success' : 'error', size: 'small' }, { default: () => r.result }),
  },
  {
    title: '操作', key: 'actions', width: 45,
    render: (r) => h(NButton, { size: 'tiny', onClick: () => showWcsDetail(r) }, { default: () => '详情' }),
  },
];
const wcsRowKey = (_, i) => i;

// ── 虚拟滚动：按行高前缀和 + 二分查可视窗口 ──────────────────────────
const lineLayout = computed(() => {
  const items = activeLineRows.value;
  const offsets = new Array(items.length + 1);
  let acc = 0;
  for (let i = 0; i < items.length; i++) {
    offsets[i] = acc;
    acc += LINE_META_H + items[i].lines.length * LINE_ROW_H;
  }
  offsets[items.length] = acc;
  return { offsets, total: acc, count: items.length };
});

const visibleWindow = computed(() => {
  const { offsets, total, count } = lineLayout.value;
  if (!count) return { start: 0, end: 0, padTop: 0, padBottom: 0 };
  const top = Math.max(0, lineScrollTop.value - LINE_OVERSCAN * LINE_ROW_H * 2);
  const bottom = lineScrollTop.value + LINE_VIEW_H + LINE_OVERSCAN * LINE_ROW_H * 2;

  let lo = 0;
  let hi = count;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (offsets[mid] < top) lo = mid + 1;
    else hi = mid;
  }
  const start = Math.max(0, lo - 1);
  let end = start;
  while (end < count && offsets[end] < bottom) end++;
  return { start, end, padTop: offsets[start], padBottom: total - offsets[end] };
});

const visibleLineRows = computed(() => activeLineRows.value.slice(visibleWindow.value.start, visibleWindow.value.end));

let _scrollRaf = 0;
function onLineScroll(e) {
  const top = e.target.scrollTop;
  if (_scrollRaf) return;
  _scrollRaf = requestAnimationFrame(() => {
    _scrollRaf = 0;
    lineScrollTop.value = top;
  });
}
function resetLineScroll() {
  lineScrollTop.value = 0;
  if (lineScrollRef.value) lineScrollRef.value.scrollTop = 0;
}
watch([wcsResultTab, framesOnlyLift, collectScope], resetLineScroll);

function selectAllLines() {
  excludedLines.value = new Set();
}
function clearAllLines() {
  excludedLines.value = new Set(candidateLines.value.map(l => l.key));
}

/** 把选中的多帧报文送到「电梯报文工具」解析 */
function openLiftTool() {
  const text = selectedText.value;
  if (!text) {
    message.warning('没有可发送的报文，请检查过滤条件或选择行');
    return;
  }
  const src = collectScope.value === 'all'
    ? `${Object.keys(wcsParseResult.value?.results || {}).length} 个文件`
    : wcsResultTab.value;
  try {
    sessionStorage.setItem(LIFT_HANDOFF_KEY, text);
    sessionStorage.setItem(LIFT_HANDOFF_SRC, src);
  } catch (e) { /* 忽略存储失败，仍可复制手动粘贴 */ }
  router.push(LIFT_TOOL_PATH);
}

async function copyText(text) {
  if (!text) {
    message.warning('没有可复制的内容');
    return;
  }
  try {
    await navigator.clipboard.writeText(text);
    message.success('已复制到剪贴板');
  } catch (e) {
    message.error('复制失败，请手动选择复制');
  }
}

const hoverTip = ref({ show: false, raw: '', title: '', lines: [], highlight: '' });
let _hideTimer = null;

function _showTip(_e, raw, title, lines, highlight = '') {
  clearTimeout(_hideTimer);
  hoverTip.value = { show: true, raw, title, lines, highlight };
}
function _hideTip() {
  _hideTimer = setTimeout(() => { hoverTip.value.show = false; }, 500);
}

function _cellSpan(raw, color) {
  return h('span', {
    style: `color:${color};cursor:default;font-size:12px`,
    onMouseenter: null,
    onMouseleave: null,
  }, raw.slice(0, 16) + '…');
}

/** 渲染 AB66 电梯报文单元格（isResponse=true 时按应答结果着色） */
function renderLiftCell(raw, isResponse) {
  const lift = cachedParseLift(raw);
  const f = lift?.frames?.[0];
  if (!lift?.isValid || !f) {
    return h('span', {
      style: 'color:var(--n-warning-color);cursor:default;font-size:12px',
      onMouseenter: (e) => _showTip(e, raw, '电梯报文(AB66) 解析失败',
        [lift?.error || '未知错误', ...(lift?.errors || []).slice(0, 2)]),
      onMouseleave: _hideTip,
    }, raw.slice(0, 16) + '…');
  }
  const color = !isResponse || f.result === undefined ? LIFT_COLOR
    : (f.result ? 'var(--n-success-color)' : 'var(--n-warning-color)');
  return h('span', {
    style: `color:${color};cursor:default;font-size:12px`,
    onMouseenter: (e) => _showTip(e, raw, `电梯报文 · ${f.command.name}（${f.directionText}）`, agvParser.elevatorTipLines(lift)),
    onMouseleave: _hideTip,
  }, raw.slice(0, 16) + '…');
}

function renderReqCell(row) {
  const raw = row.request || '';
  if (looksLikeLiftFrame(raw)) return renderLiftCell(raw, false);
  const isEqQuery = raw.toUpperCase().startsWith('0506E002');
  const p = cachedParseAGV(raw);
  if (!p?.isValid) {
    return h('span', {
      style: `color:${isEqQuery ? '#e6a23c' : 'var(--n-text-color-3)'};cursor:default;font-size:12px`,
      onMouseenter: (e) => _showTip(e, raw, '原始数据', []),
      onMouseleave: _hideTip,
    }, raw.slice(0, 16) + '…');
  }
  const trayLabel = p.command.traySize === 1 ? '小' : p.command.traySize === 2 ? '大' : p.command.traySize;
  const lines = [
    `${p.command.commandTypeText} | ${p.command.layerText}`,
    `Port1: ${p.command.port1 ? '✓' : '✗'}  Port2: ${p.command.port2 ? '✓' : '✗'}`,
    `到位: ${p.command.agvArrived ? '✓' : '✗'}  Tray: ${trayLabel}  ID: ${p.trayId || '-'}`,
  ];
  return h('span', {
    style: `color:${isEqQuery ? '#e6a23c' : 'var(--n-primary-color)'};cursor:default;font-size:12px`,
    onMouseenter: (e) => _showTip(e, raw, 'AGV 控制指令', lines),
    onMouseleave: _hideTip,
  }, raw.slice(0, 16) + '…');
}

function renderRespCell(row) {
  const raw = row.response || '';
  const ok = row.result?.toLowerCase() === 'yes';
  if (looksLikeLiftFrame(raw)) return renderLiftCell(raw, true);
  const p = cachedParseEQ(raw);
  if (!p?.isValid) {
    return h('span', {
      style: 'color:var(--n-text-color-3);cursor:default;font-size:12px',
      onMouseenter: (e) => _showTip(e, raw, '解析失败', []),
      onMouseleave: _hideTip,
    }, raw.slice(0, 16) + '…');
  }
  const lo = p.gratingStatus?.lowerGrating?.text || '?';
  const up = p.gratingStatus?.upperGrating?.text || '?';
  const tid = wcsForm.value.trayid || '';
  const half = Math.ceil(p.ports.length / 2);
  const lines = [{ t: `${p.portCount} 个Port | 光栅: ${lo} / ${up}` }];
  if (p.ports.length) {
    const lowerIds = p.ports.slice(0, half).map(po => po.trayId).filter(Boolean).join(' ');
    const upperIds = p.ports.slice(half).map(po => po.trayId).filter(Boolean).join(' ');
    if (lowerIds) lines.push({ t: `下层: ${lowerIds}` });
    if (upperIds) lines.push({ t: `上层: ${upperIds}` });
  }
  return h('span', {
    style: `color:${ok ? 'var(--n-success-color)' : 'var(--n-warning-color)'};cursor:default;font-size:12px`,
    onMouseenter: (e) => _showTip(e, raw, `EQ 状态${ok ? '' : ' (result!=yes)'}`, lines, tid),
    onMouseleave: _hideTip,
  }, raw.slice(0, 16) + '…');
}

function fmtLogLabel(f) {
  const name = f.filename;
  const m = name.match(/^(\d{2})\.(\d{2})\.(\d{2})—(\d{2})\.(\d{2})\.(\d{2})_default\.log/);
  const label = m ? `${m[1]}:${m[2]} — ${m[4]}:${m[5]}  default.log` : name;
  return `${label}  (${(f.mtime || '').replace('T', ' ').slice(0, 19)})`;
}

function showWcsDetail(row) {
  wcsDetailRow.value = row;
  wcsDetailLiftReq.value = liftStream(row.request);
  wcsDetailLiftResp.value = liftStream(row.response);
  try { wcsDetailReq.value = agvParser.parseAGVCommand(row.request); } catch (e) { wcsDetailReq.value = { error: e.message }; }
  try { wcsDetailResp.value = agvParser.parseEQStatus(row.response); } catch (e) { wcsDetailResp.value = { error: e.message }; }
  wcsDetailModal.value = true;
}

// ── Clean ──────────────────────────────────────────────────────────────
const cleanUsage = ref({});
const rcdRequestedId = ref('');

function onOpenRcdFromEvtSens(payload) {
  const id = payload?.id || payload;
  if (!id) return;
  rcdRequestedId.value = '';
  rcdRequestedId.value = id;
  agvTab.value = 'rcd';
}

async function loadCleanUsage() {
  try {
    const res = await fetch(`${apiBase}/clean/usage`);
    if (res.ok) cleanUsage.value = await res.json();
  } catch (e) { /* ignore */ }
}

// ── Watch ──────────────────────────────────────────────────────────────
watch(wcsRemoteSubTab, (val) => {
  if (val === 'logbak' && !bakRemoteFiles.value.length) loadBakRemoteFiles();
});
watch(pioSource, () => { agvSelectedFiles.value = []; });
watch(wcsTab, (val) => {
  if (val === 'remote') {
    if (wcsRemoteSubTab.value === 'logbak') {
      if (!bakRemoteFiles.value.length) loadBakRemoteFiles();
    } else {
      if (!wcsRemoteFiles.value.length) loadWcsRemoteFiles();
    }
  }
});

// ── 统一文件管理（AGV 各类型 / WCS / log_bak / RCD / 地图 / 激光）──────
const fileCategoryOptions = [
  { label: 'AGV 日志（AGV）', value: 'agvlog' },
  { label: 'TDCL', value: 'tdcl' },
  { label: 'evt', value: 'evt' },
  { label: 'RCD 日志（.hiklog）', value: 'rcdlog' },
  { label: 'lidar（激光）', value: 'lidar' },
  { label: 'SENS', value: 'sens' },
  { label: 'SLAM_LOG', value: 'slam_log' },
  { label: 'WPA', value: 'wpa' },
  { label: 'WCS 日志', value: 'wcslog' },
  { label: 'log_bak 压缩包', value: 'logbak' },
  { label: 'HK 地图（.hk）', value: 'hkmap' },
  { label: '激光回放日志', value: 'hklaser' },
];
const fmFiles = ref([]);
const fmLoading = ref(false);
const fmSelected = ref([]);
const fmUploading = ref(false);
const fmUploadInput = ref(null);

const fmUploadAccept = computed(() => {
  if (fileCategory.value === 'rcdlog') return '.hiklog';
  if (fileCategory.value === 'hkmap') return '.hk';
  return '';
});

function formatFileMtime(v) {
  if (typeof v === 'number') {
    return new Date(v * 1000).toLocaleString('zh-CN', { hour12: false });
  }
  return String(v || '').replace('T', ' ').slice(0, 19);
}

function fmDownloadUrl(row) {
  const cat = fileCategory.value;
  const agvType = AGV_LOG_CATEGORY_TO_TYPE[cat];
  if (agvType) {
    return `${apiBase}/agv_logs/types/${agvType}/download?filename=${encodeURIComponent(row.filename)}`;
  }
  if (cat === 'wcslog' || cat === 'logbak') {
    return `${apiBase}/clean/${cat}/download?filename=${encodeURIComponent(row.filename)}`;
  }
  if (cat === 'rcdlog') return `/api/rcd/files/${encodeURIComponent(row.key)}/download`;
  if (cat === 'hkmap') return `/api/hk/files/${encodeURIComponent(row.key)}/download`;
  if (cat === 'hklaser') return `/api/hk/laser/files/${encodeURIComponent(row.key)}/download`;
  return '';
}

function downloadFmFile(row) {
  const url = fmDownloadUrl(row);
  if (url) triggerBrowserDownload(url, row.filename);
}

const fmColumns = computed(() => {
  const cols = [
    { type: 'selection' },
    { title: '文件名', key: 'filename', ellipsis: { tooltip: true } },
    { title: '大小', key: 'size_str', width: 100 },
    { title: '修改时间', key: 'mtime', width: 180 },
  ];
  cols.push({
    title: '操作',
    key: 'actions',
    width: fileCategory.value === 'logbak' ? 130 : 80,
    render: (row) => {
      const downloadBtn = h(NButton, {
        size: 'tiny',
        secondary: true,
        onClick: () => downloadFmFile(row),
      }, { default: () => '下载' });
      if (fileCategory.value === 'logbak') {
        const extractBtn = h(NButton, {
          size: 'tiny',
          type: 'warning',
          secondary: true,
          loading: extractingFile.value === row.filename,
          disabled: extractingFile.value !== null && extractingFile.value !== row.filename,
          onClick: () => extractLogbak(row.filename),
        }, { default: () => '解压' });
        return h('div', { style: 'display:flex;gap:4px' }, [downloadBtn, extractBtn]);
      }
      return downloadBtn;
    },
  });
  return cols;
});

async function loadFileManager() {
  fmLoading.value = true;
  fmSelected.value = [];
  const cat = fileCategory.value;
  const agvType = AGV_LOG_CATEGORY_TO_TYPE[cat];
  try {
    if (agvType) {
      const res = await fetch(`${apiBase}/agv_logs/types/${agvType}/files`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || '加载失败');
      fmFiles.value = (Array.isArray(data) ? data : []).map((f) => ({
        key: f.filename,
        filename: f.filename,
        size_str: f.size_str,
        mtime: formatFileMtime(f.mtime),
      }));
    } else if (cat === 'wcslog' || cat === 'logbak') {
      const res = await fetch(`${apiBase}/clean/${cat}`);
      const data = await res.json();
      fmFiles.value = (data.files || []).map((f) => ({
        key: f.index,
        filename: f.filename,
        size_str: f.size_str,
        mtime: formatFileMtime(f.mtime),
      }));
    } else if (cat === 'rcdlog') {
      await loadRcdFiles();
      fmFiles.value = rcdFiles.value.map((f) => ({
        key: f.id,
        filename: f.name,
        size_str: formatSize(f.size),
        mtime: formatFileMtime(f.mtime),
      }));
    } else if (cat === 'hkmap') {
      await loadMapFiles();
      fmFiles.value = mapFiles.value.map((f) => ({
        key: f.id,
        filename: f.name,
        size_str: formatSize(f.size),
        mtime: formatFileMtime(f.mtime),
      }));
    } else if (cat === 'hklaser') {
      await loadLaserFiles();
      fmFiles.value = laserFiles.value.map((f) => ({
        key: f.id,
        filename: f.name,
        size_str: formatSize(f.size),
        mtime: formatFileMtime(f.mtime),
      }));
    }
  } catch (e) {
    message.error('加载文件列表失败：' + (e.message || e));
  } finally {
    fmLoading.value = false;
  }
}

async function reloadLocalFileLists() {
  await Promise.allSettled([
    loadAgvLocalFiles(),
    loadAgvLogTypes(),
    loadAgvLocalTypeFiles(),
    loadWcsFiles(),
    loadCleanUsage(),
    loadRcdFiles(),
    loadMapFiles(),
    loadLaserFiles(),
  ]);
}

async function deleteFmKeys(keys) {
  if (!keys.length) return;
  const cat = fileCategory.value;
  const agvType = AGV_LOG_CATEGORY_TO_TYPE[cat];
  try {
    if (agvType) {
      const res = await fetch(`${apiBase}/agv_logs/types/${agvType}`, {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(keys),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || '删除失败');
      message.success(`已删除 ${data.count} 个文件`);
      if (data.errors?.length) message.error(`部分删除失败：${data.errors[0].error}`);
    } else if (cat === 'wcslog' || cat === 'logbak') {
      const res = await fetch(`${apiBase}/clean/${cat}`, {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(keys),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || '删除失败');
      message.success(`已删除 ${data.count} 个文件`);
    } else {
      const deleter = cat === 'rcdlog' ? deleteRcdFile
        : cat === 'hkmap' ? deleteMapFile
          : deleteLaserFile;
      let ok = 0;
      const errors = [];
      for (const k of keys) {
        try {
          await deleter(k);
          ok++;
        } catch (err) {
          errors.push(`${k}: ${err.response?.data?.detail || err.message}`);
        }
      }
      if (ok) message.success(`已删除 ${ok} 个文件`);
      if (errors.length) message.error(`部分删除失败：${errors[0]}`);
    }
  } catch (e) {
    message.error('删除失败：' + e.message);
  } finally {
    fmSelected.value = [];
    await reloadLocalFileLists();
    await loadFileManager();
  }
}

function deleteFmSelected() {
  deleteFmKeys([...fmSelected.value]);
}

function deleteFmAll() {
  deleteFmKeys(fmFiles.value.map((f) => f.key));
}

function pickFmUpload() {
  fmUploadInput.value?.click();
}

async function onFmUploadChange(e) {
  const list = Array.from(e.target.files || []);
  e.target.value = '';
  if (!list.length) return;
  const cat = fileCategory.value;
  const agvType = AGV_LOG_CATEGORY_TO_TYPE[cat];
  fmUploading.value = true;
  try {
    for (const file of list) {
      try {
        if (cat === 'rcdlog') {
          if (!file.name.toLowerCase().endsWith('.hiklog')) {
            message.error(`${file.name}: 只支持 .hiklog 文件`);
            continue;
          }
          const data = await uploadRcdFile(file);
          if (data.duplicated) message.info(`相同文件已存在：${data.name}`);
          else message.success(`上传成功：${data.name || file.name}`);
        } else if (cat === 'hkmap') {
          if (!file.name.toLowerCase().endsWith('.hk')) {
            message.error(`${file.name}: 只支持 .hk 地图包`);
            continue;
          }
          const data = await uploadMapFile(file);
          if (data.duplicated) message.info(`相同文件已存在：${data.name}`);
          else message.success(`上传成功：${data.name || file.name}`);
        } else if (cat === 'hklaser') {
          const data = await uploadLaserFile(file);
          if (data.duplicated) message.info(`相同文件已存在：${data.name}`);
          else message.success(`上传成功：${data.name || file.name}`);
        } else if (agvType || cat === 'wcslog' || cat === 'logbak') {
          const url = agvType
            ? `${apiBase}/agv_logs/types/${agvType}/upload`
            : `${apiBase}/clean/${cat}/upload`;
          const fd = new FormData();
          fd.append('file', file, file.name);
          const res = await fetch(url, { method: 'POST', body: fd });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || '上传失败');
          if (data.overwritten) message.info(`已覆盖：${data.filename}`);
          else message.success(`上传成功：${data.filename}`);
        }
      } catch (err) {
        message.error(`上传失败 ${file.name}：${err.response?.data?.detail || err.message}`);
      }
    }
  } finally {
    fmUploading.value = false;
    await reloadLocalFileLists();
    await loadFileManager();
  }
}

watch(fileCategory, () => { loadFileManager(); });
watch(() => agvForm.value.log_type, () => {
  agvSelectedFiles.value = [];
  agvRemoteFiles.value = [];
  loadAgvLocalTypeFiles();
});

const rcdTotalSize = computed(() => rcdFiles.value.reduce((s, f) => s + (f.size || 0), 0));
const hkMapTotalSize = computed(() => mapFiles.value.reduce((s, f) => s + (f.size || 0), 0));
const hkLaserTotalSize = computed(() => laserFiles.value.reduce((s, f) => s + (f.size || 0), 0));
const agvTypesTotalSize = computed(() => agvLogTypes.value.filter((t) => t.key !== 'rcd').reduce((s, t) => s + (t.total_size || 0), 0));
const totalLogSize = computed(() =>
  (cleanUsage.value.wcslog?.total_size || 0)
  + (cleanUsage.value.logbak?.total_size || 0)
  + agvTypesTotalSize.value
  + rcdTotalSize.value + hkMapTotalSize.value + hkLaserTotalSize.value
);
const diskUsageText = computed(() => {
  const parts = [];
  if (agvTypesTotalSize.value) parts.push(`AGV 日志类 ${formatSize(agvTypesTotalSize.value)}`);
  if (cleanUsage.value.wcslog) parts.push(`WCS ${cleanUsage.value.wcslog.total_size_str}`);
  if (cleanUsage.value.logbak) parts.push(`log_bak ${cleanUsage.value.logbak.total_size_str}`);
  if (rcdFiles.value.length) parts.push(`RCD 日志 ${formatSize(rcdTotalSize.value)}`);
  if (mapFiles.value.length) parts.push(`地图 ${formatSize(hkMapTotalSize.value)}`);
  if (laserFiles.value.length) parts.push(`激光回放 ${formatSize(hkLaserTotalSize.value)}`);
  return parts.join(' + ');
});

// ── Mount ──────────────────────────────────────────────────────────────
loadAgvLocalFiles();
loadAgvLogTypes();
loadAgvLocalTypeFiles();
loadWcsFiles();
loadCleanUsage();
loadRcdFiles().catch(() => {});
loadMapFiles().catch(() => {});
loadLaserFiles().catch(() => {});
loadFileManager();
</script>

<template>
  <div class="log-parser-container">
    <div class="page-head">
      <h2 style="margin:0">日志分析</h2>
      <div v-if="diskUsageText" class="disk-usage">
        <span style="color:var(--n-text-color-3);white-space:nowrap">
          {{ totalLogSize > 1073741824 ? '🔴' : totalLogSize > 524288000 ? '🟡' : totalLogSize > 209715200 ? '🔵' : '🟢' }}
          日志文件磁盘占用 {{ diskUsageText }}
        </span>
        <div class="progress-track" style="width:80px;height:6px;flex-shrink:0">
          <div class="progress-fill" :style="{
            width: Math.min(100, (totalLogSize / 1073741824) * 100) + '%',
            background: totalLogSize > 1073741824 ? '#d03050' : totalLogSize > 524288000 ? '#f0a020' : totalLogSize > 209715200 ? '#2080f0' : '#18a058'
          }"></div>
        </div>
      </div>
    </div>

    <n-tabs type="line" size="large" v-model:value="mainTab">
      <!-- ═══ AGV 日志 ═══ -->
      <n-tab-pane name="agv" tab="AGV 日志">
        <n-tabs type="card" size="medium" v-model:value="agvTab" display-directive="show">
          <!-- 下载 + PIO 分析 -->
          <n-tab-pane name="download" tab="下载与 PIO 分析">
            <n-card size="small" title="从 AGV 下载日志 / PIO 信号分析">
              <n-form :model="agvForm" label-placement="left" label-width="100">
                <n-form-item label="IP / CarID" required>
                  <n-space>
                    <n-input v-model:value="agvForm.ip_or_carid" placeholder="172.26.126.120 或 carid" style="width:240px" />
                    <n-button @click="loadAgvRemoteFiles" :loading="agvRemoteLoading" size="small" secondary>
                      获取文件列表
                    </n-button>
                  </n-space>
                </n-form-item>
                <n-form-item label="日志类型">
                  <n-space align="center">
                    <n-select v-model:value="agvForm.log_type" :options="agvLogTypeSelectOptions" style="width:300px" />
                    <n-text depth="3" style="font-size:12px">{{ currentAgvType?.desc }}</n-text>
                  </n-space>
                </n-form-item>
                <n-form-item v-if="agvRemoteFiles.length" label="选择文件">
                  <n-select multiple v-model:value="agvSelectedFiles"
                    :options="agvRemoteFiles.map(f => ({ label: `${f.name}  (${f.size_str}  ${f.mtime})`, value: f.name }))"
                    placeholder="选择要下载的文件（支持该目录下任意文件）" filterable clearable style="min-width:500px" />
                </n-form-item>
                <n-form-item v-if="agvRemoteFiles.length">
                  <n-space>
                    <n-text depth="3">{{ agvSelectedFiles.length }} / {{ agvRemoteFiles.length }} 个文件</n-text>
                    <n-button type="primary" @click="downloadAgvLogs" :loading="agvDownloading"
                      :disabled="!agvSelectedFiles.length">
                      开始下载
                    </n-button>
                  </n-space>
                </n-form-item>

                <n-divider style="margin:10px 0">{{ currentAgvType?.label }} 日志（服务器）</n-divider>
                <div style="margin-bottom:8px">
                  <n-space align="center" style="margin-bottom:8px">
                    <n-text depth="3" style="font-size:12px">
                      远程目录 {{ currentAgvType?.remote_dir }}，下载后保存到服务端该类型目录；可下载到本地或到「文件管理」上传/删除
                    </n-text>
                    <n-button size="small" secondary :loading="agvLocalTypeLoading" @click="loadAgvLocalTypeFiles()">刷新</n-button>
                  </n-space>
                  <n-dataTable
                    :columns="agvTypeFileColumns" :data="agvLocalTypeFiles" :loading="agvLocalTypeLoading"
                    size="small" :bordered="false" max-height="260" :scroll-x="560"
                    :row-key="(r) => r.filename" />
                  <n-text v-if="!agvLocalTypeLoading && !agvLocalTypeFiles.length" depth="3"
                    style="font-size:12px;display:block;margin-top:4px">
                    该类型暂无服务端文件，可从上方下载或到「文件管理」上传
                  </n-text>
                </div>

                <n-divider style="margin:10px 0">PIO 信号分析</n-divider>
                <n-form-item label="文件来源">
                  <n-radio-group v-model:value="pioSource" name="pioSource">
                    <n-radio-button value="remote">远程 AGV</n-radio-button>
                    <n-radio-button value="local">本地文件</n-radio-button>
                  </n-radio-group>
                </n-form-item>
                <n-form-item v-if="pioSource === 'remote'">
                  <n-text depth="3" style="font-size:12px">
                    使用上方远程列表中选中的文件进行 PIO 分析（仅支持 AGV_ 开头的 AGV 日志）
                  </n-text>
                </n-form-item>
                <template v-else>
                  <n-form-item label="本地文件">
                    <n-space>
                      <n-select multiple v-model:value="agvSelectedFiles"
                        :options="agvLocalFiles.filter(f => f.filename.startsWith('AGV_')).map(f => ({ label: `${f.filename}  (${formatSize(f.size)}  ${(f.mtime||'').replace('T',' ').slice(0,19)})`, value: f.filename }))"
                        placeholder="选择本地AGV日志文件（仅原始 AGV_ 文件）" filterable clearable style="min-width:500px" />
                      <n-button @click="loadAgvLocalFiles" :loading="agvLocalLoading" size="small" secondary>刷新</n-button>
                    </n-space>
                  </n-form-item>
                </template>
                <n-form-item v-if="agvSelectedFiles.length">
                  <n-space>
                    <n-text depth="3">{{ agvSelectedFiles.length }} 个文件</n-text>
                    <n-button type="primary" @click="runPioAnalysis" :loading="pioLoading"
                      :disabled="!agvSelectedFiles.length">
                      开始分析
                    </n-button>
                  </n-space>
                </n-form-item>
              </n-form>

              <div v-if="agvDownloadLogs.length" class="progress-area">
                <n-spin v-if="agvDownloading || pioLoading" size="small" />
                <div class="log-lines">
                  <div v-for="(entry, i) in agvDownloadLogs" :key="i"
                    :class="['log-line', entry.type]">
                    <n-text :depth="entry.type === 'error' ? undefined : entry.type === 'success' ? undefined : 2"
                      :type="entry.type === 'error' ? 'error' : entry.type === 'success' ? 'success' : undefined">
                      {{ entry.text }}
                    </n-text>
                  </div>
                </div>
              </div>
              <div v-if="agvDownloadFiles.length" class="download-result">
                <n-tag v-for="f in agvDownloadFiles" :key="f" type="success" size="small">{{ f }}</n-tag>
              </div>

              <!-- PIO 结果 -->
              <div v-if="pioResult && pioResult.length" class="pio-result">
                <n-divider>PIO 分析结果（{{ pioResult.length }} 组）</n-divider>
                <n-dataTable
                  :columns="[
                    { title: '#', key: 'index', width: 50, render: (_, i) => i + 1 },
                    { title: '时间段', key: 'time', render: (r) => `${r.start_time} ~ ${r.end_time}` },
                    { title: 'PIO Result', key: 'pio_result', width: 100, render: (r) => '0x' + r.pio_result.toString(16).toUpperCase() },
                    { title: 'PIO Value', key: 'pio_value', width: 100, render: (r) => '0x' + r.pio_value.toString(16).toUpperCase() },
                    { title: '合并行数', key: 'count', width: 80 },
                    { title: '操作', key: 'actions', width: 80, render: (r) => h(NButton, { size: 'tiny', onClick: () => showPioDetail(r) }, { default: () => '详情' }) },
                  ]"
                  :data="pioResult" size="small" :bordered="false" max-height="500" :scroll-x="560" />
              </div>
            </n-card>
          </n-tab-pane>

          <!-- RCD 日志 -->
          <n-tab-pane name="rcd" tab="RCD 日志">
            <RcdLogView :requested-file-id="rcdRequestedId" />
          </n-tab-pane>

          <!-- EVT / SENS 联合诊断 -->
          <n-tab-pane name="evt_sens" tab="EVT / SENS 分析">
            <EvtSensLogView @open-rcd="onOpenRcdFromEvtSens" />
          </n-tab-pane>

          <!-- WPA 无线网络日志分析 -->
          <n-tab-pane name="wpa" tab="WPA 分析">
            <WpaLogView />
          </n-tab-pane>
        </n-tabs>
      </n-tab-pane>

      <!-- ═══ WCS 日志 ═══ -->
      <n-tab-pane name="wcs" tab="WCS 日志">
        <n-tabs type="card" size="medium" v-model:value="wcsTab">
          <!-- 本地解析 -->
          <n-tab-pane name="local" tab="本地解析">
            <n-card size="small" title="WCS 日志解析">
              <n-form :model="wcsForm" label-placement="left" label-width="100">
                <n-form-item label="日志文件">
                  <n-select v-model:value="wcsForm.filenames" multiple :options="wcsFiles.map(f => ({ label: fmtLogLabel(f), value: f.filename }))"
                    placeholder="选择WCS日志文件（可多选）" filterable clearable />
                </n-form-item>
                <n-form-item label="过滤条件">
                  <n-space>
                    <n-auto-complete v-model:value="wcsForm.device_type" :options="deviceTypeOptions" placeholder="设备类型" style="width:130px" clearable />
                    <n-input v-model:value="wcsForm.shortcode" placeholder="外设编号: 528000" style="width:160px" clearable />
                    <n-input v-model:value="wcsForm.taskid" placeholder="任务ID" style="width:320px" clearable />
                    <n-input v-model:value="wcsForm.trayid" placeholder="TrayID" style="width:210px" clearable />
                  </n-space>
                </n-form-item>
                <n-form-item>
                  <n-space>
                    <n-button type="primary" @click="parseWcsLog" :loading="wcsParsing">开始解析</n-button>
                    <n-button @click="loadWcsFiles" :loading="wcsFilesLoading" secondary>刷新文件列表</n-button>
                  </n-space>
                </n-form-item>
              </n-form>

              <div v-if="wcsParseResult" class="wcs-result">
                <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
                  <n-divider style="margin:8px 0;flex:1;min-width:200px">
                    解析结果（{{ Object.values(wcsParseResult.results||{}).reduce((s,r) => s + (r.count||0), 0) }} 条，{{ Object.keys(wcsParseResult.results||{}).length }} 个文件）
                  </n-divider>
                  <n-radio-group v-model:value="wcsResultView" size="small">
                    <n-radio-button value="table">表格视图</n-radio-button>
                    <n-radio-button value="lines">报文行视图</n-radio-button>
                  </n-radio-group>
                </div>

                <!-- 报文行视图工具条：收集多帧 → 电梯报文工具 -->
                <div v-if="wcsResultView === 'lines'" class="line-toolbar">
                  <n-space align="center" size="small" style="flex:1">
                    <n-checkbox v-model:checked="framesOnlyLift">仅 AB66 电梯报文</n-checkbox>
                    <n-radio-group v-model:value="collectScope" size="small">
                      <n-radio-button value="file">当前文件</n-radio-button>
                      <n-radio-button value="all">全部文件</n-radio-button>
                    </n-radio-group>
                    <n-text depth="3" style="font-size:12px">
                      已选 {{ selectedLines.length }} / {{ candidateLines.length }} 帧
                      · 显示 {{ activeLineRows.length }} 行 / 共 {{ lineLayout.count }} 行
                    </n-text>
                    <n-text depth="3" style="font-size:11px">点击报文行可加入 / 移出收集</n-text>
                  </n-space>
                  <n-space align="center" size="small">
                    <n-button size="tiny" secondary @click="selectAllLines">全选</n-button>
                    <n-button size="tiny" secondary @click="clearAllLines">清空</n-button>
                    <n-button size="tiny" :disabled="!selectedLines.length" @click="copyText(selectedText)">复制报文</n-button>
                    <n-button size="tiny" type="primary" :disabled="!selectedLines.length" @click="openLiftTool">
                      在电梯报文工具中多帧解析 →
                    </n-button>
                  </n-space>
                </div>

                <div v-if="wcsResultView === 'table'" class="hover-bar" :class="{ on: hoverTip.show }">
                  <span v-if="hoverTip.show">
                    <span class="hover-bar-title">{{ hoverTip.title }}</span>
                    <span v-for="(l, i) in hoverTip.lines" :key="i" class="hover-bar-line"
                      :class="{ 'hl-match': l.hl, 'hl-normal': l.hl === false }">{{ l.t ?? l }}</span>
                    <span class="hover-bar-raw" v-if="hoverTip.raw">{{ hoverTip.raw.slice(0, 80) }}…</span>
                  </span>
                  <span v-else>鼠标悬停在 Request/Response 字段查看解析详情</span>
                </div>

                <n-tabs v-model:value="wcsResultTab" type="card" size="small" style="margin-top:8px">
                  <n-tab-pane v-for="(r, fn) in wcsParseResult.results" :key="fn" :name="fn" :tab="fn.length > 50 ? fn.slice(0,47)+'...' : fn">
                    <n-text v-if="r.error" type="error">{{ r.error }}</n-text>

                    <!-- 表格视图 -->
                    <n-dataTable v-else-if="wcsResultView === 'table'"
                    :columns="wcsRowColumns"
                    :data="r.rows" size="small" :bordered="false" max-height="450" virtual-scroll
                    :row-key="wcsRowKey" :scroll-x="720" />

                    <!-- 报文行视图：Request / Response 逐行列在一起（虚拟滚动） -->
                    <div v-else class="frame-lines" ref="lineScrollRef" @scroll.passive="onLineScroll">
                      <n-text v-if="!activeLineRows.length" depth="3" style="font-size:12px">
                        当前文件没有符合条件的报文行{{ framesOnlyLift ? '（已开启「仅 AB66 电梯报文」）' : '' }}。
                      </n-text>
                      <template v-else>
                        <div class="frame-spacer" :style="{ height: visibleWindow.padTop + 'px' }"></div>
                        <div v-for="item in visibleLineRows" :key="item.i" class="frame-row"
                          :style="{ height: (LINE_META_H + item.lines.length * LINE_ROW_H) + 'px' }">
                          <div class="frame-meta">
                            <span class="frame-idx">{{ item.i + 1 }}</span>
                            <span class="frame-time">{{ (item.row.time || '').slice(11) }}</span>
                            <span class="frame-step">{{ item.row.action_type }}<template v-if="item.row.task_step"> / {{ item.row.task_step }}</template></span>
                            <span v-if="isLiftRow(item.row)" class="frame-flag lift">Lift</span>
                            <span class="frame-flag" :class="item.row.result?.toLowerCase() === 'yes' ? 'ok' : 'bad'">{{ item.row.result }}</span>
                            <span class="frame-task" :title="item.row.task_key">{{ item.row.task_key }}</span>
                          </div>
                          <div v-for="l in item.lines" :key="l.kind" class="frame-line"
                            :class="{ off: isLineExcluded(l.key), ab66: l.ab66 }"
                            :title="l.raw" @click="toggleLine(l.key)">
                            <span class="frame-kind" :class="l.kind">{{ l.kind === 'request' ? 'REQ ' : 'RESP' }}</span>
                            <span class="frame-hex">{{ l.raw }}</span>
                            <span class="frame-act">
                              <span class="act" @click.stop="copyText(l.raw)">复制</span>
                              <span class="act" @click.stop="showWcsDetail(item.row)">详情</span>
                            </span>
                          </div>
                        </div>
                        <div class="frame-spacer" :style="{ height: visibleWindow.padBottom + 'px' }"></div>
                      </template>
                    </div>
                  </n-tab-pane>
                </n-tabs>
              </div>
            </n-card>
          </n-tab-pane>

          <!-- 远程下载 -->
          <n-tab-pane name="remote" tab="远程下载">
            <n-card size="small" title="从WCS服务器下载日志">
              <n-space style="margin-bottom:12px" align="center">
                <n-radio-group v-model:value="wcsRemoteSubTab" name="wcsRemoteSubTab" size="small">
                  <n-radio-button value="default">default.log</n-radio-button>
                  <n-radio-button value="logbak">log_bak 压缩包</n-radio-button>
                </n-radio-group>
              </n-space>

              <!-- default.log view -->
              <template v-if="wcsRemoteSubTab === 'default'">
                <n-space style="margin-bottom:8px" align="center" justify="space-between">
                  <n-space align="center">
                    <n-input v-model:value="wcsRemoteSearch" placeholder="搜索文件名..." clearable style="width:200px"
                      @keyup.enter="wcsRemotePage=1;loadWcsRemoteFiles()" />
                    <n-button size="small" @click="wcsRemotePage=1;loadWcsRemoteFiles()">搜索</n-button>
                    <n-button size="small" @click="loadWcsRemoteFiles" :loading="wcsRemoteLoading" secondary>刷新</n-button>
                    <n-checkbox v-model:checked="wcsSelectAll" @update:checked="toggleWcsSelectAll"
                      :disabled="!wcsRemoteFiles.length">全选</n-checkbox>
                    <n-text depth="3">{{ wcsRemoteFiles.filter(f => f._checked).length }} / {{ wcsRemoteFiles.length }} 选中</n-text>
                  </n-space>
                  <n-button type="primary" @click="downloadWcsLogs" :loading="wcsDownloading"
                    :disabled="!wcsRemoteFiles.filter(f => f._checked).length">
                    下载选中
                  </n-button>
                </n-space>

                <!-- 卡片网格 -->
                <n-spin :show="wcsRemoteLoading">
                  <div class="log-grid">
                    <div v-for="f in wcsRemoteFiles" :key="f._idx"
                      :class="['log-card', { checked: f._checked }]"
                      @click="f._checked = !f._checked; onWcsCheckChange()">
                      <n-checkbox :checked="f._checked" @click.stop @update:checked="v => { f._checked = v; onWcsCheckChange(); }" />
                      <div class="log-card-body">
                        <span class="log-card-name">{{ f.filename }}</span>
                        <span class="log-card-time">{{ (f.time||'').replace('T',' ').slice(0,19) }}</span>
                      </div>
                    </div>
                  </div>
                  <n-text v-if="!wcsRemoteFiles.length && !wcsRemoteLoading" depth="3" style="text-align:center;display:block;padding:20px">
                    暂无文件
                  </n-text>
                </n-spin>

                <n-space v-if="wcsRemoteTotal > wcsRemotePageSize" justify="center" style="margin-top:12px">
                  <n-pagination v-model:page="wcsRemotePage" :page-size="wcsRemotePageSize"
                    :item-count="wcsRemoteTotal" :page-slot="5" size="small"
                    @update:page="onWcsRemotePageChange" />
                </n-space>
              </template>

              <!-- log_bak view -->
              <template v-if="wcsRemoteSubTab === 'logbak'">
                <n-space style="margin-bottom:8px" align="center" justify="space-between">
                  <n-space align="center">
                    <n-input v-model:value="bakRemoteSearch" placeholder="搜索文件名..." clearable style="width:200px"
                      @keyup.enter="bakRemotePage=1;loadBakRemoteFiles()" />
                    <n-button size="small" @click="bakRemotePage=1;loadBakRemoteFiles()">搜索</n-button>
                    <n-button size="small" @click="loadBakRemoteFiles" :loading="bakRemoteLoading" secondary>刷新</n-button>
                    <n-checkbox v-model:checked="bakSelectAll" @update:checked="toggleBakSelectAll"
                      :disabled="!bakRemoteFiles.length">全选</n-checkbox>
                    <n-text depth="3">{{ bakRemoteFiles.filter(f => f._checked).length }} / {{ bakRemoteFiles.length }} 选中</n-text>
                  </n-space>
                  <n-button type="primary" @click="downloadWcsLogs" :loading="wcsDownloading"
                    :disabled="!bakRemoteFiles.filter(f => f._checked).length">
                    下载选中
                  </n-button>
                </n-space>

                <n-spin :show="bakRemoteLoading">
                  <div class="log-grid">
                    <div v-for="f in bakRemoteFiles" :key="f._idx"
                      :class="['log-card', { checked: f._checked }]"
                      @click="f._checked = !f._checked; onBakCheckChange()">
                      <n-checkbox :checked="f._checked" @click.stop @update:checked="v => { f._checked = v; onBakCheckChange(); }" />
                      <div class="log-card-body">
                        <span class="log-card-name">{{ f.filename }}</span>
                        <span class="log-card-time">{{ (f.time||'').replace('T',' ').slice(0,19) }}</span>
                      </div>
                    </div>
                  </div>
                  <n-text v-if="!bakRemoteFiles.length && !bakRemoteLoading" depth="3" style="text-align:center;display:block;padding:20px">
                    暂无文件
                  </n-text>
                </n-spin>

                <n-space v-if="bakRemoteTotal > bakRemotePageSize" justify="center" style="margin-top:12px">
                  <n-pagination v-model:page="bakRemotePage" :page-size="bakRemotePageSize"
                    :item-count="bakRemoteTotal" :page-slot="5" size="small"
                    @update:page="onBakRemotePageChange" />
                </n-space>
              </template>

              <!-- 下载进度 + 结果（公共） -->

              <div v-if="wcsDownloading && (wcsProgress.filename || bakProgress.filename)" class="wcs-progress-bar" style="margin-top:12px">
                <n-text depth="3" style="font-size:12px">{{ (wcsRemoteSubTab === 'logbak' ? bakProgress : wcsProgress).filename }}</n-text>
                <div class="progress-track">
                  <div class="progress-fill"
                    :style="{ width: ((wcsRemoteSubTab === 'logbak' ? bakProgress : wcsProgress).percentage || 0) + '%' }"></div>
                </div>
                <n-text depth="3" style="font-size:12px">
                  {{ (wcsRemoteSubTab === 'logbak' ? bakProgress : wcsProgress).percentage }}%
                  ({{ (wcsRemoteSubTab === 'logbak' ? bakProgress : wcsProgress).downloaded_str }}
                  / {{ (wcsRemoteSubTab === 'logbak' ? bakProgress : wcsProgress).total_str }})
                </n-text>
              </div>

              <div v-if="wcsDownloadLogs.length" class="progress-area" style="margin-top:12px">
                <n-spin v-if="wcsDownloading" size="small" />
                <div class="log-lines">
                  <div v-for="(entry, i) in wcsDownloadLogs" :key="i"
                    :class="['log-line', entry.type]">
                    <n-text :depth="entry.type === 'error' ? undefined : entry.type === 'success' ? undefined : 2"
                      :type="entry.type === 'error' ? 'error' : entry.type === 'success' ? 'success' : undefined">
                      {{ entry.text }}
                    </n-text>
                  </div>
                </div>
              </div>

              <div v-if="wcsDownloadFiles.length" class="download-result">
                <n-tag v-for="f in wcsDownloadFiles" :key="f" type="success" size="small">{{ f }}</n-tag>
              </div>
            </n-card>
          </n-tab-pane>
        </n-tabs>

        <!-- WCS 详情弹窗 -->
        <n-modal v-model:show="wcsDetailModal" title="WCS 指令详情" preset="card" style="width:1200px;max-width:98vw">
          <div v-if="wcsDetailRow">
            <n-text depth="2">
              {{ wcsDetailRow.time }} | {{ wcsDetailRow.task_key }} | {{ wcsDetailRow.action_type }} | {{ wcsDetailRow.task_step }}
            </n-text>
            <n-tag v-if="isLiftRow(wcsDetailRow)" size="tiny" type="info" style="margin-left:8px">Lift · 电梯报文 AB66</n-tag>
            <n-collapse v-model="wcsDetailCollapse" :default-expanded-names="['req']" style="margin-top:8px">
              <n-collapse-item
                :title="wcsDetailLiftReq ? `Request (电梯报文 AB66${wcsDetailLiftReq.count > 1 ? ' × ' + wcsDetailLiftReq.count : ''})` : 'Request (AGV 控制指令)'"
                name="req">
                <div v-if="wcsDetailLiftReqFrame" style="font-size:12px;line-height:1.8">
                  <n-text depth="2">
                    {{ wcsDetailLiftReqFrame.directionText }} · {{ wcsDetailLiftReqFrame.command.name }}
                    (0x{{ wcsDetailLiftReqFrame.command.hex }}) |
                    组编号 BNK={{ wcsDetailLiftReqFrame.bnk }} · 设备编号 NOD={{ wcsDetailLiftReqFrame.nod }} · LEN={{ wcsDetailLiftReqFrame.len }}
                  </n-text>
                  <n-data-table :columns="liftFieldColumns" :data="wcsDetailLiftReqFrame.fields"
                    size="small" :bordered="false" style="margin-top:4px;margin-bottom:4px" />
                  <n-text v-if="wcsDetailLiftReq.count > 1" depth="3" style="font-size:12px">
                    报文共 {{ wcsDetailLiftReq.count }} 帧（仅展示第 1 帧）：{{ liftFrameNames(wcsDetailLiftReq) }}
                  </n-text>
                  <div v-for="w in wcsDetailLiftReq.errors" :key="w">
                    <n-text type="warning" style="font-size:12px">⚠ {{ w }}</n-text>
                  </div>
                </div>
                <div v-else-if="wcsDetailReq?.isValid" style="font-size:12px;line-height:1.8">
                  <n-text>
                    指令类型: {{ wcsDetailReq.command.commandTypeText }} |
                    层级: {{ wcsDetailReq.command.layerText }} |
                    Port1: <n-tag :type="wcsDetailReq.command.port1 ? 'info' : 'default'" size="tiny">{{ wcsDetailReq.command.port1 ? '是' : '否' }}</n-tag>
                    Port2: <n-tag :type="wcsDetailReq.command.port2 ? 'info' : 'default'" size="tiny">{{ wcsDetailReq.command.port2 ? '是' : '否' }}</n-tag>
                    到位: {{ wcsDetailReq.command.agvArrived ? '✓' : '✗' }}
                    滚动: {{ wcsDetailReq.command.rollerAction ? '✓' : '✗' }}
                    TrayOk: {{ wcsDetailReq.command.agvTrayOk ? '✓' : '✗' }}
                    离开: {{ wcsDetailReq.command.agvLeave ? '✓' : '✗' }}
                    Tray: {{ wcsDetailReq.command.traySize === 1 ? '小' : wcsDetailReq.command.traySize === 2 ? '大' : wcsDetailReq.command.traySize }}
                    TrayID: {{ wcsDetailReq.trayId || '无' }}
                  </n-text>
                </div>
                <n-text v-else type="error" depth="3">{{ wcsDetailReq?.error || '解析失败' }}</n-text>
              </n-collapse-item>
              <hr>
            </n-collapse>

            <n-collapse v-model="wcsDetailCollapse">
              <n-collapse-item
                :title="wcsDetailLiftResp ? `Response (电梯报文 AB66${wcsDetailLiftResp.count > 1 ? ' × ' + wcsDetailLiftResp.count : ''})` : 'Response (EQ 状态)'"
                name="resp" style="">
                <div v-if="wcsDetailLiftRespFrame" style="font-size:12px;line-height:1.8">
                  <n-text depth="2">
                    {{ wcsDetailLiftRespFrame.directionText }} · {{ wcsDetailLiftRespFrame.command.name }}
                    (0x{{ wcsDetailLiftRespFrame.command.hex }}) |
                    楼层 {{ wcsDetailLiftRespFrame.floorText }} |
                    结果 <n-tag size="tiny" :type="wcsDetailLiftRespFrame.result === undefined ? 'default' : wcsDetailLiftRespFrame.result ? 'success' : 'error'">
                      {{ wcsDetailLiftRespFrame.result === undefined ? '不适用' : wcsDetailLiftRespFrame.result ? '成功' : '失败' }}
                    </n-tag>
                  </n-text>
                  <n-data-table :columns="liftFieldColumns" :data="wcsDetailLiftRespFrame.fields"
                    size="small" :bordered="false" style="margin-top:4px;margin-bottom:4px" />
                  <n-text v-if="wcsDetailLiftResp.count > 1" depth="3" style="font-size:12px">
                    报文共 {{ wcsDetailLiftResp.count }} 帧（仅展示第 1 帧）：{{ liftFrameNames(wcsDetailLiftResp) }}
                  </n-text>
                  <div v-for="w in wcsDetailLiftResp.errors" :key="w">
                    <n-text type="warning" style="font-size:12px">⚠ {{ w }}</n-text>
                  </div>
                </div>
                <div v-else-if="wcsDetailResp?.isValid">
                    下层光栅：{{ wcsDetailResp.gratingStatus.lowerGrating.text }} ； 
                    上层光栅：{{ wcsDetailResp.gratingStatus.upperGrating.text }}
                  <n-dataTable
                    :columns="[
                      { title: '层', key: 'layer', width: 20, render: (_, i) => i < Math.ceil(wcsDetailResp.ports.length / 2) ? '下' : '上' },
                      { title: '位置', key: 'portPosition', width: 80 },
                      { title: '就绪', key: 'ready', width: 60, render: (r) => r.status.readyStatus.text },
                      { title: 'TrayOk', key: 'trayOk', width: 80, render: (r) => r.status.trayOkStatus.text },
                      { title: '在线', key: 'online', width: 120, render: (r) => r.status.onlineStatus.text },
                      { title: 'Tray盘', key: 'present', width: 120, render: (r) => r.status.trayPresentStatus.text },
                      { title: '滚动', key: 'roller', width: 80, render: (r) => r.status.rollerStartStatus.text },
                      { title: '尺寸', key: 'size', width: 60, render: (r) => r.status.traySize.text },
                      { title: 'TrayID', key: 'trayId', width: 140 },
                    ]"
                    :data="wcsDetailResp.ports" size="small" :bordered="false" style="margin-top:4px;" :scroll-x="640" />
                </div>
                <n-text v-else-if="wcsDetailResp" type="error" depth="3">{{ wcsDetailResp.error || '解析失败' }}</n-text>
              </n-collapse-item>
            </n-collapse>

            <div style="font-family:monospace;font-size:11px;word-break:break-all;margin-top:8px">
              <span style="color:var(--n-primary-color);font-weight:600">RAW Request:</span>
              <n-text depth="3"> {{ wcsDetailRow.request }}</n-text>
            </div>
            <div style="font-family:monospace;font-size:11px;word-break:break-all;margin-top:4px">
              <span style="color:var(--n-success-color);font-weight:600">RAW Response:</span>
              <n-text depth="3"> {{ wcsDetailRow.response }}</n-text>
            </div>
          </div>
        </n-modal>
      </n-tab-pane>

      <!-- ═══ HK 地图 / 激光回放 ═══ -->
      <n-tab-pane name="hk" tab="HK 地图 / 激光">
        <HkMapView embedded />
      </n-tab-pane>

      <!-- ═══ 统一文件管理 ═══ -->
      <n-tab-pane name="files" tab="文件管理">
        <n-card size="small" title="日志文件管理">
          <n-space v-if="agvLogTypes.length || Object.keys(cleanUsage).length || rcdFiles.length || mapFiles.length || laserFiles.length"
            style="margin-bottom:12px">
            <n-tag v-for="t in agvLogTypes.filter((x) => x.key !== 'rcd')" :key="t.key" size="small"
              :type="fileCategory === t.category ? 'info' : 'default'">
              {{ t.label }}: {{ t.total_size_str }} ({{ t.file_count }} 个文件)
            </n-tag>
            <n-tag v-if="cleanUsage.wcslog" size="small" :type="fileCategory === 'wcslog' ? 'info' : 'default'">
              WCS: {{ cleanUsage.wcslog.total_size_str }} ({{ cleanUsage.wcslog.file_count }} 个文件)
            </n-tag>
            <n-tag v-if="cleanUsage.logbak" size="small" :type="fileCategory === 'logbak' ? 'info' : 'default'">
              log_bak: {{ cleanUsage.logbak.total_size_str }} ({{ cleanUsage.logbak.file_count }} 个文件)
            </n-tag>
            <n-tag size="small" :type="fileCategory === 'rcdlog' ? 'info' : 'default'">
              RCD 日志: {{ formatSize(rcdTotalSize) }} ({{ rcdFiles.length }} 个文件)
            </n-tag>
            <n-tag size="small" :type="fileCategory === 'hkmap' ? 'info' : 'default'">
              HK 地图: {{ formatSize(hkMapTotalSize) }} ({{ mapFiles.length }} 个文件)
            </n-tag>
            <n-tag size="small" :type="fileCategory === 'hklaser' ? 'info' : 'default'">
              激光回放: {{ formatSize(hkLaserTotalSize) }} ({{ laserFiles.length }} 个文件)
            </n-tag>
            <n-button text size="tiny" @click="loadAgvLogTypes(); loadCleanUsage(); loadRcdFiles(); loadMapFiles(); loadLaserFiles(); loadFileManager()">↻</n-button>
          </n-space>

          <n-space align="center" style="margin-bottom:12px" justify="space-between">
            <n-space align="center">
              <n-text>文件类型：</n-text>
              <n-select v-model:value="fileCategory" :options="fileCategoryOptions" size="small" style="width:230px" />
              <n-button @click="loadFileManager" :loading="fmLoading" size="small">刷新</n-button>
              <n-text depth="3" style="font-size:12px">支持上传与浏览器下载</n-text>
            </n-space>
            <n-space align="center">
              <n-button type="primary" size="small" :loading="fmUploading" @click="pickFmUpload">
                {{ fileCategory === 'rcdlog' ? '上传 .hiklog' : fileCategory === 'hkmap' ? '上传 .hk' : '上传文件' }}
              </n-button>
              <n-popconfirm @positive-click="deleteFmSelected">
                <template #trigger>
                  <n-button type="error" secondary size="small" :disabled="!fmSelected.length">删除选中</n-button>
                </template>
                确定要删除选中的 {{ fmSelected.length }} 个文件吗？
              </n-popconfirm>
              <n-popconfirm @positive-click="deleteFmAll">
                <template #trigger>
                  <n-button type="error" secondary size="small" :disabled="!fmFiles.length">清空全部</n-button>
                </template>
                确定要清空当前类型的全部 {{ fmFiles.length }} 个文件吗？
              </n-popconfirm>
            </n-space>
          </n-space>
          <input ref="fmUploadInput" type="file" :accept="fmUploadAccept" multiple style="display:none"
            @change="onFmUploadChange" />

          <n-dataTable
            :columns="fmColumns" :data="fmFiles" :loading="fmLoading" size="small" :bordered="false"
            :row-key="(r) => r.key" max-height="420" :scroll-x="640"
            v-model:checked-row-keys="fmSelected" />

          <!-- log_bak 解压进度 -->
          <div v-if="extractingFile" class="wcs-progress-bar" style="margin-top:12px">
            <n-text depth="3" style="font-size:12px">{{ extractingFile }}</n-text>
            <div class="progress-track">
              <div class="progress-fill" :style="{ width: (extractingProgress.percentage || 0) + '%' }"></div>
            </div>
            <n-text depth="3" style="font-size:12px">
              {{ extractingProgress.total > 1000 ? (extractingProgress.current / 1048576).toFixed(1) + '/' + (extractingProgress.total / 1048576).toFixed(1) + ' MB' : extractingProgress.current + '/' + extractingProgress.total }}
              ({{ extractingProgress.percentage }}%)
            </n-text>
          </div>

          <div v-if="extractingLogs.length" class="progress-area" style="margin-top:12px">
            <n-spin v-if="extractingFile" size="small" />
            <div class="log-lines">
              <div v-for="(entry, i) in extractingLogs" :key="i"
                :class="['log-line', entry.type]">
                <n-text :depth="entry.type === 'error' ? undefined : entry.type === 'success' ? undefined : 2"
                  :type="entry.type === 'error' ? 'error' : entry.type === 'success' ? 'success' : undefined">
                  {{ entry.text }}
                </n-text>
              </div>
            </div>
          </div>

          <n-text v-if="!fmLoading && !fmFiles.length" depth="3" style="margin-top:12px;display:block">
            {{ fileCategory === 'logbak'
              ? '暂无本地 log_bak 压缩包，请先在 WCS 日志 → 远程下载 中下载。'
              : '该类型暂无文件' }}
          </n-text>
        </n-card>
      </n-tab-pane>
    </n-tabs>

    <!-- PIO 详情弹窗 -->
    <n-modal v-model:show="pioDetailModal" title="PIO 位对比详情" preset="card" style="width: min(520px, 94vw)">
      <div v-if="pioCurrentGroup">
        <n-text depth="2">
          {{ pioCurrentGroup.start_time }} ~ {{ pioCurrentGroup.end_time }}<br />
          PIO Result: 0x{{ pioCurrentGroup.pio_result.toString(16).toUpperCase() }}
          &nbsp;|&nbsp; PIO Value: 0x{{ pioCurrentGroup.pio_value.toString(16).toUpperCase() }}
          &nbsp;|&nbsp; 合并 {{ pioCurrentGroup.count }} 行
        </n-text>
        <n-divider />
        <n-dataTable
          :columns="[
            { title: '位', key: 'bit', width: 50 },
            { title: '含义', key: 'name', width: 100 },
            { title: 'Result', key: 'result', width: 70 },
            { title: 'Value', key: 'value', width: 70 },
            { title: '状态', key: 'match', width: 80, render: (r) => h(NTag, { type: r.match ? 'success' : 'error', size: 'small' }, { default: () => r.match ? '√ 匹配' : 'X 不匹配' }) },
          ]"
          :data="compareBits(pioCurrentGroup.pio_result_bin, pioCurrentGroup.pio_value_bin)"
          size="small" :bordered="false" :scroll-x="400" />
      </div>
    </n-modal>

  </div>
</template>

<style scoped>
.log-parser-container {
  padding: 8px 12px;
  max-width: 1200px;
  margin: 0 auto;
}
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}
.page-head h2 {
  white-space: nowrap;
}
.disk-usage {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  min-width: 0;
}
.disk-usage span {
  white-space: nowrap;
}
.log-parser-container :deep(.n-data-table td) {
  white-space: nowrap;
}
.progress-area {
  margin-top: 12px;
  padding: 8px 12px;
  background: var(--n-color-embedded);
  border-radius: 6px;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  max-height: 320px;
  overflow-y: auto;
}
.log-lines {
  flex: 1;
  font-family: 'Consolas', 'Courier New', monospace;
  font-size: 13px;
  line-height: 1.7;
}
.log-line.error {
  color: var(--n-error-color);
}
.log-line.success {
  color: var(--n-success-color);
}
.log-line.progress {
  color: var(--n-primary-color);
}
.download-result {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.pio-result, .wcs-result {
  margin-top: 8px;
}
.hover-bar {
  height: 28px;
  padding: 3px 10px;
  margin-bottom: 4px;
  border-radius: 4px;
  font-size: 12px;
  /* line-height: 20px; */
  /* border: 1px solid transparent; */
  background: transparent;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.hover-bar.on {
  background: var(--n-info-color-suppl);
  border-color: var(--n-info-color);
}
.hover-bar-title {
  font-weight: 600;
  margin-right: 10px;
}
.hover-bar-line {
  color: var(--n-text-color-2);
  margin-right: 8px;
}
.hover-bar-line.hl-match {
  color: #e6a23c;
  font-weight: 600;
}
.hover-bar-line.hl-normal {
  color: #67c23a;
}
.hover-bar-raw {
  color: var(--n-text-color-3);
  font-family: monospace;
  font-size: 11px;
}
.wcs-progress-bar {
  padding: 8px 12px;
  background: var(--n-color-embedded);
  border-radius: 6px;
}
.progress-track {
  margin: 6px 0;
  height: 8px;
  background: #e0e0e0;
  border-radius: 4px;
  overflow: hidden;
}
[data-theme="dark"] .progress-track {
  background: #444;
}
.progress-fill {
  height: 100%;
  background: #2080f0;
  border-radius: 4px;
  transition: width 0.3s ease;
  min-width: 2px;
}

/* log 卡片网格 */
.log-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 8px;
  max-height: 400px;
  overflow-y: auto;
}
.log-card {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid var(--n-border-color, #e0e0e0);
  border-radius: 6px;
  cursor: pointer;
  transition: border-color 0.2s, background 0.2s;
}
.log-card:hover {
  border-color: #2080f0;
}
.log-card.checked {
  border-color: #2080f0;
  background: rgba(32, 128, 240, 0.06);
}
.log-card-body {
  display: flex;
  flex-direction: column;
  min-width: 0;
  font-size: 12px;
}
.log-card-name {
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.log-card-time {
  color: var(--n-text-color-3);
  font-size: 11px;
  margin-top: 2px;
}

/* ── 报文行视图 ─────────────────────────────────────────────────── */
.line-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 6px 10px;
  margin-bottom: 4px;
  border-radius: 6px;
  background: var(--n-color-embedded);
}
.frame-lines {
  /* 虚拟滚动容器：固定高度，行高与脚本中的 LINE_META_H / LINE_ROW_H 保持一致 */
  height: 460px;
  overflow-y: auto;
  overflow-x: hidden;
  font-family: 'Consolas', 'Courier New', monospace;
  contain: content;
}
.frame-spacer {
  width: 100%;
  pointer-events: none;
}
.frame-row {
  box-sizing: border-box;
  padding: 0 6px;
  border-bottom: 1px dashed var(--n-border-color, #e0e0e0);
  overflow: hidden;
}
.frame-row:hover {
  background: var(--n-color-embedded);
}
.frame-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 20px;
  font-size: 11px;
  color: var(--n-text-color-3);
  white-space: nowrap;
  overflow: hidden;
}
.frame-idx {
  min-width: 26px;
  text-align: right;
  color: var(--n-text-color-3);
}
.frame-time {
  color: var(--n-text-color-2);
}
.frame-step {
  color: var(--n-text-color-2);
}
.frame-flag {
  flex-shrink: 0;
  font-size: 10px;
  padding: 0 4px;
  border-radius: 3px;
  border: 1px solid transparent;
}
.frame-flag.lift {
  color: #9254de;
  border-color: #9254de;
  background: rgba(146, 84, 222, 0.12);
}
.frame-flag.ok {
  color: var(--n-success-color);
  border-color: var(--n-success-color);
}
.frame-flag.bad {
  color: var(--n-error-color);
  border-color: var(--n-error-color);
}
.frame-task {
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.frame-line {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 22px;
  padding: 0 4px;
  border-radius: 4px;
  cursor: pointer;
  font-size: 12px;
  line-height: 22px;
  white-space: nowrap;
  overflow: hidden;
}
.frame-line:hover {
  background: rgba(32, 128, 240, 0.08);
}
.frame-line.ab66 .frame-hex {
  color: #9254de;
  font-weight: 600;
}
.frame-line.off {
  opacity: 0.4;
  text-decoration: line-through;
}
.frame-kind {
  flex-shrink: 0;
  width: 30px;
  text-align: center;
  font-size: 10px;
  border-radius: 3px;
  background: var(--n-color-embedded);
  color: var(--n-text-color-3);
}
.frame-kind.request {
  color: var(--n-primary-color);
}
.frame-kind.response {
  color: var(--n-success-color);
}
.frame-hex {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.frame-act {
  flex-shrink: 0;
  display: flex;
  gap: 6px;
  opacity: 0;
  transition: opacity 0.15s;
  font-family: system-ui, -apple-system, 'Segoe UI', sans-serif;
}
.frame-line:hover .frame-act {
  opacity: 1;
}
.frame-act .act {
  font-size: 11px;
  color: var(--n-primary-color);
  cursor: pointer;
}
.frame-act .act:hover {
  text-decoration: underline;
}

/* ── 移动端适配 ─────────────────────────────────────────────── */
@media (max-width: 768px) {
  .log-parser-container {
    padding: 4px 6px;
    overflow-x: hidden;
  }

  .page-head {
    flex-wrap: wrap;
    align-items: flex-start;
  }

  .page-head h2 {
    font-size: 18px;
  }

  .disk-usage {
    flex-wrap: wrap;
  }

  .disk-usage span {
    white-space: normal !important;
  }

  /* 表单项改为上下布局，标签不再挤占输入框宽度 */
  .log-parser-container :deep(.n-form-item) {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto auto auto;
    grid-template-areas: "label" "blank" "feedback";
  }

  .log-parser-container :deep(.n-form-item .n-form-item-label) {
    width: auto !important;
    min-height: 0;
    padding: 0 0 4px !important;
    text-align: left;
  }

  .log-parser-container :deep(.n-form-item-blank) {
    min-width: 0;
  }

  /* 表单里写死的像素宽度（240 / 500 / 320 …）在手机上改为铺满 */
  .log-parser-container :deep(.n-input),
  .log-parser-container :deep(.n-input-number),
  .log-parser-container :deep(.n-base-selection) {
    width: 100% !important;
    min-width: 0 !important;
  }

  .log-parser-container :deep(.n-space) {
    width: 100%;
  }

  /* NSpace 的每一项在手机上独占一行，避免输入框被按钮挤窄 */
  .log-parser-container :deep(.n-space > div) {
    width: 100%;
    flex: 1 1 100%;
    min-width: 0;
  }

  /* 按钮组：允许多行，避免把页面撑宽 */
  .log-parser-container :deep(.n-space > .n-button),
  .log-parser-container :deep(.n-space > .n-button-group) {
    max-width: 100%;
  }

  .log-grid {
    grid-template-columns: 1fr;
  }

  .frame-lines {
    height: 55vh;
  }

  .log-lines {
    font-size: 12px;
  }

  .progress-area {
    padding: 6px 8px;
  }
}
</style>
