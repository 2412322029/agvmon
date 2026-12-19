<template>
  <div class="fm">
    <section ref="mapSection" class="fm-section" :class="{ focus: focus === 'map' }">
      <div class="fm-head">
        <div class="fm-title">
          地图文件（.hk）
          <span class="fm-count">{{ mapFiles.length }}</span>
        </div>
        <div class="fm-tools">
          <n-button
            size="small"
            type="primary"
            :loading="uploadingMap"
            @click="mapInput?.click()"
          >
            上传 .hk
          </n-button>
          <n-button
            size="small"
            secondary
            :disabled="!mapFiles.length"
            @click="toggleAllMaps"
          >
            {{ allMapsChecked ? '取消全选' : '全选' }}
          </n-button>
          <n-button
            size="small"
            secondary
            type="error"
            :disabled="!checkedMapIds.length"
            @click="deleteCheckedMaps"
          >
            删除所选
          </n-button>
          <n-button size="small" secondary :loading="mapFilesLoading" @click="refreshMaps">
            刷新
          </n-button>
          <input
            ref="mapInput"
            type="file"
            accept=".hk"
            hidden
            @change="onMapInputChange"
          />
        </div>
      </div>
      <div v-if="!mapFiles.length" class="fm-empty">还没有地图文件</div>
      <div
        v-for="f in mapFiles"
        :key="f.id"
        class="fm-row"
        :class="{
          selected: f.id === selectedMapId,
          checked: checkedMapIds.includes(f.id),
        }"
      >
        <input
          class="fm-check"
          type="checkbox"
          :checked="checkedMapIds.includes(f.id)"
          title="勾选后可统一删除"
          @change="toggleMapCheck(f.id)"
        />
        <div class="fm-main" title="点击选择该地图" @click="chooseMap(f.id)">
          <div class="fm-name">{{ f.name }}</div>
          <div class="fm-meta">{{ formatBytes(f.size) }} · {{ formatTime(f.mtime) }}</div>
        </div>
        <span v-if="f.id === selectedMapId" class="fm-current">当前</span>
      </div>
    </section>

    <section ref="laserSection" class="fm-section" :class="{ focus: focus === 'laser' }">
      <div class="fm-head">
        <div class="fm-title">
          激光日志（.hiklog / SLM_*）
          <span class="fm-count">{{ laserFiles.length }}</span>
          <span v-if="selectedLaserIds.length" class="fm-selected">
            已选 {{ selectedLaserIds.length }}
          </span>
        </div>
        <div class="fm-tools">
          <n-button
            size="small"
            type="primary"
            :loading="uploadingLaser"
            @click="laserInput?.click()"
          >
            上传日志
          </n-button>
          <n-button
            size="small"
            secondary
            :disabled="!laserFiles.length"
            @click="toggleAllLasers"
          >
            {{ allLasersChecked ? '取消全选' : '全选' }}
          </n-button>
          <n-button
            size="small"
            secondary
            type="error"
            :disabled="!selectedLaserIds.length"
            @click="deleteCheckedLasers"
          >
            删除所选
          </n-button>
          <n-button
            size="small"
            secondary
            :disabled="!selectedLaserIds.length"
            @click="clearLaserSelection"
          >
            清空所选
          </n-button>
          <n-button size="small" secondary :loading="laserFilesLoading" @click="refreshLasers">
            刷新
          </n-button>
          <input
            ref="laserInput"
            type="file"
            multiple
            hidden
            @change="onLaserInputChange"
          />
        </div>
      </div>
      <div v-if="!laserFiles.length" class="fm-empty">还没有激光日志文件</div>
      <div
        v-for="f in laserFiles"
        :key="f.id"
        class="fm-row"
        :class="{ selected: selectedLaserIds.includes(f.id) }"
      >
        <input
          class="fm-check"
          type="checkbox"
          :checked="selectedLaserIds.includes(f.id)"
          @change="toggleLaser(f.id)"
        />
        <div class="fm-main" title="点击勾选/取消" @click="toggleLaser(f.id)">
          <div class="fm-name">{{ f.name }}</div>
          <div class="fm-meta">{{ formatBytes(f.size) }} · {{ formatTime(f.mtime) }}</div>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { NButton, useDialog, useMessage } from 'naive-ui'
import { computed, nextTick, onMounted, ref } from 'vue'
import {
  deleteLaserFile,
  deleteMapFile,
  laserFiles,
  laserFilesLoading,
  loadLaserFiles,
  loadMapFiles,
  mapFiles,
  mapFilesLoading,
  uploadLaserFile,
  uploadMapFile,
} from '@/composables/hkFiles'
import { formatBytes, formatTime } from '@/composables/hkMapCanvas'

const props = defineProps({
  selectedMapId: { type: String, default: null },
  selectedLaserIds: { type: Array, default: () => [] },
  focus: { type: String, default: '' },
})

const emit = defineEmits(['update:selectedMapId', 'update:selectedLaserIds'])

const message = useMessage()
const dialog = useDialog()

const mapInput = ref(null)
const laserInput = ref(null)
const mapSection = ref(null)
const laserSection = ref(null)
const uploadingMap = ref(false)
const uploadingLaser = ref(false)
const checkedMapIds = ref([])

const allMapsChecked = computed(
  () =>
    mapFiles.value.length > 0 &&
    mapFiles.value.every((f) => checkedMapIds.value.includes(f.id)),
)
const allLasersChecked = computed(
  () =>
    laserFiles.value.length > 0 &&
    laserFiles.value.every((f) => props.selectedLaserIds.includes(f.id)),
)

async function refreshMaps() {
  try {
    const list = await loadMapFiles()
    if (props.selectedMapId && !list.some((f) => f.id === props.selectedMapId)) {
      emit('update:selectedMapId', null)
    }
  } catch (e) {
    message.error(`获取地图文件列表失败：${e.response?.data?.detail || e.message}`)
  }
}

async function refreshLasers() {
  try {
    const list = await loadLaserFiles()
    const exist = new Set(list.map((f) => f.id))
    const filtered = props.selectedLaserIds.filter((id) => exist.has(id))
    if (filtered.length !== props.selectedLaserIds.length) {
      emit('update:selectedLaserIds', filtered)
    }
  } catch (e) {
    message.error(`获取激光日志列表失败：${e.response?.data?.detail || e.message}`)
  }
}

function chooseMap(id) {
  emit('update:selectedMapId', id)
}

function toggleMapCheck(id) {
  checkedMapIds.value = checkedMapIds.value.includes(id)
    ? checkedMapIds.value.filter((x) => x !== id)
    : [...checkedMapIds.value, id]
}

function toggleAllMaps() {
  checkedMapIds.value = allMapsChecked.value
    ? []
    : mapFiles.value.map((f) => f.id)
}

function toggleAllLasers() {
  emit(
    'update:selectedLaserIds',
    allLasersChecked.value ? [] : laserFiles.value.map((f) => f.id),
  )
}

function onMapInputChange(e) {
  const f = e.target.files?.[0]
  e.target.value = ''
  if (f) uploadMap(f)
}

async function uploadMap(file) {
  if (!file.name.toLowerCase().endsWith('.hk')) {
    message.error('只支持 .hk 地图包文件')
    return
  }
  uploadingMap.value = true
  try {
    const data = await uploadMapFile(file)
    if (data.duplicated) message.info('相同文件已存在，无需重复上传')
    else message.success('上传成功')
    await refreshMaps()
  } catch (e) {
    message.error(`上传失败：${e.response?.data?.detail || e.message}`)
  } finally {
    uploadingMap.value = false
  }
}

function onLaserInputChange(e) {
  const list = Array.from(e.target.files || [])
  e.target.value = ''
  if (list.length) uploadLasers(list)
}

async function uploadLasers(list) {
  uploadingLaser.value = true
  const uploaded = []
  const duplicated = []
  try {
    for (const file of list) {
      try {
        const data = await uploadLaserFile(file)
        uploaded.push(data.id)
        if (data.duplicated) duplicated.push(file.name)
      } catch (e) {
        message.error(`上传失败 ${file.name}：${e.response?.data?.detail || e.message}`)
      }
    }
    if (uploaded.length) {
      const added = uploaded.length - duplicated.length
      if (!added) message.info('相同文件已存在，无需重复上传')
      else if (duplicated.length) {
        message.success(`已上传 ${added} 个激光日志，${duplicated.length} 个文件已存在`)
      } else {
        message.success(`已上传 ${added} 个激光日志`)
      }
      await refreshLasers()
      const merged = Array.from(new Set([...props.selectedLaserIds, ...uploaded]))
      emit('update:selectedLaserIds', merged)
    }
  } finally {
    uploadingLaser.value = false
  }
}

function toggleLaser(id) {
  const has = props.selectedLaserIds.includes(id)
  const next = has
    ? props.selectedLaserIds.filter((x) => x !== id)
    : [...props.selectedLaserIds, id]
  emit('update:selectedLaserIds', next)
}

function clearLaserSelection() {
  emit('update:selectedLaserIds', [])
}

async function deleteCheckedMaps() {
  const ids = [...checkedMapIds.value]
  if (!ids.length) return
  dialog.warning({
    title: '删除地图文件',
    content: `确定删除所选 ${ids.length} 个地图文件吗？`,
    positiveText: '删除',
    negativeText: '取消',
    onPositiveClick: async () => {
      const results = await Promise.allSettled(ids.map((id) => deleteMapFile(id)))
      const deleted = ids.filter((_, i) => results[i].status === 'fulfilled')
      const failed = ids.filter((_, i) => results[i].status !== 'fulfilled')
      if (deleted.length) message.success(`已删除 ${deleted.length} 个地图文件`)
      if (failed.length) message.error(`${failed.length} 个地图文件删除失败`)
      checkedMapIds.value = checkedMapIds.value.filter((id) => !deleted.includes(id))
      if (deleted.includes(props.selectedMapId)) emit('update:selectedMapId', null)
      await refreshMaps()
    },
  })
}

async function deleteCheckedLasers() {
  const ids = [...props.selectedLaserIds]
  if (!ids.length) return
  dialog.warning({
    title: '删除激光日志',
    content: `确定删除所选 ${ids.length} 个激光日志文件吗？`,
    positiveText: '删除',
    negativeText: '取消',
    onPositiveClick: async () => {
      const results = await Promise.allSettled(ids.map((id) => deleteLaserFile(id)))
      const deleted = ids.filter((_, i) => results[i].status === 'fulfilled')
      const failed = ids.filter((_, i) => results[i].status !== 'fulfilled')
      if (deleted.length) {
        message.success(`已删除 ${deleted.length} 个激光日志`)
        emit(
          'update:selectedLaserIds',
          props.selectedLaserIds.filter((id) => !deleted.includes(id)),
        )
      }
      if (failed.length) message.error(`${failed.length} 个激光日志删除失败`)
      await refreshLasers()
    },
  })
}

onMounted(async () => {
  await Promise.all([refreshMaps(), refreshLasers()])
  if (props.focus) {
    await nextTick()
    const target = props.focus === 'laser' ? laserSection.value : mapSection.value
    target?.scrollIntoView({ block: 'nearest' })
  }
})
</script>

<style scoped>
.fm {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-height: min(66vh, 620px);
  overflow: auto;
  padding-right: 4px;
  scrollbar-width: thin;
  scrollbar-color: rgba(128, 128, 128, 0.4) transparent;
  --fm-border: #e3e6ec;
  --fm-muted: #6b7280;
  --fm-card: #ffffff;
  --fm-hover: rgba(24, 160, 88, 0.08);
}

.fm::-webkit-scrollbar {
  width: 7px;
  height: 7px;
}

.fm::-webkit-scrollbar-track {
  background: transparent;
}

.fm::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: rgba(128, 128, 128, 0.32);
  border: 1px solid transparent;
  background-clip: padding-box;
}

.fm::-webkit-scrollbar-thumb:hover {
  background: rgba(128, 128, 128, 0.55);
  border: 1px solid transparent;
  background-clip: padding-box;
}

[data-theme='dark'] .fm {
  scrollbar-color: rgba(255, 255, 255, 0.28) transparent;
}

[data-theme='dark'] .fm::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.24);
  border: 1px solid transparent;
  background-clip: padding-box;
}

[data-theme='dark'] .fm::-webkit-scrollbar-thumb:hover {
  background: rgba(255, 255, 255, 0.42);
  border: 1px solid transparent;
  background-clip: padding-box;
}

[data-theme='dark'] .fm {
  --fm-border: rgba(255, 255, 255, 0.12);
  --fm-muted: rgba(255, 255, 255, 0.55);
  --fm-card: #1c2029;
  --fm-hover: rgba(24, 160, 88, 0.16);
}

.fm-section {
  border: 1px solid var(--fm-border);
  border-radius: 10px;
  background: var(--fm-card);
  padding: 8px 10px 10px;
  scroll-margin-top: 8px;
}

.fm-section.focus {
  border-color: rgba(24, 160, 88, 0.6);
}

.fm-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.fm-title {
  font-size: 13px;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 6px;
}

.fm-count,
.fm-selected {
  font-size: 11.5px;
  font-weight: 500;
  color: var(--fm-muted);
  background: rgba(127, 127, 127, 0.12);
  border-radius: 999px;
  padding: 0 7px;
  line-height: 18px;
}

.fm-selected {
  color: #18a058;
  background: rgba(24, 160, 88, 0.12);
}

.fm-tools {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.fm-empty {
  font-size: 12.5px;
  color: var(--fm-muted);
  padding: 12px 4px;
}

.fm-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 8px;
  border: 1px solid transparent;
  transition: background 0.12s ease, border-color 0.12s ease;
}

.fm-row + .fm-row {
  margin-top: 2px;
}

.fm-row:hover {
  background: var(--fm-hover);
}

.fm-row.selected {
  border-color: rgba(24, 160, 88, 0.45);
  background: var(--fm-hover);
}

.fm-row.checked {
  background: rgba(229, 72, 77, 0.08);
}

.fm-check {
  width: 15px;
  height: 15px;
  flex-shrink: 0;
  accent-color: #18a058;
  cursor: pointer;
}

.fm-main {
  flex: 1 1 auto;
  min-width: 0;
  cursor: pointer;
}

.fm-name {
  font-size: 13px;
  line-height: 1.4;
  word-break: break-all;
  white-space: normal;
}

.fm-meta {
  font-size: 11.5px;
  color: var(--fm-muted);
  margin-top: 1px;
}

.fm-current {
  flex-shrink: 0;
  font-size: 11.5px;
  color: #18a058;
  border: 1px solid rgba(24, 160, 88, 0.4);
  border-radius: 999px;
  padding: 0 7px;
  line-height: 18px;
}
</style>