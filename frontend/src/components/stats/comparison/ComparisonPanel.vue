<script lang="ts">
// 只记来源位置。离开后重新读本机数据，不缓存注单或金额。
type Position = { cursors: string[]; version: string }
type Bookmark = Position & { path: string; top: number; target: string }
let bookmark: Bookmark | undefined
</script>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ComparisonError, getComparison, outcomes, relations, sources, type ComparisonFilter, type ComparisonPage, type ComparisonRow } from '@/api/comparison'
import { cashTime, fieldChoices, fieldDisplay } from '@/components/records/wagerDisplay'
import SideDrawer from '@/components/common/SideDrawer.vue'
import EmptyState from '@/components/common/EmptyState.vue'
import StatisticsFilters from '../StatisticsFilters.vue'
import { readFilter } from '../personal'
import ComparisonEvidence from './ComparisonEvidence.vue'

defineProps<{ reviewEnabled?: boolean }>()
const route = useRoute()
const router = useRouter()
const sourceLabels = { ...fieldChoices.decision_source, unmarked: '未标记' }
const filter = computed<ComparisonFilter>(() => {
  const result: ComparisonFilter = readFilter(route.query)
  const { relation, decision_source, outcome } = route.query
  if (typeof relation === 'string' && Object.hasOwn(relations, relation)) result.relation = relation as keyof typeof relations
  if (typeof decision_source === 'string' && Object.hasOwn(sourceLabels, decision_source)) result.decision_source = decision_source as keyof typeof sourceLabels
  if (typeof outcome === 'string' && Object.hasOwn(outcomes, outcome)) result.outcome = outcome as keyof typeof outcomes
  return result
})
const all = computed(() => 'preset' in filter.value && filter.value.preset === 'all' && Object.keys(filter.value).length === 1)
const report = shallowRef<ComparisonPage>()
const cursors = shallowRef<string[]>([])
const heading = ref<HTMLElement>()
const list = ref<HTMLElement>()
const loading = ref(false)
const failure = ref('')
const notice = ref('')
const retryPage = shallowRef<Position>()
const selected = shallowRef<ComparisonRow>()
const open = ref(false)
const saving = ref(false)
let controller: AbortController | undefined
onBeforeUnmount(() => controller?.abort())

function remember(row: ComparisonRow, event: MouseEvent) {
  if (!report.value || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  bookmark = { path: route.fullPath, top: window.scrollY, target: row.wager_id, cursors: cursors.value, version: report.value.version }
}
async function load(position?: Position, restore?: Bookmark) {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  const stack = position?.cursors ?? []
  const cursor = stack.at(-1)
  failure.value = ''
  retryPage.value = undefined
  loading.value = true
  if (!position) report.value = undefined
  try {
    const next = position && { version: position.version, ...(cursor ? { cursor } : {}) }
    const page = await getComparison(filter.value, signal, next)
    if (signal.aborted) return
    report.value = page
    cursors.value = stack
    await nextTick()
    if (signal.aborted) return
    if (restore) {
      requestAnimationFrame(() => {
        if (signal.aborted) return
        const link = document.getElementById(`compare-review-${restore.target}`)
        if (link) window.scrollTo(0, restore.top)
        ;(link ?? heading.value)?.focus({ preventScroll: !!link })
      })
    } else if (position) list.value?.focus()
  } catch (e) {
    if (signal.aborted) return
    const stale = e instanceof ComparisonError && e.stale
    if (stale) report.value = undefined
    else retryPage.value = position
    failure.value = e instanceof Error ? e.message : '读取人机对比失败。'
    await nextTick()
    if (!signal.aborted && position) heading.value?.focus()
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
watch(() => JSON.stringify(filter.value), () => {
  if (route.query.tab !== 'comparison') return
  const restore = bookmark?.path === route.fullPath ? bookmark : undefined
  bookmark = undefined
  open.value = false
  notice.value = ''
  void load(restore, restore)
}, { immediate: true })
function pageBy(direction: -1 | 1) {
  const page = report.value
  if (loading.value || !page) return
  const stack = [...cursors.value]
  if (direction === 1 && page.next_cursor) stack.push(page.next_cursor)
  else if (direction === -1 && stack.length) stack.pop()
  else return
  notice.value = ''
  void load({ version: page.version, cursors: stack })
}
function refresh(message = '') {
  open.value = false
  notice.value = message
  void load()
  if (message) void nextTick(() => heading.value?.focus())
}
function choose(key: 'outcome' | 'decision_source' | 'relation', value: string) {
  void router.replace({ query: { ...route.query, [key]: value || undefined } })
}
function reset() {
  void router.replace({ query: { tab: 'comparison', preset: 'all' } })
}
function inspect(row: ComparisonRow) {
  selected.value = row
  open.value = true
}
function returned(restored: boolean) {
  selected.value = undefined
  if (!restored || document.activeElement === document.body) heading.value?.focus()
}
</script>

<template>
  <section class="comparison num" :aria-busy="loading">
    <header class="line">
      <h2 ref="heading" class="section-title" tabindex="-1">人机对比 · 美东比赛日</h2>
      <button type="button" class="btn" :disabled="loading" @click="refresh()">刷新对比</button>
    </header>
    <StatisticsFilters :filter="filter" :fallback="report?.scope" />
    <div class="page-actions" role="group" aria-label="对比筛选">
      <label>方向关系 <select class="select" name="relation" :value="filter.relation ?? ''" @change="choose('relation', ($event.target as HTMLSelectElement).value)">
        <option value="">全部关系</option><option v-for="(label, key) in relations" :key="key" :value="key">{{ label }}</option>
      </select></label>
      <label>决策来源 <select class="select" name="decision_source" :value="filter.decision_source ?? ''" @change="choose('decision_source', ($event.target as HTMLSelectElement).value)">
        <option value="">全部来源</option><option v-for="key in sources" :key="key" :value="key">{{ sourceLabels[key] }}</option>
      </select></label>
      <label>对比结果 <select class="select" name="outcome" :value="filter.outcome ?? ''" @change="choose('outcome', ($event.target as HTMLSelectElement).value)">
        <option value="">全部结果</option><option v-for="(label, key) in outcomes" :key="key" :value="key">{{ label }}</option>
      </select></label>
      <button class="btn" type="button" @click="reset">清除筛选</button>
    </div>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="loading" role="status">正在读取人机对比…</p>
    <div v-if="failure" class="alert alert--bad" role="alert">{{ failure }}
      <button class="btn" type="button" @click="load(retryPage)">{{ retryPage ? '重试翻页' : '重新读取第一页' }}</button>
    </div>
    <template v-if="report">
      <p class="text-2">{{ loading || failure ? '上次读取 · ' : '' }}{{ report.scope.from }} 至 {{ report.scope.to }}（美东） · 读取于 {{ cashTime(report.as_of) }}（北京）</p>
      <EmptyState v-if="!report.total" :title="all ? '还没有注单' : '没有符合筛选条件的注单'">
        <template #actions>
          <RouterLink v-if="all" class="btn" to="/records?create=1">记一笔</RouterLink>
          <button v-else type="button" class="btn" @click="reset">查看全部注单</button>
        </template>
      </EmptyState>
      <template v-else>
        <section class="panel panel-pad matrix">
          <header class="line">
            <h3 class="section-title">严格对比 {{ report.summary.strict }} / {{ report.total }} 笔</h3>
            <span>涉及 {{ report.summary.ai_games }} 场比赛（同场去重）</span>
          </header>
          <div class="counts" role="group" aria-label="按对比结果筛选">
            <button v-for="(label, key) in outcomes" :key="key" type="button" :aria-pressed="filter.outcome === key" :disabled="loading" @click="choose('outcome', filter.outcome === key ? '' : key)">
              {{ label }}<strong class="num-display">{{ report.summary[key] }}</strong>
            </button>
          </div>
          <p class="text-2">按注单统计，走盘单列。仅比较注单明确关联、成交前已锁定的同场同玩法同盘口同规则判断。方向一致不代表采纳。</p>
        </section>
        <header class="line">
          <h3 ref="list" class="section-title" tabindex="-1">逐笔对比</h3>
          <span role="status">第 {{ cursors.length + 1 }} 页 · 本页 {{ report.items.length }} 笔 · 共 {{ report.total }} 笔</span>
        </header>
        <ul class="rows">
          <li v-for="row in report.items" :key="row.wager_id">
            <strong>{{ row.away_team }} vs {{ row.home_team }}<small>{{ row.game_date }} · {{ fieldDisplay('market_type', row.market) }}</small></strong>
            <span>参考 {{ fieldDisplay('side', row.ai_side) }} {{ row.ai_line ?? '—' }}<small>成交 {{ fieldDisplay('side', row.side) }} {{ row.line ?? '—' }}</small></span>
            <span>{{ relations[row.relation] }}<small>决策来源 · {{ sourceLabels[row.decision_source] }}</small></span>
            <span>{{ outcomes[row.outcome] }}<small>{{ row.rule_confirmed ? '规则已确认' : '规则未确认' }}</small></span>
            <div class="page-actions">
              <button type="button" class="btn" :disabled="loading" :aria-label="`查看对比 ${row.away_team} vs ${row.home_team} 注单 ${row.wager_id}`" @click="inspect(row)">查看对比</button>
              <RouterLink v-if="reviewEnabled && row.game_id && row.game_revision" :id="`compare-review-${row.wager_id}`" class="btn" :to="{ path: '/statistics', query: { tab: 'review', game_id: row.game_id, game_revision: row.game_revision, prediction_id: row.prediction_id ?? undefined } }" @click="remember(row, $event)">复盘</RouterLink>
            </div>
          </li>
        </ul>
        <nav class="page-actions" aria-label="人机对比分页" v-if="cursors.length || report.next_cursor">
          <button type="button" class="btn" :disabled="loading || !cursors.length" @click="pageBy(-1)">上一页</button>
          <button type="button" class="btn" :disabled="loading || !report.next_cursor" @click="pageBy(1)">下一页</button>
        </nav>
      </template>
    </template>
    <SideDrawer v-model:open="open" wide focus-close :dismiss-locked="saving" label="逐笔对比" @returned="returned">
      <template #title><h3 v-if="selected" class="section-title matchup">{{ selected.away_team }} vs {{ selected.home_team }} · {{ selected.game_date }}（美东）</h3></template>
      <ComparisonEvidence v-if="selected" :row="selected" v-model:busy="saving" @refresh="refresh" />
    </SideDrawer>
  </section>
</template>

<style scoped>
.comparison, .matrix { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; font-size: 13px; line-height: 1.65; }
.comparison, .matchup { overflow-wrap: anywhere; }
.line, label, .counts button { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
label, small, .line span { color: var(--text-2); }
.alert { flex-wrap: wrap; }
p, .rows { margin: 0; }
.counts { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); border-block: 1px solid var(--line); }
.counts button { padding: 12px 10px; background: transparent; color: var(--text-2); border: none; outline-offset: -3px; }
.counts button:hover, .counts button[aria-pressed='true'] { background: var(--cyan-soft); color: var(--cyan); }
.counts strong { color: var(--text); font-size: 20px; }
.rows { list-style: none; padding: 0; }
li { padding-block: 12px; display: grid; grid-template-columns: 1.4fr 1.2fr 1.15fr 1fr auto; gap: 10px; align-items: center; border-top: 1px solid var(--line); }
small { display: block; font-size: 12px; font-weight: 400; }
@media (max-width: 1100px) { .counts { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 900px) {
  li { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  li .page-actions { grid-column: 1 / -1; }
  .btn, .select { min-height: 44px; }
}
@media (max-width: 600px) {
  .counts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  label { width: 100%; }
  .select { flex: 1; }
  .counts button { padding: 10px 6px; gap: 4px; }
}
</style>
