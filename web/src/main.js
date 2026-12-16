import axios from 'axios'
import { create, NLoadingBarProvider } from 'naive-ui'
import { createApp, h } from 'vue'
import App from './App.vue'
import './composables/view-json.js'
import { installPullToRefresh } from './composables/pullToRefresh.js'

import router from './router'

// 创建Naive UI实例
const naive = create({
  // 全局配置
  configProvider: {
    theme: 'light',
  },
})

// 创建根组件，使用NLoadingBarProvider包裹
const Root = {
  render() {
    return h(NLoadingBarProvider, null, {
      default: () => h(App)
    })
  }
}

// 创建Vue应用实例
const app = createApp(Root)

// 配置axios
axios.defaults.baseURL = '/api'
app.config.globalProperties.$axios = axios

// 使用插件
app.use(router)
app.use(naive)

// 挂载应用
app.mount('#app')

// 安卓壳：下拉刷新当前页面
installPullToRefresh()

// 把 App 自己的明暗主题同步给原生壳，状态栏/导航栏颜色跟着页面走
function syncShellTheme() {
  const dark = document.documentElement.dataset.theme === 'dark'
  if (window.AndroidShell && typeof window.AndroidShell.setUiTheme === 'function') {
    window.AndroidShell.setUiTheme(dark, dark ? '#1e1f22' : '#fbfbfd')
  }
}
new MutationObserver(syncShellTheme).observe(document.documentElement, {
  attributes: true,
  attributeFilter: ['data-theme'],
})
syncShellTheme()

// 安卓壳：blob:/data: 下载走原生保存，落到系统「下载」目录
if (window.AndroidShell && typeof window.AndroidShell.saveFile === 'function') {
  const nativeShell = window.AndroidShell
  const blobUrls = new Map()
  const createObjectURL = URL.createObjectURL
  const revokeObjectURL = URL.revokeObjectURL

  URL.createObjectURL = function (obj) {
    const url = createObjectURL.call(URL, obj)
    if (obj instanceof Blob) blobUrls.set(url, obj)
    return url
  }
  URL.revokeObjectURL = function (url) {
    // 延迟释放，避免刚触发下载地址就失效
    setTimeout(() => {
      blobUrls.delete(url)
      try {
        revokeObjectURL.call(URL, url)
      } catch (e) {
        /* ignore */
      }
    }, 30000)
  }

  const bytesToBase64 = (bytes) => {
    let binary = ''
    const chunk = 0x8000
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk))
    }
    return btoa(binary)
  }

  const saveBlob = async (url, name) => {
    try {
      const blob = blobUrls.get(url) || (await (await fetch(url)).blob())
      const bytes = new Uint8Array(await blob.arrayBuffer())
      nativeShell.saveFile(
        name || 'download',
        blob.type || 'application/octet-stream',
        bytesToBase64(bytes)
      )
    } catch (e) {
      // 原生保存失败时退回浏览器下载
      const link = document.createElement('a')
      link.href = url
      link.download = name || 'download'
      link.click()
    }
  }

  const nativeClick = HTMLAnchorElement.prototype.click
  HTMLAnchorElement.prototype.click = function () {
    const href = this.getAttribute('href') || ''
    if (this.hasAttribute('download') && (href.startsWith('blob:') || href.startsWith('data:'))) {
      saveBlob(href, this.getAttribute('download'))
      return
    }
    return nativeClick.apply(this, arguments)
  }

  document.addEventListener(
    'click',
    (event) => {
      const anchor =
        event.target && event.target.closest ? event.target.closest('a[download]') : null
      if (!anchor) return
      const href = anchor.getAttribute('href') || ''
      if (!href.startsWith('blob:') && !href.startsWith('data:')) return
      event.preventDefault()
      event.stopPropagation()
      saveBlob(href, anchor.getAttribute('download'))
    },
    true
  )
}

// PWA：只在生产构建 + HTTPS 下注册 service worker。
// 不在 HTTP（包括 localhost）注册：从 HTTP 切到 HTTPS 后，旧 HTTP 作用域的
// service worker 会继续接管页面并返回过期缓存，造成“HTTP 还能打开但页面残缺”。
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  if (window.isSecureContext && location.protocol === 'https:') {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js').catch(() => {
        /* 注册失败不影响正常使用 */
      })
    })
  } else {
    // 非 HTTPS 页面：顺手注销历史遗留的 HTTP service worker
    navigator.serviceWorker
      .getRegistrations()
      .then((regs) => regs.forEach((reg) => reg.unregister()))
      .catch(() => {})
  }
}
