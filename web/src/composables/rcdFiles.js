import axios from 'axios'
import { ref } from 'vue'

export const rcdFiles = ref([])
export const rcdFilesLoading = ref(false)

export async function loadRcdFiles() {
  rcdFilesLoading.value = true
  try {
    const { data } = await axios.get('/rcd/files')
    rcdFiles.value = data.files || []
    return rcdFiles.value
  } finally {
    rcdFilesLoading.value = false
  }
}

export async function uploadRcdFile(file) {
  const fd = new FormData()
  fd.append('file', file, file.name)
  const { data } = await axios.post('/rcd/upload', fd, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
  })
  return data
}

export async function deleteRcdFile(id) {
  await axios.delete(`/rcd/files/${encodeURIComponent(id)}`)
}