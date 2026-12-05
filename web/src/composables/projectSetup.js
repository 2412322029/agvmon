import { ref } from 'vue'

// 全局共享：当前项目名与首次初始化引导的显隐
export const currentProjectName = ref('')
export const setupWizardVisible = ref(false)

export function openSetupWizard() {
  setupWizardVisible.value = true
}

export function closeSetupWizard() {
  setupWizardVisible.value = false
}