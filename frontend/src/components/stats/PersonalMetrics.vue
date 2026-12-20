<script setup lang="ts">
import { computed } from 'vue'
import { metrics, type Metric, type Summary } from '@/types/statistics'
import { coreMetrics, metricNotes, metricTone, rates, yuan } from './personal'

const props = defineProps<{ summary: Summary; compact?: boolean }>()
defineEmits<{ inspect: [metric: Metric] }>()
const figures = computed(() => rates(props.summary))
const notes = computed(() => metricNotes(props.summary))
</script>

<template>
  <div class="readings" :class="{ compact }">
    <button type="button" data-metric="records" aria-haspopup="dialog" @click="$emit('inspect', 'records')">
      <span>逐笔明细 · {{ summary.count }} 笔</span>
      <strong class="num-display">{{ summary.wins }} 赢 / {{ summary.losses }} 输</strong>
      <span class="num">{{ summary.pushes }} 走盘 / {{ summary.voids }} 作废</span>
    </button>
    <button v-for="key in coreMetrics" :key="key" type="button" :data-metric="key" aria-haspopup="dialog" @click="$emit('inspect', key)">
      <span>{{ metrics[key] }}</span>
      <strong class="num-display" :class="metricTone(summary, key)">{{ figures[key] }}</strong>
      <span class="num">{{ notes[key] }}</span>
    </button>
  </div>
  <p v-if="summary.fallback_count" class="date-note text-2">{{ summary.fallback_count }} 笔缺实际结算时间，暂不入账。战绩和已核对净额优先按北京实际结算日统计，缺失时依次用北京开球日、美东比赛日。</p>
  <p v-if="summary.missing_risk_count" class="alert alert--warn">缺投入 {{ summary.missing_risk_count }} 笔，净额 {{ yuan(summary.missing_risk_net) }} 已入账，未计入 ROI。</p>
</template>

<style scoped>
.readings { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); margin-top: 12px; }
.readings.compact { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.readings button { display: grid; align-content: start; gap: 6px; padding: 12px; text-align: right; border: 0; border-top: 1px solid var(--line); background: transparent; color: var(--text); overflow-wrap: anywhere; }
.readings button:hover { background: var(--cyan-soft); }
.readings span, .date-note { font-size: 13px; color: var(--text-2); }
.readings strong { font-size: clamp(20px, 2vw, 27px); }
.date-note { margin: 0; padding-top: 10px; border-top: 1px solid var(--line); line-height: 1.7; }
@media (max-width: 1000px) { .readings { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 700px) { .readings button { padding: 10px 5px; } }
@media (max-width: 359px) { .readings, .readings.compact { grid-template-columns: minmax(0, 1fr); } }
</style>
