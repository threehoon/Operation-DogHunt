<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { periods, marketLabels, type StatFilter } from '@/types/statistics'

const props = defineProps<{ filter: StatFilter; fallback?: { from: string | null; to: string | null } }>()
const route = useRoute()
const router = useRouter()
const custom = ref(false)
const start = ref('')
const end = ref('')
const error = ref('')
const finish = ref<HTMLInputElement>()
const first = ref<HTMLInputElement>()
watch(() => props.filter, filter => {
  error.value = ''
  custom.value = 'from' in filter
  if ('from' in filter) { start.value = filter.from; end.value = filter.to }
}, { immediate: true })
function showCustom() {
  custom.value = true
  start.value ||= props.fallback?.from ?? ''
  end.value ||= props.fallback?.to ?? ''
}
function setFilter(filter: StatFilter) {
  const query = { ...route.query, from: undefined, to: undefined, preset: undefined, market: undefined, ...filter }
  const previous = window.scrollY
  void router.replace({ query }).then(() => requestAnimationFrame(() => {
    if (route.name === 'statistics') window.scrollTo(0, previous)
  }))
}
function choose(preset: keyof typeof periods) {
  custom.value = false
  setFilter({ preset, ...(props.filter.market ? { market: props.filter.market } : {}) })
}
function apply() {
  if (start.value > end.value || (Date.parse(end.value) - Date.parse(start.value)) / 86400000 > 36599) {
    error.value = '结束日期不能早于开始日期，范围最多 36600 天。'
    finish.value?.focus()
    return
  }
  setFilter({ from: start.value, to: end.value, ...(props.filter.market ? { market: props.filter.market } : {}) })
}
function changeMarket(event: Event) {
  const market = (event.target as HTMLSelectElement).value as StatFilter['market']
  const { market: _previous, ...range } = props.filter
  setFilter({ ...range, ...(market ? { market } : {}) })
}
</script>

<template>
  <div class="filters">
    <div class="seg" role="group" aria-label="趋势周期">
      <button v-for="(label, key) in periods" :key="key" type="button" :aria-pressed="!custom && 'preset' in filter && filter.preset === key" @click="choose(key)">{{ label }}</button>
      <button type="button" :aria-pressed="custom" @click="showCustom(); $nextTick(() => first?.focus())">自定义</button>
    </div>
    <label>玩法 <select class="select" :value="filter.market ?? ''" @change="changeMarket">
      <option value="">全部玩法</option>
      <option v-for="(label, key) in marketLabels" :key="key" :value="key">{{ label }}</option>
    </select></label>
    <form v-if="custom" @submit.prevent="apply" @input="error = ''">
      <label>开始日期 <input ref="first" v-model="start" class="input" type="date" required max="9999-12-31" /></label>
      <label>结束日期 <input ref="finish" v-model="end" class="input" type="date" required max="9999-12-31" :aria-invalid="!!error" :aria-describedby="error ? 'period-error' : undefined" /></label>
      <button type="submit" class="btn">应用日期</button>
      <p v-if="error" id="period-error" role="alert" class="alert alert--bad">{{ error }}</p>
    </form>
  </div>
</template>

<style scoped>
.filters, form, label { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; max-width: 100%; color: var(--text-2); font-size: 13px; }
form { width: 100%; }
.input { min-width: 0; max-width: 100%; color-scheme: dark; }
.seg button { outline-offset: -3px; color: var(--text-2); }
@media (max-width: 700px) {
  .seg { flex-wrap: wrap; }
  .seg button { flex: 1 0 auto; justify-content: center; padding: 0 10px; }
  .seg button, .input, .select, .btn { min-height: 44px; }
}
</style>
