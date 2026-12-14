<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'
import { traceOf } from '@/api/client'
import { getSpreadPilot } from '@/api/spreadPilot'
import EmptyState from '@/components/common/EmptyState.vue'
import TraceLink from '@/components/logs/TraceLink.vue'
import { percent, units } from '@/components/records/labels'
import type { SpreadPilotLedger } from '@/types/spreadPilot'

const ledger = shallowRef<SpreadPilotLedger | null>(null)
const loading = ref(true)
const error = ref<{ message: string; trace: string | null } | null>(null)
const summary = computed(() => ledger.value?.summary)
const coverage = computed(() => ledger.value?.freeze_coverage)
const settled = computed(() => summary.value?.counts.settled ?? 0)
/** 清单外的锁定记录：不进正式指标，但要说清有多少，否则用户以为没有。 */
const unplanned = computed(() => ledger.value?.diagnostics?.unplanned ?? 0)
/** 误差是分数，保留一位小数就够看。 */
function points(value: number | null | undefined) {
  return value == null ? '—' : value.toFixed(1)
}

async function load() {
  loading.value = true
  error.value = null
  try {
    ledger.value = await getSpreadPilot()
  } catch (cause) {
    ledger.value = null
    error.value = { message: cause instanceof Error ? cause.message : '无法读取试点台账。', trace: traceOf(cause) }
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <EmptyState v-if="error" title="试点台账读取失败" tone="warn">
    <p role="alert">{{ error.message }} <TraceLink v-if="error.trace" :id="error.trace" /></p>
    <template #actions><button type="button" class="btn" @click="load">重试</button></template>
  </EmptyState>
  <EmptyState v-else-if="loading" title="正在读取试点战绩"><p role="status">正在读全场让分试点的锁定与结算记录。</p></EmptyState>
  <template v-else-if="ledger && summary && coverage">
    <EmptyState v-if="!settled" title="试点台账还没有可统计的战绩">
      <p>台账里有 {{ summary.counts.locked }} 场正式锁定，还没结算出结果。锁定和结算都在<RouterLink to="/records/spread-pilot">全场让分试点</RouterLink>页完成。</p>
      <p class="score-hint">演示数据只用于看界面，不代表真实表现。</p>
      <template #actions><RouterLink class="btn btn--primary" to="/records/spread-pilot">去试点页</RouterLink></template>
    </EmptyState>
    <div class="metrics" :class="{ 'metrics--pending': !settled }">
      <article class="panel panel-pad">
        <span class="label">方向胜率</span>
        <strong class="num-display">{{ percent(summary.direction.win_rate_excluding_pushes) }}</strong>
        <p>{{ summary.direction.wins }} 赢 / {{ summary.direction.losses }} 输 · {{ summary.direction.pushes }} 走盘不计</p>
        <small>{{ summary.direction.settled_leans }} 场方向已结算</small>
      </article>
      <article class="panel panel-pad">
        <span class="label">模拟净盈亏</span>
        <strong class="num-display" :class="{ pos: (summary.simulation.net_units ?? 0) > 0, neg: (summary.simulation.net_units ?? 0) < 0 }">{{ summary.simulation.net_units == null ? '—' : units(summary.simulation.net_units) }}</strong>
        <p>单位 · 每场方向固定投入 1 单位</p>
        <small>收益率 {{ summary.simulation.return_on_staked_units == null ? '—' : percent(summary.simulation.return_on_staked_units) }}</small>
      </article>
      <article class="panel panel-pad">
        <span class="label">同场平均误差（分）</span>
        <strong class="num-display">{{ points(summary.paired_mae.method) }}</strong>
        <p>试点 vs 盘口 {{ points(summary.paired_mae.market) }}</p>
        <small>{{ summary.paired_mae.games }} 场同时有估计和盘口</small>
      </article>
      <article class="panel panel-pad">
        <span class="label">锁定覆盖率</span>
        <strong class="num-display">{{ percent(coverage.rate) }}</strong>
        <p>{{ coverage.frozen }} 场按时锁定 / {{ coverage.planned }} 场清单比赛</p>
        <small>清单外锁定 {{ unplanned }} 场只作诊断</small>
      </article>
    </div>
    <p class="score-note">
      正式样本 {{ settled }} 场已结算 · {{ summary.counts.pending }} 场待结算 · 观测到有方向 {{ summary.counts.lean }} 场（占锁定 {{ percent(summary.direction.lean_coverage_of_locked) }}）。
      <RouterLink to="/records/spread-pilot">查看台账明细 ↗</RouterLink>
    </p>
    <p v-if="settled > 0 && settled < 40" class="alert alert--warn score-warning">已结算样本还不到 40 场，比例容易上下跳；先按锁定流程攒样本，再据此改方法。</p>
  </template>
</template>

<style scoped>
.score-hint { color: var(--text-3); }
.score-note { margin: 14px 0 0; font-size: 12px; line-height: 1.8; color: var(--text-3); }
.score-note a { color: var(--text-1); text-decoration: underline; text-underline-offset: 3px; }
.score-warning { margin-top: 12px; }
.metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); border: 1px solid var(--line); border-radius: var(--radius-lg); background: linear-gradient(180deg, rgba(17, 25, 32, .86), rgba(11, 16, 21, .86)); box-shadow: inset 0 1px 0 rgba(200, 232, 238, .045); }
.metrics article.panel { min-width: 0; padding: 20px 22px 18px; border: 0; border-left: 1px solid var(--line); border-radius: 0; background: none; box-shadow: none; }
.metrics--pending { margin-top: 14px; }
.metrics article.panel:first-child { border-left: 0; }
.metrics strong { display: block; margin: 22px 0 20px; font-size: clamp(26px, 2.6vw, 34px); line-height: 1; }
.metrics p { margin: 0 0 4px; font-size: 12px; color: var(--text-2); }
.metrics small { font-size: 12px; color: var(--text-3); }
@media (max-width: 1100px) {
  .metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .metrics article.panel:nth-child(odd) { border-left: 0; }
  .metrics article.panel:nth-child(n + 3) { border-top: 1px solid var(--line); }
}
@media (max-width: 700px) {
  .metrics article.panel { padding: 16px 14px 14px; }
  .metrics strong { margin: 16px 0 14px; font-size: 26px; }
}
</style>
