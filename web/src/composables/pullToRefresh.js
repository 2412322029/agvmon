/**
 * 安卓壳内的下拉刷新：页面已在顶部时继续下拉，松手后重新加载当前页面。
 * 只在 window.AndroidShell 存在时启用；地图、编辑器、终端和表单控件上不拦截手势。
 */

const THRESHOLD = 56
const MAX_PULL = 96
const DAMPING = 0.55
const EXEMPT_SELECTOR =
  'canvas, input, textarea, select, [contenteditable="true"], .monaco-editor, .xterm, .interaction-layer, [data-no-pull-refresh]'

let installed = false
let root = null
let label = null
let tracking = false
let pulling = false
let refreshing = false
let atTop = false
let startX = 0
let startY = 0
let startAt = 0
let rawDy = 0

function isAtTop(target) {
  const scroller = document.scrollingElement || document.documentElement
  if (scroller && scroller.scrollTop > 0) return false
  let node = target instanceof Element ? target : null
  while (node && node !== document.body && node !== document.documentElement) {
    if (node.scrollTop > 0) return false
    node = node.parentElement
  }
  return true
}

function render() {
  const dist = Math.min(MAX_PULL, rawDy * DAMPING)
  const ready = dist >= THRESHOLD
  root.classList.add('ptr-dragging')
  root.classList.toggle('ptr-ready', ready)
  root.style.opacity = '1'
  root.style.transform = `translate(-50%, ${Math.round(dist - 16)}px)`
  label.textContent = ready ? '松开刷新' : '下拉刷新'
}

function resetIndicator() {
  if (!root) return
  root.classList.remove('ptr-dragging', 'ptr-ready', 'ptr-refreshing')
  root.style.opacity = ''
  root.style.transform = ''
  label.textContent = '下拉刷新'
}

function cancelPull() {
  tracking = false
  pulling = false
  rawDy = 0
  if (!refreshing) resetIndicator()
}

function triggerRefresh() {
  refreshing = true
  root.classList.remove('ptr-dragging', 'ptr-ready')
  root.classList.add('ptr-refreshing')
  root.style.opacity = '1'
  root.style.transform = 'translate(-50%, 12px)'
  label.textContent = '正在刷新…'

  const shell = window.AndroidShell
  window.setTimeout(() => {
    try {
      if (shell && typeof shell.refreshPage === 'function') {
        shell.refreshPage()
        return
      }
    } catch (e) {
      /* 桥接失败时退回整页刷新 */
    }
    window.location.reload()
  }, 180)

  // 页面没重新加载时兜底收起指示器
  window.setTimeout(() => {
    if (refreshing) {
      refreshing = false
      resetIndicator()
    }
  }, 4000)
}

function onTouchStart(event) {
  if (refreshing || event.touches.length !== 1) {
    tracking = false
    return
  }
  const target = event.target
  if (target instanceof Element && target.closest(EXEMPT_SELECTOR)) {
    tracking = false
    return
  }
  tracking = true
  pulling = false
  rawDy = 0
  startX = event.touches[0].clientX
  startY = event.touches[0].clientY
  startAt = Date.now()
  atTop = isAtTop(target)
}

function onTouchMove(event) {
  if (!tracking || refreshing) return
  if (event.touches.length !== 1) {
    cancelPull()
    return
  }
  const touch = event.touches[0]
  const dx = touch.clientX - startX
  const dy = touch.clientY - startY

  if (!pulling) {
    if (dy <= 0) {
      if (dy < -6) tracking = false
      return
    }
    if (!atTop || dy < 10) return
    // 长按选中文字后再拖动不算下拉
    if (Date.now() - startAt > 600) {
      tracking = false
      return
    }
    // 横向手势交给页面自己处理
    if (Math.abs(dx) > dy * 0.8) {
      tracking = false
      return
    }
    pulling = true
  }

  if (dy <= 0) {
    cancelPull()
    return
  }
  rawDy = dy
  if (event.cancelable) event.preventDefault()
  render()
}

function onTouchEnd() {
  if (!tracking) return
  const shouldRefresh = pulling && rawDy * DAMPING >= THRESHOLD
  tracking = false
  pulling = false
  rawDy = 0
  if (shouldRefresh) triggerRefresh()
  else if (!refreshing) resetIndicator()
}

export function installPullToRefresh() {
  if (installed || typeof window === 'undefined' || typeof document === 'undefined') return
  if (!window.AndroidShell) return
  installed = true

  const style = document.createElement('style')
  style.id = 'ptr-style'
  style.textContent = `
.ptr-indicator{position:fixed;top:0;left:50%;z-index:2147483000;display:flex;align-items:center;gap:8px;
padding:8px 14px;border-radius:999px;background:rgba(255,255,255,.96);color:#333;font-size:13px;line-height:1;
box-shadow:0 4px 16px rgba(0,0,0,.16);pointer-events:none;opacity:0;transform:translate(-50%,-72px);
transition:transform .2s ease,opacity .2s ease;white-space:nowrap}
.ptr-indicator.ptr-dragging{transition:none}
.ptr-spinner{width:15px;height:15px;border-radius:50%;border:2px solid rgba(120,130,140,.3);
border-top-color:currentColor;transform:rotate(0deg)}
.ptr-indicator.ptr-ready .ptr-spinner{transform:rotate(180deg)}
.ptr-indicator.ptr-refreshing .ptr-spinner{animation:ptr-spin .8s linear infinite}
@keyframes ptr-spin{to{transform:rotate(360deg)}}
:root[data-theme="dark"] .ptr-indicator{background:rgba(46,48,53,.96);color:#e6e8eb;
box-shadow:0 4px 16px rgba(0,0,0,.5)}
`
  document.head.appendChild(style)

  root = document.createElement('div')
  root.className = 'ptr-indicator'
  root.setAttribute('aria-hidden', 'true')
  const spinner = document.createElement('span')
  spinner.className = 'ptr-spinner'
  label = document.createElement('span')
  label.textContent = '下拉刷新'
  root.append(spinner, label)
  document.body.appendChild(root)

  document.addEventListener('touchstart', onTouchStart, { passive: true, capture: true })
  document.addEventListener('touchmove', onTouchMove, { passive: false, capture: true })
  document.addEventListener('touchend', onTouchEnd, { passive: true, capture: true })
  document.addEventListener('touchcancel', onTouchEnd, { passive: true, capture: true })
}