<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { chat, daily, decisionOptions, engines, type EvalQuery, type Version } from '@/api/evaluation'
import { periods } from '@/types/statistics'
import { versionName } from './evidence'

const props = defineProps<{ query: EvalQuery; versions: Version[] }>()
const router = useRouter()
function fields(q: EvalQuery) {
  return { decision: q.decision ?? '', source: q.source, phase: q.phase, engine: q.engine, market: q.market ?? '', version: q.version ?? '',
    preset: 'preset' in q ? q.preset : 'custom', from: 'from' in q ? q.from : '', to: 'to' in q ? q.to : '' }
}
const draft = ref(fields(props.query))
watch(() => props.query, q => { draft.value = fields(q) })
const changed = computed(() => Object.entries(fields(props.query)).some(([k, value]) =>
  k !== 'version' && draft.value[k as keyof typeof draft.value] !== value))
function sourceChanged() {
  draft.value.phase = draft.value.source === 'chat' ? 'final' : '60'
  draft.value.version = ''
  draft.value.engine = draft.value.source === 'chat' ? 'model' : 'program'
}
function apply() {
  const { source, phase, engine, market, version, preset, from, to } = draft.value
  const dates = preset === 'custom' ? { from, to } : { preset }
  void router.replace({ query: { tab: 'ai', source, phase, engine, ...dates, decision: draft.value.decision || undefined, market: market || undefined, version: version || undefined } })
}
</script>

<template>
  <div role="search">
    <form action="/statistics" aria-label="筛选 AI 战绩" @submit.prevent="apply">
      <label>来源<select v-model="draft.source" name="source" class="select" @change="sourceChanged"><option value="daily">自主分析</option><option value="chat">聊天分析</option></select></label>
      <label>时点<select v-model="draft.phase" name="phase" class="select" @change="draft.version = ''"><option v-for="(name, k) in draft.source === 'chat' ? chat : daily" :key="k" :value="k">{{ name }}</option></select></label>
      <label>引擎<select v-model="draft.engine" name="engine" class="select" @change="draft.version = ''"><option v-for="(name, k) in engines" :key="k" :value="k">{{ name }}</option></select></label>
      <label>玩法<select v-model="draft.market" name="market" class="select" @change="draft.version = ''"><option value="">全部玩法</option><option value="spread">让分</option><option value="total">大小分</option></select></label>
      <label>判断<select v-model="draft.decision" name="decision" class="select"><option value="">全部判断</option><option v-for="(name, k) in decisionOptions" :key="k" :value="k">{{ name }}</option></select></label>
      <label>比赛日（美东）<select v-model="draft.preset" name="preset" class="select" @change="draft.version = ''"><option v-for="(name, k) in periods" :key="k" :value="k">{{ name }}</option><option value="custom">自定义</option></select></label>
      <template v-if="draft.preset === 'custom'">
        <label>开始日期<input v-model="draft.from" name="from" type="date" class="input" required max="9999-12-31" @input="draft.version = ''" /></label>
        <label>结束日期<input v-model="draft.to" name="to" type="date" class="input" required :min="draft.from" max="9999-12-31" @input="draft.version = ''" /></label>
      </template>
      <label>模型与版本<select v-model="draft.version" name="version" class="select" :disabled="changed">
        <option value="">{{ changed ? '应用后更新版本' : '全部版本分列' }}</option>
        <option v-if="draft.version && !versions.some(v => v.version === draft.version)" :value="draft.version">{{ draft.version.slice(0, 10) }}</option>
        <option v-for="v in versions" :key="v.version" :value="v.version">{{ versionName(v) }}</option>
      </select></label>
      <button type="submit" class="btn">应用筛选</button>
      <RouterLink to="/statistics?tab=ai" class="btn">重置筛选</RouterLink>
    </form>
  </div>
</template>

<style scoped>
form { display: flex; flex-wrap: wrap; align-items: end; gap: 12px; }
label { display: grid; gap: 5px; font-size: 13px; color: var(--text-2); min-width: 0; max-width: min(100%, 22rem); }
.select, .input { min-width: 0; max-width: 100%; color-scheme: dark; }
@media (max-width: 700px) { .btn, .select, .input { min-height: 44px; } label { flex: 1 1 9rem; } }
</style>
