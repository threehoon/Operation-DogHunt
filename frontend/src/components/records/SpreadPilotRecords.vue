<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'
import { traceOf } from '@/api/client'
import { getSpreadPilot, settleSpreadPilotGame } from '@/api/spreadPilot'
import EmptyState from '@/components/common/EmptyState.vue'
import TraceLink from '@/components/logs/TraceLink.vue'
import { dateTime, signed, team } from '@/components/odds/format'
import { percent, STATE_LABEL, STATE_TONE } from './labels'
import RecordDrawer from './RecordDrawer.vue'
import SpreadPilotCandidates from './SpreadPilotCandidates.vue'
import type { SpreadPilotLedger, SpreadPilotPlanGame, SpreadPilotPrediction, SpreadPilotRecord } from '@/types/spreadPilot'

const SAMPLE_LABEL = { official: '正式样本', unplanned: '清单外 · 诊断', time_conflict: '时间冲突 · 诊断' } as const
const SAMPLE_TONE = { official: 'tag--info', unplanned: 'tag--warn', time_conflict: 'tag--warn' } as const
const PLAN_LABEL = { awaiting_freeze: '等待锁定', missed_freeze: '错过锁定' } as const
const SCORE_LABEL = {
  before_tipoff: '还未开赛',
  no_recent_snapshot: '还没有赛后比分快照',
  awaiting_final: '快照里还没有终场比分',
  ready: '终场比分已就绪',
  needs_review: '赛果与锁定记录需要核对',
} as const

type UnfrozenGame = SpreadPilotPlanGame & { status: keyof typeof PLAN_LABEL }
type LedgerRow = { key: string; day: string; startsAt: string; home: string; away: string } & (
  { record: SpreadPilotRecord; game: null } | { record: null; game: UnfrozenGame }
)

const ledger = shallowRef<SpreadPilotLedger | null>(null)
const loading = ref(true)
const error = ref<{ message: string; trace: string | null } | null>(null)
const selected = shallowRef<SpreadPilotRecord | null>(null)
const drawerOpen = ref(false)
const settling = ref<string | null>(null)
const actionNote = ref<string | null>(null)
const summary = computed(() => ledger.value?.summary)
const coverage = computed(() => ledger.value?.freeze_coverage)
const scores = computed(() => ledger.value?.score_status ?? {})
const showScoreHelp = computed(() => Object.values(scores.value).some(status => status === 'no_recent_snapshot' || status === 'awaiting_final'))
const rows = computed(() => {
  if (!ledger.value) return []
  const entries: LedgerRow[] = ledger.value.records.map(record => {
    const { event_id, game_day, starts_at, home, away } = record.prediction
    return { key: `record-${event_id}`, day: game_day, startsAt: starts_at, home, away, record, game: null }
  })
  for (const { game_day, games } of ledger.value.days) {
    for (const game of games) {
      if (game.status !== 'awaiting_freeze' && game.status !== 'missed_freeze') continue
      entries.push({ key: `plan-${game_day}-${game.score_game_id}`, day: game_day, startsAt: game.starts_at,
        home: game.home, away: game.away, record: null, game: { ...game, status: game.status } })
    }
  }
  return entries.sort((a, b) => Date.parse(b.startsAt) - Date.parse(a.startsAt))
})

async function load() {
  loading.value = true
  error.value = null
  try {
    const data = await getSpreadPilot(true)
    ledger.value = data
    if (selected.value) {
      const eventId = selected.value.prediction.event_id
      const updated = data.records.find(row => row.prediction.event_id === eventId)
      if (updated) selected.value = updated
      else drawerOpen.value = false
    }
  } catch (cause) {
    drawerOpen.value = false
    ledger.value = null
    error.value = { message: cause instanceof Error ? cause.message : '无法读取试点台账。', trace: traceOf(cause) }
  } finally {
    loading.value = false
  }
}

async function settle(record: SpreadPilotRecord) {
  const eventId = record.prediction.event_id
  if (settling.value !== null || loading.value) return
  settling.value = eventId
  actionNote.value = null
  try {
    const status = await settleSpreadPilotGame(eventId)
    const { home, away } = record.prediction
    actionNote.value = {
      settled: `${team(away)[0]} vs ${team(home)[0]} 已按最终比分结算。`,
      already_settled: '这场之前已经结算过，结果没有改动。',
      pending: '本地快照里还没有终场比分。可到比赛页更新盘口，等后台比分快照保存后再刷新台账。',
    }[status]
    await load()
  } catch (cause) {
    actionNote.value = cause instanceof Error ? cause.message : '结算没有写成。'
  } finally {
    settling.value = null
  }
}

function inspect(record: SpreadPilotRecord) {
  selected.value = record
  drawerOpen.value = true
}

function decisionText({ decision, home, away, quote }: SpreadPilotPrediction) {
  if (decision.status === 'pass') return STATE_LABEL.pass
  if (decision.status === 'insufficient_data') return STATE_LABEL.insufficient
  if (!decision.side) return '有方向'
  const isHome = decision.side === 'home'
  const handicap = isHome ? quote?.home_handicap : quote?.away_handicap
  return `${team(isHome ? home : away)[0]}${handicap == null ? '' : ` ${signed(handicap)}`}`
}

onMounted(load)
</script>

<template>
  <section aria-labelledby="spread-pilot-title" :aria-busy="loading">
    <div class="pilot-head">
      <div>
        <h2 id="spread-pilot-title" class="section-title">NBA 全场让分试点</h2>
        <p v-if="ledger" class="pilot-caption">{{ ledger.book }} · {{ ledger.method_version }} · 本机台账</p>
      </div>
      <button type="button" class="btn btn--primary" :disabled="loading" @click="load">{{ loading ? '读取中…' : '刷新台账' }}</button>
    </div>

    <p v-if="actionNote" class="pilot-note" role="status">{{ actionNote }}</p>
    <SpreadPilotCandidates @changed="load" />

    <EmptyState v-if="error" title="试点台账读取失败" tone="warn">
      <p role="alert">{{ error.message }} <TraceLink v-if="error.trace" :id="error.trace" /></p>
      <template #actions><button type="button" class="btn" @click="load">重试</button></template>
    </EmptyState>
    <EmptyState v-else-if="!ledger && loading" title="正在读取试点台账"><p role="status">正在读取锁定记录和赛前清单。</p></EmptyState>
    <template v-else-if="ledger && summary && coverage">
      <div class="summary-grid">
        <article class="panel panel-pad">
          <span class="label">锁定覆盖率</span>
          <strong class="num-display">{{ percent(coverage.rate) }}</strong>
          <small>{{ coverage.frozen }} 场按时锁定 / {{ coverage.planned }} 场清单比赛</small>
        </article>
        <article class="panel panel-pad">
          <span class="label">方向覆盖率</span>
          <strong class="num-display">{{ percent(summary.direction.lean_coverage_of_locked) }}</strong>
          <small>{{ summary.counts.lean }} 场有方向 / {{ summary.counts.locked }} 场正式锁定</small>
        </article>
        <article class="panel panel-pad">
          <span class="label">方向胜率</span>
          <strong class="num-display">{{ percent(summary.direction.win_rate_excluding_pushes) }}</strong>
          <small>{{ summary.direction.wins }} 赢 / {{ summary.direction.losses }} 输 · {{ summary.direction.pushes }} 走盘不计</small>
        </article>
        <article class="panel panel-pad">
          <span class="label">模拟净盈亏</span>
          <strong class="num-display" :class="{ pos: (summary.simulation.net_units ?? 0) > 0, neg: (summary.simulation.net_units ?? 0) < 0 }">{{ summary.simulation.net_units == null ? '—' : signed(summary.simulation.net_units) }}</strong>
          <small>单位 · {{ summary.direction.settled_leans }} 场方向已结算</small>
        </article>
      </div>
      <p v-if="showScoreHelp" class="page-note">终场比分不会随「刷新台账」从外部取得。赛后在<RouterLink to="/matches">比赛页</RouterLink>更新盘口会在后台取比分；保存后回这里刷新台账。<template v-if="ledger.score_snapshot_at"> 最近本地比分快照：{{ dateTime(ledger.score_snapshot_at) }}（北京时间）。</template></p>
      <div v-if="rows.length" class="panel records-table">
        <div class="table-caption">
          <h2 class="section-title">试点记录 <small>{{ rows.length }} 场</small></h2>
          <span>比赛日按美东日期 · 开赛及锁定时间为北京时间</span>
        </div>
        <div class="table-wrap" tabindex="0" role="region" aria-label="试点记录表">
          <table class="table">
            <thead><tr><th scope="col">比赛 / 开赛时间</th><th scope="col">样本 / 锁定状态</th><th scope="col">判断</th><th scope="col">赛果（客 : 主）</th><th scope="col" class="right">模拟盈亏</th><th scope="col"><span class="sr-only">详情</span></th></tr></thead>
            <tbody>
              <tr v-for="row in rows" :key="row.key">
                <td><strong>{{ team(row.away)[0] }} vs {{ team(row.home)[0] }}</strong><small class="record-meta num">{{ row.day }} · {{ dateTime(row.startsAt) }}</small></td>
                <template v-if="row.record">
                  <td><span class="tag" :class="SAMPLE_TONE[row.record.sample_status]">{{ SAMPLE_LABEL[row.record.sample_status] }}</span><small class="record-meta num">锁定 {{ dateTime(row.record.prediction.frozen_at) }}</small></td>
                  <td>{{ decisionText(row.record.prediction) }}</td>
                  <td v-if="row.record.settlement">
                    <strong class="num">{{ row.record.settlement.away_score }} : {{ row.record.settlement.home_score }}</strong>
                    <small v-if="row.record.settlement.result === 'no_action'" class="record-meta">无模拟投入</small>
                    <span v-else class="tag pilot-result" :class="STATE_TONE[row.record.settlement.result]">{{ STATE_LABEL[row.record.settlement.result] }}</span>
                  </td>
                  <td v-else>
                    <span class="tag tag--info">待结算</span>
                    <small v-if="scores[row.record.prediction.event_id]" class="record-meta">{{ SCORE_LABEL[scores[row.record.prediction.event_id]] }}</small>
                    <button v-if="!scores[row.record.prediction.event_id] || scores[row.record.prediction.event_id] === 'ready'" type="button" class="btn btn--sm pilot-settle" :disabled="settling !== null || loading"
                      :aria-label="`结算 ${row.record.prediction.event_id}`"
                      @click="settle(row.record)">{{ settling === row.record.prediction.event_id ? '结算中…' : '结算' }}</button>
                  </td>
                  <td class="right num" :class="{ pos: (row.record.settlement?.simulated_units ?? 0) > 0, neg: (row.record.settlement?.simulated_units ?? 0) < 0 }">{{ row.record.settlement?.simulated_units == null ? '—' : signed(row.record.settlement.simulated_units) }}</td>
                  <td><button type="button" class="btn btn--sm" :aria-label="`查看记录 ${row.record.prediction.event_id}`" @click="inspect(row.record)">详情 ↗</button></td>
                </template>
                <template v-else>
                  <td><span class="tag" :class="row.game.status === 'missed_freeze' ? 'tag--warn' : 'tag--info'">{{ PLAN_LABEL[row.game.status] }}</span><small class="record-meta num">锁定窗口 {{ dateTime(row.game.cutoff_at) }} – {{ dateTime(row.game.lock_closes_at) }}</small></td>
                  <td>—</td><td>—</td><td class="right">—</td><td></td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <EmptyState v-else title="暂无试点记录"><p>目前没有锁定记录或待核对的清单比赛。</p></EmptyState>
      <p v-if="rows.length" class="page-note">
        正式样本 {{ summary.counts.settled }} 场已结算 · {{ summary.counts.pending }} 场待结算 · 观望 {{ summary.counts.pass }} 场 · 数据不足 {{ summary.counts.insufficient_data }} 场。诊断记录不计入正式指标。<br />
        同样本平均绝对误差（{{ summary.paired_mae.games }} 场，单位：分） · 试点 {{ summary.paired_mae.method ?? '—' }} · 基础方法 {{ summary.paired_mae.unadjusted ?? '—' }} · 盘口 {{ summary.paired_mae.market ?? '—' }}
      </p>
    </template>

    <RecordDrawer v-if="selected && ledger" v-model:open="drawerOpen" :pilot="{ record: selected, book: ledger.book, methodVersion: ledger.method_version, sampleLabel: SAMPLE_LABEL[selected.sample_status], sampleTone: SAMPLE_TONE[selected.sample_status] }" />
  </section>
</template>

<style scoped>
.records-table { overflow: hidden; }
.records-table .table-wrap { overflow-x: auto; }
.table-caption { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 8px; padding: 16px; }
.table-caption > span { font-size: 12px; color: var(--text-3); }
.pilot-head { display: flex; gap: 12px; align-items: center; justify-content: space-between; flex-wrap: wrap; margin-bottom: 16px; }
.pilot-caption { margin: 4px 0 0; font-size: 12px; color: var(--text-3); }
.pilot-result { margin-left: 8px; }
.pilot-settle { margin-left: 8px; }
.pilot-note { margin: 0 0 14px; font-size: 12px; line-height: 1.8; color: var(--text-3); }
</style>
