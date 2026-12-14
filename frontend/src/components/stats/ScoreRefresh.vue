<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { refreshLocalScores } from '@/api/scoring'
import { cashTime } from '@/components/records/wagerDisplay'

defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{ refreshed: []; busy: [active: boolean] }>()
const controller = new AbortController()
const busy = ref(false)
const message = ref('')
const error = ref('')
onBeforeUnmount(() => controller.abort())

async function refresh() {
  if (busy.value) return
  busy.value = true
  emit('busy', true)
  error.value = message.value = ''
  try {
    const r = await refreshLocalScores(controller.signal)
    if (controller.signal.aborted) return
    message.value = `赛程采集于 ${cashTime(r.captured_at)}（北京）。新增 ${r.added} 场，修订 ${r.revised} 场，撤回 ${r.withdrawn} 场，未变 ${r.unchanged} 场，跳过 ${r.skipped} 场。评分 ${r.scored} 条。`
    emit('refreshed')
  } catch (e) {
    if (!controller.signal.aborted) error.value = e instanceof Error ? e.message : '读取本机赛程失败，请重试。'
  } finally {
    busy.value = false
    emit('busy', false)
  }
}
</script>

<template>
  <div class="score-refresh">
    <button type="button" class="btn" :disabled="busy || disabled" @click="refresh">{{ busy ? '正在核对…' : '读取本机终场' }}</button>
    <span>用已保存的赛程更新 AI 评分，不联网、不改注单金额。</span>
    <p v-if="message" role="status">{{ message }}</p>
    <p v-if="error" role="alert" class="alert alert--warn">{{ error }}</p>
  </div>
</template>

<style scoped>
.score-refresh { display: flex; align-items: center; gap: 6px 12px; flex-wrap: wrap; color: var(--text-2); font-size: 13px; }
p { margin: 0; width: 100%; color: var(--cyan); }
@media (max-width: 700px) { .btn { min-height: 44px; } }
</style>
