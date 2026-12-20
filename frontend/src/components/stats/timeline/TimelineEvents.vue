<script setup lang="ts">
import AnalystDisclosure from '@/components/stats/analyst/AnalystDisclosure.vue'

import { computed } from 'vue'
import { daily, engines } from '@/api/evaluation'
import { outcomes, relations } from '@/api/comparison'
import { gameMarkets, gameSources, type Timeline } from '@/api/timeline'
import { cashTime, fieldDisplay, statusLabel } from '@/components/records/wagerDisplay'
import { reason, verdicts } from '../evaluation/evidence'
import { money } from '../personal'

const props = defineProps<{ report: Timeline }>()
const groups = computed(() => [
  { title: '事实时间线', events: props.report.events.filter(e => e.at !== null) },
  { title: '时间未记录，无法判断先后', events: props.report.events.filter(e => e.at === null) },
].filter(group => group.events.length))
const judgments = computed(() => new Set(props.report.events.flatMap(e => e.kind === 'prediction' ? [e.prediction_id] : [])))
const actions = { confirm: '核对确认', revoke: '撤销核对', invalidate: '订正后原核对失效' }
const evidence: Record<string, string> = {
  ...gameMarkets, strength: '实力', pace: '节奏', rest: '休息时间', injury: '伤病', movement: '盘口变化', price: '赔率',
  opponent_adjusted: '对手强度调整', rolling_errors: '滚动误差', odds: '盘口与赔率', schedule: '赛程', injuries: '伤病',
  season_strength: '赛季实力', team_efficiency: '球队效率', team_form: '近期表现', schedule_rest: '赛程与休息',
  season: '赛季', efficiency: '效率', market_signals: '市场信号', standings: '排名', form: '近期表现',
}
const describe = (lines: string[]) => lines.map(s => Object.hasOwn(evidence, s) ? evidence[s] : s).join('、') || '—'
function locate(id: string) {
  const row = document.getElementById(`judgment-${id}`)
  row?.focus({ preventScroll: true })
  row?.scrollIntoView({ block: 'center' })
}
</script>

<template>
  <section v-for="group in groups" :key="group.title" class="timeline panel panel-pad">
    <h3 class="section-title">{{ group.title }} · {{ group.events.length }} 条</h3>
    <ol role="list">
      <li v-for="e in group.events" :key="e.id" :id="e.kind === 'prediction' ? `judgment-${e.prediction_id}` : undefined"
        :tabindex="e.kind === 'prediction' ? -1 : undefined" :class="{ target: e.kind === 'prediction' && e.prediction_id === report.prediction_id }">
        <time v-if="e.at" :datetime="e.at" class="num">{{ cashTime(e.at) }}</time>
        <span v-else class="missing">时间未知</span>
        <article>
          <template v-if="e.kind === 'slot'">
            <h4>登记采样 · {{ daily[e.phase] }} · {{ engines[e.engine] }}</h4>
            <p>{{ reason(e.state) }}<template v-if="e.reason"> · {{ reason(e.reason) }}</template> · 截止 {{ cashTime(e.deadline) }} · 锁定 {{ cashTime(e.locked_at) }}</p>
          </template>
          <template v-else-if="e.kind === 'snapshot' || e.kind === 'prediction'">
            <h4>
              <span v-if="e.kind === 'prediction' && e.prediction_id === report.prediction_id" class="tag">所选判断</span>
              {{ e.kind === 'snapshot' ? '快照' : '判断' }} · {{ e.phase === 'chat' ? gameSources.chat : daily[e.phase] }} · {{ e.engine ? engines[e.engine] : '共用' }}
            </h4>
            <template v-if="e.kind === 'snapshot'">
              <p>采集 {{ cashTime(e.captured_at) }} · 保存 {{ cashTime(e.staged_at) }} · 公司 {{ e.book ?? '—' }}</p>
              <p>资料来源 {{ describe(e.sources) }}</p>
            </template>
            <template v-else>
              <p><strong>{{ gameMarkets[e.market] }} · {{ reason(e.decision) }}</strong> · {{ fieldDisplay('side', e.side) }} {{ e.line ?? '—' }} · 公司 {{ e.book ?? '—' }} · 把握 {{ e.confidence ?? '—' }}</p>
              <p>{{ e.eligible ? '有效判断' : '未纳入' }}<template v-if="e.reason"> · {{ reason(e.reason) }}</template><template v-if="e.first"> · 首次</template><template v-if="e.final"> · 最终</template></p>
              <p>当时依据 {{ describe(e.basis) }}</p>
              <p v-if="e.missing.length" class="missing">缺少 {{ describe(e.missing) }}</p>
              <p v-if="e.verdict">赛后评分 {{ verdicts[e.verdict] }}<template v-if="e.result_revision"> · 比分第 {{ e.result_revision }} 版</template></p>
            </template>
            <details>
              <summary>查看档案编号与摘要</summary>
              <p v-if="e.kind === 'prediction'">判断编号 {{ e.prediction_id }}<br />版本摘要 {{ e.version ?? '—' }}</p>
              <p>运行编号 {{ e.run_id ?? '—' }}</p><p v-if="e.slot_id">时点编号 {{ e.slot_id }}</p><p>快照摘要 {{ e.snapshot_hash ?? '—' }}</p>
            </details>
            <AnalystDisclosure v-if="e.kind === 'prediction'" :key="e.prediction_id" :prediction-id="e.prediction_id" />
          </template>
          <template v-else-if="e.kind === 'reference'">
            <h4>标记参考 · {{ e.marked_pregame ? '赛前已标记' : '未在判断锁定后、开赛前标记' }}</h4>
          </template>
          <template v-else-if="e.kind === 'wager'">
            <h4>成交 · {{ fieldDisplay('market_type', e.market) }} · {{ fieldDisplay('side', e.side) }} {{ e.line ?? '—' }} · {{ statusLabel[e.status] }}</h4>
            <p>金额 {{ e.stake ?? '—' }} {{ e.currency }}（{{ fieldDisplay('amount_basis', e.amount_basis) }}） · 赔率 {{ e.odds ?? '—' }}（{{ fieldDisplay('odds_format', e.odds_format) }}）</p>
            <p>决策来源 {{ e.decision_source === 'unmarked' ? '未标记' : fieldDisplay('decision_source', e.decision_source) }} · {{ relations[e.relation] }} · {{ outcomes[e.outcome] }}</p>
            <p>全场含加时且无提前结算{{ e.rule_confirmed ? '已确认' : '未确认' }} · 按终场复算，个人 {{ e.personal_verdict ? verdicts[e.personal_verdict] : '—' }}，AI {{ e.ai_verdict ? verdicts[e.ai_verdict] : '—' }}</p>
            <p v-if="e.reasons.length" class="missing">排除原因 {{ e.reasons.join('') }}</p>
            <p v-if="!e.prediction_id">未关联参考判断</p>
          </template>
          <template v-else-if="e.kind === 'result'">
            <h4>终场 · 客 {{ e.away_score }} 比 主 {{ e.home_score }} · 第 {{ e.result_revision }} 版（{{ e.withdrawn_at ? '已撤回' : e.current ? '当前' : '历史' }}）</h4>
            <p>采集 {{ cashTime(e.captured_at) }}</p>
          </template>
          <template v-else-if="e.kind === 'reconciliation'">
            <h4>{{ actions[e.action] }} · {{ statusLabel[e.status] }}<template v-if="e.action === 'confirm'"> · {{ e.current ? '当前有效' : '历史记录' }}</template></h4>
            <p v-if="e.action === 'confirm'">实际净额 {{ money(e.actual_net) }} {{ e.currency }} · 实际结算 {{ cashTime(e.actual_settled_at) }}</p>
          </template>
          <p v-if="e.kind === 'wager' || e.kind === 'reconciliation'">注单 {{ e.wager_id }} · 第 {{ e.kind === 'wager' ? e.revision : e.version }} 版</p>
          <p v-if="(e.kind === 'reference' || e.kind === 'wager') && e.prediction_id">
            <button v-if="judgments.has(e.prediction_id)" type="button" class="btn" @click="locate(e.prediction_id)">定位参考判断</button>
            <span v-else>本版无对应判断</span> {{ e.prediction_id }}
          </p>
        </article>
      </li>
    </ol>
  </section>
</template>

<style scoped>
ol { list-style: none; margin: 10px 0 0; padding: 0; }
li { display: grid; grid-template-columns: 12rem minmax(0, 1fr); gap: 12px; padding: 16px 0; border-top: 1px solid var(--line); color: var(--text-2); font-size: 13px; line-height: 1.7; overflow-wrap: anywhere; }
li.target { border-color: var(--cyan); }
li.target .tag, summary { color: var(--cyan); }
h4, strong { color: var(--text); font-size: 14px; }
h4, p { margin: 0; }
p { margin-top: 4px; }
summary { cursor: pointer; width: fit-content; padding-block: 6px; }
.missing { color: var(--amber); }
@media (max-width: 700px) {
  li { grid-template-columns: minmax(0, 1fr); gap: 4px; }
  summary, .btn { min-height: 44px; }
}
</style>
