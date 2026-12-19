import axios from 'axios'
import { ref } from 'vue'

export const mapFiles = ref([])
export const mapFilesLoading = ref(false)
export const laserFiles = ref([])
export const laserFilesLoading = ref(false)

export async function loadMapFiles() {
  mapFilesLoading.value = true
  try {
    const { data } = await axios.get('/hk/files')
    mapFiles.value = data.files || []
    return mapFiles.value
  } finally {
    mapFilesLoading.value = false
  }
}

export async function loadLaserFiles() {
  laserFilesLoading.value = true
  try {
    const { data } = await axios.get('/hk/laser/files')
    laserFiles.value = data.files || []
    return laserFiles.value
  } finally {
    laserFilesLoading.value = false
  }
}

export async function uploadMapFile(file) {
  const fd = new FormData()
  fd.append('file', file, file.name)
  const { data } = await axios.post('/hk/upload', fd, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
  })
  return data
}

export async function uploadLaserFile(file) {
  const fd = new FormData()
  fd.append('file', file, file.name)
  const { data } = await axios.post('/hk/laser/upload', fd, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
  })
  return data
}

export async function deleteMapFile(id) {
  await axios.delete(`/hk/files/${encodeURIComponent(id)}`)
}

export async function deleteLaserFile(id) {
  await axios.delete(`/hk/laser/files/${encodeURIComponent(id)}`)
}