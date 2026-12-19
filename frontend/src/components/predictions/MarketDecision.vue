<script setup lang="ts">
import { computed } from 'vue'
import type { PredictionMarket } from '@/api/predictions'

const props = defineProps<{
  title: string
  market: PredictionMarket | null
}>()

const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 })

const tone = computed(() => {
  if (!props.market) return ''
  switch (props.market.decision) {
    case 'recommend': return 'tag--ok'
    case 'lean': return 'tag--info'
    case 'insufficient': return 'tag--warn'
    case 'unrecognized': return 'tag--bad'
    default: return ''
  }
})

const headline = computed(() => {
  const market = props.market
  if (!market) return ''
  if (market.line_display) return market.line_display
  switch (market.decision) {
    case 'pass': return '观望，无方向盘口'
    case 'insufficient': return '资料不足，暂不判断'
    case 'unrecognized': return '结论格式无法识别'
    default: return market.side_label || '方向已给出，盘口线待核对'
  }
})

const details = computed(() => {
  const market = props.market
  if (!market) return []
  const rows: string[] = []
  if (market.book) rows.push(`来源 ${market.book}`)
  if (market.confidence_label) rows.push(`信心 ${market.confidence_label}`)
  else if (market.confidence) rows.push(`信心 ${market.confidence}`)
  if (market.probability !== null) rows.push(`模型概率 ${percent.format(market.probability)}`)
  return rows
})
</script>

<template>
  <div class="market-card" :class="{ 'market-card--empty': !market }">
    <div class="market-head">
      <span class="market-title">{{ title }}</span>
      <span v-if="market" class="tag" :class="tone">{{ market.decision_label }}</span>
    </div>
    <template v-if="market">
      <p class="market-line">{{ headline }}</p>
      <p v-if="details.length" class="market-meta">
        <span v-for="row in details" :key="row">{{ row }}</span>
      </p>
      <p v-if="market.exclusion_label" class="market-exclusion">
        <span class="tag tag--warn">未计入</span>
        <span>{{ market.exclusion_label }}</span>
      </p>
    </template>
    <p v-else class="market-none">尚无该盘口结论</p>
  </div>
</template>

<style scoped>
.market-card {
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--well);
  padding: 12px 14px;
  min-width: 0;
}
.market-card--empty {
  border-style: dashed;
}
.market-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.market-title {
  color: var(--text-3);
  font-size: 11px;
  letter-spacing: 0.08em;
}
.market-line {
  margin: 9px 0 0;
  color: var(--text);
  font-family: var(--font-num);
  font-size: 18px;
  font-weight: 600;
  line-height: 1.35;
  overflow-wrap: anywhere;
}
.market-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin: 7px 0 0;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.5;
}
.market-exclusion {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin: 9px 0 0;
  color: var(--amber);
  font-size: 12px;
  line-height: 1.55;
}
.market-none {
  margin: 9px 0 0;
  color: var(--text-3);
  font-size: 13px;
}
</style>
