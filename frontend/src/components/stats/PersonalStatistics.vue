<script lang="ts">
// 二号工位返回时仅带回位置与筛选，不缓存任何金额或样本。
let bookmark: { path: string; top: number; drill: Drill | null; sample?: SampleLocation; target?: string } | undefined
</script>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { getOverview } from '@/api/statistics'
import type { Drill, Market, Metric, Overview, StatFilter } from '@/types/statistics'
import { marketLabels } from '@/types/statistics'
import { cashTime } from '@/components/records/wagerDisplay'
import EmptyState from '@/components/common/EmptyState.vue'
import OverviewActivity from './OverviewActivity.vue'
import ScoreRefresh from './ScoreRefresh.vue'
import StatisticsFilters from './StatisticsFilters.vue'
import PersonalMetrics from './PersonalMetrics.vue'
import CashTrend from './CashTrend.vue'
import BankrollPanel from './BankrollPanel.vue'
import PersonalBreakdown from './PersonalBreakdown.vue'
import SampleDrawer, { type SampleLocation } from './SampleDrawer.vue'
import { readFilter, scopeText, yuan } from './personal'

import EvaluationPanel from './evaluation/EvaluationPanel.vue'

defineProps<{ personal: boolean; reviewEnabled?: boolean }>()
const aiRefresh = ref(0)
const route = useRoute()
const router = useRouter()
const requested = computed(() => readFilter(route.query))
const loaded = shallowRef<{ report: Overview; filter: StatFilter }>()
const report = computed(() => loaded.value?.report)
const todo = computed(() => report.value?.pending)
const loading = ref(false)
const failure = ref('')
const heading = ref<HTMLElement>()
const drill = shallowRef<Drill | null>(null)
const resume = shallowRef<SampleLocation>()
let controller: AbortController | undefined
let returning = bookmark?.path === route.fullPath ? bookmark : undefined
bookmark = undefined
let selected: SampleLocation | undefined
onBeforeRouteLeave((to, from) => {
  if (to.name !== 'records') return
  const target = document.activeElement?.closest('a')?.getAttribute('href') ?? undefined
  bookmark = { path: from.fullPath, top: window.scrollY, drill: drill.value, sample: selected, target }
})
onBeforeUnmount(() => controller?.abort())

async function load() {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  const filter = requested.value
  loading.value = true
  failure.value = ''
  try {
    const result = await getOverview(filter, signal)
    if (signal.aborted) return
    loaded.value = { report: result, filter }
    const previous = returning?.drill ?? drill.value
    if (previous) {
      resume.value = returning?.sample
      if (resume.value && previous.version !== result.version) resume.value = { ...resume.value, cursors: [null], top: 0 }
      drill.value = { ...previous, version: result.version }
    }
    if (returning) {
      const saved = returning
      returning = undefined
      await nextTick()
      requestAnimationFrame(() => {
        if (signal.aborted) return
        window.scrollTo(0, saved.top)
        if (!saved.drill && saved.target) {
          const link = Array.from(document.querySelectorAll<HTMLAnchorElement>('.statistics-page a')).find(a => a.getAttribute('href') === saved.target)
          link?.focus({ preventScroll: true })
        }
      })
    }
  } catch (error) {
    if (!signal.aborted) failure.value = error instanceof Error ? error.message : '读取个人战绩失败。'
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
watch(() => JSON.stringify(requested.value), () => { drill.value = null; void load() }, { immediate: true })
function inspect(metric: Metric, options: { date?: string; game?: string; market?: Market; global?: boolean } = {}) {
  if (!loaded.value) return
  const { filter, report } = loaded.value
  const { date, game, market, global } = options
  const range: StatFilter = date ? { from: date, to: date } : global ? { preset: 'all' } : filter
  const play = global ? undefined : market ?? filter.market
  selected = undefined
  resume.value = undefined
  drill.value = { ...range, version: report.version, metric, ...(play ? { market: play } : {}), ...(game ? { game } : {}) }
}
function setGrouping(games: boolean) {
  const top = window.scrollY
  void router.replace({ query: { ...route.query, group: games ? 'games' : 'markets' } }).then(() => {
    requestAnimationFrame(() => { if (route.name === 'statistics') window.scrollTo(0, top) })
  })
}
function reset() {
  void router.replace({ query: { ...route.query, preset: 'all', market: undefined, from: undefined, to: undefined } })
}
function returned(restored: boolean) {
  if (!restored || document.activeElement === document.body) heading.value?.focus({ preventScroll: true })
}
</script>

<template>
  <section class="personal" :aria-busy="loading">
    <header class="line">
      <h2 ref="heading" class="section-title" tabindex="-1">{{ personal ? '个人战绩' : '今日摘要' }}</h2>
      <button type="button" class="btn" :disabled="loading" @click="aiRefresh++; load()">刷新统计</button>
    </header>
    <p v-if="loading" role="status">正在读取个人战绩…</p>
    <div v-if="failure" class="alert alert--bad" role="alert">{{ failure }} <button class="btn" type="button" @click="load">重试读取统计</button></div>
    <p v-if="loaded && (loading || failure)" role="status">显示上次读取结果：{{ scopeText(loaded.report.scope) }} · {{ loaded.filter.market ? marketLabels[loaded.filter.market] : '全部玩法' }} · {{ cashTime(loaded.report.as_of) }}（北京）</p>
    <ScoreRefresh v-if="!personal" @refreshed="aiRefresh++; load()" />
    <nav v-if="todo" class="queue num" :class="{ clear: !todo.unchecked_count && !todo.count }" aria-label="全部未处理">
      <strong>{{ todo.unchecked_count || todo.count ? '全部未处理' : '暂无待办' }}</strong>
      <RouterLink to="/records?check=unchecked">待核对 {{ todo.unchecked_count }} 笔 ↗</RouterLink>
      <RouterLink to="/records?status=pending">待结算 {{ todo.count }} 笔 ↗</RouterLink>
      <button v-if="todo.count" type="button" aria-haspopup="dialog" @click="inspect('pending', { global: true })">已知风险额 {{ yuan(todo.risk, false) }} · 未知 {{ todo.unknown_count }} 笔</button>
    </nav>
    <div v-if="!personal" class="today panel">
      <section class="panel-pad">
        <h3 class="section-title">个人实战 · 北京结算日 <small>{{ report?.today_date }}</small></h3>
        <div v-if="report && !report.today.count" class="today-empty">
          <strong>今日暂无已核对的结算</strong>
          <p>核对实际净额与结算时间后，这里会显示盈亏、投入和命中率。</p>
          <RouterLink :to="todo?.unchecked_count ? '/records?check=unchecked' : '/records?create=1'">{{ todo?.unchecked_count ? '去核对注单' : '记一笔注单' }} ↗</RouterLink>
        </div>
        <PersonalMetrics v-else-if="report" compact :summary="report.today" @inspect="inspect($event, { date: report?.today_date, global: true })" />
        <p v-else-if="failure">今日摘要暂不可用。</p>
      </section>
      <EvaluationPanel class="panel-pad" mode="today" :refresh="aiRefresh" :review-enabled="reviewEnabled" />
    </div>
    <p v-if="todo && (todo.missing_date_count || todo.missing_currency_count || todo.missing_net_count)" class="alert alert--warn">全部记录中币种缺失或非人民币 {{ todo.missing_currency_count }} 笔；已核对记录中缺结算日期 {{ todo.missing_date_count }} 笔，缺实际净额 {{ todo.missing_net_count }} 笔。</p>
    <section class="panel panel-pad trend">
      <h3 class="section-title">{{ personal ? '个人实战 · 北京结算日' : '区间表现' }} <small v-if="report && personal">{{ scopeText(report.scope) }}</small></h3>
      <StatisticsFilters :filter="requested" :fallback="report?.scope" />
      <div v-if="!personal" class="overview-grid">
        <section>
          <h3 class="section-title">个人实战 <small v-if="report">{{ scopeText(report.scope) }} · 北京</small></h3>
          <PersonalMetrics v-if="report?.summary.count" compact :summary="report.summary" @inspect="inspect($event)" />
          <p v-else-if="report">当前范围暂无已核对的结算。已确认的人民币净额按实际结算日累计。</p>
          <RouterLink :to="{ query: { tab: 'personal', ...requested } }">查看个人战绩 ↗</RouterLink>
        </section>
        <EvaluationPanel mode="period" :refresh="aiRefresh" :review-enabled="reviewEnabled" />
      </div>
      <template v-if="personal && report">
        <PersonalMetrics v-if="report.summary.count" :summary="report.summary" @inspect="inspect($event)" />
        <p class="text-2 rule">仅计入已核对且有实际结算日期的人民币净额。ROI 使用风险额与净额均确认的赢、输、走盘；命中率不含走盘和作废。</p>
        <EmptyState v-if="report.personal_status === 'empty'" title="还没有注单"><template #actions><RouterLink class="btn" to="/records?create=1">记一笔</RouterLink></template></EmptyState>
        <EmptyState v-else-if="!report.summary.count" title="当前范围没有已核对样本">
          <template #actions><button type="button" class="btn" @click="reset">清除筛选</button><RouterLink class="btn" to="/records?check=unchecked">查看待核对</RouterLink></template>
        </EmptyState>
      </template>
    </section>
    <template v-if="report && report.summary.count">
      <PersonalBreakdown v-if="personal" :report="report" :games="route.query.group === 'games'" @inspect="inspect" @toggle="setGrouping" />
      <CashTrend :series="report.series" :scope="report.scope" :calendar="personal" @inspect="inspect('net', { date: $event })" />
    </template>
    <OverviewActivity v-if="!personal" :filter="requested" :refresh="aiRefresh" />
    <BankrollPanel v-if="personal && loaded" :filter="loaded.filter" :refresh="loaded.report.as_of" />
    <SampleDrawer :drill="drill" :resume="resume" :refreshing="loading" :refresh-error="failure" @close="drill = null" @refresh="load" @returned="returned" @remember="selected = $event" />
  </section>
</template>

<style scoped>
.personal { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; margin-bottom: 26px; overflow-wrap: anywhere; }
.line, .queue, .section-title, .alert { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; }
.line { justify-content: space-between; }
.queue { padding: 8px 16px; border-left: 2px solid var(--amber); background: var(--amber-soft); font-size: 14px; color: var(--amber); }
.queue.clear { color: var(--green); background: var(--green-soft); border-left-color: var(--green); }
.queue a, .queue button { padding: 6px 0; border: 0; background: none; color: var(--text-2); text-align: left; }
.queue a:hover, .queue button:hover { color: var(--cyan); }
.today-empty { margin-top: 14px; padding-top: 16px; display: grid; gap: 8px; border-top: 1px solid var(--line); }
.today-empty p, .overview-grid p { color: var(--text-2); font-size: 13px; margin-block: 4px; line-height: 1.7; }
.today-empty a, .overview-grid a { color: var(--cyan); font-size: 13px; padding-block: 8px; display: inline-block; }
.today-empty a:hover, .overview-grid a:hover { text-decoration: underline; }
.overview-grid { margin-top: 16px; padding-top: 20px; border-top: 1px solid var(--line); gap: 32px; }
.overview-grid section > h3 { margin-bottom: 12px; }
.overview-grid, .today { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.today section + section { border-left: 1px solid var(--line); }
.trend > h3 { margin-bottom: 16px; }
.rule, .today p { font-size: 13px; }
@media (max-width: 960px) {
  .overview-grid, .today { grid-template-columns: minmax(0, 1fr); }
  .today section + section { border: 0; border-top: 1px solid var(--line); }
}
@media (max-width: 700px) {
  .panel-pad { padding: 16px 12px; }
  .queue { gap: 0 12px; }
  .queue strong { font-size: 13px; }
  .queue a, .queue button, .btn { min-height: 44px; display: inline-flex; align-items: center; }
}
</style>
