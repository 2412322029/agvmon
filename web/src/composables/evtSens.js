import axios from 'axios'
import { ref } from 'vue'

export const evtSensBundles = ref([])
export const evtSensBundlesLoading = ref(false)

export async function loadEvtSensBundles() {
  evtSensBundlesLoading.value = true
  try {
    const { data } = await axios.get('/evt_sens/bundles')
    evtSensBundles.value = data.bundles || []
    return evtSensBundles.value
  } finally {
    evtSensBundlesLoading.value = false
  }
}

export async function uploadEvtSensBundle(files, { name, bundleId, paths } = {}) {
  const fd = new FormData()
  const list = Array.from(files || [])
  for (const file of list) fd.append('files', file, file.name)
  if (name) fd.append('name', name)
  if (bundleId) fd.append('bundle_id', bundleId)
  if (Array.isArray(paths) && paths.length) fd.append('paths', JSON.stringify(paths))
  else {
    const rel = list.map((f) => f?.webkitRelativePath || f?.name || '')
    if (rel.some((x) => x && x.includes('/'))) fd.append('paths', JSON.stringify(rel))
  }
  const url = bundleId
    ? `/evt_sens/bundles/${encodeURIComponent(bundleId)}/files`
    : '/evt_sens/bundles'
  const { data } = await axios.post(url, fd, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
  })
  return data
}

export async function deleteEvtSensBundle(id) {
  await axios.delete(`/evt_sens/bundles/${encodeURIComponent(id)}`)
}

export async function fetchEvtSensLibraryFiles() {
  const { data } = await axios.get('/evt_sens/library-files')
  return data
}

export async function createEvtSensBundleFromExisting(files, { name, bundleId } = {}) {
  const payload = { files }
  if (name) payload.name = name
  if (bundleId) payload.bundle_id = bundleId
  const { data } = await axios.post('/evt_sens/bundles/from-existing', payload, { timeout: 0 })
  return data
}

export async function renameEvtSensBundle(id, name) {
  const { data } = await axios.post(`/evt_sens/bundles/${encodeURIComponent(id)}/rename`, { name })
  return data
}

export async function deleteEvtSensFile(id, filename) {
  const { data } = await axios.delete(
    `/evt_sens/bundles/${encodeURIComponent(id)}/files/${encodeURIComponent(filename)}`,
  )
  return data
}

export async function fetchEvtSensOverview(id, distThreshold) {
  const { data } = await axios.get(`/evt_sens/bundles/${encodeURIComponent(id)}/overview`, {
    params: { dist_threshold: distThreshold },
  })
  return data
}

export async function fetchEvtSensEvt(id, params = {}) {
  const { data } = await axios.get(`/evt_sens/bundles/${encodeURIComponent(id)}/evt`, { params })
  return data
}

export async function fetchEvtSensSens(id, params = {}) {
  const { data } = await axios.get(`/evt_sens/bundles/${encodeURIComponent(id)}/sens`, { params })
  return data
}
export async function fetchEvtSensRcd(id) {
  const { data } = await axios.get(`/evt_sens/bundles/${encodeURIComponent(id)}/rcd`)
  return data
}

export async function fetchEvtSensCorrelate(id, params = {}) {
  const { data } = await axios.get(`/evt_sens/bundles/${encodeURIComponent(id)}/correlate`, {
    params,
  })
  return data
}

export async function attachRcdToBundle(id, ids) {
  const { data } = await axios.post(`/evt_sens/bundles/${encodeURIComponent(id)}/attach-rcd`, { ids })
  return data
}

export async function attachLaserToBundle(id, ids) {
  const { data } = await axios.post(`/evt_sens/bundles/${encodeURIComponent(id)}/attach-laser`, { ids })
  return data
}

export async function fetchEvtSensReplay(id, distThreshold) {
  const { data } = await axios.get(`/evt_sens/bundles/${encodeURIComponent(id)}/replay`, {
    params: { dist_threshold: distThreshold },
  })
  return data
}

export async function fetchReplayObstacles(id, params = {}) {
  const { data } = await axios.get(`/evt_sens/bundles/${encodeURIComponent(id)}/replay/obstacles`, {
    params,
  })
  return data
}

export async function fetchReplayLaserData(id, filename) {
  const { data } = await axios.get(
    `/evt_sens/bundles/${encodeURIComponent(id)}/laser/${encodeURIComponent(filename)}/data`,
    { responseType: 'arraybuffer', timeout: 0 },
  )
  return data instanceof ArrayBuffer ? data : data.buffer
}

export async function openRcdFromBundle(id, filename) {
  const { data } = await axios.post(`/evt_sens/bundles/${encodeURIComponent(id)}/rcd-open`, {
    filename,
  })
  return data
}
