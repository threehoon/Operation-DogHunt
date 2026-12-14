<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { CandidateError, getCandidateStatus, hypothesisId, journalActions, journalStates, type JournalStatus } from '@/api/candidates'
import { cashTime } from '@/components/records/wagerDisplay'

const props = defineProps<{ disabled: boolean }>()
const emit = defineEmits<{ sync: [id: string, status: JournalStatus | null] }>()
const heading = ref<HTMLElement>()
const input = ref('')
const result = shallowRef<JournalStatus>()
const error = ref('')
const searching = ref(false)
let controller: AbortController | undefined
function clear() {
  controller?.abort()
  searching.value = false
  result.value = undefined
  error.value = ''
}
onBeforeUnmount(clear)
async function lookup(id = input.value.trim()) {
  if (props.disabled) return
  clear()
  input.value = id
  if (!hypothesisId(id)) {
    error.value = '请填写 64 位假设编号，只能使用数字和小写字母 a 至 f。'
    return
  }
  heading.value?.focus()
  controller = new AbortController()
  const { signal } = controller
  searching.value = true
  try {
    const status = await getCandidateStatus(id, signal)
    if (signal.aborted) return
    result.value = status
    emit('sync', id, status)
  } catch (e) {
    if (signal.aborted) return
    error.value = '状态不可核实，不能采用此候选。' + (e instanceof CandidateError ? e.message : '请重新查询。')
    emit('sync', id, null)
  } finally {
    if (!signal.aborted) searching.value = false
  }
}
defineExpose({ lookup, clear })
</script>

<template>
  <section aria-label="审核轨迹" class="journal">
    <h3 ref="heading" tabindex="-1">实验室审核轨迹</h3>
    <form @submit.prevent="lookup()">
      <label for="candidate-number">假设编号</label>
      <input id="candidate-number" class="input" v-model="input" autocomplete="off" autocapitalize="off" spellcheck="false"
        placeholder="也可查询历史编号" required :disabled="disabled" @input="clear" />
      <button type="submit" class="btn" :disabled="disabled || searching">查询审核轨迹</button>
    </form>
    <p v-if="searching" role="status">正在核实审核记录…</p>
    <p v-else-if="error" class="alert alert--bad" role="alert">{{ error }}</p>
    <template v-else-if="result">
      <p role="status"><strong>{{ journalStates[result.state] }}</strong> ·
        <template v-if="result.state === 'approved'">批准不会自动上线，使用前请重新核实状态。</template>
        <template v-else-if="result.state === 'withdrawn'">此候选已失效，不可继续采用。</template>
        <template v-else-if="result.state === 'absent'">审核簿没有该编号的记录，不能采用。</template>
        <template v-else>尚未批准，不能采用。</template>
      </p>
      <p>假设编号 <code>{{ result.hypothesis_id }}</code></p>
      <p v-if="result.approval_hash">批准摘要 <code>{{ result.approval_hash }}</code></p>
      <ol v-if="result.events.length" aria-label="实验室审核事件">
        <li v-for="event in result.events" :key="event.sequence">
          <strong>{{ journalActions[event.action] }}</strong> · {{ event.actor }} · 北京时间 <time :datetime="event.recorded_at">{{ cashTime(event.recorded_at) }}</time>
        </li>
      </ol>
    </template>
  </section>
</template>

<style scoped>
.journal { display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; }
h3, p, ol { margin: 0; }
h3, strong { color: var(--text); }
h3 { font-size: 14px; }
ol { padding-inline-start: 1.5em; }
form { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.input { flex: 1 1 22rem; min-width: 0; max-width: 37rem; }
@media (max-width: 700px) {
  .input, button { min-height: 44px; }
  .input { flex-basis: 100%; }
}
</style>
