<template>
  <div
    class="hk-view"
    @dragover.prevent="onDragOver"
    @dragleave="onDragLeave"
    @drop.prevent="onDrop"
  >
    <div class="hk-topbar">
      <div class="mode-switch">
        <button
          class="mode-btn"
          :class="{ active: activeTab === 'preview' }"
          :disabled="!currentId"
          @click="setTab('preview')"
        >
          地图预览
        </button>
        <button
          class="mode-btn"
          :class="{ active: activeTab === 'playback' }"
          :disabled="!currentId || !hasReplay"
          :title="hasReplay ? '关键帧激光扫描回放' : '该地图包不含 .hkk 关键帧数据'"
          @click="setTab('playback')"
        >
          激光回放
        </button>
        <button
          class="mode-btn"
          :class="{ active: activeTab === 'laser' }"
          title="回放外部激光日志（.hiklog / SLM_*），可多选同时回放"
          @click="setTab('laser')"
        >
          日志回放
        </button>
        <button
          class="mode-btn"
          :class="{ active: activeTab === 'files' }"
          @click="setTab('files')"
        >
          文件管理
        </button>
      </div>
      <div class="hk-actions">
        <button
          class="map-trigger"
          :title="currentMapLabel"
          @click="openFileModal('map')"
        >
          <span class="map-trigger-label">{{ currentMapLabel }}</span>
          <span class="map-trigger-caret">▾</span>
        </button>
        <n-button size="small" type="primary" class="hk-btn" :loading="uploading" @click="pickFile">
          上传 .hk
        </n-button>
        <input
          ref="fileInput"
          type="file"
          accept=".hk"
          style="display: none"
          @change="onFileInputChange"
        />
      </div>
    </div>

    <template v-if="activeTab === 'files'">
      <div class="files-page">
        <HkFileManager
          :selected-map-id="currentId"
          :selected-laser-ids="selectedLaserIds"
          @update:selected-map-id="onPickMap"
          @update:selected-laser-ids="onLaserSelectionChange"
        />
      </div>
    </template>
    <HkLaserLogPanel
      v-else-if="activeTab === 'laser'"
      ref="laserPanel"
      :hk-id="currentId"
      :info="info"
      :selected-ids="selectedLaserIds"
      @update:selected-ids="onLaserSelectionChange"
      @open-files="openFileModal('laser')"
    />
    <template v-else>
      <div v-if="infoLoading" class="hk-state">
        <n-spin size="large" />
        <span>正在解析地图包…</span>
      </div>
      <div v-else-if="loadError" class="hk-state error">
        <span>{{ loadError }}</span>
        <n-button size="small" @click="selectFileById(currentId)">重试</n-button>
      </div>
      <template v-else-if="info && currentId">
        <HkPreviewPanel v-if="activeTab === 'preview'" :hk-id="currentId" :info="info" />
        <HkPlaybackPanel v-else :hk-id="currentId" :info="info" />
      </template>
      <div v-else-if="currentId" class="hk-empty">
        <div class="empty-title">已选择地图文件</div>
        <div class="empty-sub">{{ currentMapLabel }}</div>
        <div class="empty-actions">
          <n-button type="primary" @click="selectFileById(currentId)">加载地图</n-button>
          <n-button @click="openFileModal('map')">更换地图</n-button>
        </div>
      </div>
      <div v-else class="hk-empty">
        <template v-if="mapFiles.length">
          <div class="empty-title">未选择地图文件</div>
          <div class="empty-sub">请选择要预览的 .hk 地图文件，或上传新的地图包</div>
          <div class="empty-actions">
            <n-button type="primary" @click="openFileModal('map')">选择地图文件</n-button>
            <n-button :loading="uploading" @click="pickFile">上传 .hk 文件</n-button>
          </div>
        </template>
        <template v-else>
          <div class="empty-title">还没有 .hk 地图文件</div>
          <div class="empty-sub">点击右上角「上传 .hk」或把 .hk 文件拖到页面中</div>
          <n-button type="primary" :loading="uploading" @click="pickFile">
            上传 .hk 文件
          </n-button>
        </template>
      </div>
    </template>

    <n-modal
      v-model:show="fileModalOpen"
      preset="card"
      title="文件管理"
      :bordered="false"
      style="width: 780px; max-width: 94vw"
    >
      <HkFileManager
        :selected-map-id="currentId"
        :selected-laser-ids="selectedLaserIds"
        :focus="fileModalFocus"
        @update:selected-map-id="onPickMap"
        @update:selected-laser-ids="onLaserSelectionChange"
      />
    </n-modal>

    <div v-if="draggingOver" class="drop-mask">
      <div class="drop-mask-inner">松开鼠标上传文件</div>
    </div>
  </div>
</template>

<script setup>
import axios from 'axios'
import { NButton, NModal, NSpin, useMessage } from 'naive-ui'
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import HkFileManager from '@/components/HkFileManager.vue'
import HkLaserLogPanel from '@/components/HkLaserLogPanel.vue'
import HkPlaybackPanel from '@/components/HkPlaybackPanel.vue'
import HkPreviewPanel from '@/components/HkPreviewPanel.vue'
import {
  laserFiles,
  loadLaserFiles,
  loadMapFiles,
  mapFiles,
  uploadMapFile,
} from '@/composables/hkFiles'

const props = defineProps({
  embedded: { type: Boolean, default: false },
})

const message = useMessage()
const route = useRoute()
const router = useRouter()

const currentId = ref(null)
const info = ref(null)
const infoLoading = ref(false)
const loadError = ref('')
const uploading = ref(false)
const fileModalOpen = ref(false)
const fileModalFocus = ref('')
const laserPanel = ref(null)
const draggingOver = ref(false)
const fileInput = ref(null)
let infoToken = 0

function restoreLaserSelection() {
  try {
    const raw = JSON.parse(localStorage.getItem('hk_laser_sel') || '[]')
    return Array.isArray(raw) ? raw.filter((x) => typeof x === 'string') : []
  } catch {
    return []
  }
}

const selectedLaserIds = ref(restoreLaserSelection())
const activeTab = ref(
  route.query.tab === 'laser'
    ? 'laser'
    : route.query.tab === 'files'
      ? 'files'
      : 'preview',
)

const currentFile = computed(
  () => mapFiles.value.find((f) => f.id === currentId.value) || null,
)
const currentMapLabel = computed(() => {
  if (!currentId.value) return '选择地图文件'
  return info.value?.name || currentFile.value?.name || '已选择地图'
})
const hasReplay = computed(() => !!info.value?.hkk)

function pickFile() {
  fileInput.value?.click()
}

function setTab(tab) {
  if (tab === 'preview' && !currentId.value) return
  if (tab === 'playback' && (!currentId.value || !hasReplay.value)) return
  activeTab.value = tab
  if (props.embedded) return
  const query = { ...route.query }
  if (tab === 'playback' || tab === 'laser' || tab === 'files') query.tab = tab
  else delete query.tab
  router.replace({ query }).catch(() => {})
}

function openFileModal(focus = '') {
  fileModalFocus.value = focus
  fileModalOpen.value = true
}

function clearMapSelection() {
  infoToken++
  currentId.value = null
  info.value = null
  loadError.value = ''
  infoLoading.value = false
}

function chooseMapOnly(id) {
  infoToken++
  currentId.value = id
  info.value = null
  loadError.value = ''
  infoLoading.value = false
}

async function selectFileById(id) {
  if (!id) {
    clearMapSelection()
    return
  }
  const token = ++infoToken
  currentId.value = id
  info.value = null
  loadError.value = ''
  infoLoading.value = true
  try {
    const { data } = await axios.get(`/hk/${encodeURIComponent(id)}/info`)
    if (token !== infoToken) return
    info.value = data
    if (activeTab.value === 'playback' && !data.hkk) {
      setTab('preview')
    }
  } catch (e) {
    if (token !== infoToken) return
    loadError.value = e.response?.data?.detail || `解析地图包失败：${e.message}`
  } finally {
    if (token === infoToken) infoLoading.value = false
  }
}

function onPickMap(id) {
  if (!id) {
    clearMapSelection()
    return
  }
  fileModalOpen.value = false
  if (id !== currentId.value || !info.value) {
    chooseMapOnly(id)
  }
  if (activeTab.value === 'files') setTab('preview')
}

function onLaserSelectionChange(ids) {
  selectedLaserIds.value = Array.isArray(ids) ? ids : []
  try {
    localStorage.setItem('hk_laser_sel', JSON.stringify(selectedLaserIds.value))
  } catch {
    /* ignore */
  }
}

async function refreshMapFiles() {
  try {
    await loadMapFiles()
  } catch (e) {
    message.error(`获取地图文件列表失败：${e.response?.data?.detail || e.message}`)
  }
}

async function uploadFile(file) {
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.hk')) {
    message.error('只支持 .hk 地图包文件')
    return
  }
  uploading.value = true
  try {
    const data = await uploadMapFile(file)
    if (data.duplicated) {
      message.info('相同文件已存在，已直接使用已有地图')
    } else {
      message.success('上传成功')
    }
    await refreshMapFiles()
    if (data.id !== currentId.value || !info.value) chooseMapOnly(data.id)
  } catch (e) {
    message.error(`上传失败：${e.response?.data?.detail || e.message}`)
  } finally {
    uploading.value = false
  }
}

function onFileInputChange(e) {
  const f = e.target.files?.[0]
  e.target.value = ''
  if (f) uploadFile(f)
}

function onDragOver(e) {
  if (e.dataTransfer?.types?.includes('Files')) draggingOver.value = true
}

function onDragLeave(e) {
  if (!e.currentTarget?.contains(e.relatedTarget)) draggingOver.value = false
}

async function onDrop(e) {
  draggingOver.value = false
  const list = Array.from(e.dataTransfer?.files || [])
  if (!list.length) return
  if (list.length === 1 && list[0].name.toLowerCase().endsWith('.hk')) {
    uploadFile(list[0])
    return
  }
  if (activeTab.value !== 'laser') setTab('laser')
  await nextTick()
  laserPanel.value?.uploadFiles(list)
}

onMounted(async () => {
  try {
    await Promise.all([loadMapFiles(), loadLaserFiles()])
  } catch (e) {
    message.error(`获取文件列表失败：${e.response?.data?.detail || e.message}`)
  }
  const exist = new Set(laserFiles.value.map((f) => f.id))
  const filtered = selectedLaserIds.value.filter((id) => exist.has(id))
  if (filtered.length !== selectedLaserIds.value.length) {
    onLaserSelectionChange(filtered)
  }
})
</script>

<style scoped>
.hk-view {
  --hk-border: #e3e6ec;
  --hk-muted: #6b7280;
  --hk-card: #ffffff;
  --hk-accent: #18a058;
  padding: 5px 6px 0;
}

[data-theme='dark'] .hk-view {
  --hk-border: rgba(255, 255, 255, 0.12);
  --hk-muted: rgba(255, 255, 255, 0.55);
  --hk-card: #1c2029;
}

.hk-topbar {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.hk-actions {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 6px;
  flex: 1 1 auto;
  min-width: 0;
  justify-content: flex-end;
}

.hk-actions :deep(.n-button) {
  flex-shrink: 0;
  padding: 0 8px;
  font-size: 12.5px;
}

.map-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: 1 1 auto;
  min-width: 0;
  max-width: 320px;
  height: 28px;
  padding: 0 8px;
  border-radius: 3px;
  border: 1px solid var(--hk-border);
  background: var(--hk-card);
  color: inherit;
  font-family: inherit;
  font-size: 12.5px;
  cursor: pointer;
  text-align: left;
}

.map-trigger:hover {
  border-color: var(--hk-accent);
}

.map-trigger-label {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.map-trigger-caret {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--hk-muted);
}

.mode-switch {
  display: inline-flex;
  flex-shrink: 0;
  padding: 2px;
  border-radius: 9px;
  border: 1px solid var(--hk-border);
  background: var(--hk-card);
  gap: 2px;
}

.mode-btn {
  border: none;
  background: transparent;
  color: var(--hk-muted);
  font-size: 12.5px;
  padding: 4px 9px;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
  font-family: inherit;
  white-space: nowrap;
}

.mode-btn:hover:not(:disabled) {
  color: var(--hk-accent);
}

.mode-btn.active {
  background: rgba(24, 160, 88, 0.14);
  color: var(--hk-accent);
  font-weight: 600;
}

.mode-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.files-page {
  border: 1px solid var(--hk-border);
  border-radius: 12px;
  background: var(--hk-card);
  padding: 12px;
}

.hk-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  min-height: 420px;
  color: var(--hk-muted);
  font-size: 14px;
}

.hk-state.error {
  color: #e5484d;
}

.hk-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 420px;
  border: 1px dashed var(--hk-border);
  border-radius: 12px;
  background: var(--hk-card);
  text-align: center;
  padding: 24px;
}

.empty-title {
  font-size: 16px;
  font-weight: 600;
}

.empty-sub {
  font-size: 13px;
  color: var(--hk-muted);
  margin-bottom: 6px;
}

.empty-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: center;
}

@media (max-width: 720px) {
  .hk-topbar {
    flex-wrap: wrap;
  }
  .map-trigger {
    max-width: none;
  }
}

.drop-mask {
  position: fixed;
  inset: 0;
  z-index: 2000;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(24, 160, 88, 0.14);
  backdrop-filter: blur(2px);
  pointer-events: none;
}

.drop-mask-inner {
  padding: 28px 42px;
  border-radius: 16px;
  border: 2px dashed var(--hk-accent);
  background: var(--hk-card);
  color: var(--hk-accent);
  font-size: 18px;
  font-weight: 600;
}
</style>