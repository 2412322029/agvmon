import axios from 'axios'

export async function loadWpaFiles() {
  const { data } = await axios.get('/wpa/files')
  return data
}

export async function analyzeWpaLogs(filenames) {
  const { data } = await axios.post('/wpa/analyze', { filenames }, { timeout: 0 })
  return data
}

export async function fetchWpaRaw(params = {}) {
  const { data } = await axios.get('/wpa/raw', { params })
  return data
}

export async function uploadWpaLog(file) {
  const fd = new FormData()
  fd.append('file', file, file.name)
  const { data } = await axios.post('/log_parser/agv_logs/types/wpa/upload', fd, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
  })
  return data
}