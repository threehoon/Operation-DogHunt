<script lang="ts">
let bookmark: { path: string; mode?: string; key: string; drill: Drill; top: number; position: SamplePosition } | undefined
</script>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { chat, daily, decisionOptions, getEvaluation, type EvalQuery, type Evaluation, type Group, type Phase } from '@/api/evaluation'
import { downloadCsv, evaluationCsv } from '@/components/records/csv'
import { cashTime } from '@/components/records/wagerDisplay'
import EmptyState from '@/components/common/EmptyState.vue'
import { readFilter, scopeText } from '../personal'
import ScoreRefresh from '../ScoreRefresh.vue'
import GroupMetrics from './GroupMetrics.vue'
import EvaluationFilters from './EvaluationFilters.vue'
import EvaluationSamples from './EvaluationSamples.vue'
import { groupKey, type Drill, type SamplePosition } from './evidence'

const props = defineProps<{ mode?: 'today' | 'period'; refresh?: number; reviewEnabled?: boolean }>()
const route = useRoute()
const periodChat = ref(false)
const heading = ref<HTMLElement>()
const report = shallowRef<Evaluation>()
const loading = ref(false)
const error = ref('')
const selected = shallowRef<{ group: Group; drill: Drill; restore?: SamplePosition }>()
const query = computed<EvalQuery>(() => {
  const { market, ...range } = readFilter(route.query)
  const play = market && market !== 'other' ? { market } : {}
  if (props.mode === 'today') return { source: 'daily', phase: '60', preset: 'today' }
  if (props.mode && periodChat.value) return { source: 'chat', phase: 'final', engine: 'model', ...range, ...play }
  if (props.mode) return { source: 'daily', phase: '60', ...range, ...play }
  const { phase, version, engine, decision } = route.query
  const source = route.query.source === 'chat' ? 'chat' : 'daily'
  const activePhase = typeof phase === 'string' && Object.hasOwn(source === 'chat' ? chat : daily, phase)
    ? phase as Phase : source === 'chat' ? 'final' : '60'
  return { ...range, ...play, source, phase: activePhase, engine: engine === 'model' || (!engine && source === 'chat') ? 'model' : 'program',
    ...(typeof decision === 'string' && Object.hasOwn(decisionOptions, decision) ? { decision: decision as keyof typeof decisionOptions } : {}),
    ...(typeof version === 'string' && version ? { version } : {}) }
})
function remember(position: SamplePosition) {
  if (!selected.value) return
  bookmark = { position, key: groupKey(selected.value.group), path: route.fullPath, mode: props.mode, top: window.scrollY, drill: selected.value.drill }
}
function close(restored: boolean) {
  if (!restored || selected.value?.restore || document.activeElement === document.body) heading.value?.focus({ preventScroll: true })
  selected.value = undefined
}
let controller: AbortController | undefined
onBeforeUnmount(() => controller?.abort())
async function load() {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  error.value = ''
  loading.value = true
  try {
    const result = await getEvaluation(query.value, signal)
    if (signal.aborted) return
    report.value = result
    const saved = bookmark
    if (saved && saved.path === route.fullPath && saved.mode === props.mode) {
      bookmark = undefined
      const group = result.groups.find(g => groupKey(g) === saved.key)
      await nextTick()
      if (signal.aborted) return
      window.scrollTo(0, saved.top)
      heading.value?.focus({ preventScroll: true })
      if (group) selected.value = { group, drill: saved.drill, restore: saved.position }
    }
  } catch (cause) {
    if (!signal.aborted) error.value = cause instanceof Error ? cause.message : '读取 AI 战绩失败。'
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
watch(() => JSON.stringify(query.value), () => { report.value = undefined; selected.value = undefined; void load() }, { immediate: true })
watch(() => props.refresh, () => { void load() })
</script>

<template>
  <section class="evaluation" :class="{ 'panel panel-pad': !mode }" :aria-busy="loading">
    <header>
      <h2 ref="heading" class="section-title" tabindex="-1">{{ !mode ? 'AI 战绩' : query.source === 'chat' ? '聊天最终判断' : 'AI 自主正式判断' }} · 美东比赛日 <small v-if="report">{{ scopeText(report.scope) }}</small></h2>
      <button v-if="!mode && report" type="button" class="btn" :disabled="loading || !!error || !report.groups.some(g => g.samples.length)"
        @click="downloadCsv('DogHunt-预测明细.csv', evaluationCsv(report))">导出筛选结果 CSV</button>
      <button v-if="!mode" type="button" class="btn" :disabled="loading" @click="load">刷新 AI 战绩</button>
      <RouterLink v-else class="link" :to="{ query: { tab: 'ai', ...query } }">查看 AI 战绩 ↗</RouterLink>
    </header>
    <div v-if="mode === 'period'" class="seg" role="group" aria-label="区间分析来源">
      <button type="button" :aria-pressed="!periodChat" @click="periodChat = false">自主正式档</button>
      <button type="button" :aria-pressed="periodChat" @click="periodChat = true">聊天最终判断</button>
    </div>
    <nav v-if="report && mode !== 'period'" aria-label="分析档案" class="sources">
      <RouterLink :to="{ query: { tab: 'ai', source: 'chat', phase: 'final', engine: 'model', preset: 'all' } }">
        <span :class="report.sources.archive_enabled ? 'on' : 'off'">●</span> 聊天归档{{ report.sources.archive_enabled ? '已开启' : '未开启' }} · {{ report.sources.chat_runs }} 轮 ↗
      </RouterLink>
      <RouterLink :to="{ query: { tab: 'ai', source: 'daily', phase: '60', engine: 'program', preset: 'all' } }">
        自主分析 · 已登记 {{ report.sources.daily_games }} 场 ↗
      </RouterLink>
    </nav>
    <details v-if="report?.sources.manual_reviews && mode !== 'period'" class="disputed">
      <summary>全期有 {{ report.sources.manual_reviews }} 轮比赛资料冲突，需人工核对</summary>
      <p>比赛时间、对阵或来源编号不一致。原回答保存在本机，本轮未计分。最近五轮可按调用编号回查。</p>
      <p v-for="r in report.sources.recent_reviews" :key="r.request_id">{{ cashTime(r.at) }}（北京） · {{ r.request_id }}</p>
      <RouterLink to="/logs" class="link">查看调用日志 ↗</RouterLink>
    </details>
    <ScoreRefresh v-if="!mode" @refreshed="selected = undefined; load()" />
    <EvaluationFilters v-if="!mode" :query="query" :versions="report?.available_versions ?? []" />
    <p v-if="loading" role="status">正在读取 AI 战绩…</p>
    <div v-if="error" class="alert alert--bad" role="alert">{{ error }} <button class="btn" type="button" @click="load">重试读取 AI 战绩</button></div>
    <template v-if="report">
      <p v-if="error || loading" role="status">显示上次结果：{{ scopeText(report.scope) }} · {{ cashTime(report.as_of) }}（北京读取）</p>
      <p v-if="mode === 'period' && readFilter(route.query).market === 'other'">AI 仅评价让分和大小分，不适用「其他」玩法。</p>
      <template v-else-if="report.groups.length">
        <p v-if="query.decision" class="alert alert--warn">只统计「{{ decisionOptions[query.decision] }}」对应的样本。查看整体覆盖率时，请选择全部判断。</p>
        <p>去重 {{ report.game_count }} 场 · {{ report.groups.length }} 组，各组单独计分。</p>
        <GroupMetrics v-for="group in report.groups" :key="groupKey(group)" :group="group" :compact="!!mode" @inspect="selected = { group, drill: $event }" />
      </template>
      <div v-else-if="mode && query.source === 'chat'" class="empty">
        <strong>当前范围没有聊天判断</strong>
        <p>在 NBA 助手里选定一场比赛并询问让分或大小分，完成的判断才会进入档案。</p>
        <RouterLink class="link" to="/">去 NBA 助手 ↗</RouterLink>
      </div>
      <div v-else-if="mode" class="empty">
        <strong>{{ report.sources.daily_games ? '这段时间没有正式档样本' : '自主分析尚未登记比赛' }}</strong>
        <p>{{ mode === 'today' ? '正式档取赛前 60 分钟的判断，聊天分析单独统计。' : '让分和大小分分别统计。取得按时锁定的判断后，这里会显示命中率与覆盖率。' }}</p>
        <RouterLink class="link" to="/statistics?tab=ai&source=chat&phase=final&engine=model&preset=all">查看聊天战绩 ↗</RouterLink>
      </div>
      <EmptyState v-else :title="query.source === 'daily' && !report.sources.daily_games ? '尚无自主分析记录' : query.source === 'chat' && !report.sources.chat_runs ? '尚无聊天分析记录' : '当前筛选没有匹配的判断'">
        <p v-if="query.source === 'daily' && !report.sources.daily_games">自主三档需要事先登记。当前不会自动取数或调用模型，已有聊天可在「聊天分析」中查看。</p>
        <p v-else-if="query.source === 'chat' && !report.sources.chat_runs">{{ report.sources.archive_enabled ? '在 NBA 助手里选定一场比赛和平台，询问让分或大小分。新回答会保存在本机，旧聊天不会倒填。' : '聊天预测归档当前关闭。' }}</p>
        <p v-else>可扩大比赛日范围，或清除判断与版本筛选。</p>
        <template #actions>
          <RouterLink class="btn" :to="{ query: { tab: 'ai', source: 'chat', phase: 'final', engine: 'model', preset: 'all' } }">全部聊天战绩</RouterLink>
          <RouterLink class="btn" to="/">去 NBA 助手 ↗</RouterLink>
        </template>
      </EmptyState>
      <EvaluationSamples v-if="selected" v-bind="selected" :scope="scopeText(report.scope)" :review-enabled="reviewEnabled" @remember="remember" @close="close" />
    </template>
  </section>
</template>

<style scoped>
.disputed { font-size: 13px; color: var(--amber); }
.disputed summary { cursor: pointer; padding: 8px 0; }
.sources { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 16px; font-size: 13px; }
.sources a { color: var(--text-2); padding-block: 6px; }
.sources a:hover { color: var(--cyan); }
.seg { justify-self: start; max-width: 100%; flex-wrap: wrap; }
.seg button { color: var(--text-2); }
@media (max-width: 700px) { .seg button { min-height: 44px; } }
.on { color: var(--green); }
.off { color: var(--amber); }
.empty { display: grid; justify-items: start; gap: 8px; padding-top: 16px; border-top: 1px solid var(--line); }
.empty strong { font-size: 16px; }
.evaluation { display: grid; grid-template-columns: minmax(0, 1fr); align-content: start; gap: 12px; overflow-wrap: anywhere; }
header { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
p, .link { margin: 0; font-size: 13px; color: var(--text-2); }
.link { color: var(--cyan); padding-block: 8px; }
@media (max-width: 700px) { .panel-pad { padding: 16px 12px; } .btn, .link { min-height: 44px; } }
</style>
