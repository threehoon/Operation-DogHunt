<script setup lang="ts">
// 首屏展示比赛估分，盘口取舍可随分析展开。
import { computed } from 'vue'
import AnalystDisclosure from '@/components/stats/analyst/AnalystDisclosure.vue'
import type { AnalysisCard, AnalysisLean, ChatOutlook, MarketOutlook } from '@/types/api'
import { dateTime, signed, team } from '@/components/odds/format'
import { finalDecisions } from './decisions'
import TeamComparison from './TeamComparison.vue'
import ScoreEvidence from './ScoreEvidence.vue'

const props = defineProps<{ cards: AnalysisCard[]; outlook?: ChatOutlook; streaming?: boolean; compact?: boolean; content: string; requestId?: string | null }>()

const tone = { 高: 'lean-conf--high', 中: 'lean-conf--mid', 低: 'lean-conf--low' } as const
const markets = { spread: '让分', total: '大小分' } as const
const decisions = computed(() => props.streaming ? [] : finalDecisions(props.content))

function short(name: string): string {
  return team(name)[0]
}

function spreadSide(lean: AnalysisLean): string {
  return lean.point === null ? short(lean.side) : `${short(lean.side)} ${signed(lean.point)}`
}

function totalSide(lean: AnalysisLean): string {
  const word = lean.side === 'Over' ? '大分' : '小分'
  return lean.point === null ? word : `${word} ${lean.point}`
}

/** expected 是主队净胜分范围，换成“谁赢几分”的说法。 */
function margin(card: AnalysisCard, [low, high]: [number, number]): string {
  if (low >= 0) return `${short(card.home)}赢 ${low}–${high} 分`
  if (high <= 0) return `${short(card.away)}赢 ${-high}–${-low} 分`
  return `${short(card.away)}赢 ${-low} 到${short(card.home)}赢 ${high} 分`
}

interface MarketView {
  market: 'spread' | 'total'
  label: string
  decision?: { pick: string; reason?: string }
  projection?: MarketOutlook
  projectionEstimate: string
  estimate: string
  recent: string
  line: string
}

function decisionFor(card: AnalysisCard, market: 'spread' | 'total', projection?: MarketOutlook) {
  if (props.streaming || (props.cards.length !== 1 && !outlookFor(card))) return
  const decision = decisions.value.find(item => item.market === market)
  if (!decision) return
  if (projection && projection.comparison !== 'current') {
    return { pick: '', reason: noPickReason(projection) }
  }
  if (!decision.side) return { pick: '', reason: decision.reason ?? (projection ? noPickReason(projection) : '本场未达到出手条件') }
  if (projection) {
    const pick = direction(card, projection)
    return pick ? { pick } : { pick: '', reason: noPickReason(projection) }
  }
  return { pick: decision.side }
}

function noPickReason(row: MarketOutlook) {
  if (row.comparison === 'unpriced') return '缺少可核实的报价'
  const gap = lineDistance(row)
  if (gap === null || gap === 0) return '估分刚好压线'
  const { season_mae, recent_mae } = row.support ?? {}
  if (season_mae != null && recent_mae != null && gap < Math.min(season_mae, recent_mae)) {
    return `估分与盘口仅差 ${displayGap(gap)} 分，小于历史平均误差`
  }
  if (row.comparison === 'saved_only') return '当前缺少可核实的报价'
  return row.confidence_reason || '本场未达到出手条件'
}

function marginPoint(card: AnalysisCard, value: number): string {
  return value === 0 ? '两队分差接近 0 分' : `${short(value > 0 ? card.home : card.away)}赢 ${Math.abs(value)} 分`
}

function direction(card: AnalysisCard, row: MarketOutlook): string {
  if (!row.side || row.line === null) return ''
  if (row.side === 'home' || row.side === 'away') return short(card[row.side]) + ' ' + signed(row.line)
  return (row.side === 'over' ? '大分 ' : '小分 ') + row.line
}

function lineDistance(row: MarketOutlook) {
  if (row.line === null) return null
  const threshold = row.side === 'home' ? -row.line : row.line
  return Math.abs(row.estimate - threshold)
}

function displayGap(gap: number) {
  const rounded = Number(gap.toFixed(2))
  return gap > 0 && rounded === 0 ? '<0.01' : String(rounded)
}

function outlookFor(card: AnalysisCard) {
  return !props.streaming && props.outlook?.event_id === card.event_id ? props.outlook : undefined
}

function isV2(card: AnalysisCard): card is Extract<AnalysisCard, { version: 'match_analysis_v2' }> {
  return card.version === 'match_analysis_v2'
}

function view(card: Extract<AnalysisCard, { version: 'match_analysis_v2' }>, market: 'spread' | 'total'): MarketView {
  const lean = market === 'spread' ? card.spread : card.total
  const outlook = outlookFor(card)
  const projection = outlook?.[market]
  const decision = decisionFor(card, market, projection)
  const describe = (value: number) => market === 'total' ? `${value} 分` : marginPoint(card, value)
  const recent = lean?.scenarios.find(s => s.label === '近况攻守交叉')
  const point = lean?.point
  const side = lean?.status === 'lean' && lean.side === card.away ? card.away : card.home
  const line = point == null ? '' : market === 'total' ? `总分线 ${point}` : `${short(side)} ${signed(point)}`
  return {
    market, label: markets[market], decision, projection, line,
    projectionEstimate: projection ? describe(projection.estimate) : '',
    estimate: lean?.estimate == null ? '' : describe(lean.estimate),
    recent: recent ? describe(recent.value) : '',
  }
}

const results = computed(() => props.cards.map(source => {
  let rows = isV2(source) ? [view(source, 'spread'), view(source, 'total')] : []
  if (props.compact || (props.cards.length === 1 && decisions.value.length)) {
    rows = rows.filter(row => row.projection || row.decision)
  }
  const badge = rows.length ? '赛前预测' : '赛前参考'
  return { source, rows, badge, pickLabel: Date.parse(source.commence_time) <= Date.now() ? '当时建议' : '建议' }
}))
</script>

<template>
  <section class="results" aria-label="分析结果">
    <article v-for="{ source, rows, badge, pickLabel } in results" :key="source.event_id" class="result">
      <header class="result-head">
        <span class="result-badge">{{ streaming ? '分析中' : badge }}</span>
        <h3 class="result-match">
          {{ short(source.away) }} <span class="result-at">@</span> {{ short(source.home) }}
        </h3>
        <span class="result-meta">{{ dateTime(source.commence_time) }}<template v-if="source.book && !isV2(source)"> · {{ source.book }}</template></span>
      </header>

      <template v-if="isV2(source)">
        <div class="result-grid">
          <section v-for="row in rows" :key="row.market" class="market" :aria-label="row.label">
            <span class="market-name">{{ row.label }}</span>
            <strong class="market-call" :class="{ 'market-call--muted': streaming || (!row.projectionEstimate && !row.estimate) }">
              <template v-if="streaming">正在预测</template>
              <template v-else-if="row.projectionEstimate">{{ row.market === 'total' ? '预测总分' : '预测' }} {{ row.projectionEstimate }}</template>
              <template v-else-if="row.estimate">{{ row.market === 'total' ? '估计总分' : '估计' }} {{ row.estimate }}</template>
              <template v-else>暂无估分</template>
            </strong>
            <p v-if="row.projection?.basis" class="market-reason">{{ row.projection.basis }}</p>
          </section>
        </div>
        <details v-if="!streaming && (rows.some(row => row.estimate || row.projection || row.decision) || source.evidence.length || source.missing.length || $slots.details || requestId)" class="proof">
          <summary>查看完整分析</summary>
          <slot name="details" />
          <TeamComparison v-if="outlookFor(source)?.evidence" :data="outlookFor(source)!.evidence!"
            :home="short(source.home)" :away="short(source.away)" />
          <div v-for="row in rows" :key="row.market" class="market-proof">
            <template v-if="row.projection || row.estimate || row.decision">
              <strong>{{ row.label }}</strong>
              <p v-if="row.decision">盘口判断 · {{ row.decision.pick ? `${pickLabel} ${row.decision.pick}` : '观望' }}<template v-if="row.decision.reason"> · {{ row.decision.reason }}</template></p>
              <template v-if="row.projection">
                <p>综合估分 · {{ row.projectionEstimate }}
                  · 估分把握 {{ row.projection.confidence }}</p>
                <p>{{ row.projection.basis }}</p>
                <p v-if="row.projection.confidence_reason || row.projection.support?.reason">
                  {{ row.projection.confidence_reason || row.projection.support?.reason }}
                </p>
                <p>改判条件 · {{ row.projection.reversal }}</p>
              </template>
              <p v-if="row.estimate">赛季估算 · {{ row.estimate }}</p>
              <p v-if="row.recent">近期攻守 · {{ row.recent }}</p>
              <p v-if="row.line && (!row.projection || row.projection.comparison === 'current')">快照盘口 · {{ row.line }}</p>
              <p v-if="row.projection?.support?.games">
                同批 {{ row.projection.support.games }} 场逐日回算，赛季算法平均误差 {{ row.projection.support.season_mae }} 分，
                近十场算法 {{ row.projection.support.recent_mae }} 分。
              </p>
            </template>
          </div>
          <ScoreEvidence v-if="outlookFor(source)?.evidence" :outlook="outlookFor(source)!"
            :home="short(source.home)" :away="short(source.away)" />
          <p v-else-if="outlookFor(source)">这次回答未保存逐场比分，无法复算近期表现。</p>
          <template v-else>
            <p v-for="item in source.evidence" :key="item">{{ item }}</p>
          </template>
          <p v-if="source.missing.length">缺少资料 · {{ source.missing.join('、') }}</p>
          <AnalystDisclosure v-if="requestId && source.event_id"
            :key="requestId + source.event_id" :event-id="source.event_id" :request-id="requestId" label="查看归档报告" />
        </details>
      </template>
      <div v-else class="legacy">
        <div v-if="source.spread" class="legacy-row">
          <span class="market-name">让分</span>
          <strong>{{ spreadSide(source.spread) }}</strong>
          <span class="lean-conf" :class="tone[source.spread.confidence]">{{ source.spread.confidence }}</span>
          <span class="legacy-range">{{ margin(source, source.spread.expected) }}</span>
        </div>
        <div v-if="source.total" class="legacy-row">
          <span class="market-name">大小分</span>
          <strong>{{ totalSide(source.total) }}</strong>
          <span class="lean-conf" :class="tone[source.total.confidence]">{{ source.total.confidence }}</span>
          <span class="legacy-range">总分 {{ source.total.expected[0] }}–{{ source.total.expected[1] }}</span>
        </div>
      </div>
    </article>
  </section>
</template>

<style scoped>
.results { display: grid; gap: 8px; margin: 0 0 14px; }
.result { padding: 12px 14px 4px; border: 1px solid var(--line); border-left: 2px solid var(--cyan-line); border-radius: var(--radius); background: rgba(5, 8, 11, .42); }
.result-head { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 10px; }
.result-badge { padding: 1px 6px; border-radius: 1px; background: var(--cyan-soft); font-size: 11px; letter-spacing: .08em; color: var(--cyan); }
.result-match { margin: 0; font-size: 14px; font-weight: 600; letter-spacing: .04em; }
.result-at { color: var(--text-3); font-weight: 400; }
.result-meta { margin-left: auto; font-size: 11px; font-variant-numeric: tabular-nums; color: var(--text-3); }
.result-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr)); gap: 8px 24px; margin-top: 8px; }
.market { padding-top: 8px; border-top: 1px solid var(--line); font-variant-numeric: tabular-nums; }
.market-name { font-size: 12px; letter-spacing: .06em; color: var(--text-3); }
.market { min-width: 0; overflow-wrap: anywhere; }
.market-call { display: block; margin: 4px 0 8px; color: var(--text); font-size: 19px; line-height: 1.4; }
.market-call--muted { color: var(--text-2); }
.market-reason { margin: -4px 0 8px; color: var(--text-2); font-size: 12px; }
.market-proof:empty { display: none; }
.market-proof + .market-proof { margin-top: 10px; }
.legacy { display: grid; gap: 4px; margin: 8px 0 4px; }
.legacy-row { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 10px; padding-top: 6px; border-top: 1px solid var(--line); font-size: 13px; font-variant-numeric: tabular-nums; }
.lean-conf { padding: 0 6px; border: 1px solid var(--line-2); border-radius: 1px; font-size: 12px; }
.lean-conf--high { border-color: var(--cyan-line); color: var(--cyan); }
.lean-conf--mid { border-color: var(--amber-line); color: var(--amber); }
.lean-conf--low { color: var(--text-3); }
.legacy-range { font-size: 12px; color: var(--text-3); }
.result :deep(summary) { padding: 4px 0 8px; font-size: 12px; }
.proof { color: var(--text-2); font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
.proof summary { cursor: pointer; color: var(--cyan); }
.proof p { margin: 4px 0; }
@media (max-width: 700px) {
  .result-meta { margin-left: 0; flex-basis: 100%; }
}
</style>
