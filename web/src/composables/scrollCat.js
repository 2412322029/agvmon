import { ref } from 'vue'

const KEY = 'scroll_cat'

// 默认关闭：悬浮小猫是可选的装饰，不影响页面滚动与回到顶部
const _show = ref(localStorage.getItem(KEY) === '1')

export function useScrollCat() {
  function setShowScrollCat(value) {
    _show.value = !!value
    try {
      localStorage.setItem(KEY, value ? '1' : '0')
    } catch {
      /* 隐私模式下忽略持久化失败 */
    }
  }

  return { showScrollCat: _show, setShowScrollCat }
}
