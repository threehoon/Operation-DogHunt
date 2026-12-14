<script setup lang="ts">
import { reviewCategories, reviewFields, reviewStatuses, type Review } from '@/api/review'
import { cashTime } from '@/components/records/wagerDisplay'

defineProps<{ history: Review[]; evidenceHash: string; compare: boolean }>()
</script>

<template>
  <section v-if="history.length">
    <h4>复盘历史 · {{ history.length }} 版</h4>
    <details v-for="(row, index) in history" :key="row.id" :open="index === 0 && compare">
      <summary>第 {{ row.version }} 版 · {{ reviewStatuses[row.status] }} · {{ reviewCategories[row.category] }} · {{ cashTime(row.recorded_at) }}（北京）</summary>
      <p class="num">客 {{ row.facts.away_team }} {{ row.facts.away_score ?? '—' }} : {{ row.facts.home_score ?? '—' }} {{ row.facts.home_team }} 主 · 比分第 {{ row.facts.result_revision ?? '—' }} 版</p>
      <p v-if="row.evidence_hash !== evidenceHash" class="warning">本版保存时的依据与当前不同。</p>
      <dl>
        <template v-for="(label, key) in reviewFields" :key="key">
          <dt>{{ label }}</dt><dd>{{ row[key] ?? '—' }}</dd>
        </template>
      </dl>
      <p v-if="!row.evidence_ids.length">未引用赛前判断</p>
      <template v-for="p in row.facts.predictions" :key="p.id">
        <p v-if="row.evidence_ids.includes(p.id)">引用判断 {{ p.prediction_id }} · 快照摘要 {{ p.snapshot_hash }}</p>
      </template>
      <p>依据摘要 {{ row.evidence_hash }}<br />请求编号 {{ row.client_request_id }}</p>
    </details>
  </section>
  <p v-else>此玩法还没有复盘记录。</p>
</template>

<style scoped>
h4 { font-size: 14px; color: var(--text); margin: 0 0 6px; }
summary { color: var(--cyan); cursor: pointer; padding-block: 8px; }
details { border-top: 1px solid var(--line); }
dl { display: grid; grid-template-columns: 5em minmax(0, 1fr); gap: 6px 12px; }
dd { margin: 0; white-space: pre-wrap; color: var(--text); }
p { margin: 6px 0; }
.warning { color: var(--amber); }
@media (max-width: 700px) { summary { min-height: 44px; } }
</style>
