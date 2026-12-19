export const DEG = Math.PI / 180

export function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v))
}

export function formatBytes(n) {
  if (n == null) return '-'
  let v = Number(n)
  const units = ['B', 'KB', 'MB', 'GB']
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${v.toFixed(i === 0 ? 0 : 2)} ${units[i]}`
}

export function formatTime(ts) {
  if (!ts) return ''
  const d = new Date(ts * 1000)
  const p = (x) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

/**
 * 世界坐标（mm，y 轴向上）↔ 画布屏幕坐标（CSS 像素，y 轴向下）。
 */
export class MapViewport {
  constructor() {
    this.cx = 0
    this.cy = 0
    this.pxPerMm = 0.03
    this.w = 1
    this.h = 1
  }

  setSize(w, h) {
    this.w = Math.max(1, w)
    this.h = Math.max(1, h)
  }

  worldToScreen(x, y) {
    return [
      this.w / 2 + (x - this.cx) * this.pxPerMm,
      this.h / 2 - (y - this.cy) * this.pxPerMm,
    ]
  }

  screenToWorld(sx, sy) {
    return [
      this.cx + (sx - this.w / 2) / this.pxPerMm,
      this.cy - (sy - this.h / 2) / this.pxPerMm,
    ]
  }

  centerOn(x, y) {
    this.cx = x
    this.cy = y
  }

  fitBounds(x0, y0, x1, y1, pad = 0.03) {
    const w = Math.max(1, x1 - x0)
    const h = Math.max(1, y1 - y0)
    this.pxPerMm = Math.min(
      this.w / (w * (1 + pad * 2)),
      this.h / (h * (1 + pad * 2)),
    )
    this.cx = (x0 + x1) / 2
    this.cy = (y0 + y1) / 2
  }

  zoomAt(factor, sx, sy) {
    const [wx, wy] = this.screenToWorld(sx, sy)
    this.pxPerMm = clamp(this.pxPerMm * factor, 0.002, 2.0)
    this.cx = wx - (sx - this.w / 2) / this.pxPerMm
    this.cy = wy + (sy - this.h / 2) / this.pxPerMm
  }

  /** 地图 PNG 与 hk_viewer 的坐标约定一致：图像顶行对应栅格行 raster_h - 1。 */
  drawMapImage(ctx, img, world, scale, alpha = 1) {
    if (!img || !img.naturalWidth) return
    const { x0, y0, cell_mm, raster_h } = world
    const imgW = img.naturalWidth * scale * cell_mm
    const imgH = img.naturalHeight * scale * cell_mm
    const topWorldY = y0 + (raster_h - 1) * cell_mm
    const [sx, sy] = this.worldToScreen(x0, topWorldY)
    ctx.save()
    ctx.globalAlpha = alpha
    ctx.imageSmoothingEnabled = true
    ctx.drawImage(img, sx, sy, imgW * this.pxPerMm, imgH * this.pxPerMm)
    ctx.restore()
  }
}

export function resizeCanvasTo(canvas, container) {
  const dpr = window.devicePixelRatio || 1
  const rect = container.getBoundingClientRect()
  const W = Math.max(120, Math.round(rect.width))
  const H = Math.max(120, Math.round(rect.height))
  canvas.width = Math.round(W * dpr)
  canvas.height = Math.round(H * dpr)
  canvas.style.width = `${W}px`
  canvas.style.height = `${H}px`
  return { W, H, dpr }
}

export function imageUrl(hkId, layer, scale) {
  return `/api/hk/${encodeURIComponent(hkId)}/image?layer=${encodeURIComponent(layer)}&scale=${scale}`
}

export function loadImageElement(url) {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.onload = () => resolve(img)
    img.onerror = () => reject(new Error('图层加载失败'))
    img.src = url
  })
}