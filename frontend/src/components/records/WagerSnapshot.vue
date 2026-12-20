<script setup lang="ts">
import { cashTime, fieldDisplay, fieldLabel, matchupTime, signedMoney, statusLabel, statusTone, wagerMatch } from './wagerDisplay'
import PredictionLink from './PredictionLink.vue'
import { reconciliationLabel, wagerFields } from '@/types/wagers'
import type { BetRecord } from '@/types/wagers'
defineProps<{ row: BetRecord; heading?: string }>()
</script>

<template>
  <div class="snapshot">
    <h3 v-if="heading" class="section-title">{{ heading }} <small>版本 {{ row.revision }}</small></h3>
    <p class="match">{{ wagerMatch(row.game) }}</p>
    <dl>
      <div><dt>比赛日（美东）</dt><dd class="num">{{ row.game.game_date }}</dd></div>
      <div><dt>开赛时间</dt><dd class="num">{{ matchupTime(row.game) }}</dd></div>
      <div v-for="field in wagerFields" :key="field" :class="{ notes: field === 'notes' }"><dt>{{ fieldLabel[field] }}</dt><dd :class="{ num: field === 'line' || field === 'odds' || field === 'stake' }">{{ fieldDisplay(field, row[field]) }}</dd></div>
      <div><dt>结算状态</dt><dd><span class="tag" :class="statusTone[row.status]">{{ statusLabel[row.status] }}</span></dd></div>
      <div><dt>核对状态</dt><dd>{{ reconciliationLabel[row.reconciliation_state] }}</dd></div>
      <div><dt>个人战绩</dt><dd>{{ row.statistics.counted ? '已计入战绩' : '待结算' }}</dd></div>
      <div>
        <dt>现金统计</dt>
        <dd>
          <span class="tag" :class="row.statistics.net_counted ? 'tag--ok' : 'tag--warn'">{{ row.statistics.net_counted ? '已入账' : '未入账' }}</span>
          <template v-if="row.statistics.reasons.length"> · {{ row.statistics.reasons.join('、') }}</template>
        </dd>
      </div>
      <template v-if="row.reconciliation">
        <div><dt>实际净额</dt><dd class="num" :class="{ pos: Number(row.reconciliation.actual_net) > 0, neg: Number(row.reconciliation.actual_net) < 0 }">{{ row.reconciliation.actual_net !== null ? signedMoney(row.reconciliation.actual_net, row.reconciliation.currency || row.currency) : '—' }}</dd></div>
        <div><dt>已确认风险额</dt><dd class="num">{{ row.reconciliation.risk_amount ?? '—' }} {{ row.currency }}</dd></div>
        <div><dt>实际结算时间（北京）</dt><dd class="num">{{ cashTime(row.reconciliation.actual_settled_at) }}</dd></div>
        <div><dt>程序净额 / 差额</dt><dd class="num">{{ row.reconciliation.calculated_net ?? '—' }} / {{ row.reconciliation.difference ?? '—' }}</dd></div>
      </template>
    </dl>
    <PredictionLink v-if="row.prediction_id" :key="row.prediction_id" :prediction-id="row.prediction_id" :placed-at="row.placed_at" />
    <section v-if="row.history?.length" class="history">
      <h3 class="section-title">核对历史</h3>
      <article v-for="event in row.history" :key="event.version">
        <strong>版本 {{ event.version }} · {{ { confirm: '核对', revoke: '撤销', invalidate: '原始信息已变更' }[event.action] }} · {{ statusLabel[event.status] }}</strong>
        <div class="num">实际净额 {{ event.actual_net ?? '—' }} {{ event.currency }} · 风险额 {{ event.risk_amount ?? '—' }} · 程序净额 {{ event.calculated_net ?? '—' }} · 差额 {{ event.difference ?? '—' }}</div>
        <div>结算（北京）{{ cashTime(event.actual_settled_at) }}</div>
        <div class="text-2">{{ event.actor }} · 操作（北京）{{ cashTime(event.confirmed_at) }}</div>
        <div v-if="event.reason">理由：{{ event.reason }}</div>
      </article>
    </section>
  </div>
</template>

<style scoped>
.snapshot { min-width: 0; overflow-wrap: anywhere; }
.history { margin-top: 20px; }
.history article { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--line); font-size: 13px; line-height: 1.8; }
.match { margin: 0 0 14px; font-size: 18px; font-weight: 600; }
h3 + .match { margin: 10px 0; font-size: 15px; }
dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 16px; margin: 0; font-size: 13px; }
dl .notes { grid-column: 1 / -1; }
dt { margin-bottom: 4px; color: var(--text-2); font-size: 12px; }
dd { margin: 0; white-space: pre-wrap; }
@media (max-width: 700px) { dl { grid-template-columns: minmax(0, 1fr); } }
</style>
