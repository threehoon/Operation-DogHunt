<script setup lang="ts">
import { computed } from 'vue'
import { cashTime } from '@/components/records/wagerDisplay'
import { metrics, type Market, type Metric, type Overview } from '@/types/statistics'
import { coreMetrics, rates, tone, yuan } from './personal'

const props = defineProps<{ report: Overview; games: boolean }>()
defineEmits<{ inspect: [metric: Metric, options: { game?: string; market?: Market }]; toggle: [games: boolean] }>()
const rows = computed(() => (props.games ? props.report.games : props.report.markets).map(group => ({
  ...group, values: rates(group.summary), filter: props.games ? { game: group.key } : { market: group.key as Market },
})))
const drawdown = computed(() => props.report.drawdown)
const streak = computed(() => props.report.streak)
</script>

<template>
  <section class="panel panel-pad">
    <div class="risk num">
      <div>
        <h3 class="section-title">最大回撤 <span>{{ yuan(drawdown.amount, false) }}</span></h3>
        <template v-if="Number(drawdown.amount) > 0">
          <p>峰值 {{ drawdown.peak_at ? cashTime(drawdown.peak_at) : '区间起点' }} · 谷值 {{ cashTime(drawdown.trough_at) }}</p>
          <p>{{ drawdown.recovered_at ? `恢复于 ${cashTime(drawdown.recovered_at)}` : '区间内尚未恢复' }}（北京时间）</p>
        </template>
        <p v-else>{{ drawdown.amount === null ? '暂无可计算的净额' : '区间内无回撤' }}</p>
      </div>
      <div>
        <h3 class="section-title">连续胜负 <span>{{ streak.current ? `当前 ${streak.length} 连${streak.current === 'win' ? '胜' : '负'}` : '—' }}</span></h3>
        <p>最长连胜 {{ streak.wins ?? '—' }} · 最长连负 {{ streak.losses ?? '—' }}</p>
        <p>按实际结算顺序，跳过走盘和作废。</p>
      </div>
    </div>
    <div class="seg" role="group" aria-label="分组方式">
      <button type="button" :aria-pressed="!games" @click="$emit('toggle', false)">按玩法</button>
      <button type="button" :aria-pressed="games" @click="$emit('toggle', true)">按比赛</button>
    </div>
    <div v-if="rows.length" class="table-wrap" tabindex="0" role="region" aria-label="分组战绩">
      <table class="table num">
        <caption class="sr-only">按{{ games ? '比赛' : '玩法' }}汇总的区间战绩</caption>
        <thead><tr><th scope="col">{{ games ? '比赛' : '玩法' }}</th><th scope="col" class="right">笔数</th><th v-for="metric in coreMetrics" :key="metric" scope="col" class="right">{{ metrics[metric] }}</th></tr></thead>
        <tbody><tr v-for="row in rows" :key="row.key">
          <th scope="row"><button @click="$emit('inspect', 'records', row.filter)">{{ row.label }}</button></th>
          <td class="right">{{ row.summary.count }}</td>
          <td v-for="metric in coreMetrics" :key="metric" class="right">
            <button :class="metric === 'net' || metric === 'roi' ? tone(row.summary[metric]) : ''" :aria-label="`${row.label} ${metrics[metric]} ${row.values[metric]}`" @click="$emit('inspect', metric, row.filter)">{{ row.values[metric] }}</button>
          </td>
        </tr></tbody>
      </table>
    </div>
    <p v-else>暂无可分组的样本。</p>
  </section>
</template>

<style scoped>
.risk { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; border-bottom: 1px solid var(--line); padding-bottom: 12px; margin-bottom: 16px; }
.section-title { flex-wrap: wrap; gap: 6px 16px; }
p, .seg button { color: var(--text-2); font-size: 13px; }
p { margin: 6px 0; }
.seg button { outline-offset: -3px; }
.table-wrap { margin-top: 10px; max-height: 400px; }
.table { white-space: nowrap; }
.table th, .table td { padding: 5px 9px; }
.table button { border: none; background: none; padding: 6px 0; }
.table th button, .table button:hover { color: var(--cyan); }
@media (max-width: 700px) {
  .risk { grid-template-columns: minmax(0, 1fr); }
  .panel-pad { padding: 16px 12px; }
  .seg button, .table button { min-height: 44px; }
}
</style>
