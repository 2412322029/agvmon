/**
 * RCS2000 拓扑地图 JSON 解析
 *
 * 数据来源：RCS2000 导出的地图 JSON（一般缓存在 util/data/cache/<host>/<目录>/map.json）
 * 结构：
 *   {
 *     mapInfo:  { version, mapCode, row, column, stepLenX, stepLenY, dir, ... },
 *     pointList:[ { attribute:{ pointCode, uuid, cooX, cooY, element, outlook, ... },
 *                  amr:{ attribute:{...} }, carrier:{ attribute:{...} } }, ... ],
 *     edgeList: [ { attribute:{ edgeCode, uuid, startNodeUuid, endNodeUuid, length,
 *                             CurveType, ctrlPoint:[...] },
 *                  amr:{ attribute:{ speed, allowPass, ... } }, ... }, ... ],
 *     areaList: [ { attribute:{ areaCode, areaName, areaType, backColor,
 *                             areaShape:{ areaRect:[{startX,startY,endX,endY}] } }, ... } ]
 *   }
 *
 * 坐标约定：
 *   - 点坐标 cooX / cooY、线段 length、区域 areaRect、outlook 尺寸等均为毫米（mm）
 *   - 解析后统一换算为米（m），供画布直接使用；地码仍按毫米生成：
 *       地码 = {x_mm}{mapCode}{y_mm}（各 6 位补零）
 *   - 地图代码只认 mapInfo.mapCode；缓存目录名（如 BB）不代表地图代码
 *
 * 解析结果与 agvTopology.js 的 parseTopologyXml 保持同一套结构，
 * 便于复用画布绘制、地码生成等工具。
 */

const MM_PER_M = 1000

function toNumber(value, fallback = 0) {
  const n = Number.parseFloat(value)
  return Number.isFinite(n) ? n : fallback
}

/** 毫米 → 米（保留原始数值精度，显示时再格式化） */
export function mmToMeters(value) {
  const n = Number.parseFloat(value)
  return Number.isFinite(n) ? n / MM_PER_M : 0
}

/**
 * 解析 RCS2000 颜色：``#AARRGGBB``（示例 #4cff8400）、``#RRGGBB``、``#RRGGBBAA``
 */
export function parseMapColor(raw, fallback = 'rgba(99, 102, 241, 0.16)') {
  const text = String(raw ?? '').trim()
  if (!text.startsWith('#')) return fallback
  const hex = text.slice(1)
  try {
    if (hex.length === 8) {
      const a = Number.parseInt(hex.slice(0, 2), 16)
      const r = Number.parseInt(hex.slice(2, 4), 16)
      const g = Number.parseInt(hex.slice(4, 6), 16)
      const b = Number.parseInt(hex.slice(6, 8), 16)
      if ([a, r, g, b].some((v) => !Number.isFinite(v))) return fallback
      return `rgba(${r}, ${g}, ${b}, ${round3(a / 255)})`
    }
    if (hex.length === 6) {
      const r = Number.parseInt(hex.slice(0, 2), 16)
      const g = Number.parseInt(hex.slice(2, 4), 16)
      const b = Number.parseInt(hex.slice(4, 6), 16)
      if ([r, g, b].some((v) => !Number.isFinite(v))) return fallback
      return `rgba(${r}, ${g}, ${b}, 0.9)`
    }
  } catch {
    /* 颜色格式不识别时用默认色 */
  }
  return fallback
}

function round3(value) {
  return Math.round(value * 1000) / 1000
}

/** 解析曲线控制点，兼容 {cooX,cooY} / {xpos,ypos} / {x,y} / [x,y] */
function parseCtrlPoints(raw) {
  const list = Array.isArray(raw) ? raw : []
  const points = []
  for (const item of list) {
    let x
    let y
    if (Array.isArray(item) && item.length >= 2) {
      x = item[0]
      y = item[1]
    } else if (item && typeof item === 'object') {
      x = item.cooX ?? item.xpos ?? item.x
      y = item.cooY ?? item.ypos ?? item.y
    } else {
      continue
    }
    const px = mmToMeters(x)
    const py = mmToMeters(y)
    if (Number.isFinite(px) && Number.isFinite(py)) points.push({ x: px, y: py })
  }
  return points
}

/** 贝塞尔曲线采样（de Casteljau），controls 为 [起点, ...控制点, 终点] */
function sampleBezier(controls) {
  const n = controls.length - 1
  if (n < 1) return controls.map((p) => ({ x: p.x, y: p.y }))
  let chord = 0
  for (let i = 1; i < controls.length; i += 1) {
    chord += Math.hypot(controls[i].x - controls[i - 1].x, controls[i].y - controls[i - 1].y)
  }
  // 约每 40mm 采样一个点，限制在 24~200 段
  const steps = Math.max(24, Math.min(200, Math.ceil(chord / 0.04)))
  const out = []
  for (let step = 0; step <= steps; step += 1) {
    const t = step / steps
    const work = controls.map((p) => ({ x: p.x, y: p.y }))
    for (let level = n; level > 0; level -= 1) {
      for (let i = 0; i < level; i += 1) {
        work[i].x = work[i].x * (1 - t) + work[i + 1].x * t
        work[i].y = work[i].y * (1 - t) + work[i + 1].y * t
      }
    }
    out.push({ x: work[0].x, y: work[0].y })
  }
  return out
}

function readAmrAttr(payload) {
  const attr = payload?.amr?.attribute
  return attr && typeof attr === 'object' ? attr : {}
}

function readCarrierAttr(payload) {
  const attr = payload?.carrier?.attribute
  return attr && typeof attr === 'object' ? attr : {}
}

/**
 * 解析单点
 * @param {object} raw pointList 中的一项
 * @param {number} fallbackId 内部数值 ID 兜底
 */
function parsePoint(raw, fallbackId) {
  const attr = raw?.attribute && typeof raw.attribute === 'object' ? raw.attribute : {}
  const rawX = Number.parseFloat(attr.cooX)
  const rawY = Number.parseFloat(attr.cooY)
  if (!Number.isFinite(rawX) || !Number.isFinite(rawY)) return null
  const x = rawX / MM_PER_M
  const y = rawY / MM_PER_M
  const outlook = attr.outlook && typeof attr.outlook === 'object' ? attr.outlook : {}
  const amrAttr = readAmrAttr(raw)
  const carrierAttr = readCarrierAttr(raw)

  return {
    // 内部数值 ID：优先用 pointCode，后面在 parseTopologyJson 里去重
    id: fallbackId,
    pointCode: attr.pointCode === undefined ? '' : String(attr.pointCode),
    uuid: attr.uuid === undefined ? '' : String(attr.uuid),
    x,
    y,
    element: attr.element === undefined ? '' : String(attr.element),
    areaCode: attr.areaCode === undefined ? '' : String(attr.areaCode),
    nickName: attr.nickName === undefined ? '' : String(attr.nickName),
    virtualPoint: Number(attr.virtualPoint) === 1,
    heightLimit: toNumber(attr.heightLimit, 0),
    width: mmToMeters(outlook.width),
    height: mmToMeters(outlook.height),
    // 与原 XML 解析结果同名的便捷字段（无对应值的先保留默认）
    value: toNumber(attr.element, 0),
    roadProperty: 0,
    allDir: 0,
    eleDir: '',
    elePre: 0,
    rotRad: 0,
    robotType: '',
    rotarySwitch: 0,
    sensorswitchPoint: 0,
    pioPoint: -1,
    ctuStance: 0,
    tranZoneType: 0,
    // AMR / 载体属性
    allowPass: toNumber(amrAttr.allowPass, 0),
    allowPark: toNumber(amrAttr.allowPark, 0),
    allowRot: toNumber(amrAttr.allowRot, 0),
    amrDir: toNumber(amrAttr.amrDir, 999),
    updateCarrier: toNumber(carrierAttr.updateCarrier, 0),
    carrierDir: toNumber(carrierAttr.carrierDir, 666),
    isEmpty: false,
    neighbors: [],
    linkKeys: [],
    props: { ...attr, ...prefixAttrs('amr', amrAttr), ...prefixAttrs('carrier', carrierAttr) },
    raw,
  }
}

function prefixAttrs(prefix, attr) {
  const out = {}
  for (const [key, value] of Object.entries(attr || {})) {
    out[`${prefix}.${key}`] = Array.isArray(value) ? value.join(',') : value
  }
  return out
}

/**
 * 解析 RCS2000 拓扑地图 JSON
 * @param {string|object} input JSON 文本或已解析对象
 * @param {string} [sourceLabel] 来源标签（文件名等）
 */
export function parseTopologyJson(input, sourceLabel = '') {
  let data = input
  if (typeof input === 'string') {
    if (!input.trim()) throw new Error('地图 JSON 内容为空')
    try {
      data = JSON.parse(input)
    } catch (error) {
      throw new Error(`地图 JSON 解析失败：${error.message}`)
    }
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    throw new Error('不是有效的拓扑地图 JSON（应为对象）')
  }
  const pointList = Array.isArray(data.pointList) ? data.pointList : []
  const edgeList = Array.isArray(data.edgeList) ? data.edgeList : []
  if (!pointList.length) throw new Error('未解析到 pointList，请确认是 RCS2000 拓扑地图 JSON')

  const info = data.mapInfo && typeof data.mapInfo === 'object' ? data.mapInfo : {}
  const mapCode = String(info.mapCode ?? '').trim()

  /* ── 节点 ── */
  const nodes = []
  const nodeById = new Map()
  const nodeByUuid = new Map()
  const usedIds = new Set()
  let nextFallbackId = 1
  for (let i = 0; i < pointList.length; i += 1) {
    const raw = pointList[i]
    const attr = raw?.attribute && typeof raw.attribute === 'object' ? raw.attribute : {}
    // 先按 pointCode 分配，冲突则用兜底 ID
    const codeNum = Number.parseInt(attr.pointCode, 10)
    let id = Number.isFinite(codeNum) ? codeNum : null
    if (id === null || usedIds.has(id)) {
      while (usedIds.has(nextFallbackId)) nextFallbackId += 1
      id = nextFallbackId
      nextFallbackId += 1
    }
    const node = parsePoint(raw, id)
    if (!node) continue
    node.id = id
    usedIds.add(id)
    nodes.push(node)
    nodeById.set(id, node)
    if (node.uuid) {
      if (!nodeByUuid.has(node.uuid)) nodeByUuid.set(node.uuid, node)
    }
  }
  if (!nodes.length) throw new Error('pointList 中没有可用坐标点')

  /* ── 线段 ── */
  const links = []
  const linkByKey = new Map()
  const directedEdges = []
  let dangling = 0

  const straight = (a, b) => [
    { x: a.x, y: a.y },
    { x: b.x, y: b.y },
  ]

  for (const raw of edgeList) {
    const attr = raw?.attribute && typeof raw.attribute === 'object' ? raw.attribute : {}
    const start = nodeByUuid.get(String(attr.startNodeUuid ?? ''))
    const end = nodeByUuid.get(String(attr.endNodeUuid ?? ''))
    if (!start || !end) {
      dangling += 1
      continue
    }
    const amrAttr = readAmrAttr(raw)
    const carrierAttr = readCarrierAttr(raw)
    const length = mmToMeters(attr.length)
    const distance = length > 0 ? length : Math.hypot(end.x - start.x, end.y - start.y)
    const ctrlPoints = parseCtrlPoints(attr.ctrlPoint)

    const a = start.id < end.id ? start : end
    const b = start.id < end.id ? end : start
    const key = `${a.id}_${b.id}`
    let link = linkByKey.get(key)
    if (!link) {
      link = {
        key,
        id: links.length,
        a: a.id,
        b: b.id,
        ax: a.x,
        ay: a.y,
        bx: b.x,
        by: b.y,
        distance,
        dirs: {},
        polylines: [],
        curved: false,
        uuid: '',
        edgeCode: '',
      }
      linkByKey.set(key, link)
      links.push(link)
    }
    if (!link.distance && distance) link.distance = distance

    const dir = {
      targetId: end.id,
      distance,
      lengthMm: toNumber(attr.length, 0),
      speed: toNumber(amrAttr.speed, 0),
      allowPass: toNumber(amrAttr.allowPass, 0),
      allowPassWithoutCarrier: toNumber(amrAttr.allowPassWithoutCarrier, 0),
      autoBackToMap: toNumber(amrAttr.autoBackToMap, 0),
      noStopping: toNumber(amrAttr.noStopping, 0),
      revert: toNumber(amrAttr.revert, 0),
      laserPlan: toNumber(amrAttr.laserPlan, 0),
      robotType: amrAttr.robottype ?? '',
      carryType: carrierAttr.carryType === undefined ? '' : String(carrierAttr.carryType),
      ctrlPoints,
      attrs: {
        ...attr,
        speed: amrAttr.speed,
        allowPass: amrAttr.allowPass,
        allowPassWithoutCarrier: amrAttr.allowPassWithoutCarrier,
      },
      uuid: attr.uuid === undefined ? '' : String(attr.uuid),
      edgeCode: attr.edgeCode === undefined ? '' : String(attr.edgeCode),
    }
    // 同一对点、同一方向可能有多条边：保留第一条，并记录条数
    if (!link.dirs[start.id]) link.dirs[start.id] = { ...dir, dirCount: 1 }
    else link.dirs[start.id].dirCount += 1
    if (!link.uuid && dir.uuid) link.uuid = dir.uuid
    if (!link.edgeCode && dir.edgeCode) link.edgeCode = dir.edgeCode

    // 有向段折线（起点 → 终点）；有控制点时按贝塞尔曲线采样
    const curved = ctrlPoints.length > 0
    const points = curved
      ? sampleBezier([{ x: start.x, y: start.y }, ...ctrlPoints, { x: end.x, y: end.y }])
      : straight(start, end)
    const signature = curved
      ? JSON.stringify({ from: start.id, to: end.id, ctrlPoints })
      : JSON.stringify(points)
    if (!link.polylines.some((poly) => poly.signature === signature)) {
      link.polylines.push({ signature, points, from: start.id, to: end.id, curved })
    }
    if (curved) link.curved = true

    directedEdges.push({
      from: start.id,
      to: end.id,
      distance,
      speed: dir.speed,
      uuid: dir.uuid,
      edgeCode: dir.edgeCode,
      ctrlPoints,
    })
  }

  // 至少有一条显示用折线
  for (const link of links) {
    if (!link.polylines.length) {
      link.polylines.push({
        signature: 'straight',
        points: straight({ x: link.ax, y: link.ay }, { x: link.bx, y: link.by }),
        from: link.a,
        to: link.b,
        curved: false,
      })
    }
    link.polylines.sort((p1, p2) => Number(p2.curved) - Number(p1.curved))
    link.path = link.polylines[0].points
    link.directed = Boolean(link.dirs[link.a]) && Boolean(link.dirs[link.b])
    link.curved = link.polylines.some((poly) => poly.curved)
    // 曲线可能超出起终点连线范围，按显示折线计算包围盒供视口裁剪使用
    let minX = Infinity
    let maxX = -Infinity
    let minY = Infinity
    let maxY = -Infinity
    for (const poly of link.polylines) {
      for (const point of poly.points) {
        if (point.x < minX) minX = point.x
        if (point.x > maxX) maxX = point.x
        if (point.y < minY) minY = point.y
        if (point.y > maxY) maxY = point.y
      }
    }
    link.bounds = { minX, maxX, minY, maxY }
  }

  // 邻接表（有向）
  for (const edge of directedEdges) {
    const from = nodeById.get(edge.from)
    if (!from) continue
    from.neighbors.push({
      targetId: edge.to,
      distance: edge.distance,
      speed: edge.speed,
      ctrlPoints: edge.ctrlPoints,
      attrs: { Speed: edge.speed, edgeUuid: edge.uuid, edgeCode: edge.edgeCode },
    })
    from.linkKeys.push(edge.from < edge.to ? `${edge.from}_${edge.to}` : `${edge.to}_${edge.from}`)
  }
  for (const node of nodes) node.isEmpty = node.neighbors.length === 0

  /* ── 区域 ── */
  const areas = []
  const areaList = Array.isArray(data.areaList) ? data.areaList : []
  for (const raw of areaList) {
    const attr = raw?.attribute && typeof raw.attribute === 'object' ? raw.attribute : {}
    const rectsRaw = Array.isArray(attr.areaShape?.areaRect) ? attr.areaShape.areaRect : []
    const rects = []
    for (const rect of rectsRaw) {
      const minX = mmToMeters(rect.startX)
      const minY = mmToMeters(rect.startY)
      const maxX = mmToMeters(rect.endX)
      const maxY = mmToMeters(rect.endY)
      if (![minX, minY, maxX, maxY].every(Number.isFinite)) continue
      rects.push({
        minX: Math.min(minX, maxX),
        maxX: Math.max(minX, maxX),
        minY: Math.min(minY, maxY),
        maxY: Math.max(minY, maxY),
      })
    }
    areas.push({
      code: attr.areaCode === undefined ? '' : String(attr.areaCode),
      name: attr.areaName === undefined ? '' : String(attr.areaName),
      type: attr.areaType === undefined ? '' : String(attr.areaType),
      color: parseMapColor(attr.backColor),
      rects,
    })
  }

  /* ── 范围 ── */
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  const expand = (x, y) => {
    if (x < minX) minX = x
    if (x > maxX) maxX = x
    if (y < minY) minY = y
    if (y > maxY) maxY = y
  }
  for (const node of nodes) expand(node.x, node.y)
  for (const area of areas) {
    for (const rect of area.rects) {
      expand(rect.minX, rect.minY)
      expand(rect.maxX, rect.maxY)
    }
  }

  return {
    meta: {
      name: mapCode || sourceLabel || '未命名地图',
      mapCode,
      version: info.version === undefined ? '' : String(info.version),
      row: toNumber(info.row, 0),
      col: toNumber(info.column, 0),
      stepLenX: mmToMeters(info.stepLenX),
      stepLenY: mmToMeters(info.stepLenY),
      dir: toNumber(info.dir, 0),
      updateCarrier: toNumber(info.updateCarrier, 0),
      carrierControl: toNumber(info.carrierControl, 0),
      source: sourceLabel,
      raw: info,
    },
    nodes,
    links,
    areas,
    nodeById,
    nodeByUuid,
    linkByKey,
    bounds: { minX, maxX, minY, maxY },
    stats: {
      nodeCount: nodes.length,
      linkCount: links.length,
      directedCount: directedEdges.length,
      curvedCount: links.filter((link) => link.curved).length,
      dangling,
      isolatedCount: nodes.filter((node) => node.isEmpty).length,
      areaCount: areas.length,
    },
  }
}
