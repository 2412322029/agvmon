// 在安卓壳里把 naive-ui 的 message 提示改成系统原生 Toast。
// naive 的 message api 是 provider 里同一个对象，原地替换方法即可全局生效。
const nativeToast =
  typeof window !== 'undefined' &&
  window.AndroidShell &&
  typeof window.AndroidShell.toast === 'function'
    ? window.AndroidShell.toast.bind(window.AndroidShell)
    : null

function textOf(content) {
  if (typeof content === 'string') return content
  if (typeof content === 'number') return String(content)
  return null
}

function showNative(text, duration) {
  const ms = Number.isFinite(duration) && duration > 0 ? duration : 3000
  try {
    nativeToast(text, ms)
  } catch (e) {
    /* 桥接异常时静默，不影响业务 */
  }
}

export function patchMessageApi(api) {
  if (!api || !nativeToast || api.__nativeToast) return api
  const native = {}
  const fallback = {}
  for (const type of ['success', 'error', 'warning', 'info']) {
    fallback[type] = api[type].bind(api)
    native[type] = (content, options) => {
      const text = textOf(content)
      // VNode 等富内容交给 Web UI
      if (text == null) return fallback[type](content, options)
      api.destroyAll()
      showNative(text, options && options.duration)
      return { destroy() {} }
    }
    api[type] = native[type]
  }
  api.__nativeToast = true
  return api
}