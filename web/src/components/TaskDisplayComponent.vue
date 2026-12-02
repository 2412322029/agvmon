<script setup>
import { NButton, NCard, NForm, NFormItem, NH3, NInput, NModal, NRadioButton, NRadioGroup, NScrollbar, NSelect, NSpin, NSwitch, NTable, NTag, useDialog, useMessage } from 'naive-ui';
import { computed, reactive, ref, watch } from 'vue';
const dialog = useDialog()
const props = defineProps({
    tasks: {
        type: Array,
        default: () => []
    },
    robotCode: {
        type: String,
        default: ''
    },
    showQueryParams: {
        type: Boolean,
        default: true
    },
    showDetails: {
        type: Boolean,
        default: true
    },
    taskStatus: {
        type: Number,
        default: 2
    }
})

const message = useMessage()
const emit = defineEmits(['task-canceled'])
const loading = ref(false)
const error = ref("")
const internalTasks = ref([])
const selectedTask = ref(null)
const showModal = ref(false)
const expandedTasks = ref(new Set())
const subTasksData = ref({})
const subTasksLoading = ref({})

// 首页任务查询最多展示最新 30 条
const taskQueryLimit = 30

// 任务范围：默认只看“正在执行”，可切换为全部状态
const statusFilter = ref(
    props.taskStatus === undefined || props.taskStatus === null
        ? 2
        : Number(props.taskStatus)
)

function handleStatusFilterChange() {
    queryTasksByRobotCode()
}

// 计算最终显示的任务数据 - 优先使用外部传入的tasks，否则使用内部查询的结果
const displayTasks = computed(() => {
    if (props.tasks && Array.isArray(props.tasks) && props.tasks.length > 0) {
        return props.tasks;
    }
    if (internalTasks.value && Array.isArray(internalTasks.value)) {
        return internalTasks.value;
    }
    return [];
})

// 根据机器人代码查询任务
let queryRequestId = 0
const queryTasksByRobotCode = async () => {
    if (!props.robotCode) {
        queryRequestId += 1
        internalTasks.value = [];
        return;
    }

    const requestId = ++queryRequestId
    loading.value = true;
    error.value = '';

    try {
        // 构建查询参数；全部状态时传空串，后端不做 taskStatus 过滤
        const queryParams = {
            robotCode: props.robotCode,
            taskStatus: statusFilter.value === 'all' ? '' : statusFilter.value,
            limit: taskQueryLimit
        };

        // 调用后端API，使用POST方法和JSON body
        const response = await fetch('/api/rcs_web/find_tasks_detail', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(queryParams)
        });
        const data = await response.json();
        if (requestId !== queryRequestId) return;

        if (data.success || data.code === 0) {
            internalTasks.value = data.data || [];
        } else {
            error.value = data.message + ":" + data?.errors?.join(',') || '查询失败';
            message.error(error.value)
            internalTasks.value = [];
        }
    } catch (e) {
        if (requestId !== queryRequestId) return;
        error.value = '网络错误：' + e.message;
        console.error('查询任务失败：', e);
        internalTasks.value = [];
    } finally {
        if (requestId === queryRequestId) loading.value = false;
    }
};

// 当机器人代码变化时，自动查询任务
watch(() => props.robotCode, (newRobotCode) => {
    if (newRobotCode) {
        queryTasksByRobotCode();
    } else {
        internalTasks.value = [];
    }
}, { immediate: true });

// RCS 4.x 任务状态（0-12）
const taskStatusTextMap = {
    '0': '发送异常',
    '1': '已创建',
    '2': '正在执行',
    '3': '正在发送',
    '4': '正在取消',
    '5': '已取消',
    '7': '已重发',
    '8': '待重发',
    '9': '已结束',
    '10': '被打断',
    '12': '延迟发送'
}

const taskStatusTypeMap = {
    '0': 'error',
    '1': 'warning',
    '2': 'success',
    '3': 'info',
    '4': 'warning',
    '5': 'default',
    '7': 'info',
    '8': 'warning',
    '9': 'primary',
    '10': 'warning',
    '12': 'info'
}

// 获取任务状态文本（优先使用 RCS 返回的 taskStatusText）
const getTaskStatusText = (status) => {
    return taskStatusTextMap[String(status)] || (status === undefined || status === null ? '-' : String(status))
}

const taskStatusTextOf = (task) => task?.taskStatusText || getTaskStatusText(task?.taskStatus)

// 获取任务状态对应的标签类型
const getStatusType = (status) => taskStatusTypeMap[String(status)] || 'default'

// RCS 4.x 原始字段
const taskIdOf = (task) => task?.taskChainCode || task?.tranTaskNum || task?.taskId || ''
const subTaskIdOf = (task) => task?.subTaskCode || task?.subTaskNum || ''
const taskTypeOf = (task) => task?.taskChainType || task?.processDefName || task?.taskTyp || '-'
const subTaskTypeOf = (task) => task?.subTaskType || task?.taskNodeType || '未知任务'

const taskStartPointOf = (task) =>
    task?.startRouteName || task?.startRouteCode || task?.startSlotCode || task?.startSiteCode ||
    task?.startEqptName || task?.startEqptCode || task?.srcEqName || '-'

const taskEndPointOf = (task) =>
    task?.endRouteName || task?.endRouteCode || task?.endSlotCode || task?.endSiteCode ||
    task?.endEqptName || task?.endEqptCode || task?.desEqName || '-'

function taskStartTimeText(task) {
    const start = task?.createTime || task?.sendTaskTime || task?.dateCr
    return start ? (timeAgo(start) || start) : '-'
}

function taskEndTimeText(task) {
    const end = task?.endTime || task?.dateChg
    return end ? (timeAgo(end) || end) : '进行中'
}

function taskStartTimeRaw(task) {
    return task?.createTime || task?.sendTaskTime || task?.dateCr || '-'
}

function taskEndTimeRaw(task) {
    return task?.endTime || task?.dateChg || '进行中'
}

function parseJsonObject(value) {
    if (!value) return null
    if (typeof value === 'object') return value
    try {
        return JSON.parse(value)
    } catch {
        return null
    }
}

// 字段名中文说明（未列出的字段直接显示原字段名）
const fieldLabels = {
    taskChainCode: '任务链编号',
    businessKey: '业务键',
    piCode: '流程实例 ID',
    taskChainType: '任务链类型',
    processDefName: '流程名称',
    processDefId: '流程定义 ID',
    taskGroupCode: '任务组',
    groupSeq: '组序号',
    seqTask: '顺序任务',
    parentTaskCode: '父任务',
    seqId: '序号',
    amrCode: '机器人',
    mapCode: '地图',
    taskStatus: '任务状态码',
    taskStatusText: '任务状态',
    maxTime: '最大耗时',
    priority: '优先级',
    taskGenParam: '任务生成参数',
    sendTaskTime: '下发时间',
    taskStartTime: '开始时间',
    loadItemTime: '载货时间',
    endTime: '结束时间',
    createTime: '创建时间',
    updateTime: '更新时间',
    timeout: '超时',
    existStartSubTask: '存在开始子任务',
    existCancelingSubTask: '存在取消中子任务',
    taskCancelParam: '取消参数',
    cancelReason: '取消原因',
    startSlotCode: '起点货位',
    endSlotCode: '终点货位',
    needHistory: '需要历史',
    migrate: '迁移',
    needLink: '需要链接',
    strategyValue: '策略值',
    dataLabel: '数据标签',
    carrierCode: '载具编号',
    startRouteType: '起点类型',
    startRouteCode: '起点代码',
    endRouteType: '终点类型',
    endRouteCode: '终点代码',
    traceId: '追踪 ID',
    createUser: '创建用户',
    crossMapResources: '跨图资源',
    startRouteName: '起点名称',
    endRouteName: '终点名称',
    startEqptCode: '起点设备代码',
    endEqptCode: '终点设备代码',
    startEqptName: '起点设备',
    endEqptName: '终点设备',
    subTaskCode: '子任务编号',
    taskNodeType: '节点类型',
    subTaskType: '子任务类型',
    itemCode: '物料编号',
    applyStatus: '申请状态码',
    applyStatusText: '申请状态',
    startSiteCode: '起点站点',
    endSiteCode: '终点站点',
    endMapCode: '终点地图',
    subTaskMsg: '子任务消息',
    subTaskMsgDesc: '消息字段解析',
    amrCategory: '机器人类别',
    amrType: '机器人类型',
    amrTypeText: '机器人类型名称',
    carrierType: '载具类型',
    carrierTypeText: '载具类型名称',
    carrierCategory: '载具类别',
    carrierCategoryText: '载具类别名称',
    nodeId: '节点 ID',
    nodeName: '节点名称',
    orgCode: '组织编码',
    remark: '备注',
    assign: '指定',
    interrupt: '打断',
    cancelSubTaskCode: '被取消子任务',
    cancelType: '取消类型',
    cancelTypeText: '取消类型名称',
    switchSubTaskCode: '切换子任务',
    temporaryCarrier: '临时载具',
    labelValue: '标签值',
    notifyEventCode: '通知事件',
    notifyEvents: '通知事件列表',
    notifyFlag: '通知标志',
    notifySystems: '通知系统',
    subTaskGenParam: '子任务生成参数',
    startSlotCategory: '起点货位类别',
    endSlotCategory: '终点货位类别',
    startSlotName: '起点货位名称',
    endSlotName: '终点货位名称',
    startStackCode: '起点堆垛',
    endStackCode: '终点堆垛',
}

const detailHiddenKeys = new Set(['subTaskMsgDesc'])
const secretKeyPattern = /^(authorization|token|accessToken|refreshToken|password|longPwd|secret|apiKey|api_key)$/i

function redactSecrets(value) {
    if (Array.isArray(value)) return value.map(redactSecrets)
    if (value && typeof value === 'object') {
        const out = {}
        for (const [key, item] of Object.entries(value)) {
            out[key] = secretKeyPattern.test(key) ? '***' : redactSecrets(item)
        }
        return out
    }
    return value
}

// 任务参数里会带 RCS 内部的 authorization，展示前必须打码
function maskSecretText(text) {
    return String(text)
        .replace(/("?(?:authorization|token|accessToken|refreshToken|password|longPwd|secret|apiKey|api_key)"?\s*[:=]\s*")[^"]*(")/gi, '$1***$2')
        .replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, 'Bearer ***')
}

function isJsonLike(value) {
    if (value && typeof value === 'object') return true
    if (typeof value !== 'string') return false
    const text = value.trim()
    if (!((text.startsWith('{') && text.endsWith('}')) || (text.startsWith('[') && text.endsWith(']')))) return false
    return parseJsonObject(text) !== null
}

function prettyJson(value) {
    const parsed = typeof value === 'string' ? parseJsonObject(value) : value
    if (parsed === null || parsed === undefined) return maskSecretText(value)
    return maskSecretText(JSON.stringify(redactSecrets(parsed), null, 2))
}

function formatFieldValue(value) {
    if (value === null || value === undefined || value === '') return '-'
    if (typeof value === 'boolean') return value ? '是' : '否'
    return maskSecretText(String(value))
}

const detailEntries = computed(() => {
    const task = selectedTask.value
    if (!task) return []
    // 任务生成参数 / 子任务生成参数放到详情最后
    const lastFields = subTaskIdOf(task) ? ['subTaskGenParam'] : ['taskGenParam']
    return Object.entries(task)
        .filter(([key]) => !detailHiddenKeys.has(key))
        .map(([key, value]) => ({
            key,
            label: fieldLabels[key] || key,
            value,
            json: isJsonLike(value),
            wide: isJsonLike(value) || (value !== null && typeof value === 'object') || String(value ?? '').length > 80,
        }))
        .sort((a, b) => {
            const aLast = lastFields.includes(a.key)
            const bLast = lastFields.includes(b.key)
            if (aLast === bLast) return 0
            return aLast ? 1 : -1
        })
})

const detailMessageDescriptions = computed(() => {
    const list = selectedTask.value?.subTaskMsgDesc
    return Array.isArray(list)
        ? list.filter(item => item && (item.fieldPath || item.description))
        : []
})

const detailTitle = computed(() => (subTaskIdOf(selectedTask.value) ? '子任务详情' : '任务详情'))

// 显示任务详情
const showTaskDetail = (task) => {
    selectedTask.value = task
    showModal.value = true
}

// 切换任务展开状态
const toggleExpand = async (task) => {
    const taskId = taskIdOf(task)
    // 实现展开互斥功能 - 同时只能有一个子任务展开
    if (expandedTasks.value.has(taskId)) {
        expandedTasks.value.delete(taskId)
    } else {
        // 清空之前展开的所有任务，确保只有一个任务展开
        expandedTasks.value.clear()
        expandedTasks.value.add(taskId)
        await loadSubTasks(taskId)
    }
}

// 加载子任务数据
const loadSubTasks = async (taskId) => {
    subTasksLoading.value[taskId] = true

    try {
        const response = await fetch('/api/rcs_web/find_sub_tasks_detail', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                trans_task_num: taskId,
                search_year: 2020,
                show_his_data: "false"
            })
        })

        const data = await response.json()

        if (data.success) {
            subTasksData.value[taskId] = data.data || []
        } else {
            message.error(data.message + ":" + data?.errors?.join(',') || '获取子任务失败')
            subTasksData.value[taskId] = []
        }
    } catch (e) {
        console.error('获取子任务失败：', e)
        message.error('网络错误：' + e.message)
        subTasksData.value[taskId] = []
    } finally {
        subTasksLoading.value[taskId] = false
    }
}

// 检查任务是否已展开
const isExpanded = (task) => {
    const taskId = taskIdOf(task)
    return expandedTasks.value.has(taskId)
}

// 显示子任务详情
const showSubTaskDetail = (subTask) => {
    selectedTask.value = subTask
    showModal.value = true
}

// ── 任务取消（RCS 4.x taskChain/cancel） ──
const cancelDialogShow = ref(false)
const cancelMode = ref('CANCEL')
const cancelLoading = ref(false)
const cancelOptionsLoading = ref(false)
const cancelPrecheckLoading = ref(false)
const cancelOptions = ref({ cancelTypes: {}, returnTaskTypes: {}, reasons: {} })
const cancelPrecheck = ref({ relationTask: {}, isCMR: false })
const cancelTask = ref(null)
const cancelForm = reactive({
    returnTaskType: '',
    areaCode: '',
    reasonType: 'amrAbnormal',
    reason: '',
    autoHandleMsg: false,
    cancelRelationTask: false,
})

const isMainTask = computed(() => !!selectedTask.value && !subTaskIdOf(selectedTask.value))

const cancelBlockReason = computed(() => {
    const task = selectedTask.value
    if (!task || subTaskIdOf(task)) return ''
    if (!task.taskChainCode) return '当前不是 RCS 4.x 任务链（重启后端后生效）'
    if (String(task.taskStatus) === '4') return '任务正在取消中'
    if (String(task.taskStatus) === '5') return '任务已取消'
    if (String(task.taskStatus) === '9') return '任务已结束，无法取消'
    if (String(task.existCancelingSubTask || '0') === '1') return '存在取消中的子任务'
    return ''
})

const relationTaskCount = computed(() => {
    const relation = cancelPrecheck.value.relationTask
    if (!relation) return 0
    if (Array.isArray(relation)) return relation.length
    if (typeof relation === 'object') return Object.keys(relation).length
    return 0
})
const hasRelationTask = computed(() => relationTaskCount.value > 0)

const returnTaskTypeOptions = computed(() =>
    Object.entries(cancelOptions.value.returnTaskTypes || {}).map(([value, label]) => ({ value, label }))
)

const reasonOptions = computed(() => [
    ...Object.entries(cancelOptions.value.reasons || {}).map(([value, label]) => ({ value, label })),
    { value: 'custom', label: '自定义' },
])

async function loadCancelOptions() {
    cancelOptionsLoading.value = true
    try {
        const response = await fetch('/api/rcs_web/task_cancel_options')
        const data = await response.json()
        const payload = data.data || {}
        cancelOptions.value = {
            cancelTypes: payload.cancelTypes || {},
            returnTaskTypes: payload.returnTaskTypes || {},
            reasons: payload.reasons || {},
        }
    } catch (e) {
        console.error('获取任务取消选项失败：', e)
    } finally {
        cancelOptionsLoading.value = false
    }
    // RCS 不可达时使用现场默认值，至少保证按钮可用
    if (!Object.keys(cancelOptions.value.returnTaskTypes).length) {
        cancelOptions.value.returnTaskTypes = { 'PF-TASK-CANCEL-RETURN': '任务取消-载具回库流程' }
    }
    if (!Object.keys(cancelOptions.value.reasons).length) {
        cancelOptions.value.reasons = { amrAbnormal: 'AMR设备异常', machineAbnormal: '机台设备异常' }
    }
}

async function precheckTaskCancel(code) {
    cancelPrecheckLoading.value = true
    try {
        const response = await fetch('/api/rcs_web/task_cancel_precheck', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_chain_codes: [code] }),
        })
        const data = await response.json()
        if (data?.data) {
            cancelPrecheck.value = {
                relationTask: data.data.relationTask || {},
                isCMR: Boolean(data.data.isCMR),
            }
        }
    } catch (e) {
        console.error('取消前检查失败：', e)
    } finally {
        cancelPrecheckLoading.value = false
    }
}

async function openCancelDialog(mode) {
    const task = selectedTask.value
    const code = taskIdOf(task)
    if (!task || !code) {
        message.warning('任务编号不存在')
        return
    }
    cancelMode.value = mode
    cancelTask.value = task
    cancelForm.returnTaskType = ''
    cancelForm.reasonType = 'amrAbnormal'
    cancelForm.reason = ''
    cancelForm.autoHandleMsg = false
    cancelForm.cancelRelationTask = false
    const gen = parseJsonObject(task.taskGenParam)
    const extra = gen?.value?.extra || {}
    cancelForm.areaCode = String(extra.startAreaCode || extra.endAreaCode || '')
    cancelPrecheck.value = { relationTask: {}, isCMR: false }
    cancelDialogShow.value = true
    await loadCancelOptions()
    if (!cancelForm.returnTaskType) {
        cancelForm.returnTaskType = Object.keys(cancelOptions.value.returnTaskTypes)[0] || ''
    }
    const reasonKeys = Object.keys(cancelOptions.value.reasons || {})
    cancelForm.reasonType = reasonKeys[0] || 'custom'
    await precheckTaskCancel(code)
}

function resolveCancelReason() {
    if (cancelMode.value !== 'DROP') return ''
    if (cancelForm.reasonType === 'custom') return cancelForm.reason.trim()
    return cancelOptions.value.reasons[cancelForm.reasonType] || cancelForm.reasonType
}

function confirmCancel() {
    const code = taskIdOf(cancelTask.value)
    if (!code) return
    const areaCode = cancelForm.areaCode.trim()
    const reason = resolveCancelReason()
    if (cancelMode.value === 'CANCEL' && !areaCode) {
        message.warning('请填写回区域')
        return
    }
    if (cancelMode.value === 'DROP' && !reason) {
        message.warning('请填写取消原因')
        return
    }
    if (cancelMode.value === 'DROP') {
        dialog.warning({
            title: '强制取消任务',
            content: `确认强制取消任务 ${code}？该操作跳过正常回库流程，可能留下脏状态。`,
            positiveText: '确认取消',
            negativeText: '再想想',
            onPositiveClick: () => submitCancel(code, areaCode, reason),
        })
        return
    }
    submitCancel(code, areaCode, reason)
}

async function submitCancel(code, areaCode, reason) {
    cancelLoading.value = true
    try {
        const response = await fetch('/api/rcs_web/cancel_task_chain', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                task_chain_code: code,
                cancel_type: cancelMode.value,
                area_code: cancelMode.value === 'CANCEL' ? areaCode : '',
                return_task_type: cancelMode.value === 'CANCEL' ? cancelForm.returnTaskType : '',
                reason,
                auto_handle_msg: cancelForm.autoHandleMsg ? 1 : 0,
                cancel_relation_task: cancelForm.cancelRelationTask ? 1 : 0,
            }),
        })
        const data = await response.json()
        if (data.success) {
            message.success(data.message || '已提交取消')
            cancelDialogShow.value = false
            showModal.value = false
            emit('task-canceled')
            if (props.robotCode) queryTasksByRobotCode()
        } else {
            message.error(data.message || '取消任务失败')
        }
    } catch (e) {
        console.error('取消任务失败：', e)
        message.error('取消任务失败：' + e.message)
    } finally {
        cancelLoading.value = false
    }
}
//2026-01-21 01:20:22
function timeAgo(timestamp) {
    if (!timestamp) {
        return '';
    }
    const now = new Date();
    // RCS 返回 "2026-11-27 10:04:39.156"，部分浏览器需要把 - 换成 /
    const taskTime = new Date(String(timestamp).replace(/-/g, '/'));
    if (Number.isNaN(taskTime.getTime())) {
        return '';
    }
    const diff = now - taskTime;
    const diffMinutes = Math.floor(diff / (1000 * 60));
    if (diffMinutes < 1) {
        return '刚刚';
    } else if (diffMinutes < 120) {
        return `${diffMinutes} 分钟前`;
    } else {
        const diffHours = Math.floor(diff / (1000 * 60 * 60));
        return `${diffHours} 小时前`;
    }
}
</script>

<template>
    <div class="task-display-container">
        <div v-if="robotCode" class="task-filter-bar">
            <span class="task-filter-label">任务范围</span>
            <NRadioGroup v-model:value="statusFilter" size="small" @update:value="handleStatusFilterChange">
                <NRadioButton :value="2">仅执行中</NRadioButton>
                <NRadioButton value="all">全部状态</NRadioButton>
            </NRadioGroup>
            <span class="task-filter-hint">
                {{ statusFilter === 'all'
                    ? `显示最新 ${taskQueryLimit} 条任务`
                    : `只显示正在执行的任务（最多 ${taskQueryLimit} 条）` }}
            </span>
        </div>

        <NSpin :show="loading">
            <NTable v-if="displayTasks.length > 0" :bordered="true" :single-line="false" :striped="true" :scroll-x="420">
                <thead>
                    <tr>
                        <!-- <th width="50"></th> -->
                        <th>任务类型</th>
                        <th>起点 / 终点 / 时间</th>
                        <th>任务状态</th>
                    </tr>
                </thead>
                <tbody>
                    <template v-for="task in displayTasks" :key="taskIdOf(task) || $index">
                        <tr>
                            <td class="task-type-cell">
                                <span @click="toggleExpand(task)"
                                    :class="['expand-toggle', isExpanded(task) ? 'expanded' : 'collapsed']"
                                    style="cursor: pointer; display: inline-block; padding: 4px 8px;">
                                    {{ isExpanded(task) ? '▼' : '▶' }}
                                </span>
                                {{ taskTypeOf(task) }}
                            </td>
                            <td class="task-route-time">
                                <div class="route-line" :title="`${taskStartPointOf(task)}  ${taskStartTimeRaw(task)}`">
                                    <span class="route-flag">起</span>
                                    <span class="task-point">{{ taskStartPointOf(task) }}</span>
                                    <span class="task-time-text">{{ taskStartTimeText(task) }}</span>
                                </div>
                                <div class="route-line" :title="`${taskEndPointOf(task)}  ${taskEndTimeRaw(task)}`">
                                    <span class="route-flag">终</span>
                                    <span class="task-point">{{ taskEndPointOf(task) }}</span>
                                    <span class="task-time-text">{{ taskEndTimeText(task) }}</span>
                                </div>
                            </td>
                            <td>
                                <NTag :type="getStatusType(task.taskStatus)" @click="showTaskDetail(task)"
                                    style="cursor: pointer;" :bordered="false">
                                    {{ taskStatusTextOf(task) }}
                                </NTag>
                            </td>
                        </tr>

                        <!-- 子任务行 (嵌套在主任务行内) -->
                        <tr v-show="isExpanded(task)">
                            <td colspan="3" class="sub-task-cell">
                                <div class="sub-task-expanded">
                                    <NCard size="small" :bordered="false" class="sub-task-card">
                                        <template #header>
                                            <NH3 prefix="bar" style="margin: 0;">
                                                <span style="font-size: 12px;">SubTask
                                                    <n-tag size="small">{{ task.startRouteName || task.startRouteCode || '-' }}</n-tag>
                                                    to <n-tag size="small">{{ task.endRouteName || task.endRouteCode || '-' }}</n-tag>
                                                </span>
                                            </NH3>
                                        </template>

                                        <NSpin :show="subTasksLoading[taskIdOf(task)]">
                                            <div v-if="subTasksData[taskIdOf(task)]?.length"
                                                class="vertical-timeline">
                                                <div v-for="(subTask, index) in subTasksData[taskIdOf(task)]"
                                                    :key="subTask.subTaskCode || index" class="timeline-item-vertical"
                                                    @click="showSubTaskDetail(subTask)">
                                                    <div class="timeline-content-vertical">
                                                        <div class="task-seq"></div>
                                                        <div class="task-type">#{{ subTask.seqId || subTask.seqTask || index + 1 }} {{
                                                            subTaskTypeOf(subTask) }} <NTag
                                                                :type="getStatusType(subTask.taskStatus)"
                                                                size="small">
                                                                {{ subTask.taskStatusText || getTaskStatusText(subTask.taskStatus) }}
                                                            </NTag>
                                                        </div>

                                                        <div class="task-num">{{ timeAgo(subTask.createTime || subTask.dateCr) || subTask.createTime || subTask.dateCr || '-' }}~{{
                                                            timeAgo(subTask.updateTime || subTask.dateChg) || subTask.updateTime || subTask.dateChg || '-' }}
                                                        </div>
                                                    </div>
                                                </div>
                                            </div>

                                            <div v-else class="no-sub-tasks">
                                                暂无子任务数据
                                            </div>
                                        </NSpin>
                                    </NCard>
                                </div>
                            </td>
                        </tr>
                    </template>
                </tbody>
            </NTable>

            <div v-else class="empty-result">
                {{ statusFilter === 'all'
                    ? '没有找到匹配的记录'
                    : '当前没有正在执行的任务，可切换为「全部状态」查看历史任务' }}
            </div>
        </NSpin>

        <!-- 错误信息 -->
        <div v-if="error" class="error-message">
            {{ error }}
        </div>

        <!-- 任务详情模态框：直接展示 RCS 4.x 返回的全部字段 -->
        <NModal v-model:show="showModal" :mask-closable="true" :close-on-esc="true" preset="card"
            :title="detailTitle"
            :style="{ width: '90%', maxWidth: '960px', maxHeight: '84vh' }">
            <NScrollbar style="height: 64vh;">
                <div v-if="selectedTask" class="task-detail-content">
                    <div class="detail-grid">
                        <div v-for="entry in detailEntries" :key="entry.key"
                            :class="['detail-item', entry.wide ? 'full-width' : '']">
                            <div class="detail-label">
                                {{ entry.label }}
                                <span class="detail-key">{{ entry.key }}</span>
                            </div>
                            <div class="detail-value">
                                <view-json v-if="entry.json" class="json-view">{{ prettyJson(entry.value) }}</view-json>
                                <span v-else>{{ formatFieldValue(entry.value) }}</span>
                            </div>
                        </div>
                    </div>

                    <div v-if="detailMessageDescriptions.length" class="msg-desc-section">
                        <div class="detail-section-title">消息字段解析</div>
                        <NScrollbar x-scrollable style="max-height: 260px;">
                            <NTable size="small" :bordered="true" :single-line="false">
                                <thead>
                                    <tr>
                                        <th>字段</th>
                                        <th>说明</th>
                                        <th>值</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    <tr v-for="(item, index) in detailMessageDescriptions"
                                        :key="item.fieldPath || index">
                                        <td class="msg-field">{{ item.fieldPath || '-' }}</td>
                                        <td>{{ item.description || '-' }}</td>
                                        <td class="msg-value">{{ maskSecretText(item.value ?? item.formattedLine ?? '-') }}</td>
                                    </tr>
                                </tbody>
                            </NTable>
                        </NScrollbar>
                    </div>

                    </div>
            </NScrollbar>

            <template #footer>
                <div class="task-detail-footer">
                    <span v-if="isMainTask && cancelBlockReason" class="cancel-block-hint">{{ cancelBlockReason }}</span>
                    <NButton v-if="isMainTask" type="warning" secondary
                        :loading="cancelLoading && cancelMode === 'CANCEL'"
                        :disabled="cancelLoading || !!cancelBlockReason" @click="openCancelDialog('CANCEL')">
                        软取消任务
                    </NButton>
                    <NButton v-if="isMainTask" type="error" secondary
                        :loading="cancelLoading && cancelMode === 'DROP'"
                        :disabled="cancelLoading || !!cancelBlockReason" @click="openCancelDialog('DROP')">
                        强制取消任务
                    </NButton>
                    <NButton :disabled="cancelLoading" @click="showModal = false">关闭</NButton>
                </div>
            </template>
        </NModal>

        <!-- 任务取消弹窗（RCS 4.x taskChain/cancel） -->
        <NModal v-model:show="cancelDialogShow" preset="card"
            :title="cancelMode === 'CANCEL' ? '软取消任务（回区域）' : '强制取消任务'"
            :style="{ width: '92%', maxWidth: '520px' }">
            <div class="cancel-task-code">任务号：{{ taskIdOf(cancelTask) || '-' }}</div>
            <NForm label-placement="left" label-width="120" :show-feedback="false">
                <template v-if="cancelMode === 'CANCEL'">
                    <NFormItem label="返回任务类型">
                        <NSelect v-model:value="cancelForm.returnTaskType" :options="returnTaskTypeOptions"
                            :loading="cancelOptionsLoading" placeholder="选择返回流程" />
                    </NFormItem>
                    <NFormItem label="回区域" required>
                        <NInput v-model:value="cancelForm.areaCode" placeholder="如 3" />
                    </NFormItem>
                </template>
                <template v-else>
                    <NFormItem label="取消原因" required>
                        <NSelect v-model:value="cancelForm.reasonType" :options="reasonOptions"
                            :loading="cancelOptionsLoading" />
                    </NFormItem>
                    <NFormItem v-if="cancelForm.reasonType === 'custom'" label="自定义原因">
                        <NInput v-model:value="cancelForm.reason" placeholder="填写取消原因" />
                    </NFormItem>
                </template>
                <NFormItem label="自动处理消息">
                    <NSwitch v-model:value="cancelForm.autoHandleMsg" />
                </NFormItem>
                <NFormItem v-if="hasRelationTask" label="同时取消关联任务">
                    <NSwitch v-model:value="cancelForm.cancelRelationTask" />
                </NFormItem>
            </NForm>

            <div v-if="cancelPrecheckLoading" class="cancel-hint">正在检查关联任务…</div>
            <div v-else-if="hasRelationTask" class="cancel-hint">
                检测到 {{ relationTaskCount }} 个关联任务{{ cancelForm.cancelRelationTask ? '，将一并取消' : '（默认不取消，可打开上方开关）' }}。
            </div>
            <div v-if="cancelPrecheck.isCMR" class="cancel-hint warn">
                该任务涉及 CMR 车辆，取消可能触发额外确认流程。
            </div>

            <template #footer>
                <div class="cancel-footer">
                    <NButton :disabled="cancelLoading" @click="cancelDialogShow = false">取消</NButton>
                    <NButton type="primary" :loading="cancelLoading" @click="confirmCancel">确定</NButton>
                </div>
            </template>
        </NModal>
    </div>
</template>

<style scoped>
.expand-toggle.expanded {
    color: #f56c6c;
    /* 蓝色表示已展开 */
    transform: rotate(0deg);
    /* 确保箭头向下 */
}

.expand-toggle.collapsed {
    /* 灰色表示未展开 */
    transform: rotate(0deg);
    /* 确保箭头向右 */
}



.task-display-container {
    width: 100%;
    margin-bottom: 20px;
}

.task-filter-bar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 10px;
    margin-bottom: 10px;
}

.task-filter-label {
    font-size: 13px;
    font-weight: 600;
}

.task-filter-hint {
    font-size: 12px;
    color: #909399;
}

.task-type-cell {
    white-space: nowrap;
}

.task-route-time {
    vertical-align: top;
}

.route-line {
    display: flex;
    align-items: center;
    gap: 4px;
    line-height: 1.6;
}

.task-route-time .route-line {
    max-width: 460px;
}

.task-point {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.route-flag {
    flex: none;
    display: inline-block;
    min-width: 14px;
    font-size: 11px;
    color: #909399;
}

.task-time-text {
    flex: none;
    margin-left: auto;
    padding-left: 12px;
    font-size: 12px;
    color: #909399;
    white-space: nowrap;
}

.empty-result {
    text-align: center;
    padding: 50px 0;
    color: #909399;
    font-size: 14px;
}

.error-message {
    background-color: #fef0f0;
    border: 1px solid #fbc4c4;
    color: #f56c6c;
    padding: 10px 15px;
    border-radius: 4px;
    margin-bottom: 20px;
    font-size: 14px;
}

.detail-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 15px;
}

/* 在较小屏幕上进一步缩小详情网格 */
@media (max-width: 768px) {
    .detail-grid {
        grid-template-columns: 1fr;
        gap: 10px;
    }

    .detail-label,
    .detail-value {
        font-size: 12px;
    }
}

.detail-item {
    display: flex;
    flex-direction: column;
}

.detail-label {
    font-weight: 500;
    font-size: 13px;
    margin-bottom: 4px;
}

.detail-value {
    font-size: 14px;
    word-break: break-all;
}

.sub-task-cell {
    padding: 0 !important;
}

.sub-task-expanded {
    margin-top: -1px;
    /* Reduce space between main task and subtasks */
}

.sub-task-card {
    margin: 0;
    border-radius: 0;
    border-left: none;
    border-right: none;
    border-bottom: none;
}

.no-sub-tasks {
    text-align: center;
    padding: 20px 0;
    font-style: italic;
}

/* 垂直时间线样式 */
.vertical-timeline {
    display: flex;
    flex-direction: column;
    padding: 5px 0;
    gap: 10px;
}

.timeline-item-vertical {
    display: flex;
    flex-direction: column;
    /* border: 1px solid #e4e7ed; */
    border-radius: 4px;
    padding: 5px;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.1);
    cursor: pointer;
    transition: transform 0.2s ease, box-shadow 0.2s ease;
    position: relative;
}

[data-theme="dark"] .timeline-item-vertical {
    border: 1px solid #303030;
}

[data-theme="light"] .timeline-item-vertical {
    border: 1px solid #e4e7ed;
}

.timeline-item-vertical:hover {
    transform: translateY(-2px);
    box-shadow: 0 4px 8px rgba(0, 0, 0, 0.15);
}

.timeline-content-vertical {
    text-align: left;
    width: 100%;
}

.task-seq {
    font-weight: bold;
    color: #409eff;
    margin-bottom: 3px;
    font-size: 14px;
}

.task-type {
    font-weight: 550;
    margin-bottom: 5px;
}

.task-num {
    font-size: 12px;
    margin-top: 3px;
}

.timeline-connector-vertical {
    position: relative;
    height: 20px;
}

.timeline-connector-vertical::before {
    content: '';
    position: absolute;
    top: -10px;
    left: 50%;
    transform: translateX(-50%);
    width: 2px;
    height: 20px;
}

.task-detail-content {
    overflow-y: auto;
}

/* 任务消息XML显示样式 */
.full-width {
    grid-column: 1 / -1;
    /* 占据整行 */
}

.detail-key {
    margin-left: 6px;
    font-size: 11px;
    font-weight: 400;
    color: #909399;
}

.json-view {
    display: block;
    max-height: 360px;
    overflow: auto;
    border-radius: 4px;
}

.msg-desc-section {
    margin-top: 18px;
}

.detail-section-title {
    font-weight: 600;
    font-size: 13px;
    margin-bottom: 8px;
}

.msg-field,
.msg-value {
    font-family: 'Monaco', 'Consolas', 'Courier New', monospace;
    font-size: 12px;
    word-break: break-all;
}

.task-detail-footer {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 10px;
    flex-wrap: wrap;
}

.cancel-block-hint {
    margin-right: auto;
    font-size: 12px;
    color: #909399;
}

.cancel-task-code {
    font-family: 'Monaco', 'Consolas', 'Courier New', monospace;
    font-size: 12px;
    margin-bottom: 12px;
    word-break: break-all;
}

.cancel-hint {
    font-size: 12px;
    color: #909399;
    margin-top: 4px;
}

.cancel-hint.warn {
    color: #f0a020;
}

.cancel-footer {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
}

/* 移动端：表格不撑破页面，路线时间换行显示 */
@media (max-width: 640px) {
    .task-display-container :deep(.n-data-table-td),
    .task-display-container :deep(.n-data-table-th) {
        padding: 7px 6px;
        font-size: 12.5px;
    }

    .task-route-time .route-line {
        max-width: none;
        flex-wrap: wrap;
        row-gap: 2px;
    }

    .task-point {
        white-space: normal;
        overflow-wrap: anywhere;
    }

    .task-time-text {
        width: 100%;
        margin-left: 0;
        padding-left: 18px;
        font-size: 11px;
    }

    .route-flag {
        font-size: 10px;
    }

    .expand-toggle {
        padding: 4px 6px 4px 0 !important;
    }

    .task-detail-footer {
        justify-content: stretch;
    }

    .task-detail-footer .n-button {
        flex: 1 1 auto;
    }
}
</style>