import axios from 'axios'
import { create, NLoadingBarProvider } from 'naive-ui'
import { createApp, h } from 'vue'
import App from './App.vue'
import './composables/view-json.js'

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
