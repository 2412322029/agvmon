<script setup>
import {
  NAutoComplete, NButton, NCard, NCheckbox, NCollapse, NCollapseItem, NDataTable,
  NDivider, NForm, NFormItem, NInput,
  NModal, NPopconfirm, NPagination, NRadioButton, NRadioGroup, NSelect, NSpace, NSpin, NTabPane,
  NTabs, NTag, NText, NVirtualList, useMessage
} from 'naive-ui';
import { computed, h, ref, shallowRef, watch } from 'vue';
import AGVProtocolParser from './AGVProtocolParser.js';
import RcdLogView from './RcdLogView.vue';
import EvtSensLogView from './EvtSensLogView.vue';
import WpaLogView from './WpaLogView.vue';
import HkMapView from './HkMapView.vue';
import LogDiagPanel from '@/components/LogDiagPanel.vue';
import CtuStorageFlow from '@/components/CtuStorageFlow.vue';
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
const agvTab = ref(initMain === 'agv' && ['download', 'parse', 'rcd', 'evt_sens', 'wpa'].includes(initSub) ? initSub : 'download');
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
const agvDownloadSelected = ref([]);
const agvParseSelected = ref([]);
const agvParseLogs = ref([]);
const agvParseFileOptions = computed(() =>
  agvLocalFiles.value
    .filter((f) => f.filename.startsWith('AGV_'))
    .map((f) => ({
      label: `${f.filename}  (${formatSize(f.size)}  ${(f.mtime || '').replace('T', ' ').slice(0, 19)})`,
      value: f.filename,
    }))
);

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

// ── AGV 日志解析 state ────────────────────────────────────────────────
const agvParseResult = shallowRef(null);
const agvParseLoading = ref(false);
const agvParseTab = ref('timeline');
const agvCtuTab = ref('diag');
const timelineSelectedCategories = ref([]);
const timelineKeyword = ref('');
const timelineOnlyIssues = ref(false);
const timelineDetailModal = ref(false);
const timelineCurrentEvent = ref(null);
const agvParseTimeline = computed(() => agvParseResult.value?.timeline || []);
const timelineCategories = computed(() => agvParseResult.value?.summary?.timeline_categories || []);
const filteredTimeline = computed(() => {
  const selected = new Set(timelineSelectedCategories.value);
  const keyword = timelineKeyword.value.trim().toLowerCase();
  const onlyIssues = timelineOnlyIssues.value;
  return agvParseTimeline.value.filter((e) => {
    if (!selected.has(e.category)) return false;
    if (onlyIssues && !['warning', 'error'].includes(e.level)) return false;
    if (!keyword) return true;
    const hay = [
      e.time, e.end_time, e.title, e.summary, e.category_label,
      ...(e.fields || []).flatMap((f) => [String(f.label), String(f.value)]),
    ].filter(Boolean).join(' ').toLowerCase();
    return hay.includes(keyword);
  });
});

function toggleTimelineCategory(key) {
  const arr = timelineSelectedCategories.value;
  timelineSelectedCategories.value = arr.includes(key)
    ? arr.filter((k) => k !== key)
    : [...arr, key];
}
function selectAllTimelineCategories() {
  timelineSelectedCategories.value = timelineCategories.value.map((c) => c.key);
}
function resetTimelineFilter() {
  selectAllTimelineCategories();
  timelineKeyword.value = '';
  timelineOnlyIssues.value = false;
}
function showTimelineDetail(event) {
  timelineCurrentEvent.value = event;
  timelineDetailModal.value = true;
}
function levelTagType(level) {
  if (level === 'error') return 'error';
  if (level === 'warning') return 'warning';
  if (level === 'success') return 'success';
  return 'info';
}
function levelLabel(level) {
  return { error: '错误', warning: '警告', success: '成功' }[level] || '信息';
}
const agvCtuDiag = computed(() => agvParseResult.value?.ctu?.diagnosis || null);
const agvCtuMaterials = computed(() => agvParseResult.value?.ctu?.materials || {});
const ctuCheckFailCount = computed(
  () => (agvCtuMaterials.value.storage_checks || []).filter((c) => c.ret === 2).length,
);
function ctuStateText(v) {
  if (v === 0) return '无料箱';
  if (v === 1) return '有料箱';
  return '-';
}
function ctuCheckRetTagType(ret) {
  if (ret === 1) return 'success';
  if (ret === 2) return 'error';
  return 'warning';
}
function ctuFloorSeqText(events) {
  if (!events || !events.length) return '-';
  const seq = [events[0].old_status, ...events.map((e) => e.new_status)];
  return seq.map((v) => (v === 1 ? '有' : '无')).join(' → ');
}
function ctuGridLayers(grid) {
  return (grid?.material_info || []).filter((it) => it && it.value);
}
const agvDiag = computed(() => agvParseResult.value?.diagnosis || null);
const agvOverviewDiag = computed(() => agvDiag.value?.overview || []);
const agvTaskDiag = computed(() => agvDiag.value?.sections?.tasks || null);
const agvAlarmDiag = computed(() => agvDiag.value?.sections?.alarms || null);
const agvStatusDiag = computed(() => agvDiag.value?.sections?.status || null);
const agvSchemeDiag = computed(() => agvDiag.value?.sections?.schemes || null);
const agvPioDiag = computed(() => agvDiag.value?.sections?.pio || null);
function diagIssueCount(section) {
  return agvDiag.value?.sections?.[section]?.issues?.length || 0;
}
function diagTabLabel(label, section) {
  const n = diagIssueCount(section);
  return n ? `${label}（异常 ${n}）` : label;
}
function diagPioLabel() {
  const total = agvParseResult.value?.pio?.groups?.length || 0;
  const n = diagIssueCount('pio');
  return n ? `PIO 信号（${total}）（异常 ${n}）` : `PIO 信号（${total}）`;
}
const pioDetailModal = ref(false);
const pioCurrentGroup = ref(null);
const pioInfoMap = ['正常状态', '上仓位', '下仓位', '上料请求', '下料请求', '滚动信号', '完成信号', 'tray盘大小'];

const COL_LABELS = {
  time: '时间', start_time: '开始时间', end_time: '结束时间', duration: '时长(s)', count: '次数/行数',
  task_id: 'task_id', sub_task_id: 'sub_task_id', task_type: '类型值', task_type_label: '任务类型',
  move_type: '动作值', move_type_label: '动作类型', t_x: '目标X', t_y: '目标Y', t_dir: '目标角度',
  max_vel: '最大速度', tid: 'tid', stid: 'stid', cur_text: '当前位置(x,y,dir)',
  target_text: '目标点(x,y,dir)', final_target_text: '最终目标(x,y,dir)',
  mission_type: 'mission_type', mission_type_label: 'mission 类型', task_src: 'task_src',
  task_src_label: '任务来源', rack_text: '货架信息',
  m_type: '主类型', s_type: '子类型', grade: '等级', str: '描述', status_text: '状态',
  main_type_name: '主类型名称', sub_type_name: '子类型名称', alarm_category_label: '告警分类',
  catalog_grade: '手册等级', catalog_solution: '告警处理方法',
  code: '地码/退出码', label: '含义', ok: '成功', active: '活动', trig: 'trig',
  status: '状态值', status_label: '状态含义', s_tid: 's_tid', lifter_status: '举升状态',
  start_x: '起始X', start_y: '起始Y', end_x: '结束X', end_y: '结束Y',
  start_theta: '起始角度', end_theta: '结束角度', soc_start: '起始电量', soc_end: '结束电量',
  max_abs_vel: '最大|速度|', start_line: '起始行', end_line: '结束行',
  pio_result: 'PIO Result', pio_value: 'PIO Value',
  inway: '空车行进精度', outway: '空车非行进精度', dir: '空车角度精度',
  rack_inway: '背货行进精度', rack_outway: '背货非行进精度', rack_dir: '背货角度精度',
  put_inway: '放货行进精度', put_outway: '放货非行进精度',
  lift_inway: '举升行进精度', lift_outway: '举升非行进精度',
  threshold: '阈值', safe_dist: '安全距离', side_dec_dist: '侧向减速距离',
  agv_obs_outp_log: '日志序号', work_mode: '工作模式', b_mirco: '微型避障',
  b_main_disable: '主避障禁用', speed_limit: '限速', laser_sche: '激光方案',
  b_rot_sw: '旋转避障', b_filter_pod_leg: '过滤货架腿', recover_obs_dly: '恢复避障延时',
  action_type: '动作类型值', action_type_label: '动作类型', act: '执行机构动作',
  act_label: '动作含义', seq: 'seq', bin_height: '仓位高度', bin_theta: '仓位角度',
  bin_offset_low: '低位偏差', bin_offset_h: '高位偏差', ctnr_id: '料箱ID',
  ctnr_length: '料箱长度', width: '宽', height: '高', sto_col: '储位列', sto_row: '储位层',
  align_type: '对齐类型', b_cache_dock: '缓存对接', res_scene: '场景',
  lift_height: '举升高度', shelf_height: '货架高度', shelf_depth: '货架深度',
  bin_type: '仓位类型', ctnr_type: '容器类型', path_dir: '路径方向', mode: '模式',
  ret: 'ret', run: 'run', advance_tsk: 'advance_tsk', task_seq: 'task_seq',
  sid: 'sid', queue_idx: '队列索引', queue_num: '队列总数', cmd: 'cmd', cmd_label: '动作命令',
  param: '参数', i: '动作索引', merge: 'merge', work_type: 'work_type',
  state: '状态机状态', state_label: '状态含义', convert_state: '跳转状态',
  convert_state_label: '跳转含义', goto: '强制退出', in_loop: '循环标志',
  name: '名称', index: '索引', count: '次数', first_time: '首次时间', last_time: '末次时间',
  act_cmd: 'act_cmd', ret_counts: 'ret 分布', latest: '最新值',
  kind: '类别', param_switch_flag: '参数开关', plate_length_param: '实际伸缩距',
  decode_depth_value: '景深', material_length: '料箱长度', cset_get_camera_plane_to_actuator: '镜头面到机构',
  csec_get_get_material_target_offset: '取货伸缩增量', csec_get_put_material_target_offset: '放货伸缩增量',
  reco_dock_depth: '识别码深度', lift_run_offset: '识别偏差补偿', code2shelf: '码到货架',
  camera2plane: '相机到平面', vmd_adjust_axis_y_value: '镜头Y补偿', reco_sch: '识别方案',
  dock_height: '对接高度', code_height: '码高度',
  target_height: '目标高度', tmp_target_height: '临时目标高度', target_pos_param: '目标位置参数',
  zero_height: '推算零位', lifter_zero_height: '举升零位',
  reco_dock_sch: '识别对接方案', reco_dock_sch_label: '方案含义',
  reco_dock_bin_height: '识别仓位高度', reco_dock_code_centre_height: '识别码中心高度',
  reco_dock_actuator_height: '识别执行机构高度', reco_dock_x_offset: 'X偏移',
  reco_dock_stereo: '双目', code_main_type: '码主类型', code_main_type_label: '码主类型含义',
  code_sub_type: '码子类型', code_sub_type_label: '码子类型含义', code_size: '码L边',
  edge_size: '棋盘格尺寸', cam_main_type: '相机主类型', cam_idx: '相机索引',
  wait_camera_update_time: '等待相机更新', data_update_cnt: '更新次数', data_update_interval: '更新间隔',
  cam_idx_: '相机索引',
  depth: '景深', depth_y: 'Y向深度', axis_x: 'X偏差', axis_y: 'Y偏差', axis_z: 'Z偏差',
  theta: '角度偏差', euler_yaw: '航向角', yaw: 'yaw', x_offset: 'X偏移', y_offset: 'Y偏移',
  match_flag: '匹配标志', x: 'X', y: 'Y', reco_suc_flag: '识别成功标志', reco_flag: '识别标志',
  reco_success: '识别成功', wait_cnt: '等待次数', cam_idx: '相机索引',
  bin_business_type: '仓位业务类型', bin_type_code: '仓位类型编号', bin_loc_type: '二次定位类型',
  off: '最大允许偏差', bin_l: '仓位深', bin_w: '仓位宽', bin_h: '仓位高',
  code_type: '码类型', code_type_label: '码类型含义', sub_type: '码子类型',
  code_z_type: '码高度类型', code_z_type_label: '码高度含义', pos_x: '码X', pos_y: '码Y', pos_z: '码Z',
  size: '码L边', low_offset: '低位偏差', high_offset: '高位偏差',
  bin_sway_key: '伸缩避障', grid: '信标格大小',
  ctnr_business_type: '容器业务类型', ctnr_type_code: '容器类型编号',
  size_l: '普通容器深', size_w: '普通容器宽', size_h: '普通容器高',
  bot_size_l: '斜插料箱深', bot_size_w: '斜插料箱宽', loc: '定位开关',
  code_pos_x: '容器码X', code_pos_y: '容器码Y', code_pos_z: '容器码Z',
  ctnr_code_grid_size: '容器信标格大小', found: '匹配', type_code: '类型编号', match_idx: '匹配索引',
  raw: '原始内容', target_state: '目标状态', cur_state: '当前/目标状态', check_method: '校验方式',
  check_mask: '校验掩码', detail: '详情', storage_grid_exist: '储位存在',
  act_exist: '执行机构料箱', act_material_id: '执行机构料箱ID',
  material_exist_mask: '料箱存在掩码', material_info: '各层储位料箱',
  material_info_text: '各层储位料箱', floor: '储位层', target_state_text: '期望状态',
  cur_state_text: '当前状态', ret_text: '校验结果', expand_stat: '扩展状态',
  old_status: '变化前', new_status: '变化后', lift: '举升', sway: '摆动', rot: '旋转',
  act_weight: '执行机构重量',
  active_count: '活动次数', unmatched_count: '未匹配开始',
  total_duration: '累计时长(s)', max_duration: '最长时长(s)', status_type: '状态类型',
  occurrences: '重复次数', transition_text: '状态转移',
};

const DENOISE_LABELS = { ...COL_LABELS, time: '首次时间' };
function dcols(rows, order = null) {
  return cols(rows, order, DENOISE_LABELS);
}

function fmtCell(v) {
  if (v === null || v === undefined || v === '') return '-';
  if (typeof v === 'boolean') return v ? '是' : '否';
  if (Array.isArray(v)) {
    if (!v.length) return '-';
    const parts = v.map((it) => {
      if (it && typeof it === 'object' && 'index' in it && 'value' in it) {
        return it.value ? `层${it.index} ${it.value}` : '';
      }
      return fmtCell(it);
    }).filter((x) => x && x !== '-');
    return parts.length ? parts.join(' / ') : '-';
  }
  if (typeof v === 'object') {
    if ('index' in v && 'value' in v) return v.value || '-';
    return JSON.stringify(v);
  }
  return String(v);
}

function cols(rows, order = null, labels = COL_LABELS) {
  const list = Array.isArray(rows) ? rows : [];
  const keys = order && order.length
    ? order
    : Array.from(new Set(list.flatMap((r) => Object.keys(r || {}))));
  return keys.map((k) => ({
    title: labels[k] || k,
    key: k,
    ellipsis: { tooltip: true },
    render: (row) => fmtCell(row?.[k]),
  }));
}

function pageOpts(rows, pageSize = 15) {
  return Array.isArray(rows) && rows.length > pageSize ? { pageSize } : false;
}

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
  agvDownloadSelected.value = [];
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
  if (!agvDownloadSelected.value.length) {
    message.warning('请选择要下载的文件');
    return;
  }
  agvDownloading.value = true;
  agvDownloadLogs.value = [];
  agvDownloadFiles.value = [];

  const filenames = [...agvDownloadSelected.value];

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

// ── AGV 日志解析 (SSE) ────────────────────────────────────────────────
function applyAgvParseResult(data) {
  agvParseResult.value = data;
  agvParseTab.value = 'timeline';
  agvCtuTab.value = 'diag';
  timelineSelectedCategories.value = (data?.summary?.timeline_categories || []).map((c) => c.key);
  timelineKeyword.value = '';
  timelineOnlyIssues.value = false;
  timelineDetailModal.value = false;
  const s = data?.summary;
  if (!s) return;
  message.success(`AGV 日志解析完成：${s.robot_model}，${s.total_lines} 行`);
  const counts = s.counts || {};
  return `解析完成：${s.robot_model}，${s.total_lines} 行，` +
    `时间线 ${counts.timeline_events ?? 0} 条，任务执行 ${counts.executions ?? 0}，` +
    `告警 ${counts.alarms ?? 0}，PIO ${counts.pio_groups ?? 0} 组` +
    (data?.ctu?.has_data ? `，CTU 动作 ${counts.ctu_actions ?? 0}` : '');
}

async function runAgvAnalysis() {
  if (!agvParseSelected.value.length) {
    message.warning('请选择要解析的 AGV 日志文件');
    return;
  }
  if (agvParseSelected.value.length > 5) {
    message.warning('一次最多解析 5 个 AGV 日志文件');
    return;
  }
  if (!agvParseSelected.value.every(f => f.startsWith('AGV_'))) {
    message.warning('AGV 日志解析仅支持 AGV_ 开头的 AGV 日志文件');
    return;
  }
  agvParseLoading.value = true;
  agvParseResult.value = null;
  agvParseLogs.value = [];
  const filenames = [...agvParseSelected.value];
  const addLog = (text, type = 'info') => agvParseLogs.value.push({ text, type, time: Date.now() });
  try {
    addLog(`开始解析 AGV 日志：${filenames.join(', ')}`);
    const res = await fetch(`${apiBase}/agv_logs/analyze_local`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(filenames),
    });
    const data = await res.json();
    if (res.ok) {
      const summary = applyAgvParseResult(data);
      addLog(summary || '解析完成', 'success');
    } else {
      message.error(data.detail || 'AGV 日志解析失败');
      addLog(data.detail || 'AGV 日志解析失败', 'error');
    }
  } catch (e) {
    message.error('AGV 日志解析请求失败: ' + e.message);
    addLog('AGV 日志解析请求失败: ' + e.message, 'error');
  } finally {
    agvParseLoading.value = false;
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
  agvDownloadSelected.value = [];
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
          <!-- 日志下载 -->
          <n-tab-pane name="download" tab="日志下载">
            <n-card size="small" title="从 AGV 下载日志">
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
                  <n-select multiple v-model:value="agvDownloadSelected"
                    :options="agvRemoteFiles.map(f => ({ label: `${f.name}  (${f.size_str}  ${f.mtime})`, value: f.name }))"
                    placeholder="选择要下载的文件（支持该目录下任意文件）" filterable clearable style="min-width:500px" />
                </n-form-item>
                <n-form-item v-if="agvRemoteFiles.length">
                  <n-space>
                    <n-text depth="3">{{ agvDownloadSelected.length }} / {{ agvRemoteFiles.length }} 个文件</n-text>
                    <n-button type="primary" @click="downloadAgvLogs" :loading="agvDownloading"
                      :disabled="!agvDownloadSelected.length">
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

              </n-form>

              <div v-if="agvDownloadLogs.length" class="progress-area">
                <n-spin v-if="agvDownloading" size="small" />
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
            </n-card>
          </n-tab-pane>

          <!-- 通用 AGV 日志解析 -->
          <n-tab-pane name="parse" tab="AGV 日志解析">
            <n-card size="small" title="AGV 日志解析（潜伏机器人 / 料箱 CTU，含 PIO 信号）">
              <n-form label-placement="left" label-width="100">
                <n-form-item label="日志文件">
                  <n-space align="center">
                    <n-select multiple v-model:value="agvParseSelected"
                      :options="agvParseFileOptions"
                      placeholder="选择已下载到服务器的 AGV_ 日志文件（可多选，同一车辆最多 5 个）"
                      filterable clearable style="min-width:520px" :max-tag-count="3" />
                    <n-button @click="loadAgvLocalFiles" :loading="agvLocalLoading" size="small" secondary>刷新</n-button>
                  </n-space>
                </n-form-item>
                <n-form-item>
                  <n-text depth="3" style="font-size:12px">
                    仅支持 AGV_ 开头的 AGV 原始日志；请先在「日志下载」页下载，或在「文件管理」上传
                  </n-text>
                </n-form-item>
                <n-form-item v-if="agvParseSelected.length">
                  <n-space>
                    <n-text depth="3">{{ agvParseSelected.length }} / 5 个文件</n-text>
                    <n-button type="primary" @click="runAgvAnalysis" :loading="agvParseLoading"
                      :disabled="!agvParseSelected.length">
                      开始解析
                    </n-button>
                  </n-space>
                </n-form-item>
              </n-form>

              <div v-if="agvParseLogs.length" class="progress-area">
                <n-spin v-if="agvParseLoading" size="small" />
                <div class="log-lines">
                  <div v-for="(entry, i) in agvParseLogs" :key="i"
                    :class="['log-line', entry.type]">
                    <n-text :depth="entry.type === 'error' ? undefined : entry.type === 'success' ? undefined : 2"
                      :type="entry.type === 'error' ? 'error' : entry.type === 'success' ? 'success' : undefined">
                      {{ entry.text }}
                    </n-text>
                  </div>
                </div>
              </div>

              <!-- 统一 AGV 日志解析结果（含 PIO 信号） -->
              <div v-if="agvParseResult" class="agv-parse-result">
                <n-divider style="margin:12px 0 8px">AGV 日志解析结果</n-divider>
                <n-tabs v-model:value="agvParseTab" type="line" size="small">
                  <!-- 时间线（虚拟列表） -->
                  <n-tab-pane name="timeline" :tab="`时间线（去噪 ${agvParseTimeline.length}）`">
                    <div class="tl-toolbar">
                      <div class="tl-chips">
                        <button type="button" class="tl-filter-chip"
                          :class="{ on: timelineCategories.length > 0 && timelineSelectedCategories.length === timelineCategories.length }"
                          @click="selectAllTimelineCategories">全部</button>
                        <button v-for="c in timelineCategories" :key="c.key" type="button"
                          :class="['tl-filter-chip', c.key, { on: timelineSelectedCategories.includes(c.key) }]"
                          @click="toggleTimelineCategory(c.key)">
                          {{ c.label }} {{ c.count }}
                        </button>
                        <button type="button" class="tl-filter-chip issue"
                          :class="{ on: timelineOnlyIssues }"
                          @click="timelineOnlyIssues = !timelineOnlyIssues">
                          仅告警/异常
                        </button>
                      </div>
                      <div class="tl-search">
                        <n-input v-model:value="timelineKeyword" size="small" clearable
                          placeholder="搜索时间、标题、内容或字段..." style="width:240px" />
                        <n-button size="small" secondary @click="resetTimelineFilter">重置</n-button>
                        <n-text depth="3" style="font-size:12px">
                          显示 {{ filteredTimeline.length }} / {{ agvParseTimeline.length }} 条（重复日志已合并，保留状态变化与转移）· 点击事件查看详情
                        </n-text>
                      </div>
                    </div>
                    <div v-if="filteredTimeline.length" class="tl-list-wrap">
                      <n-virtual-list
                        style="height:600px;max-height:68vh"
                        :items="filteredTimeline"
                        :item-size="104"
                        key-field="id">
                        <template #default="{ item }">
                          <div class="tl-item" @click="showTimelineDetail(item)">
                            <div class="tl-time">
                              <div class="tl-clock">{{ (item.time || '').slice(11) || '-' }}</div>
                              <div class="tl-date">{{ (item.time || '').slice(0, 10) }}</div>
                              <div v-if="item.end_time && item.end_time.slice(11) !== (item.time || '').slice(11)" class="tl-duration">→ {{ item.end_time.slice(11) }}</div>
                              <div v-else-if="item.duration !== null && item.duration !== undefined" class="tl-duration">{{ item.duration }}s</div>
                            </div>
                            <div class="tl-axis">
                              <span :class="['tl-dot', item.category, item.level]"></span>
                            </div>
                            <div :class="['tl-card', item.category, item.level]">
                              <div class="tl-card-head">
                                <span :class="['tl-cat', item.category]">{{ item.category_label }}</span>
                                <span class="tl-title">{{ item.title }}</span>
                                <span :class="['tl-level', item.level]">{{ levelLabel(item.level) }}</span>
                              </div>
                              <div class="tl-summary">{{ item.summary }}</div>
                            </div>
                          </div>
                        </template>
                      </n-virtual-list>
                    </div>
                    <n-text v-else depth="3">没有符合筛选条件的时间线事件</n-text>
                  </n-tab-pane>

                  <!-- 概览 -->
                  <n-tab-pane name="overview" tab="概览">
                    <n-divider orientation="left" style="margin-top:0">异常诊断总览</n-divider>
                    <LogDiagPanel :issues="agvOverviewDiag" empty-text="未发现异常" show-section />
                    <n-divider orientation="left" style="margin:12px 0 8px">基础信息</n-divider>
                    <div class="parse-summary">
                      <div class="parse-stat"><span>车型</span><strong>{{ agvParseResult.summary.robot_model }}</strong></div>
                      <div class="parse-stat"><span>CarID / RobotID</span><strong>{{ agvParseResult.summary.carid || '-' }} / {{ (agvParseResult.summary.robot_ids || []).join(', ') || '-' }}</strong></div>
                      <div class="parse-stat"><span>时间范围</span><strong>{{ agvParseResult.summary.start_time || '-' }} ~ {{ agvParseResult.summary.end_time || '-' }}</strong></div>
                      <div class="parse-stat"><span>总行数</span><strong>{{ agvParseResult.summary.total_lines }}</strong></div>
                      <div class="parse-stat"><span>任务下发</span><strong>{{ agvParseResult.summary.counts.dispatch_lines }} 行 / {{ agvParseResult.summary.counts.dispatch_groups }} 组</strong></div>
                      <div class="parse-stat"><span>任务执行</span><strong>{{ agvParseResult.summary.counts.executions }}</strong></div>
                      <div class="parse-stat"><span>告警</span><strong>{{ agvParseResult.summary.counts.alarms }} 条（活动 {{ agvParseResult.summary.counts.alarms_active }}）</strong></div>
                      <div class="parse-stat"><span>trig_event</span><strong>{{ agvParseResult.summary.counts.trig_events }}</strong></div>
                      <div class="parse-stat"><span>状态上报</span><strong>{{ agvParseResult.summary.counts.status_lines }} 行 / {{ agvParseResult.summary.counts.status_segments }} 段</strong></div>
                      <div class="parse-stat"><span>PIO 信号</span><strong>{{ agvParseResult.summary.counts.pio_groups }} 组 / {{ agvParseResult.summary.counts.pio_lines }} 行</strong></div>
                      <div v-if="agvParseResult.ctu.has_data" class="parse-stat">
                        <span>CTU 执行</span><strong>{{ agvParseResult.summary.counts.ctu_actions }} 动作 / {{ agvParseResult.summary.counts.ctu_exit_errors }} 异常退出</strong>
                      </div>
                    </div>
                    <n-text depth="3" style="font-size:12px;display:block;margin-top:6px">
                      特征识别：潜伏 {{ agvParseResult.summary.features.latent }} / 料箱 {{ agvParseResult.summary.features.ctu }}；
                      文件：{{ (agvParseResult.summary.files || []).join(', ') }}
                    </n-text>
                    <div v-if="agvParseResult.status.latest" class="parse-latest">
                      <n-divider orientation="left" style="margin:10px 0 6px">最新状态（Send up）</n-divider>
                      <n-space size="small">
                        <n-tag size="small" type="info">时间 {{ agvParseResult.status.latest.time }}</n-tag>
                        <n-tag size="small">robotID {{ agvParseResult.status.latest.robot_id ?? '-' }}</n-tag>
                        <n-tag size="small">tid {{ agvParseResult.status.latest.tid ?? '-' }} / s_tid {{ agvParseResult.status.latest.s_tid ?? '-' }}</n-tag>
                        <n-tag size="small" type="warning">status {{ agvParseResult.status.latest.status_text }}<template v-if="agvParseResult.status.latest.status_label">（{{ agvParseResult.status.latest.status_label }}）</template></n-tag>
                        <n-tag size="small">x {{ agvParseResult.status.latest.x ?? '-' }}，y {{ agvParseResult.status.latest.y ?? '-' }}，θ {{ agvParseResult.status.latest.theta ?? '-' }}</n-tag>
                        <n-tag size="small">vel {{ agvParseResult.status.latest.vel ?? '-' }} / rot {{ agvParseResult.status.latest.rot ?? '-' }}</n-tag>
                        <n-tag size="small" type="success">SOC {{ agvParseResult.status.latest.soc ?? '-' }}%</n-tag>
                        <n-tag size="small">地码 {{ agvParseResult.status.latest.code || '-' }}</n-tag>
                        <n-tag v-if="agvParseResult.status.latest.lifter_status !== undefined" size="small">举升 {{ agvParseResult.status.latest.lifter_status }}</n-tag>
                      </n-space>
                    </div>
                  </n-tab-pane>

                  <!-- 任务 -->
                  <n-tab-pane name="tasks" :tab="diagTabLabel('任务', 'tasks')">
                    <LogDiagPanel v-if="agvTaskDiag" :issues="agvTaskDiag.issues" empty-text="未发现任务异常" />
                    <n-collapse style="margin-top:10px">
                      <n-collapse-item :title="`全部任务明细（下发 ${agvParseResult.tasks.dispatches.length} 组 / 执行 ${agvParseResult.tasks.executions.length} 条）`" name="detail">
                        <n-divider orientation="left" style="margin-top:0">
                          任务下发（{{ agvParseResult.summary.counts.dispatch_lines }} 行 → {{ agvParseResult.tasks.dispatches.length }} 组）
                        </n-divider>
                        <n-data-table v-if="agvParseResult.tasks.dispatches.length" size="small" :bordered="false" :scroll-x="900"
                          :pagination="pageOpts(agvParseResult.tasks.dispatches)"
                          :columns="cols(agvParseResult.tasks.dispatches, ['time','end_time','duration','count','task_id','sub_task_id','task_type','task_type_label','move_type','move_type_label','t_x','t_y','t_dir','max_vel'])"
                          :data="agvParseResult.tasks.dispatches" />
                        <n-text v-else depth="3">无任务下发记录（send task to sched）</n-text>

                        <n-divider orientation="left">任务执行（{{ agvParseResult.tasks.executions.length }}）</n-divider>
                        <n-data-table v-if="agvParseResult.tasks.executions.length" size="small" :bordered="false" :scroll-x="1100"
                          :pagination="pageOpts(agvParseResult.tasks.executions)"
                          :columns="cols(agvParseResult.tasks.executions, ['time','tid','stid','task_type','task_type_label','move_type','move_type_label','cur_text','target_text','final_target_text','max_vel','mission_type','mission_type_label','task_src','task_src_label','rack_text'])"
                          :data="agvParseResult.tasks.executions" />
                        <n-text v-else depth="3">无任务执行记录（new_task）</n-text>
                      </n-collapse-item>
                    </n-collapse>
                  </n-tab-pane>

                  <!-- 告警 -->
                  <n-tab-pane name="alarms" :tab="diagTabLabel('告警', 'alarms')">
                    <LogDiagPanel v-if="agvAlarmDiag" :issues="agvAlarmDiag.issues" empty-text="未发现异常告警" />
                    <template v-if="agvAlarmDiag && agvAlarmDiag.groups.length">
                      <n-divider orientation="left" style="margin:12px 0 8px">告警聚合（按类型，{{ agvAlarmDiag.groups.length }} 组）</n-divider>
                      <n-data-table size="small" :bordered="false" :scroll-x="1100"
                        :pagination="pageOpts(agvAlarmDiag.groups)"
                        :columns="cols(agvAlarmDiag.groups, ['main_type_name','sub_type_name','alarm_category_label','grade','count','active_count','unmatched_count','total_duration','max_duration','first_time','last_time'])"
                        :data="agvAlarmDiag.groups" />
                    </template>
                    <n-collapse style="margin-top:10px">
                      <n-collapse-item :title="`全部告警与触发记录（告警 ${agvParseResult.alarms.length} 条 / trig_event 去噪后 ${agvParseResult.trig_events.length} 组，原始 ${agvParseResult.summary.counts.trig_events} 条）`" name="detail">
                        <n-divider orientation="left" style="margin-top:0">ALARM_PROC 告警（{{ agvParseResult.alarms.length }}）</n-divider>
                        <n-data-table v-if="agvParseResult.alarms.length" size="small" :bordered="false" :scroll-x="900"
                          :pagination="pageOpts(agvParseResult.alarms)"
                          :columns="cols(agvParseResult.alarms, ['start_time','end_time','duration','m_type','main_type_name','s_type','sub_type_name','alarm_category_label','grade','catalog_grade','status_text','str','catalog_solution'])"
                          :data="agvParseResult.alarms" />
                        <n-text v-else depth="3">无告警记录</n-text>
                        <template v-if="agvParseResult.trig_events.length">
                          <n-divider orientation="left">trig_event（去噪后 {{ agvParseResult.trig_events.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="760"
                            :pagination="pageOpts(agvParseResult.trig_events)"
                            :columns="dcols(agvParseResult.trig_events, ['time','occurrences','last_time','m_type','main_type_name','s_type','sub_type_name','code','trig'])"
                            :data="agvParseResult.trig_events" />
                        </template>
                      </n-collapse-item>
                    </n-collapse>
                  </n-tab-pane>

                  <!-- 状态 -->
                  <n-tab-pane name="status" :tab="diagTabLabel('状态', 'status')">
                    <LogDiagPanel v-if="agvStatusDiag" :issues="agvStatusDiag.issues" empty-text="未发现异常状态" />
                    <template v-if="agvStatusDiag && agvStatusDiag.abnormal_segments.length">
                      <n-divider orientation="left" style="margin:12px 0 8px">
                        异常状态分段（{{ agvStatusDiag.abnormal_segments.length }}）
                      </n-divider>
                      <n-data-table size="small" :bordered="false" :scroll-x="1100"
                        :pagination="pageOpts(agvStatusDiag.abnormal_segments)"
                        :columns="cols(agvStatusDiag.abnormal_segments, ['start_time','end_time','duration','status_text','status_label','status_type','tid','code'])"
                        :data="agvStatusDiag.abnormal_segments" />
                    </template>
                    <n-collapse style="margin-top:10px">
                      <n-collapse-item :title="`全部状态明细（分段 ${agvParseResult.status.segments.length} 条）`" name="detail">
                        <n-divider orientation="left" style="margin-top:0">状态分布</n-divider>
                        <n-data-table size="small" :bordered="false" :scroll-x="500"
                          :columns="cols(agvParseResult.status.distribution, ['status_text','status','label','count'])"
                          :data="agvParseResult.status.distribution" />
                        <n-divider orientation="left">状态分段（{{ agvParseResult.status.segments.length }}）</n-divider>
                        <n-data-table v-if="agvParseResult.status.segments.length" size="small" :bordered="false" :scroll-x="1300"
                          :pagination="pageOpts(agvParseResult.status.segments)"
                          :columns="cols(agvParseResult.status.segments, ['start_time','end_time','duration','status_text','status_label','tid','s_tid','code','lifter_status','start_x','start_y','start_theta','end_x','end_y','end_theta','soc_start','soc_end','max_abs_vel','count'])"
                          :data="agvParseResult.status.segments" />
                        <n-text v-else depth="3">无状态上报记录（Send up）</n-text>
                      </n-collapse-item>
                    </n-collapse>
                  </n-tab-pane>

                  <!-- 方案参数 -->
                  <n-tab-pane name="schemes" :tab="diagTabLabel('方案参数', 'schemes')">
                    <LogDiagPanel v-if="agvSchemeDiag" :issues="agvSchemeDiag.issues" empty-text="未发现方案参数异常" />
                    <template v-if="agvSchemeDiag">
                      <n-divider orientation="left" style="margin:12px 0 8px">方案参数概览</n-divider>
                      <div class="parse-summary">
                        <div class="parse-stat"><span>精度方案</span><strong>原始 {{ agvSchemeDiag.precs_params }} 条 → 去噪 {{ agvParseResult.schemes.precs_params.length }} 组</strong></div>
                        <div class="parse-stat"><span>平台激光方案</span><strong>原始 {{ agvSchemeDiag.laser_plans }} 条 → 去噪 {{ agvParseResult.schemes.laser_plans.length }} 组</strong></div>
                        <div class="parse-stat"><span>机器人激光方案输出</span><strong>原始 {{ agvSchemeDiag.obs_outputs }} 条 → 去噪 {{ agvParseResult.schemes.obs_outputs.length }} 组</strong></div>
                      </div>
                    </template>
                    <n-collapse style="margin-top:10px">
                      <n-collapse-item title="全部方案参数明细" name="detail">
                        <n-divider orientation="left" style="margin-top:0">精度方案（precs params，去噪后 {{ agvParseResult.schemes.precs_params.length }} 条）</n-divider>
                        <n-data-table v-if="agvParseResult.schemes.precs_params.length" size="small" :bordered="false" :scroll-x="1200"
                          :columns="dcols(agvParseResult.schemes.precs_params, ['time','occurrences','last_time','inway','outway','dir','rack_inway','rack_outway','rack_dir','put_inway','put_outway','lift_inway','lift_outway'])"
                          :data="agvParseResult.schemes.precs_params" />
                        <n-text v-else depth="3">无精度方案记录</n-text>

                        <n-divider orientation="left">平台激光方案（set obs threshold / safe dist，去噪后 {{ agvParseResult.schemes.laser_plans.length }} 组）</n-divider>
                        <n-data-table v-if="agvParseResult.schemes.laser_plans.length" size="small" :bordered="false" :scroll-x="800"
                          :columns="dcols(agvParseResult.schemes.laser_plans, ['time','occurrences','last_time','threshold','safe_dist','side_dec_dist'])"
                          :data="agvParseResult.schemes.laser_plans" />
                        <n-text v-else depth="3">无平台激光方案记录</n-text>

                        <n-divider orientation="left">机器人激光方案输出（agv_obs_outp_log，去噪后 {{ agvParseResult.schemes.obs_outputs.length }} 组）</n-divider>
                        <n-data-table v-if="agvParseResult.schemes.obs_outputs.length" size="small" :bordered="false" :scroll-x="1100"
                          :pagination="pageOpts(agvParseResult.schemes.obs_outputs)"
                          :columns="dcols(agvParseResult.schemes.obs_outputs, ['time','occurrences','last_time','agv_obs_outp_log','work_mode','b_mirco','b_main_disable','speed_limit','laser_sche','safe_dist','b_rot_sw','b_filter_pod_leg','recover_obs_dly'])"
                          :data="agvParseResult.schemes.obs_outputs" />
                        <n-text v-else depth="3">无激光方案输出记录</n-text>
                      </n-collapse-item>
                    </n-collapse>
                  </n-tab-pane>

                  <!-- PIO 信号（合并到统一解析结果中） -->
                  <n-tab-pane name="pio" :tab="diagPioLabel()">
                    <template v-if="agvParseResult.pio.groups.length">
                      <LogDiagPanel v-if="agvPioDiag" :issues="agvPioDiag.issues" empty-text="未发现 PIO 信号异常" />
                      <n-collapse style="margin-top:10px">
                        <n-collapse-item :title="`PIO 分组明细（${agvParseResult.pio.groups.length} 组）`" name="detail">
                          <n-divider orientation="left" style="margin-top:0">PIO 位对比分析（agv_check_pio_input）</n-divider>
                          <n-data-table v-if="agvParseResult.pio.groups.length"
                            :columns="[
                              { title: '#', key: 'index', width: 50, render: (_, i) => i + 1 },
                              { title: '时间段', key: 'time', render: (r) => `${r.start_time} ~ ${r.end_time}` },
                              { title: 'PIO Result', key: 'pio_result', width: 100, render: (r) => '0x' + r.pio_result.toString(16).toUpperCase() },
                              { title: 'PIO Value', key: 'pio_value', width: 100, render: (r) => '0x' + r.pio_value.toString(16).toUpperCase() },
                              { title: '合并行数', key: 'count', width: 80 },
                              { title: '操作', key: 'actions', width: 80, render: (r) => h(NButton, { size: 'tiny', onClick: () => showPioDetail(r) }, { default: () => '详情' }) },
                            ]"
                            :data="agvParseResult.pio.groups" size="small" :bordered="false"
                            :pagination="pageOpts(agvParseResult.pio.groups)" :scroll-x="620" />
                        </n-collapse-item>
                      </n-collapse>
                    </template>
                    <n-text v-else depth="3">日志中未找到 PIO 信号记录</n-text>
                  </n-tab-pane>

                  <!-- 料箱机器人 CTU -->
                  <n-tab-pane v-if="agvParseResult.ctu.has_data" name="ctu" :tab="diagTabLabel('料箱 CTU', 'ctu')">
                    <n-text depth="3" style="font-size:12px;display:block;margin-bottom:8px">
                      列表已去噪：重复/周期行合并为一条（显示首次时间、重复次数与末次时间），重点保留状态变化与状态转移
                    </n-text>
                    <n-tabs v-model:value="agvCtuTab" type="segment" size="small">
                      <n-tab-pane name="diag" tab="异常诊断">
                        <template v-if="agvCtuDiag">
                          <div class="parse-summary" style="margin-top:0">
                            <div class="parse-stat">
                              <span>任务退出</span>
                              <strong>{{ agvCtuDiag.exit_ok + agvCtuDiag.exit_fail }} 次<template v-if="agvCtuDiag.exit_fail">，异常 {{ agvCtuDiag.exit_fail }} 次</template></strong>
                            </div>
                            <div v-for="c in agvCtuDiag.exit_codes" :key="c.code" class="parse-stat">
                              <span>退出码 {{ c.code }}（{{ c.ok ? '正常' : '异常' }}）</span>
                              <strong :class="{ 'ctu-err-text': !c.ok }">{{ c.label || '未知' }} × {{ c.count }}</strong>
                            </div>
                            <div class="parse-stat">
                              <span>储位层状态校验</span>
                              <strong>{{ (agvCtuMaterials.storage_checks || []).length }} 组<template v-if="ctuCheckFailCount">，失败 {{ ctuCheckFailCount }} 组</template></strong>
                            </div>
                            <div class="parse-stat">
                              <span>储位存在传感器变化</span>
                              <strong>{{ (agvCtuMaterials.storage_floor_events || []).length }} 次</strong>
                            </div>
                            <div class="parse-stat">
                              <span>各层储位变化</span>
                              <strong>{{ (agvCtuMaterials.storage_grid_events || []).length }} 次（原始快照 {{ agvCtuMaterials.storage_grid_total ?? 0 }} 行）</strong>
                            </div>
                          </div>

                          <n-divider orientation="left" style="margin:12px 0 8px">
                            异常退出诊断（{{ agvCtuDiag.failures.length }} 条）
                          </n-divider>
                          <n-text v-if="!agvCtuDiag.failures.length" type="success">未发现 CTU 异常退出</n-text>
                          <div v-for="(f, idx) in agvCtuDiag.failures" :key="idx" class="ctu-fail-card">
                            <div class="ctu-fail-head">
                              <n-tag size="small" type="error" :bordered="false">退出码 {{ f.code }}</n-tag>
                              <strong>{{ f.label || '未知退出码' }}</strong>
                              <span class="ctu-fail-muted">{{ f.time }}</span>
                            </div>
                            <div class="ctu-fail-detail">{{ f.detail || '日志中未找到进一步上下文' }}</div>
                            <div class="ctu-fail-rows">
                              <div v-if="f.storage_check" class="ctu-fail-row">
                                <span class="ctu-fail-key">储位状态校验</span>
                                <n-space size="small" align="center">
                                  <n-tag size="small">层 {{ f.storage_check.floor }}</n-tag>
                                  <n-tag size="small">期望 {{ f.storage_check.target_state_text || ctuStateText(f.storage_check.target_state) }}</n-tag>
                                  <n-tag size="small" :type="f.storage_check.target_state === f.storage_check.cur_state ? 'success' : 'warning'">实际 {{ f.storage_check.cur_state_text || ctuStateText(f.storage_check.cur_state) }}</n-tag>
                                  <n-tag size="small" :type="ctuCheckRetTagType(f.storage_check.ret)">ret {{ f.storage_check.ret }} {{ f.storage_check.ret_text || '' }}</n-tag>
                                  <n-tag size="small">wait_cnt {{ f.storage_check.wait_cnt ?? '-' }}</n-tag>
                                  <n-tag v-if="f.storage_check.expand_stat !== undefined && f.storage_check.expand_stat !== null" size="small">expand_stat {{ f.storage_check.expand_stat }}</n-tag>
                                </n-space>
                              </div>
                              <div v-if="f.floor_events && f.floor_events.length" class="ctu-fail-row">
                                <span class="ctu-fail-key">储位存在传感器</span>
                                <n-space size="small" align="center">
                                  <n-tag size="small">层 {{ f.floor_events[0].floor }}</n-tag>
                                  <n-tag size="small" :type="f.floor_events.length > 1 ? 'error' : 'warning'">
                                    {{ f.floor_events.length > 1 ? `跳变 ${f.floor_events.length} 次` : '状态变化' }}：{{ ctuFloorSeqText(f.floor_events) }}
                                  </n-tag>
                                </n-space>
                              </div>
                              <div v-if="f.grid" class="ctu-fail-row">
                                <span class="ctu-fail-key">储位料箱快照</span>
                                <n-space size="small" align="center">
                                  <n-tag v-for="l in ctuGridLayers(f.grid)" :key="l.index" size="small">层{{ l.index }} {{ l.value }}</n-tag>
                                  <n-tag v-if="!ctuGridLayers(f.grid).length" size="small" type="success">各层空</n-tag>
                                  <n-tag size="small" :type="f.grid.act_exist ? 'warning' : 'default'">执行机构 {{ f.grid.act_material_id || (f.grid.act_exist ? '有料箱' : '空') }}</n-tag>
                                  <n-tag size="small">mask 0x{{ (f.grid.material_exist_mask ?? 0).toString(16) }}</n-tag>
                                  <span class="ctu-fail-muted">快照于 {{ f.grid.time }}</span>
                                </n-space>
                              </div>
                              <div v-if="f.state || f.move_req" class="ctu-fail-row">
                                <span class="ctu-fail-key">当时上下文</span>
                                <n-space size="small" align="center">
                                  <n-tag v-if="f.state" size="small">状态机 {{ f.state.state }} {{ f.state.state_label || '' }}</n-tag>
                                  <n-tag v-if="f.move_req && f.move_req.tid !== undefined" size="small">任务 tid {{ f.move_req.tid }} / stid {{ f.move_req.stid }}</n-tag>
                                  <n-tag v-if="f.move_req && f.move_req.action_type_label" size="small">{{ f.move_req.action_type_label }}</n-tag>
                                  <n-tag v-if="f.move_req && f.move_req.final_mission !== undefined && f.move_req.final_mission !== null" size="small">final_mission {{ f.move_req.final_mission }}</n-tag>
                                </n-space>
                              </div>
                            </div>
                          </div>

                          </template>
                        <n-text v-else depth="3">无诊断信息</n-text>
                        <div v-if="(agvCtuMaterials.storage_grid_events || []).length" style="margin-top:10px">
                          <n-button size="tiny" secondary @click="agvCtuTab = 'storage'">▶ 查看各层储位状态转移</n-button>
                        </div>
                      </n-tab-pane>

                      <n-tab-pane name="storage" tab="储位状态转移">
                        <template v-if="(agvCtuMaterials.storage_grid_events || []).length">
                          <n-text depth="3" style="font-size:12px;display:block;margin-bottom:8px">
                            按时间顺序回放各层储位与执行机构的料箱变化（已忽略举升/旋转等位姿变化）· 绿色新增 / 红色移出 / 橙色料箱变化
                          </n-text>
                          <CtuStorageFlow :events="agvCtuMaterials.storage_grid_events" />
                        </template>
                        <n-text v-else depth="3">无储位变化记录</n-text>
                      </n-tab-pane>

                      <n-tab-pane name="task" tab="状态 / 流水">
                        <template v-if="agvParseResult.ctu.sm_states.length">
                          <n-divider orientation="left" style="margin-top:0">状态机转移（去噪后 {{ agvParseResult.ctu.sm_states.length }} 组 / 原始 {{ agvParseResult.ctu.sm_state_total ?? agvParseResult.ctu.sm_states.length }} 次）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1050"
                            :columns="dcols(agvParseResult.ctu.sm_states, ['time','occurrences','last_time','transition_text','state','state_label','convert_state','convert_state_label','goto','in_loop'])"
                            :data="agvParseResult.ctu.sm_states" :pagination="pageOpts(agvParseResult.ctu.sm_states)" />
                        </template>
                        <template v-if="agvParseResult.ctu.move_reqs.length">
                          <n-divider orientation="left">平台移动请求（plat_move_req_v2，去噪后 {{ agvParseResult.ctu.move_reqs.length }} 条 / 原始 {{ agvParseResult.ctu.move_req_total ?? agvParseResult.ctu.move_reqs.length }} 次）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1200"
                            :columns="dcols(agvParseResult.ctu.move_reqs, ['time','occurrences','last_time','action_type_label','tid','stid','move_type','max_vel','barrier_level','obs_sens_disable','final_mission','pause_task','add_action_time'])"
                            :data="agvParseResult.ctu.move_reqs" :pagination="pageOpts(agvParseResult.ctu.move_reqs)" />
                        </template>
                        <template v-if="agvParseResult.ctu.act_sends.length">
                          <n-divider orientation="left">任务分解动作下发（ctu_act_send，去噪后 {{ agvParseResult.ctu.act_sends.length }} 条 / 原始 {{ agvParseResult.ctu.act_send_total ?? agvParseResult.ctu.act_sends.length }} 条）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1300"
                            :columns="dcols(agvParseResult.ctu.act_sends, ['time','occurrences','last_time','act','act_label','ret','mode','run','advance_tsk','bin_height','bin_theta','ctnr_length','width','height','align_type','b_cache_dock','res_scene'])"
                            :data="agvParseResult.ctu.act_sends" :pagination="pageOpts(agvParseResult.ctu.act_sends)" />
                        </template>
                        <template v-if="agvParseResult.ctu.sm_posts.length">
                          <n-divider orientation="left">动作发送确认（ctu_sm_post，去噪后 {{ agvParseResult.ctu.sm_posts.length }} 组 / 原始 {{ agvParseResult.ctu.sm_post_total ?? agvParseResult.ctu.sm_posts.length }} 条）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="760"
                            :columns="dcols(agvParseResult.ctu.sm_posts, ['time','occurrences','last_time','tid','sid','act','act_label','ret'])"
                            :data="agvParseResult.ctu.sm_posts" :pagination="pageOpts(agvParseResult.ctu.sm_posts)" />
                        </template>
                        <template v-if="agvParseResult.ctu.decomps.length">
                          <n-divider orientation="left">动作队列分解（CTU_SM act_queue，去噪后 {{ agvParseResult.ctu.decomps.length }} 组 / 原始 {{ agvParseResult.ctu.decomp_total }} 条）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1000"
                            :columns="dcols(agvParseResult.ctu.decomps, ['time','occurrences','last_time','act','act_label','i','cmd','cmd_label','param','merge','work_type'])"
                            :data="agvParseResult.ctu.decomps" :pagination="pageOpts(agvParseResult.ctu.decomps)" />
                        </template>
                        <n-text v-if="!agvParseResult.ctu.move_reqs.length && !agvParseResult.ctu.act_sends.length && !agvParseResult.ctu.decomps.length && !agvParseResult.ctu.sm_states.length && !agvParseResult.ctu.sm_posts.length" depth="3">无 CTU 任务流水记录</n-text>
                      </n-tab-pane>

                      <n-tab-pane name="actions" tab="动作 / 校验">
                        <template v-if="agvParseResult.ctu.exits.length">
                          <n-divider orientation="left" style="margin-top:0">任务退出（ctu_run_exit，去噪后 {{ agvParseResult.ctu.exits.length }} 组 / 原始 {{ agvParseResult.ctu.exit_total ?? agvParseResult.ctu.exits.length }} 次）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="760"
                            :columns="dcols(agvParseResult.ctu.exits, ['time','occurrences','last_time','code','label','ok'])"
                            :data="agvParseResult.ctu.exits" :pagination="pageOpts(agvParseResult.ctu.exits)" />
                        </template>
                        <template v-if="agvParseResult.ctu.actions.length">
                          <n-divider orientation="left">动作执行（enter_ctu_run，去噪后 {{ agvParseResult.ctu.actions.length }} 组 / 原始 {{ agvParseResult.ctu.action_total }} 条）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="820"
                            :columns="dcols(agvParseResult.ctu.actions, ['time','occurrences','last_time','queue_idx','queue_num','cmd','cmd_label','param'])"
                            :data="agvParseResult.ctu.actions" :pagination="pageOpts(agvParseResult.ctu.actions)" />
                        </template>
                        <template v-if="agvParseResult.ctu.checks.length">
                          <n-divider orientation="left">执行机构校验（ctu_sm_check_*）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1100"
                            :columns="cols(agvParseResult.ctu.checks, ['label','name','act_cmd','count','first_time','last_time','ret','ret_counts','latest'])"
                            :data="agvParseResult.ctu.checks" :pagination="pageOpts(agvParseResult.ctu.checks)" />
                        </template>
                        <template v-if="agvParseResult.ctu.actuator_cmds.length">
                          <n-divider orientation="left">控制命令下发（ctu ctrl tsk post，共 {{ agvParseResult.ctu.actuator_cmd_total }} 条）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="700"
                            :columns="cols(agvParseResult.ctu.actuator_cmds, ['name','index','count','first_time','last_time'])"
                            :data="agvParseResult.ctu.actuator_cmds" :pagination="pageOpts(agvParseResult.ctu.actuator_cmds)" />
                        </template>
                        <n-text v-if="!agvParseResult.ctu.exits.length && !agvParseResult.ctu.actions.length && !agvParseResult.ctu.checks.length && !agvParseResult.ctu.actuator_cmds.length" depth="3">无动作/校验记录</n-text>
                      </n-tab-pane>

                      <n-tab-pane name="reco" tab="识别 / 举升">
                        <template v-if="agvParseResult.ctu.params.reco_dock.length">
                          <n-divider orientation="left" style="margin-top:0">识别对接参数（ctu_get_reco_dock_param，去噪后 {{ agvParseResult.ctu.params.reco_dock.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1300"
                            :columns="dcols(agvParseResult.ctu.params.reco_dock)"
                            :data="agvParseResult.ctu.params.reco_dock" :pagination="pageOpts(agvParseResult.ctu.params.reco_dock)" />
                        </template>
                        <template v-if="agvParseResult.ctu.params.reco_dock_code.length">
                          <n-divider orientation="left">识别码/相机参数（code_info / cam_info，去噪后 {{ agvParseResult.ctu.params.reco_dock_code.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1200"
                            :columns="dcols(agvParseResult.ctu.params.reco_dock_code, ['time','occurrences','last_time','kind','index','code_main_type','code_main_type_label','code_sub_type','code_sub_type_label','code_size','edge_size','cam_main_type','cam_idx','wait_camera_update_time','data_update_cnt','data_update_interval'])"
                            :data="agvParseResult.ctu.params.reco_dock_code" :pagination="pageOpts(agvParseResult.ctu.params.reco_dock_code)" />
                        </template>
                        <template v-if="agvParseResult.ctu.params.plate_calc.length">
                          <n-divider orientation="left">伸缩参数计算（ctu_calc_plate_*，去噪后 {{ agvParseResult.ctu.params.plate_calc.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1300"
                            :columns="dcols(agvParseResult.ctu.params.plate_calc)"
                            :data="agvParseResult.ctu.params.plate_calc" :pagination="pageOpts(agvParseResult.ctu.params.plate_calc)" />
                        </template>
                        <template v-if="agvParseResult.ctu.params.lift_calc.length">
                          <n-divider orientation="left">举升高度计算（ctu_calc_lift_updown_*，去噪后 {{ agvParseResult.ctu.params.lift_calc.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1200"
                            :columns="dcols(agvParseResult.ctu.params.lift_calc)"
                            :data="agvParseResult.ctu.params.lift_calc" :pagination="pageOpts(agvParseResult.ctu.params.lift_calc)" />
                        </template>
                        <template v-if="agvParseResult.ctu.params.lift_zero.length">
                          <n-divider orientation="left">举升零位（target_height / lifter_zero_height，去噪后 {{ agvParseResult.ctu.params.lift_zero.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="900"
                            :columns="dcols(agvParseResult.ctu.params.lift_zero)"
                            :data="agvParseResult.ctu.params.lift_zero" :pagination="pageOpts(agvParseResult.ctu.params.lift_zero)" />
                        </template>
                        <template v-if="agvParseResult.ctu.reco_outputs.length">
                          <n-divider orientation="left">相机识别结果（去噪后 {{ agvParseResult.ctu.reco_outputs.length }} 组 / 原始 {{ agvParseResult.ctu.reco_output_total }} 条）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1300"
                            :pagination="pageOpts(agvParseResult.ctu.reco_outputs)"
                            :columns="dcols(agvParseResult.ctu.reco_outputs)"
                            :data="agvParseResult.ctu.reco_outputs" />
                        </template>
                        <template v-if="agvParseResult.ctu.params.misc.length">
                          <n-divider orientation="left">其他中间参数（MID_PARAM，去噪后 {{ agvParseResult.ctu.params.misc.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1000"
                            :columns="dcols(agvParseResult.ctu.params.misc, ['time','occurrences','last_time','tag','raw'])"
                            :data="agvParseResult.ctu.params.misc" :pagination="pageOpts(agvParseResult.ctu.params.misc)" />
                        </template>
                        <n-text v-if="!agvParseResult.ctu.params.reco_dock.length && !agvParseResult.ctu.params.plate_calc.length && !agvParseResult.ctu.params.lift_calc.length && !agvParseResult.ctu.params.lift_zero.length && !agvParseResult.ctu.reco_outputs.length" depth="3">无识别/举升记录</n-text>
                      </n-tab-pane>

                      <n-tab-pane name="config" tab="仓位 / 容器">
                        <template v-if="agvParseResult.ctu.configs.bins.length">
                          <n-divider orientation="left" style="margin-top:0">仓位配置（bin_load_cfg_xml_data，去噪后 {{ agvParseResult.ctu.configs.bins.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1500"
                            :columns="dcols(agvParseResult.ctu.configs.bins, ['time','occurrences','last_time','bin_type_code','name','bin_business_type','bin_loc_type','off','bin_l','bin_w','bin_h','code_type','code_type_label','sub_type','code_z_type','code_z_type_label','pos_x','pos_y','pos_z','size','low_offset','high_offset','bin_sway_key','grid'])"
                            :data="agvParseResult.ctu.configs.bins" :pagination="pageOpts(agvParseResult.ctu.configs.bins)" />
                        </template>
                        <template v-if="agvParseResult.ctu.configs.ctnrs.length">
                          <n-divider orientation="left">容器配置（ctnr_load_cfg_xml_data，去噪后 {{ agvParseResult.ctu.configs.ctnrs.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1500"
                            :columns="dcols(agvParseResult.ctu.configs.ctnrs, ['time','occurrences','last_time','ctnr_type_code','name','ctnr_business_type','size_l','size_w','size_h','bot_size_l','bot_size_w','code_type','code_type_label','sub_type','loc','code_pos_x','code_pos_y','code_pos_z','size','ctnr_code_grid_size'])"
                            :data="agvParseResult.ctu.configs.ctnrs" :pagination="pageOpts(agvParseResult.ctu.configs.ctnrs)" />
                        </template>
                        <template v-if="agvParseResult.ctu.configs.bin_matches.length">
                          <n-divider orientation="left">仓位类型匹配（search_bin_type_code，去噪后 {{ agvParseResult.ctu.configs.bin_matches.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="800"
                            :columns="dcols(agvParseResult.ctu.configs.bin_matches, ['time','occurrences','last_time','found','type_code','match_idx','raw'])"
                            :data="agvParseResult.ctu.configs.bin_matches" :pagination="pageOpts(agvParseResult.ctu.configs.bin_matches)" />
                        </template>
                        <template v-if="agvParseResult.ctu.configs.ctnr_matches.length">
                          <n-divider orientation="left">容器类型匹配（search_ctnr_type_code，去噪后 {{ agvParseResult.ctu.configs.ctnr_matches.length }} 组）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="900"
                            :columns="dcols(agvParseResult.ctu.configs.ctnr_matches, ['time','occurrences','last_time','found','type_code','match_idx','raw'])"
                            :data="agvParseResult.ctu.configs.ctnr_matches" :pagination="pageOpts(agvParseResult.ctu.configs.ctnr_matches)" />
                        </template>
                        <n-text v-if="!agvParseResult.ctu.configs.bins.length && !agvParseResult.ctu.configs.ctnrs.length && !agvParseResult.ctu.configs.bin_matches.length && !agvParseResult.ctu.configs.ctnr_matches.length" depth="3">无仓位/容器配置记录</n-text>
                      </n-tab-pane>

                      <n-tab-pane name="materials" tab="物料状态">
                        <template v-if="agvParseResult.ctu.materials.storage_checks.length">
                          <n-divider orientation="left" style="margin-top:0">
                            储位层状态校验（ctu_check_storage_material_state，去噪后 {{ agvParseResult.ctu.materials.storage_checks.length }} 组 / 已忽略等待轮询 wait_cnt）
                          </n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1100"
                            :columns="dcols(agvParseResult.ctu.materials.storage_checks, ['time','occurrences','last_time','floor','target_state_text','cur_state_text','ret','ret_text','wait_cnt','expand_stat','param'])"
                            :data="agvParseResult.ctu.materials.storage_checks" :pagination="pageOpts(agvParseResult.ctu.materials.storage_checks)" />
                        </template>
                        <template v-if="agvParseResult.ctu.materials.storage_floor_events.length">
                          <n-divider orientation="left">
                            储位存在传感器状态变化（check_storage_whether_exist_material，共 {{ agvParseResult.ctu.materials.storage_floor_event_total ?? agvParseResult.ctu.materials.storage_floor_events.length }} 次）
                          </n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="600"
                            :columns="cols(agvParseResult.ctu.materials.storage_floor_events, ['time','floor','old_status','new_status'])"
                            :data="agvParseResult.ctu.materials.storage_floor_events" :pagination="pageOpts(agvParseResult.ctu.materials.storage_floor_events)" />
                        </template>
                        <template v-if="agvParseResult.ctu.materials.storage_grid_events.length">
                          <n-divider orientation="left">
                            各层储位变化（去噪，共 {{ agvParseResult.ctu.materials.storage_grid_events.length }} 次）
                          </n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="900"
                            :columns="cols(agvParseResult.ctu.materials.storage_grid_events, ['time','storage_grid_exist','act_exist','act_material_id','material_exist_mask','material_info_text'])"
                            :data="agvParseResult.ctu.materials.storage_grid_events" :pagination="pageOpts(agvParseResult.ctu.materials.storage_grid_events)" />
                        </template>
                        <template v-if="agvParseResult.ctu.materials.clamp_states.length">
                          <n-divider orientation="left">执行机构料箱状态（ctu_check_clamp_material_state，去噪后 {{ agvParseResult.ctu.materials.clamp_states.length }} 组 / 已忽略等待轮询）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="950"
                            :columns="dcols(agvParseResult.ctu.materials.clamp_states, ['time','occurrences','last_time','target_state','cur_state','check_method','check_mask','ret','wait_cnt','expand_stat','param','method','mask'])"
                            :data="agvParseResult.ctu.materials.clamp_states" :pagination="pageOpts(agvParseResult.ctu.materials.clamp_states)" />
                        </template>
                        <template v-if="agvParseResult.ctu.materials.protrude_checks.length">
                          <n-divider orientation="left">料箱突出检测（ctu_rt_storage_protrude_check）</n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="700"
                            :columns="cols(agvParseResult.ctu.materials.protrude_checks, ['time','detail'])"
                            :data="agvParseResult.ctu.materials.protrude_checks" :pagination="pageOpts(agvParseResult.ctu.materials.protrude_checks)" />
                        </template>
                        <template v-if="agvParseResult.ctu.materials.storage_grids.length">
                          <n-divider orientation="left">
                            储格快照（storage_grid_exist，去噪后 {{ agvParseResult.ctu.materials.storage_grids.length }} 组 / 原始 {{ agvParseResult.ctu.materials.storage_grid_total ?? agvParseResult.ctu.materials.storage_grids.length }} 行，已忽略举升/摆动/旋转等位姿变化）
                          </n-divider>
                          <n-data-table size="small" :bordered="false" :scroll-x="1100"
                            :columns="dcols(agvParseResult.ctu.materials.storage_grids, ['time','occurrences','last_time','storage_grid_exist','act_exist','act_material_id','material_exist_mask','material_info_text'])"
                            :data="agvParseResult.ctu.materials.storage_grids" :pagination="pageOpts(agvParseResult.ctu.materials.storage_grids)" />
                        </template>
                        <n-text v-if="!agvParseResult.ctu.materials.storage_checks.length && !agvParseResult.ctu.materials.storage_floor_events.length && !agvParseResult.ctu.materials.storage_grid_events.length && !agvParseResult.ctu.materials.clamp_states.length && !agvParseResult.ctu.materials.protrude_checks.length && !agvParseResult.ctu.materials.storage_grids.length" depth="3">无物料状态记录</n-text>
                      </n-tab-pane>
                    </n-tabs>
                  </n-tab-pane>
                </n-tabs>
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

    <!-- 时间线事件详情弹窗 -->
    <n-modal v-model:show="timelineDetailModal" title="时间线事件详情" preset="card" style="width: min(640px, 94vw)">
      <div v-if="timelineCurrentEvent">
        <n-space size="small" style="margin-bottom:8px">
          <n-tag size="small" :type="levelTagType(timelineCurrentEvent.level)">{{ levelLabel(timelineCurrentEvent.level) }}</n-tag>
          <n-tag size="small">{{ timelineCurrentEvent.category_label }}</n-tag>
          <n-tag size="small">{{ timelineCurrentEvent.title }}</n-tag>
          <n-tag size="small" type="info">{{ timelineCurrentEvent.time }}</n-tag>
          <n-tag v-if="timelineCurrentEvent.end_time" size="small">结束 {{ timelineCurrentEvent.end_time }}</n-tag>
        </n-space>
        <n-text depth="2" style="display:block;white-space:pre-wrap;word-break:break-all">{{ timelineCurrentEvent.summary }}</n-text>
        <n-divider style="margin:10px 0" />
        <div class="tl-detail-fields">
          <div v-for="(f, i) in timelineCurrentEvent.fields" :key="i" class="tl-detail-row">
            <span class="k">{{ f.label }}</span>
            <span class="v">{{ fmtCell(f.value) }}</span>
          </div>
        </div>
      </div>
    </n-modal>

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
.agv-parse-result {
  margin-top: 8px;
}
.parse-summary {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 8px;
}
.parse-stat {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border: 1px solid var(--n-border-color, #e0e0e0);
  border-radius: 6px;
  background: var(--n-color-embedded);
  min-width: 0;
}
.parse-stat span {
  font-size: 12px;
  color: var(--n-text-color-3);
}
.parse-stat strong {
  font-size: 13px;
  font-weight: 600;
  word-break: break-all;
}
.parse-latest {
  margin-top: 4px;
}
.ctu-err-text {
  color: #d03050;
}
.ctu-fail-card {
  border: 1px solid var(--n-border-color, #e0e0e0);
  border-left: 3px solid #d03050;
  border-radius: 6px;
  background: var(--n-color-embedded);
  padding: 10px 12px;
  margin-bottom: 8px;
}
.ctu-fail-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.ctu-fail-head strong {
  font-size: 14px;
}
.ctu-fail-muted {
  font-size: 12px;
  color: var(--n-text-color-3);
}
.ctu-fail-detail {
  margin: 6px 0 8px;
  font-size: 13px;
  line-height: 1.5;
  font-weight: 600;
}
.ctu-fail-rows {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ctu-fail-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.ctu-fail-key {
  font-size: 12px;
  color: var(--n-text-color-3);
  min-width: 96px;
  flex-shrink: 0;
}
.ctu-grid-timeline {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 320px;
  overflow-y: auto;
}
.ctu-grid-event {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 4px 8px;
  border-radius: 4px;
  background: var(--n-color-embedded);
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

/* ── 时间线虚拟列表 ─────────────────────────────────────────── */
.tl-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}
.tl-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.tl-search {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.tl-filter-chip {
  border: 1px solid var(--n-border-color, #ddd);
  background: transparent;
  color: var(--n-text-color-2);
  border-radius: 14px;
  padding: 2px 10px;
  font-size: 12px;
  line-height: 20px;
  cursor: pointer;
  transition: border-color .15s, color .15s, background .15s;
}
.tl-filter-chip:hover {
  border-color: #2080f0;
  color: #2080f0;
}
.tl-filter-chip.on {
  background: var(--n-color-embedded);
  border-color: #2080f0;
  color: #2080f0;
  font-weight: 600;
}
.tl-filter-chip.task.on { border-color: #2080f0; color: #2080f0; }
.tl-filter-chip.alarm.on, .tl-filter-chip.issue.on { border-color: #d03050; color: #d03050; }
.tl-filter-chip.status.on { border-color: #18a058; color: #18a058; }
.tl-filter-chip.pio.on { border-color: #9254de; color: #9254de; }
.tl-filter-chip.scheme.on { border-color: #f0a020; color: #f0a020; }
.tl-filter-chip.ctu.on { border-color: #13a8a8; color: #13a8a8; }
.tl-filter-chip.reco.on { border-color: #eb2f96; color: #eb2f96; }
.tl-filter-chip.material.on { border-color: #8c8c8c; color: #8c8c8c; }
.tl-list-wrap {
  border: 1px solid var(--n-border-color, #e0e0e0);
  border-radius: 8px;
  padding: 4px 8px;
  background: var(--n-color-embedded);
}
.tl-item {
  height: 104px;
  box-sizing: border-box;
  display: flex;
  gap: 8px;
  padding: 6px 2px;
  cursor: pointer;
}
.tl-time {
  width: 76px;
  flex-shrink: 0;
  text-align: right;
  padding-top: 8px;
  font-family: Consolas, 'Courier New', monospace;
}
.tl-clock {
  font-size: 13px;
  font-weight: 600;
  color: var(--n-text-color);
}
.tl-date {
  font-size: 10px;
  color: var(--n-text-color-3);
  margin-top: 2px;
}
.tl-duration {
  font-size: 10px;
  color: var(--n-text-color-3);
  margin-top: 3px;
}
.tl-axis {
  position: relative;
  width: 18px;
  flex-shrink: 0;
}
.tl-axis::before {
  content: '';
  position: absolute;
  left: 50%;
  top: 0;
  bottom: 0;
  width: 2px;
  transform: translateX(-50%);
  background: var(--n-border-color, #e0e0e0);
}
.tl-dot {
  position: absolute;
  left: 50%;
  top: 14px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  transform: translateX(-50%);
  background: #2080f0;
  box-shadow: 0 0 0 3px var(--n-color-embedded);
  z-index: 1;
}
.tl-dot.task { background: #2080f0; }
.tl-dot.alarm { background: #d03050; }
.tl-dot.status { background: #18a058; }
.tl-dot.pio { background: #9254de; }
.tl-dot.scheme { background: #f0a020; }
.tl-dot.ctu { background: #13a8a8; }
.tl-dot.reco { background: #eb2f96; }
.tl-dot.material { background: #8c8c8c; }
.tl-dot.warning { background: #f0a020 !important; }
.tl-dot.error { background: #d03050 !important; }
.tl-dot.success { background: #18a058 !important; }
.tl-card {
  flex: 1;
  min-width: 0;
  height: 100%;
  box-sizing: border-box;
  border: 1px solid var(--n-border-color, #e0e0e0);
  border-left: 3px solid #2080f0;
  border-radius: 6px;
  padding: 7px 10px;
  background: var(--n-color, #fff);
  overflow: hidden;
  transition: box-shadow .15s, border-color .15s;
}
.tl-card:hover {
  box-shadow: 0 2px 8px rgba(0, 0, 0, .12);
}
.tl-card.task { border-left-color: #2080f0; }
.tl-card.alarm { border-left-color: #d03050; }
.tl-card.status { border-left-color: #18a058; }
.tl-card.pio { border-left-color: #9254de; }
.tl-card.scheme { border-left-color: #f0a020; }
.tl-card.ctu { border-left-color: #13a8a8; }
.tl-card.reco { border-left-color: #eb2f96; }
.tl-card.material { border-left-color: #8c8c8c; }
.tl-card-head {
  display: flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  overflow: hidden;
}
.tl-cat {
  font-size: 11px;
  padding: 0 5px;
  border-radius: 3px;
  background: var(--n-color-embedded);
  color: var(--n-text-color-2);
  flex-shrink: 0;
}
.tl-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--n-text-color);
  overflow: hidden;
  text-overflow: ellipsis;
}
.tl-level {
  margin-left: auto;
  font-size: 10px;
  padding: 0 5px;
  border-radius: 3px;
  flex-shrink: 0;
  color: var(--n-text-color-3);
  border: 1px solid var(--n-border-color, #e0e0e0);
}
.tl-level.warning { color: #f0a020; border-color: #f0a020; }
.tl-level.error { color: #d03050; border-color: #d03050; }
.tl-level.success { color: #18a058; border-color: #18a058; }
.tl-summary {
  font-size: 12px;
  color: var(--n-text-color-2);
  margin-top: 5px;
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-all;
}
.tl-detail-fields {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 50vh;
  overflow-y: auto;
}
.tl-detail-row {
  display: flex;
  gap: 10px;
  font-size: 12px;
  line-height: 1.6;
}
.tl-detail-row .k {
  width: 130px;
  flex-shrink: 0;
  color: var(--n-text-color-3);
}
.tl-detail-row .v {
  flex: 1;
  color: var(--n-text-color);
  word-break: break-all;
  white-space: pre-wrap;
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
