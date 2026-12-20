<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { AnalystApiError, getControlReport, getEventReport, getJudgmentReport, type AnalystGroup } from '@/api/analyst'
import AnalystReportView from './AnalystReportView.vue'

const props = defineProps<{ predictionId?: string; requestId?: string; eventId?: string; control?: boolean; label?: string }>()
const group = shallowRef<AnalystGroup>()
const error = ref('')
const fold = ref<HTMLDetailsElement>()
let pending: AbortController | undefined

function reset() {
  pending?.abort()
  pending = undefined
  group.value = undefined
  error.value = ''
}
watch(() => [props.predictionId, props.requestId, props.eventId, props.control], () => {
  reset()
  if (fold.value) fold.value.open = false
}, { flush: 'sync' })
onBeforeUnmount(reset)

async function toggle() {
  reset()
  if (!fold.value?.open) return
  const { signal } = pending = new AbortController()
  try {
    const result = props.predictionId ? await getJudgmentReport(props.predictionId, '', signal)
      : props.control ? await getControlReport(props.eventId!, '', signal)
      : await getEventReport(props.eventId!, props.requestId!, '', signal)
    if (!signal.aborted) group.value = result
  } catch (err) {
    if (signal.aborted) return
    error.value = err instanceof AnalystApiError && err.status === 404
      ? (props.requestId ? '未找到本次归档报告。可返回本条回复核对已保存的内容。' : '暂无对应报告。')
      : err instanceof AnalystApiError ? err.message : '暂时无法核验报告。'
  }
}
</script>

<template>
  <details ref="fold" class="analyst-fold" @toggle="toggle">
    <summary>{{ label || '查看分析师报告' }}</summary>
    <AnalystReportView v-if="group" :group="group" :prediction-id="predictionId" />
    <p v-else role="status">{{ error || '正在核对原始资料…' }}</p>
  </details>
</template>

<style scoped>
.analyst-fold { min-width: 0; max-width: 100%; overflow-wrap: anywhere; }
summary { cursor: pointer; padding: 12px 0; min-height: 44px; color: var(--cyan); line-height: 1.6; }
</style>
