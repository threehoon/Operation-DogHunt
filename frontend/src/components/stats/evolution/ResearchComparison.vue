<script setup lang="ts">
import { computed } from 'vue'
import { references, type Comparison } from '@/api/evolution'
import { percent } from '@/components/records/labels'

const props = defineProps<{ title: string; result: Comparison }>()
const shadow = computed(() => props.result.shadow)
const points = (v: number | null) => v === null ? '—' : v.toFixed(2)
</script>

<template>
  <section :aria-label="title">
    <p><strong>{{ title }}</strong> · 共同样本 {{ result.shared }} / {{ result.all }} 场（{{ result.shared_days }} 个比赛日）</p>
    <p v-if="!result.shared">暂无共同可评样本。</p>
    <div v-else class="table-wrap" tabindex="0" role="region" :aria-label="`${title}误差对照`">
      <table class="table num">
        <caption>单位：分。改善值为对照 MAE 减候选 MAE，正值代表误差减小。</caption>
        <thead><tr><th scope="col">版本</th><th scope="col" class="right">平均绝对误差 MAE</th><th scope="col" class="right">平均偏差</th><th scope="col" class="right">候选改善</th><th scope="col" class="right">改善 95% 区间</th></tr></thead>
        <tbody>
          <tr><th scope="row">候选</th><td class="right">{{ points(result.metrics.candidate.mae) }}</td><td class="right">{{ points(result.metrics.candidate.bias) }}</td><td class="right">—</td><td class="right">—</td></tr>
          <tr v-for="(label, key) in references" :key="key">
            <th scope="row">{{ label }}</th><td class="right">{{ points(result.metrics[key].mae) }}</td><td class="right">{{ points(result.metrics[key].bias) }}</td>
            <td class="right">{{ points(result.gains[key].points) }}</td><td class="right">{{ result.gains[key].interval?.map(points).join(' 至 ') ?? '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p>缺失场次（可重叠）：赛果 {{ result.missing.actual }} · 候选 {{ result.missing.candidate }} · A {{ result.missing.A }} · V2 {{ result.missing.V2 }} · 市场 {{ result.missing.market }}</p>
    <p>影子判断：有报价 {{ shadow.quoted }} 场 · 有方向 {{ shadow.directed }} 场 · {{ shadow.win }} 赢 / {{ shadow.loss }} 输 / {{ shadow.push }} 走盘 · 命中 {{ percent(shadow.hit_rate) }}（{{ shadow.win }} / {{ shadow.win + shadow.loss }}<template v-if="!shadow.win && !shadow.loss">，暂无胜负样本</template>）</p>
    <p v-if="result.interval?.n">实际落入预测区间 {{ result.interval.inside }} / {{ result.interval.n }} 场</p>
  </section>
</template>

<style scoped>
section { margin-block: 12px; }
strong { color: var(--text); }
p { margin: 4px 0; }
caption { text-align: start; font: inherit; color: var(--text-2); }
td { white-space: nowrap; }
.table th { color: var(--text-2); }
</style>
