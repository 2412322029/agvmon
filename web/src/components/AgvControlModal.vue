<template>
  <n-modal
    :show="state.show"
    :mask-closable="false"
    :close-on-esc="false"
    :auto-focus="false"
    preset="card"
    :title="state.title"
    class="agvctl-modal"
    :style="{ width: 'min(1120px, 96vw)' }"
    @update:show="handleShow"
  >
    <agv-control-panel
      v-if="state.show"
      embedded
      :initial-host="state.host"
      :initial-name="state.name"
      :vehicles="state.vehicles"
      :auto-connect="state.autoConnect"
      @close="handleClose"
    />
  </n-modal>
</template>

<script setup>
import { NModal } from 'naive-ui'
import AgvControlPanel from '@/components/AgvControlPanel.vue'
import { agvControlModalState as state, closeAgvControlModal } from '@/composables/agvControlModal'

function handleShow(value) {
  if (!value) closeAgvControlModal()
}

function handleClose() {
  closeAgvControlModal()
}
</script>

<style>
.agvctl-modal {
  max-width: 96vw;
  border-radius: 14px;
  overflow: hidden;
  box-shadow: 0 18px 50px rgba(15, 23, 42, 0.22) !important;
}

.agvctl-modal .n-card__content {
  overflow: visible;
  padding: 12px;
}

.agvctl-modal .n-card-header {
  padding: 12px 16px;
  background: var(--n-color, #fff);
  border-bottom: 1px solid rgba(128, 128, 128, 0.14);
}

.agvctl-modal .n-card-header__main {
  font-weight: 700;
}

@media (max-width: 768px) {
  .agvctl-modal {
    width: 98vw !important;
    max-width: 98vw !important;
    margin: 1vh 0;
    border-radius: 12px;
  }

  .agvctl-modal .n-card-header {
    padding: 9px 12px;
  }

  .agvctl-modal .n-card__content {
    padding: 8px;
  }
}
</style>