<script setup lang="ts">
import { computed } from 'vue'
import { metrics, type Metric, type Summary } from '@/types/statistics'
import { coreMetrics, metricNotes, rates, tone, yuan } from './personal'

const props = defineProps<{ summary: Summary; compact?: boolean }>()
defineEmits<{ inspect: [metric: Metric] }>()
const figures = computed(() => rates(props.summary))
const notes = computed(() => metricNotes(props.summary))
</script>

<template>
  <div class="readings" :class="{ compact }">
    <button v-for="key in coreMetrics" :key="key" type="button" :data-metric="key" aria-haspopup="dialog" @click="$emit('inspect', key)">
      <span>{{ metrics[key] }}</span>
      <strong class="num-display" :class="key === 'net' || key === 'roi' ? tone(summary[key]) : ''">{{ figures[key] }}</strong>
      <span class="num">{{ notes[key] }}</span>
    </button>
  </div>
  <div class="outcomes num">
    <button type="button" class="link" aria-haspopup="dialog" @click="$emit('inspect', 'records')">逐笔明细 · {{ summary.count }} 笔</button>
    <span>{{ summary.wins }} 赢 / {{ summary.losses }} 输 / {{ summary.pushes }} 走盘 / {{ summary.voids }} 作废</span>
  </div>
  <p v-if="summary.missing_risk_count" class="alert alert--warn">缺投入 {{ summary.missing_risk_count }} 笔，净额 {{ yuan(summary.missing_risk_net) }} 已计入盈亏，未计入 ROI。</p>
</template>

<style scoped>
.readings { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); margin-top: 12px; }
.readings.compact { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.readings button { display: grid; align-content: start; gap: 6px; padding: 12px; text-align: right; border: 0; border-top: 1px solid var(--line); background: transparent; color: var(--text); overflow-wrap: anywhere; }
.readings button:hover { background: var(--cyan-soft); }
.readings span, .outcomes { font-size: 13px; color: var(--text-2); }
.readings strong { font-size: clamp(20px, 2vw, 27px); }
.outcomes { display: flex; align-items: center; justify-content: space-between; gap: 6px 14px; flex-wrap: wrap; padding: 6px 0; border-top: 1px solid var(--line); }
.outcomes button { padding: 0; border: 0; min-height: 36px; background: none; }
@media (max-width: 1000px) { .readings { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 700px) { .readings button { padding: 10px 5px; } .outcomes button { min-height: 44px; } }
@media (max-width: 359px) { .readings, .readings.compact { grid-template-columns: minmax(0, 1fr); } }
</style>
