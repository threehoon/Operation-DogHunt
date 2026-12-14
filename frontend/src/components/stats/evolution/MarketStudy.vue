<script setup lang="ts">
import { conclusions, type Study } from '@/api/evolution'
import { gameMarkets } from '@/api/timeline'
import { cashTime } from '@/components/records/wagerDisplay'
import ResearchComparison from './ResearchComparison.vue'

defineProps<{ study: Study }>()
const points = (n: number | null) => n === null ? '—' : n.toFixed(2)
</script>

<template>
  <article>
    <header>
      <h3>{{ study.task }} · {{ gameMarkets[study.market] }} · {{ study.engine }}</h3>
      <span class="tag tag--warn">{{ conclusions[study.status] }}</span>
      <strong>保留 {{ study.retain }}</strong>
    </header>
    <p>前瞻候选：{{ study.candidate ?? '未选出' }} · {{ study.frozen_at ? `冻结于 ${cashTime(study.frozen_at)}（北京）` : '尚未冻结' }}</p>
    <p v-if="study.status === 'do_not_adopt'">{{ study.holdout ? '未见测试未通过双基线检验。' : '验证期没有符合条件的候选。' }}</p>
    <p v-else-if="study.status === 'candidate_for_manual_review'">仅进入人工复核，尚未批准发布。</p>
    <p v-else-if="!Object.values(study.training).some(row => row.ready)">训练样本未达到最低场数或比赛日数。</p>
    <p v-else-if="!study.holdout">暂无可用的未见测试结论，须先冻结候选并等测试期结束。</p>
    <p v-else>未见测试的共同样本、比赛日或覆盖率不足。</p>
    <details>
      <summary>前瞻验证与测试 · {{ gameMarkets[study.market] }}</summary>
      <p>候选相对 V2 和市场的 MAE 都须至少改善 {{ study.minimum_gain }} 分，未见测试两项改善区间下界都须大于 0。</p>
      <div class="table-wrap" tabindex="0" role="region" :aria-label="`${study.task} 训练样本`">
        <table class="table num">
          <caption>训练期独立样本</caption>
          <thead><tr><th scope="col">候选</th><th class="right" scope="col">共同场数</th><th scope="col" class="right">比赛日</th><th scope="col" class="right">排除场数</th><th scope="col">样本门槛</th></tr></thead>
          <tbody><tr v-for="(row, name) in study.training" :key="name">
            <th scope="row">{{ name }}</th><td class="right">{{ row.shared }}</td><td class="right">{{ row.shared_days }}</td><td class="right">{{ row.excluded }}</td><td>{{ row.ready ? '已达到' : '未达到' }}</td>
          </tr></tbody>
        </table>
      </div>
      <ResearchComparison v-for="(result, name) in study.validation" :key="name" :result="result" :title="`验证期 · ${name}`" />
      <ResearchComparison v-if="study.holdout" :result="study.holdout" title="未见测试期" />
      <p v-else>未见测试结果尚未开放。</p>
    </details>
    <details>
      <summary>历史诊断 · 共同 {{ study.diagnostic.shared }} / {{ study.diagnostic.all }} 场 · A 误差 {{ points(study.diagnostic.metrics.candidate.mae) }} 分</summary>
      <ResearchComparison :result="study.diagnostic" title="固定批次 · 候选 A（不计入前瞻样本）" />
      <div v-if="study.games.length" class="table-wrap" tabindex="0" role="region" :aria-label="`${study.task} 逐场诊断`">
        <table class="table num">
          <caption>{{ study.market === 'total' ? '全场总分' : '主队净胜分' }} · 历史逐场对照</caption>
          <thead><tr><th scope="col">比赛日（美东）</th><th scope="col">客队 vs 主队</th><th scope="col">输入时刻（北京）</th><th scope="col" class="right">A</th><th scope="col" class="right">V2</th><th scope="col" class="right">市场</th><th scope="col" class="right">实际</th><th scope="col">共同样本</th></tr></thead>
          <tbody><tr v-for="game in study.games" :key="game.game_id">
            <td>{{ game.day }}</td><th scope="row">{{ game.away }} vs {{ game.home }}</th><td>{{ cashTime(game.as_of) }}</td>
            <td class="right">{{ points(game.candidate) }}</td><td class="right">{{ points(game.V2) }}</td><td class="right">{{ points(game.market) }}</td><td class="right">{{ points(game.actual) }}</td><td>{{ game.shared ? '纳入' : '排除' }}</td>
          </tr></tbody>
        </table>
      </div>
    </details>
  </article>
</template>

<style scoped>
article { min-width: 0; padding-block: 12px 4px; border-top: 1px solid var(--line); }
header { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
h3, strong { color: var(--text); font-size: 14px; margin: 0; }
h3 { margin-inline-end: auto; }
p { margin: 4px 0; }
summary { color: var(--cyan); cursor: pointer; padding-block: 6px; }
caption { text-align: start; }
.table th { color: var(--text-2); }
td { white-space: nowrap; }
@media (max-width: 700px) { summary { min-height: 44px; padding-block: 10px; } }
</style>
