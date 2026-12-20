<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { reconciliationLabel, wagerStatuses } from '@/types/wagers'
import ReconcileDrawer from '@/components/records/ReconcileDrawer.vue'
import { listWagers, readWager } from '@/api/wagers'
import DemoRibbon from '@/components/common/DemoRibbon.vue'
import EmptyState from '@/components/common/EmptyState.vue'
import { dateTime, price } from '@/components/odds/format'
import RecordDrawer from '@/components/records/RecordDrawer.vue'
import RecordFilters from '@/components/records/RecordFilters.vue'
import WagerDrawer from '@/components/records/WagerDrawer.vue'
import { downloadCsv, recordsToCsv, wagersCsv } from '@/components/records/csv'
import {
  canCompleteStatistics, checkFilters, confirmedNetTotals, detailLabel, exclusionSummary, fieldDisplay, filterLabel,
  matchupTime, signedMoney, statisticsTotals, statusLabel, statusTone, wagerAmount, wagerMatch,
} from '@/components/records/wagerDisplay'
import { MARKET_LABEL, STATE_LABEL, STATE_TONE, matchup, percent, pickText, stateOf, units } from '@/components/records/labels'
import type { RecordState } from '@/components/records/labels'
import { useRecordScope } from '@/composables/useRecordScope'
import { summarize } from '@/domain/metrics'
import { settle } from '@/domain/settlement'
import { demoEnabled } from '@/stores/demo'
import type { PredictionRecord } from '@/types/records'
import type { BetRecord, WagerFilter } from '@/types/wagers'

const { filters, records, strategies, query, reset } = useRecordScope()
const route = useRoute()
const router = useRouter()
const showingDemo = computed(() => demoEnabled.value && route.query.demo === '1')

/* —— 正式注单台账：读取、筛选与定位 —— */
const wagers = ref<BetRecord[]>([])
const total = ref(0)
const phase = ref<'loading' | 'ready' | 'error'>('loading')
const loadingMore = ref(false)
const stale = ref(false)
const shownScope = ref('')
const notice = ref('')
const noticeWarn = ref(false)
const filter = reactive<WagerFilter>({ game_date: '', status: '', check: '' })
const marked = ref<string[]>([])
const batch = ref<BetRecord[]>([])
const revoke = ref(false)
const checking = ref(false)
const createButton = ref<HTMLButtonElement>()
const messageBox = ref<HTMLElement>()
const reading = ref(false)
const returnPath = computed(() => {
  const previous = history.state?.back
  return typeof previous === 'string' && /^\/statistics(?:\?|$)/.test(previous) ? previous : '/statistics?tab=personal'
})
const drawerOpen = ref(false)
const drawerRow = ref<BetRecord | null>(null)
let listing: AbortController | null = null

const hasFilter = computed(() => Boolean(filter.game_date || filter.status || filter.check))
const selectable = computed(() => wagers.value.filter(row => !row.reconciliation))
const chosen = computed(() => selectable.value.filter(row => marked.value.includes(row.id)))
/* 盈亏按已确认净额分币种汇总；战绩与现金入账分别读取后端 statistics。 */
const confirmedTotals = computed(() => confirmedNetTotals(wagers.value))
const confirmedNetText = computed(() => confirmedTotals.value.length
  ? confirmedTotals.value.map(item => signedMoney(String(item.total), item.currency)).join(' · ') : '—')
const confirmedNetCount = computed(() => confirmedTotals.value.reduce((sum, item) => sum + item.count, 0))
const statsTotals = computed(() => statisticsTotals(wagers.value))
const statsNetText = computed(() => statsTotals.value.net === null ? '—' : signedMoney(String(statsTotals.value.net), 'CNY'))
const reviewedUncounted = computed(() => wagers.value.filter(row => row.reconciliation && !row.statistics.net_counted))
const pendingFix = computed(() => wagers.value.filter(canCompleteStatistics))
const exclusionText = computed(() => exclusionSummary(reviewedUncounted.value))
const groups = computed(() => {
  const grouped = new Map<string, BetRecord[]>()
  for (const row of wagers.value) {
    const day = row.game.game_date
    const rows = grouped.get(day)
    if (rows) rows.push(row)
    else grouped.set(day, [row])
  }
  return [...grouped].map(([day, rows]) => ({ day, rows }))
})

async function load(reset: boolean) {
  listing?.abort()
  const controller = new AbortController()
  listing = controller
  if (reset) {
    marked.value = []
    phase.value = 'loading'
  } else loadingMore.value = true
  try {
    const page = await listWagers({ ...filter }, reset ? 0 : wagers.value.length, controller.signal)
    if (controller.signal.aborted) return
    wagers.value = reset ? page.items : wagers.value.concat(page.items)
    total.value = page.total
    phase.value = 'ready'
    stale.value = false
    shownScope.value = filterLabel(filter)
  } catch {
    if (controller.signal.aborted) return
    if (wagers.value.length) {
      stale.value = true
      phase.value = 'ready'
    } else {
      phase.value = 'error'
    }
  } finally {
    if (!controller.signal.aborted) loadingMore.value = false
  }
}

function syncFilter() {
  return router.replace({ query: { ...route.query, game_date: filter.game_date || undefined, status: filter.status || undefined, check: filter.check || undefined } })
}

function applyFilter() {
  notice.value = ''
  if (filter.status === 'pending' && filter.check === 'unchecked') filter.status = ''
  void syncFilter()
  void load(true)
}

function clearFilters() {
  filter.game_date = ''
  filter.status = ''
  filter.check = ''
  applyFilter()
}

const predictionId = ref('')
function openCreate(id = '') {
  if (drawerOpen.value || checking.value) return
  predictionId.value = id
  drawerRow.value = null
  drawerOpen.value = true
}

const retryId = ref('')
async function inspect(id: string) {
  if (reading.value || showingDemo.value) return
  reading.value = true
  retryId.value = ''
  try {
    const current = await readWager(id)
    if (showingDemo.value || route.name !== 'records' || drawerOpen.value || checking.value) return
    drawerRow.value = current
    drawerOpen.value = true
  } catch (cause) {
    retryId.value = id
    noticeWarn.value = true
    notice.value = cause instanceof Error ? cause.message : '读取注单失败。'
    await nextTick()
    messageBox.value?.focus()
  } finally {
    reading.value = false
  }
}

async function beginCheck(rows: BetRecord[], cancel = false) {
  if (!rows.length || rows.length > 100 || showingDemo.value) return
  batch.value = rows
  revoke.value = cancel
  drawerOpen.value = false
  await nextTick()
  checking.value = true
}
function returnFocus(restored: boolean) {
  if (!restored) createButton.value?.focus()
}
async function checked(message: string) {
  noticeWarn.value = false
  notice.value = message
  await load(true)
  await nextTick()
  messageBox.value?.focus()
}

/** 保存后把键盘焦点放到该笔的「详情」；跨比赛日或未加载的历史页则按比赛日重读。 */
async function focusRow(id: string) {
  await nextTick()
  const row = document.getElementById(`wager-row-${id}`)
  const button = row?.querySelector<HTMLElement>('[data-wager-detail]')
  if (!button) return false
  button.scrollIntoView({ block: 'nearest' })
  button.focus()
  return true
}

async function onSaved(row: BetRecord, message: string) {
  const notes: string[] = []
  if (filter.game_date && filter.game_date !== row.game.game_date) {
    filter.game_date = row.game.game_date
    notes.push('已调整筛选以显示此注单')
  }
  if (filter.status && filter.status !== row.status) {
    filter.status = ''
    notes.push('已恢复全部状态')
  }
  if (filter.check && ((filter.check === 'confirmed') !== Boolean(row.reconciliation)
      || (filter.check === 'unchecked' && row.status === 'pending'))) {
    filter.check = ''
    notes.push('已恢复全部核对状态')
  }
  notice.value = message
  noticeWarn.value = false
  retryId.value = ''
  if (notes.length) await syncFilter()
  await load(true)
  if (await focusRow(row.id)) {
    if (notes.length) notice.value = `${[message, ...notes].join('。')}。`
    return
  }
  if (!filter.game_date) {
    filter.game_date = row.game.game_date
    notes.push(`已切到该笔比赛日 ${row.game.game_date}（美东）`)
    await syncFilter()
    await load(true)
    if (await focusRow(row.id)) {
      notice.value = `${[message, ...notes].join('。')}。`
      return
    }
  }
  noticeWarn.value = true
  notice.value = `${message}。未能在当前列表中定位这笔注单，可刷新后再看。`
}

/* —— 演示台账：保留原有筛选、统计与导出 —— */
const search = ref('')
const result = ref<'all' | RecordState>('all')
const selected = ref<PredictionRecord | null>(null)
const open = ref(false)
const rows = computed(() => records.value.map(record => ({ record, settlement: settle(record), state: stateOf(record, settle(record)) }))
  .filter(row => (result.value === 'all' || row.state === result.value)
    && `${row.record.id} ${matchup(row.record)} ${row.record.homeTeam} ${row.record.awayTeam}`.toLowerCase().includes(search.value.trim().toLowerCase())))
const summary = computed(() => summarize(rows.value.map(row => row.record)))
function resetAll() { reset(); search.value = ''; result.value = 'all' }
function inspectDemo(record: PredictionRecord) { selected.value = record; open.value = true }
function exportRows() { downloadCsv('DogHunt-演示预测记录.csv', recordsToCsv(rows.value.map(row => row.record), demoEnabled.value)) }

watch(showingDemo, (demo) => {
  open.value = false
  selected.value = null
  drawerOpen.value = false
  drawerRow.value = null
  checking.value = false
  if (demo) listing?.abort()
})

function enterLedger() {
  if (showingDemo.value || route.name !== 'records') return
  const { game_date, status, create, demo, check, id } = route.query
  filter.game_date = typeof game_date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(game_date) ? game_date : ''
  filter.status = wagerStatuses.find(value => value === status) ?? ''
  filter.check = check === 'unchecked' || check === 'confirmed' || check === 'unconfirmed' ? check : ''
  void load(true)
  if (!demo && (create === '1' || typeof id === 'string')) {
    const prediction = route.query.prediction_id
    void router.replace({ query: { ...route.query, create: undefined, id: undefined, prediction_id: undefined } })
    createButton.value?.focus()
    if (create === '1') openCreate(typeof prediction === 'string' ? prediction : '')
    else if (typeof id === 'string' && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(id)) void inspect(id)
  }
}
watch(showingDemo, enterLedger)
onMounted(enterLedger)
onBeforeUnmount(() => listing?.abort())
</script>

<template>
  <section class="page records-page">
    <header class="page-head">
      <div>
        <p class="overline"><b>03</b>二号工位</p>
        <h1 class="page-title">{{ showingDemo ? '预测记录（演示）' : '注单记录' }}</h1>
        <p class="page-sub">
          {{ showingDemo ? '与效果统计共用同一套演示记录，只用于查看界面。' : '记录已经下注的比赛与当时的成交信息，赛后逐笔核对结算。' }}
        </p>
      </div>
      <div v-if="demoEnabled" class="page-actions">
        <template v-if="showingDemo">
          <RouterLink class="btn" :to="{ query: { ...route.query, demo: undefined } }">返回注单记录</RouterLink>
          <RouterLink class="btn" :to="{ path: '/statistics', query: { ...query, demo: '1' } }">查看演示统计 ↗</RouterLink>
          <button class="btn btn--primary" :disabled="!rows.length" @click="exportRows">导出筛选结果 CSV</button>
        </template>
        <template v-else>
          <RouterLink class="btn" :to="{ query: { ...route.query, demo: '1' } }">查看演示数据</RouterLink>
          <RouterLink class="btn" to="/records/spread-pilot">全场让分试点 ↗</RouterLink>
          <button ref="createButton" class="btn btn--primary" @click="openCreate()">记一笔</button>
        </template>
      </div>
      <div v-else-if="!showingDemo" class="page-actions">
        <RouterLink class="btn" to="/records/spread-pilot">全场让分试点 ↗</RouterLink>
        <button ref="createButton" class="btn btn--primary" @click="openCreate()">记一笔</button>
      </div>
    </header>

    <template v-if="showingDemo">
      <DemoRibbon reason="与效果统计页面共用同一套演示记录。" />
      <RecordFilters v-model="filters" :strategies="strategies" @reset="resetAll" />
      <div class="record-search panel panel-pad"><label class="search"><span class="label">搜索记录</span><input v-model="search" class="input" type="search" aria-label="搜索球队或记录编号" placeholder="球队 / 记录编号" /></label><label><span class="label">结算结果</span><select v-model="result" class="select" aria-label="结算结果"><option value="all">全部结果</option><option v-for="(label, key) in STATE_LABEL" :key="key" :value="key">{{ label }}</option></select></label><span class="text-3">时间均为北京时间 · 导出与当前列表一致</span></div>
      <div class="summary-grid">
        <article class="panel panel-pad"><span class="label">当前记录</span><strong class="num-display" data-metric="analyzed">{{ summary.analyzed }}</strong><small>给出方向 {{ summary.picks }} · 观望 {{ summary.passes }}</small></article>
        <article class="panel panel-pad"><span class="label">待结算</span><strong class="num-display">{{ summary.pending }}</strong><small>等待最终比分</small></article>
        <article class="panel panel-pad"><span class="label">命中率</span><strong class="num-display">{{ percent(summary.hitRate) }}</strong><small>{{ summary.wins }} 赢 / {{ summary.losses }} 输 · 不含走盘</small></article>
        <article class="panel panel-pad"><span class="label">模拟净盈亏</span><strong class="num-display" :class="{ pos: summary.net > 0, neg: summary.net < 0 }" data-metric="net">{{ units(summary.net) }}</strong><small>单位 · 每个有效选择固定投入 1 单位</small></article>
      </div>
      <div v-if="rows.length" class="panel records-table">
        <div class="table-caption"><h2 class="section-title">判断日志 <small>{{ rows.length }} 条演示记录</small></h2><span>按开赛时间从新到旧</span></div>
        <div class="table-wrap"><table class="table"><thead><tr><th>比赛 / 开赛时间</th><th>玩法与判断</th><th>赔率</th><th>策略</th><th>结果</th><th class="right">模拟盈亏</th><th><span class="sr-only">详情</span></th></tr></thead><tbody>
          <tr v-for="row in rows" :key="row.record.id"><td><strong>{{ matchup(row.record) }}</strong><small class="record-meta num">{{ dateTime(row.record.commenceTime) }} · {{ row.record.id }}</small></td><td><span class="tag">{{ MARKET_LABEL[row.record.market] }}</span><span class="pick">{{ pickText(row.record) }}</span></td><td class="num">{{ price(row.record.price) }}</td><td class="mono">{{ row.record.strategy }}</td><td><span class="tag" :class="STATE_TONE[row.state]">{{ STATE_LABEL[row.state] }}</span></td><td class="right num" :class="{ pos: (row.settlement?.pnl ?? 0) > 0, neg: (row.settlement?.pnl ?? 0) < 0 }">{{ row.settlement?.pnl == null ? '—' : units(row.settlement.pnl) }}</td><td><button class="btn btn--sm" :aria-label="`查看记录 ${row.record.id}`" @click="inspectDemo(row.record)">详情 ↗</button></td></tr>
        </tbody></table></div>
      </div>
      <EmptyState v-else title="没有符合筛选条件的记录"><p>试试其他时间、记录来源或球队。历史模拟主要分布在更早的日期。</p><template #actions><button class="btn" @click="resetAll">重置筛选</button></template></EmptyState>
      <p class="page-note">演示记录仅供查看与导出，不写入正式存储；正式注单在「返回注单记录」里查看。</p>
    </template>

    <template v-else>
      <p v-if="notice" ref="messageBox" tabindex="-1" class="alert receipt" :class="noticeWarn ? 'alert--warn' : 'alert--ok'" role="status">{{ notice }}
        <button v-if="retryId" class="btn btn--sm" :disabled="reading" @click="inspect(retryId)">重试读取详情</button>
        <RouterLink v-else class="link" :to="returnPath">查看效果统计</RouterLink>
      </p>
      <p v-if="reading" role="status">正在读取注单详情…</p>
      <div v-if="stale" class="alert alert--warn wager-stale" role="alert">
        <span>显示上次读取的注单（{{ shownScope }}）。重试可获取最新记录。</span>
        <button type="button" class="btn btn--sm" @click="load(true)">重试</button>
      </div>
      <div class="wager-filters">
        <label class="filter"><span class="label">比赛日（美东）</span><input v-model="filter.game_date" class="input num" type="date" @change="applyFilter" /></label>
        <label class="filter"><span class="label">结算状态</span><select v-model="filter.status" class="select" @change="applyFilter"><option value="">全部状态</option><option value="pending">待结算</option><option value="win">赢</option><option value="loss">输</option><option value="push">走盘</option><option value="void">作废</option></select></label>
        <label class="filter"><span class="label">核对状态</span><select v-model="filter.check" class="select" @change="applyFilter"><option v-for="(label, key) in checkFilters" :key="key" :value="key">{{ label }}</option></select></label>
        <button type="button" class="btn" :disabled="!hasFilter" @click="clearFilters">清除筛选</button>
        <button v-if="phase === 'ready' && wagers.length" type="button" class="btn"
          :disabled="stale || loadingMore || wagers.length !== total" @click="downloadCsv('DogHunt-真实注单.csv', wagersCsv(wagers))">
          {{ wagers.length === total ? '导出注单 CSV' : '加载全部后可导出' }}
        </button>
        <button v-if="selectable.length && !stale && phase === 'ready'" class="btn btn--primary" :disabled="!chosen.length || reading" @click="beginCheck(chosen)">批量核对（{{ chosen.length }}）</button>
        <RouterLink class="link" :to="returnPath">效果统计</RouterLink>
        <span v-if="phase === 'ready'" class="text-3 filter-note">共 {{ total }} 笔 · 时间均为北京时间</span>
      </div>

      <div v-if="phase === 'loading'" class="panel panel-pad wager-loading" aria-busy="true">
        <p class="text-2" role="status">正在读取注单…</p>
      </div>
      <EmptyState v-else-if="phase === 'error'" tone="warn" title="注单读取失败">
        <p>本机注单服务或数据库暂不可用，筛选条件仍然保留。</p>
        <template #actions><button type="button" class="btn" @click="load(true)">重试</button></template>
      </EmptyState>
      <EmptyState v-else-if="!wagers.length" :title="hasFilter ? '没有符合筛选条件的注单' : '还没有注单'">
        <p v-if="hasFilter">换一个比赛日或结算状态，或者清除筛选。</p>
        <p v-else>把已经下注的比赛记在这里：选中比赛就能保存，成交信息和金额可以之后再补。</p>
        <template #actions>
          <button v-if="hasFilter" type="button" class="btn" @click="clearFilters">清除筛选</button>
          <button v-else type="button" class="btn btn--primary" @click="openCreate()">记一笔</button>
        </template>
      </EmptyState>
      <div v-else class="wager-list">
        <section class="panel wager-summary" aria-label="当前显示注单的战绩、盈亏与现金入账">
          <div class="summary-item">
            <span class="label">已核对净额</span>
            <strong class="num">{{ confirmedNetText }}</strong>
            <small>{{ confirmedNetCount }} 笔已填实际净额 · 按当前显示 {{ wagers.length }} 笔</small>
          </div>
          <div class="summary-item">
            <span class="label">已计入个人战绩</span>
            <strong class="num">{{ statsTotals.counted }} 笔</strong>
            <small>现金入账 {{ statsTotals.netCount }} 笔 · 入账净额 {{ statsNetText }}</small>
          </div>
          <div v-if="reviewedUncounted.length" class="summary-item summary-item--warn">
            <span class="label">已核对但现金未入账</span>
            <strong class="num">{{ reviewedUncounted.length }} 笔</strong>
            <small>{{ exclusionText }}</small>
            <button v-if="pendingFix.length" type="button" class="btn btn--primary btn--sm" :disabled="stale" @click="beginCheck(pendingFix)">补齐结算信息（{{ pendingFix.length }}）</button>
            <small v-if="pendingFix.length" class="text-3">只补当前显示的 {{ pendingFix.length }} 笔</small>
          </div>
        </section>
        <div class="wager-head" aria-hidden="true"><span>比赛 / 开赛时间</span><span>玩法 / 下注内容</span><span class="right">盘口 / 成交赔率</span><span class="right">金额 / 币种</span><span>结算状态</span><span class="right">盈亏 / 统计</span><span>核对状态</span><span class="right">操作</span></div>
        <section v-for="group in groups" :key="group.day" class="panel wager-group" :aria-labelledby="`wager-day-${group.day}`">
          <h2 :id="`wager-day-${group.day}`" class="section-title wager-day">{{ group.day }}（美东）<small>{{ group.rows.length }} 笔</small></h2>
          <ul class="wager-rows">
            <li v-for="row in group.rows" :key="row.id" :id="`wager-row-${row.id}`" class="wager-row">
              <div class="cell match"><strong>{{ wagerMatch(row.game) }}</strong><small class="num">{{ matchupTime(row.game) }}</small></div>
              <div class="cell trade"><span class="cell-label">玩法 / 下注内容</span><span v-if="row.market || row.market_type" class="tag">{{ row.market || fieldDisplay('market_type', row.market_type) }}</span><span class="pick">{{ row.selection ?? '—' }}</span></div>
              <div class="cell numbers"><span class="cell-label">盘口 / 成交赔率</span><b class="num">{{ row.line ?? '—' }}</b><span class="num text-2">{{ row.odds ?? '—' }}</span></div>
              <div class="cell numbers"><span class="cell-label">金额 / 币种</span><b class="num">{{ wagerAmount(row) }}</b></div>
              <div class="cell status"><span class="cell-label">结算状态</span><span class="tag" :class="statusTone[row.status]">{{ statusLabel[row.status] }}</span><small v-if="row.statistics.counted">已计战绩</small></div>
              <div class="cell stats">
                <span class="cell-label">盈亏 / 统计</span>
                <template v-if="row.reconciliation">
                  <b v-if="row.reconciliation.actual_net !== null" class="num" :class="{ pos: Number(row.reconciliation.actual_net) > 0, neg: Number(row.reconciliation.actual_net) < 0 }">{{ signedMoney(row.reconciliation.actual_net, row.reconciliation.currency) }}</b>
                  <span v-else class="text-2">未填净额</span>
                  <small v-if="row.statistics.net_counted" class="stats-ok">现金已入账</small>
                  <template v-else>
                    <small class="stats-warn">现金未入账 · {{ row.statistics.reasons.join('、') }}</small>
                    <button v-if="canCompleteStatistics(row)" type="button" class="btn btn--sm stats-fix" :disabled="stale" :aria-label="`补齐 ${wagerMatch(row.game)} 的结算信息`" @click="beginCheck([row])">补齐</button>
                  </template>
                </template>
                <template v-else>
                  <span class="text-2">—</span>
                  <small v-if="row.statistics.counted">现金待核对</small>
                </template>
              </div>
              <div class="cell check">
                <span class="cell-label">核对状态</span>
                <label v-if="!row.reconciliation" class="choose">
                  <input v-model="marked" type="checkbox" :value="row.id" :disabled="stale || (marked.length >= 100 && !marked.includes(row.id))" :aria-label="`选择核对 ${wagerMatch(row.game)} ${row.id}`" />
                  {{ reconciliationLabel[row.reconciliation_state] }}
                </label>
                <span v-else class="tag" :class="row.reconciliation_state === 'discrepancy' ? 'tag--warn' : 'tag--ok'">{{ reconciliationLabel[row.reconciliation_state] }}</span>
              </div>
              <div class="cell act"><button type="button" class="btn btn--sm" data-wager-detail :aria-label="detailLabel(row)" :aria-disabled="reading" @click="inspect(row.id)">详情</button></div>
            </li>
          </ul>
        </section>
      </div>
      <div v-if="phase === 'ready' && !stale && wagers.length < total" class="wager-more">
        <button type="button" class="btn" :disabled="loadingMore" @click="load(false)">{{ loadingMore ? '加载中…' : `加载更多（还有 ${total - wagers.length} 笔）` }}</button>
      </div>
      <p class="page-note">标记结算后，结果自动计入个人战绩。在详情中核对实际净额后可查看盈亏；人民币净额还需填写实际结算时间才会计入现金统计。</p>
    </template>

    <RecordDrawer v-if="showingDemo && selected" v-model:open="open" :record="selected" demo />
    <WagerDrawer v-if="!showingDemo" v-model:open="drawerOpen" :row="drawerRow" :prediction-id="drawerRow ? undefined : predictionId" @saved="onSaved" @reconcile="(row, cancel) => beginCheck([row], cancel)" @returned="returnFocus" />
    <ReconcileDrawer v-if="!showingDemo" v-model:open="checking" :rows="batch" :revoke="revoke" @saved="checked" @returned="returnFocus" />
  </section>
</template>

<style scoped>
/* 演示分支：搜索与结算筛选和上面的范围筛选一样平铺。 */
.record-search.panel { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 16px; margin-bottom: 22px; padding: 0; border: 0; border-radius: 0; background: none; box-shadow: none; }
.record-search label { display: grid; gap: 7px; }
.search { flex: 1; min-width: 180px; max-width: 420px; }
.record-search > span { margin-left: auto; padding-bottom: 7px; font-size: 12px; }

/* 正式注单：筛选平铺，列表用对齐的网格行，不用斑马纹。 */
.wager-filters { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 16px; margin-bottom: 18px; }
.filter { display: grid; gap: 7px; }
.filter-note { margin-left: auto; padding-bottom: 7px; font-size: 12px; }
.wager-stale { justify-content: space-between; align-items: center; margin-bottom: 12px; }
.wager-loading p { margin: 0; }
.wager-list { container-type: inline-size; display: grid; gap: 16px; }
.wager-summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px 24px; padding: 16px 22px; align-items: start; }
.summary-item { display: grid; gap: 4px; justify-items: start; min-width: 0; }
.summary-item strong { font-size: 20px; font-weight: 650; overflow-wrap: anywhere; }
.summary-item small { font-size: 11px; line-height: 1.5; color: var(--text-3); }
.summary-item--warn { padding-left: 14px; border-left: 2px solid var(--amber); }
.cell.stats { display: grid; gap: 4px; justify-items: end; text-align: right; overflow-wrap: anywhere; }
.cell.stats b { font-weight: 650; }
.cell.stats .stats-fix { justify-self: end; margin-top: 2px; min-height: 30px; padding: 0 10px; }
.wager-head, .wager-row { display: grid; grid-template-columns: minmax(130px, 1.1fr) minmax(146px, 1.3fr) minmax(82px, .65fr) minmax(82px, .65fr) 56px minmax(132px, 1.05fr) 78px 48px; gap: 14px; align-items: center; }
.wager-head { padding: 0 22px 10px; font-size: 12px; letter-spacing: .06em; color: var(--text-3); }
.wager-head .right { text-align: right; }
.wager-group { overflow: hidden; }
.wager-day { padding: 14px 22px; border-bottom: 1px solid var(--line); background: rgba(160, 190, 202, .03); }
.wager-rows { margin: 0; padding: 0; list-style: none; }
.wager-row { padding: 14px 22px; border-bottom: 1px solid var(--line); }
.wager-rows .wager-row:last-child { border-bottom: 0; }
.wager-row:hover { background: rgba(160, 190, 202, .035); }
.wager-row .cell { min-width: 0; }
.wager-row strong { display: block; font-weight: 600; }
.wager-row small { display: block; margin-top: 4px; font-size: 11px; color: var(--text-3); }
.cell-label { display: none; }
.cell.trade .tag { max-width: 100%; height: auto; min-height: 21px; white-space: normal; overflow-wrap: anywhere; }
.pick { display: block; margin-top: 6px; overflow-wrap: anywhere; }
.cell.numbers { display: grid; gap: 4px; justify-items: end; text-align: right; overflow-wrap: anywhere; }
.cell.act { justify-self: end; }
/* 平时只是一行字，指到这一行才描出边框，免得右侧竖着一列盒子。 */
.wager-row .btn { border-color: transparent; color: var(--text-3); }
.wager-row:hover .btn, .wager-row .btn:focus-visible { border-color: var(--line-2); color: var(--text); }
.wager-more { display: flex; justify-content: center; margin-top: 16px; }
.page-note { margin: 18px 0 0; font-size: 12px; line-height: 1.8; color: var(--text-3); }

.receipt { margin-bottom: 14px; flex-wrap: wrap; overflow-wrap: anywhere; }
.choose { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; cursor: pointer; min-height: 36px; color: var(--amber); }
.choose input { accent-color: var(--cyan); margin: 0; width: 16px; height: 16px; }
@container (width < 900px) {
  .wager-head { display: none; }
  .wager-row { grid-template-columns: repeat(2, minmax(0, 1fr)); row-gap: 12px; align-items: start; padding: 14px 14px 16px; }
  .cell.match, .cell.trade { grid-column: 1 / -1; }
  .cell-label { display: block; margin-bottom: 5px; font-size: 11px; letter-spacing: .08em; color: var(--text-3); }
  .cell.numbers { justify-items: start; text-align: left; }
  .cell.stats { justify-items: start; text-align: left; }
  .cell.stats .stats-fix { justify-self: start; }
  .cell.act { align-self: end; }
  .wager-day { padding: 14px; }
  .wager-summary { padding: 14px; }
}
@media (max-width: 700px) {
  .page-actions { width: 100%; }
  .page-actions > * { flex: 1; }
  .filter { flex: 1 1 160px; }
  .record-search > span { width: 100%; margin-left: 0; padding-bottom: 0; }
  .search { max-width: none; }
}
</style>

<style>
.records-page {
.summary-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); margin-bottom: 22px; border: 1px solid var(--line); border-radius: var(--radius-lg); background: linear-gradient(180deg, rgba(17, 25, 32, .86), rgba(11, 16, 21, .86)); box-shadow: inset 0 1px 0 rgba(200, 232, 238, .045); }
.summary-grid article.panel { min-width: 0; padding: 18px 22px 16px; border: 0; border-left: 1px solid var(--line); border-radius: 0; background: none; box-shadow: none; }
.summary-grid article.panel:first-child { border-left: 0; }
.summary-grid strong { display: block; margin: 10px 0 8px; font-size: clamp(26px, 2.6vw, 34px); line-height: 1; }
.summary-grid small { font-size: 12px; color: var(--text-3); }

.records-table { overflow: hidden; }
.table-caption { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 16px 22px; border-bottom: 1px solid var(--line); }
.table-caption > span { font-size: 12px; color: var(--text-3); }
.table { min-width: 820px; }
.table th:first-child, .table td:first-child { padding-left: 22px; }
.table th:last-child, .table td:last-child { padding-right: 22px; }
.table td { padding-block: 14px; }
.table tbody tr { transition: background .14s; }
.table tbody tr:hover { background: rgba(160, 190, 202, .04); }
.table td > strong { font-weight: 600; }
.table td .btn { border-color: transparent; color: var(--text-3); }
.table tbody tr:hover td .btn, .table td .btn:focus-visible { border-color: var(--line-2); color: var(--text); }
.record-meta { display: block; margin-top: 4px; font-size: 11px; color: var(--text-3); }
.pick { display: block; margin-top: 6px; }
.page-note { margin: 18px 0 0; font-size: 12px; line-height: 1.8; color: var(--text-3); }

@media (max-width: 1000px) {
  .summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .summary-grid article.panel:nth-child(odd) { border-left: 0; }
  .summary-grid article.panel:nth-child(n + 3) { border-top: 1px solid var(--line); }
}
@media (max-width: 700px) {
  .summary-grid article.panel { padding: 14px 14px 12px; }
  .summary-grid strong { font-size: 26px; }
  .table th:first-child, .table td:first-child { padding-left: 14px; }
}
}
</style>
