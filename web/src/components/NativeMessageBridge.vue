<script>
import { defineComponent } from 'vue'
import { useMessage } from 'naive-ui'
import { patchMessageApi } from '@/lib/native-message'

// 套在 n-message-provider 里层：把 useMessage() 的提示换成原生 Toast。
// 非安卓壳（浏览器）里 patchMessageApi 不做任何事，行为不变。
export default defineComponent({
  name: 'NativeMessageBridge',
  setup() {
    try {
      patchMessageApi(useMessage())
    } catch (e) {
      /* 没有 provider 时忽略 */
    }
  },
})
</script>

<template>
  <slot />
</template>