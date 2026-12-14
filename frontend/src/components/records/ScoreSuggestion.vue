<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { getScoreAdvice, refreshLocalScores, type ScoreAdvice, type ScoreRefresh } from '@/api/scoring'
import type { BetRecord } from '@/types/wagers'
import { cashTime, fieldDisplay, statusLabel } from './wagerDisplay'

const props = defineProps<{ row: BetRecord }>()
const stateLabel = { pending: '待终场', manual: '需人工核对', ready: '可供核对', discrepancy: '存在差异' }
const fullGameOT = defineModel<boolean>('fullGameOt', { default: false })
const result = ref<ScoreAdvice>()
const report = ref<ScoreRefresh>()
const busy = ref<'refresh' | 'read' | null>(null)
const error = ref('')
let current: AbortController | undefined

async function load(refresh = false) {
  if (busy.value === 'refresh' || (refresh && busy.value)) return
  current?.abort()
  current = new AbortController()
  const { signal } = current
  result.value = undefined
  error.value = ''
  try {
    if (refresh) {
      busy.value = 'refresh'
      report.value = undefined
      const receipt = await refreshLocalScores(signal)
      if (signal.aborted) return
      report.value = receipt
    }
    busy.value = 'read'
    const data = await getScoreAdvice(props.row.id, fullGameOT.value, signal)
    if (signal.aborted) return
    if (data.revision !== props.row.revision) {
      error.value = '注单已更新，请刷新注单列表后重新核对。'
      return
    }
    result.value = data
  } catch (cause) {
    if (signal.aborted) return
    const prefix = busy.value === 'refresh' ? '赛程更新未确认，请先重读建议。' : '终场建议暂不可用。'
    error.value = prefix + (cause instanceof Error ? cause.message : '')
  } finally {
    if (!signal.aborted) busy.value = null
  }
}

// 按注单与版本重新挂载；只在本次核对中使用亲自确认的规则。
watch(fullGameOT, () => load(), { immediate: true })
onBeforeUnmount(() => current?.abort())
</script>

<template>
  <section class="suggestion" aria-label="终场核算建议" :aria-busy="!!busy" @input.stop @change.stop>
    <div class="row">
      <strong>终场核算建议</strong>
      <div role="status">
        <template v-if="busy">{{ busy === 'refresh' ? '正在读取本机赛程…' : '正在读取建议…' }}</template>
        <template v-else-if="result">
          <span class="num" v-if="result.away_score !== null && result.home_score !== null">客 {{ result.away_score }} : {{ result.home_score }} 主 · 赛果版本 {{ result.result_revision ?? '—' }}</span>
          <span v-if="result.status"> 建议{{ statusLabel[result.status] }} </span>
          <span class="tag" :class="{ 'tag--warn': result.state !== 'ready' }">{{ stateLabel[result.state] }}</span>
        </template>
      </div>
    </div>
    <p class="text-2 num">玩法 {{ fieldDisplay('market_type', row.market_type) }} · 方向 {{ fieldDisplay('side', row.side) }} · 盘口 {{ row.line ?? '—' }} · 赔率格式 {{ fieldDisplay('odds_format', row.odds_format) }}</p>
    <p v-if="result?.reason && !result.discrepancy" class="text-2">{{ result.reason }}</p>
    <label>
      <input type="checkbox" v-model="fullGameOT" :disabled="busy === 'refresh'" @keydown.enter.prevent />
      我确认本笔为标准全场含加时，非提前结算
    </label>
    <template v-if="result">
      <p v-if="result.status" class="num">
        理论净额 {{ result.calculated_net ?? '—' }} · 已核对净额 {{ result.actual_net ?? '—' }} · 差额（实际 − 理论）{{ result.difference ?? '—' }} {{ result.currency }}
      </p>
      <p v-if="result.discrepancy" class="alert alert--warn">{{ result.reason ?? '终场建议与原记录有差异，请人工复核。' }}原记录未改动。</p>
      <p v-if="result.source" class="text-2 num">来源 {{ result.source }} · 比赛 {{ result.source_id ?? '—' }} · 采集（北京）{{ cashTime(result.captured_at) }}</p>
    </template>
    <p v-if="error" role="alert" class="alert alert--warn">{{ error }}</p>
    <div class="row">
      <button type="button" class="btn" :disabled="!!busy" @click="load(true)">读取本机赛程</button>
      <button v-if="error" type="button" class="btn" @click="load()">重读建议</button>
      <span class="text-2">更新最新已存赛程的全部有效终场和档案评分，不改注单。</span>
    </div>
    <p v-if="report" role="status" class="num text-2">赛程采集（北京）{{ cashTime(report.captured_at) }} · 新增 {{ report.added }} · 修订 {{ report.revised }} · 撤回 {{ report.withdrawn }} · 未变 {{ report.unchanged }} · 跳过 {{ report.skipped }} · 新增评分 {{ report.scored }}</p>
  </section>
</template>

<style scoped>
.suggestion { display: grid; gap: 6px; margin-top: 12px; padding: 10px 0; border-block: 1px solid var(--line); overflow-wrap: anywhere; }
.suggestion p { margin: 0; }
.row, label { display: flex; align-items: center; gap: 6px 12px; }
.row { flex-wrap: wrap; }
label { min-height: 34px; cursor: pointer; }
input { flex: none; width: 16px; height: 16px; accent-color: var(--cyan); }
@media (max-width: 700px) {
  label, .btn { min-height: 44px; }
}
</style>
