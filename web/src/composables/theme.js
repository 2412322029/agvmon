import { computed, ref } from 'vue'

const _accentColor = ref('')
const _settings = ref({})
let _loaded = false
let _loadingPromise = null

export function useAccentColor() {
  /**
   * 背景/强调色设置全局共享：App、设置页和多处 applyBodyBg 都会用到，
   * 同一轮页面生命周期只请求一次。
   */
  async function loadFromServer() {
    if (_loaded) return _settings.value
    if (_loadingPromise) return _loadingPromise

    _loadingPromise = (async () => {
      try {
        const res = await fetch('/api/util/background/settings')
        if (res.ok) {
          const s = await res.json()
          _settings.value = s || {}
          if (s.accent_color) {
            _accentColor.value = s.accent_color
          }
          _loaded = true
        }
      } catch { /* offline */ } finally {
        _loadingPromise = null
      }
      return _settings.value
    })()

    return _loadingPromise
  }

  function setAccent(v) {
    _accentColor.value = v
  }

  function resetAccent() {
    _accentColor.value = ''
  }

  const themeOverrides = computed(() => {
    if (!_accentColor.value) return {}
    const c = _accentColor.value
    return { common: { primaryColor: c, primaryColorHover: c, primaryColorPressed: c, primaryColorSuppl: c } }
  })

  return {
    accentColor: _accentColor,
    settings: _settings,
    setAccent,
    resetAccent,
    themeOverrides,
    loadFromServer,
  }
}