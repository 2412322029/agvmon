/**
 * 拓扑地图的浏览器缓存（IndexedDB）
 *
 * 地图 JSON 常见几 MB（如 7MB），超过 localStorage 约 5MB 的配额，
 * 所以放在 IndexedDB：页面先用缓存渲染，再后台向 RCS 拉取最新版本。
 */

const DB_NAME = 'agvmon-map-cache'
const STORE_NAME = 'maps'
const DB_VERSION = 1

let dbPromise = null

function getDb() {
  if (typeof indexedDB === 'undefined') return Promise.resolve(null)
  if (!dbPromise) {
    dbPromise = new Promise((resolve) => {
      try {
        const request = indexedDB.open(DB_NAME, DB_VERSION)
        request.onupgradeneeded = () => {
          const db = request.result
          if (!db.objectStoreNames.contains(STORE_NAME)) {
            db.createObjectStore(STORE_NAME, { keyPath: 'id' })
          }
        }
        request.onsuccess = () => resolve(request.result)
        request.onerror = () => resolve(null)
      } catch {
        resolve(null)
      }
    })
  }
  return dbPromise
}

function runWithStore(mode, run) {
  return getDb().then((db) => {
    if (!db) return null
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(STORE_NAME, mode)
        const request = run(tx.objectStore(STORE_NAME))
        tx.oncomplete = () => resolve(request?.result ?? null)
        tx.onerror = () => resolve(null)
        tx.onabort = () => resolve(null)
      } catch {
        resolve(null)
      }
    })
  })
}

/** 轻量版本指纹：地图内容变化（点数/边数/版本号）即可判断是否需要重绘。 */
export function mapSignature(data) {
  if (!data || typeof data !== 'object') return ''
  const info = data.mapInfo && typeof data.mapInfo === 'object' ? data.mapInfo : {}
  const count = (list) => (Array.isArray(list) ? list.length : 0)
  return [
    info.mapCode ?? '',
    info.version ?? '',
    count(data.pointList),
    count(data.edgeList),
    count(data.areaList),
  ].join('|')
}

export function readCachedMap(id) {
  return runWithStore('readonly', (store) => store.get(id)).then((record) => record || null)
}

export function saveCachedMap(id, data) {
  return runWithStore('readwrite', (store) => store.put({
    id,
    savedAt: Date.now(),
    signature: mapSignature(data),
    data,
  }))
}

export function removeCachedMap(id) {
  return runWithStore('readwrite', (store) => store.delete(id))
}