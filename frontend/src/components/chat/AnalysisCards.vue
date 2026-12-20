<script setup lang="ts">
import AnalystDisclosure from '@/components/stats/analyst/AnalystDisclosure.vue'

// 只展示服务端判断；旧版存档保留当时的把握与范围。
import type { AnalysisCard, AnalysisLean, AnalysisLeanV2 } from '@/types/api'
import { dateTime, signed, team } from '@/components/odds/format'

defineProps<{ cards: AnalysisCard[]; requestId?: string | null }>()

const tone = { 高: 'lean-conf--high', 中: 'lean-conf--mid', 低: 'lean-conf--low' } as const
const markets = { spread: '让分', total: '大小分' } as const
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 })

function short(name: string): string {
  return team(name)[0]
}

function spreadSide(lean: AnalysisLean | AnalysisLeanV2): string {
  return lean.point === null ? short(lean.side) : `${short(lean.side)} ${signed(lean.point)}`
}

function totalSide(lean: AnalysisLean | AnalysisLeanV2): string {
  const word = lean.side === 'Over' ? '大分' : '小分'
  return lean.point === null ? word : `${word} ${lean.point}`
}

function quote(lean: AnalysisLeanV2, home: string): string {
  if (lean.status === 'lean') return lean.market === 'spread' ? spreadSide(lean) : totalSide(lean)
  if (lean.point === null) return '暂无报价'
  return lean.market === 'spread' ? `盘口 ${short(home)} ${signed(lean.point)}` : `总分线 ${lean.point}`
}

function score(market: AnalysisLeanV2['market'], value: number): string {
  return market === 'spread' ? signed(value) : String(value)
}

/** expected 是主队净胜分范围，换成“谁赢几分”的说法。 */
function margin(card: AnalysisCard, [low, high]: [number, number]): string {
  if (low >= 0) return `${short(card.home)}赢 ${low}–${high} 分`
  if (high <= 0) return `${short(card.away)}赢 ${-high}–${-low} 分`
  return `${short(card.away)}赢 ${-low} 到${short(card.home)}赢 ${high} 分`
}
</script>

<template>
  <section class="cards" aria-label="分析卡">
    <p class="cards-title"><span>分析卡</span>服务端按固定规则算出，文字解释在下面</p>
    <article v-for="card in cards" :key="card.event_id" class="card" :class="{ 'card-v2': card.version === 'match_analysis_v2' }">
      <header class="card-head">
        <span class="card-match">{{ short(card.away) }} @ {{ short(card.home) }}</span>
        <span class="card-meta">{{ dateTime(card.commence_time) }}<template v-if="card.book"> · {{ card.book }}</template></span>
      </header>
      <template v-if="card.version === 'match_analysis_v2'">
        <div class="decisions">
          <section v-for="(lean, market) in { spread: card.spread, total: card.total }" :key="market" class="decision">
            <div class="decision-head">
              <span>{{ markets[market] }}</span>
              <template v-if="lean">
                <strong v-if="lean.status === 'pass'" class="pass">观望 · 不推荐</strong>
                <strong v-else class="direction">仅倾向</strong>
                <span :class="{ 'quote-neutral': lean.status === 'pass' }">{{ quote(lean, card.home) }}</span>
                <span v-if="lean.book && lean.book !== card.book" class="book">{{ lean.book }}</span>
              </template>
              <span v-else class="quote-neutral">暂无报价</span>
            </div>
            <template v-if="lean">
              <div class="projection">
                <span>{{ market === 'spread' ? '主队净胜分' : '总分' }}估计</span>
                <strong>{{ lean.estimate === null ? '暂无估计' : score(market, lean.estimate) }}</strong>
              </div>
              <p class="reason">{{ lean.confidence_reason }}</p>
              <div v-if="lean.scenarios.length" class="scenarios">
                <span>情景</span>
                <span v-for="(scenario, i) in lean.scenarios" :key="i">{{ scenario.label }} <b>{{ score(market, scenario.value) }}</b></span>
              </div>
              <div class="history">
                <span>滚动误差样本 {{ lean.sample }} 场</span>
                <span v-if="lean.expected.length === 2">P10–P90 区间 {{ score(market, lean.expected[0]) }} 至 {{ score(market, lean.expected[1]) }}</span>
              </div>
              <div v-if="lean.status === 'lean' && lean.probability !== null" class="probability">
                本方向历史残差估计 {{ percent.format(lean.probability) }}（非校准胜率）
              </div>
            </template>
          </section>
        </div>
        <div v-if="card.evidence.length" class="evidence">
          <strong>依据与反证</strong>
          <ul>
            <li v-for="(item, i) in card.evidence" :key="i">{{ item }}</li>
          </ul>
        </div>
      </template>
      <div v-else class="card-leans">
        <div v-if="card.spread" class="lean">
          <span class="lean-market">让分</span>
          <span class="lean-side">{{ spreadSide(card.spread) }}</span>
          <span class="lean-conf" :class="tone[card.spread.confidence]">{{ card.spread.confidence }}</span>
          <span class="lean-range">{{ margin(card, card.spread.expected) }}</span>
          <span class="lean-why">{{ card.spread.confidence_reason }}</span>
        </div>
        <div v-if="card.total" class="lean">
          <span class="lean-market">大小分</span>
          <span class="lean-side">{{ totalSide(card.total) }}</span>
          <span class="lean-conf" :class="tone[card.total.confidence]">{{ card.total.confidence }}</span>
          <span class="lean-range">总分 {{ card.total.expected[0] }}–{{ card.total.expected[1] }}</span>
          <span class="lean-why">{{ card.total.confidence_reason }}</span>
        </div>
      </div>
      <p v-if="card.missing.length" class="card-missing">缺失资料：{{ card.missing.join('、') }}</p>
      <AnalystDisclosure v-if="requestId && card.event_id && card.version === 'match_analysis_v2'"
        :key="requestId + card.event_id" :event-id="card.event_id" :request-id="requestId" />
    </article>
  </section>
</template>

<style scoped>
.cards { margin: 0 0 14px; }
.cards-title { display: flex; align-items: center; gap: 10px; margin: 0 0 8px; font-size: 12px; color: var(--text-3); }
.cards-title span { padding: 1px 6px; border-radius: 1px; background: var(--cyan-soft); font-size: 11px; letter-spacing: .08em; color: var(--cyan); }
.card { margin-bottom: 8px; padding: 10px 14px; border: 1px solid var(--line); border-radius: var(--radius); background: rgba(5, 8, 11, .4); }
.card:last-child { margin-bottom: 0; }
.card-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 6px; }
.card-match { font-size: 14px; font-weight: 600; letter-spacing: .04em; }
.card-meta { font-size: 11px; font-variant-numeric: tabular-nums; color: var(--text-3); white-space: nowrap; }
.lean { display: grid; grid-template-columns: 52px minmax(96px, auto) 28px minmax(130px, auto) minmax(0, 1fr); align-items: baseline; gap: 10px; padding: 3px 0; font-size: 13px; }
.lean-market { font-size: 12px; color: var(--text-3); }
.lean-side { font-family: var(--font-num); font-weight: 600; font-variant-numeric: tabular-nums; white-space: nowrap; }
.lean-conf { justify-self: start; padding: 0 6px; border: 1px solid var(--line-2); border-radius: 1px; font-size: 12px; }
.lean-conf--high { border-color: var(--cyan-line); color: var(--cyan); }
.lean-conf--mid { border-color: var(--amber-line); color: var(--amber); }
.lean-conf--low { color: var(--text-3); }
.lean-range { font-variant-numeric: tabular-nums; white-space: nowrap; }
.lean-why { min-width: 0; font-size: 12px; color: var(--text-3); overflow-wrap: anywhere; }
.card-missing { margin: 6px 0 0; font-size: 12px; color: var(--amber); }
.card-v2 { font-size: 13px; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.card-v2 .card-head { flex-wrap: wrap; row-gap: 2px; }
.card-v2 .card-meta { white-space: normal; }
.decisions { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 310px), 1fr)); gap: 8px 20px; }
.decision { padding-top: 8px; border-top: 1px solid var(--line); }
.decision-head, .projection, .scenarios, .history { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 10px; }
.pass { color: var(--amber); }
.direction, .evidence li::marker { color: var(--cyan); }
.quote-neutral, .projection, .scenarios, .evidence { color: var(--text-2); }
.book, .history, .probability { color: var(--text-2); font-size: 12px; }
.projection { margin-top: 4px; }
.projection strong { font-size: 16px; color: var(--text); }
.reason { margin: 3px 0 6px; }
.scenarios { margin-bottom: 5px; font-size: 12px; }
.scenarios b { color: var(--text); font-weight: 500; }
.evidence { margin-top: 8px; padding-top: 7px; border-top: 1px solid var(--line); font-size: 12px; }
.evidence ul { margin: 2px 0 0; padding-left: 16px; }
@media (max-width: 700px) {
  .lean { grid-template-columns: 44px auto 28px; row-gap: 2px; }
  .lean-range, .lean-why { grid-column: 2 / -1; }
}
</style>
