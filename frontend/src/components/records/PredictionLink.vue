<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { lookupPredictions, markReference, type Prediction } from '@/api/references'
import { cashTime, fieldChoices } from './wagerDisplay'

const props = defineProps<{ requestId?: string; predictionId?: string; placedAt?: string | null }>()
const decisions = { recommend: '明确推荐', lean: '倾向', pass: '观望', insufficient: '资料不足', unrecognized: '未识别' }
const exclusions: Record<string, string> = {
  postgame: '开赛后或赛后分析', explanation: '解释', hypothetical: '假设情景', other: '未明确要求判断',
  incomplete: '回答未完成', unrecognized: '未识别明确判断', rescheduled: '赛程已修订', stale_snapshot: '快照过期',
  late_source: '资料晚于判断', invalid_source_time: '资料时间异常', missing_quote: '缺少盘口',
  ambiguous_quote: '盘口不明确', line_mismatch: '盘口不一致',
}
const expanded = ref(false)
const rows = ref<Prediction[]>([])
const loading = ref(false)
const marking = ref('')
const error = ref('')
const controller = new AbortController()
onBeforeUnmount(() => controller.abort())

async function load() {
  if (loading.value || marking.value) return
  expanded.value = true
  loading.value = true
  error.value = ''
  rows.value = []
  try {
    rows.value = await lookupPredictions(props.requestId ? { request_id: props.requestId }
      : { prediction_id: props.predictionId ?? '' }, controller.signal)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取判断失败。'
  } finally {
    loading.value = false
  }
}

async function mark(row: Prediction) {
  if (!props.requestId || marking.value || row.marked_at || !row.eligible) return
  error.value = ''
  marking.value = row.id
  try {
    const result = await markReference(row, controller.signal)
    rows.value = rows.value.map(p => p.id === result.id ? result : p)
  } catch (cause) {
    error.value = `未确认标记。${cause instanceof Error ? cause.message : ''}可重新查询，重复标记保留首次时间。`
  } finally {
    marking.value = ''
  }
}

function label(p: Prediction) {
  return `${p.away_team} vs ${p.home_team} · ${p.engine === 'model' ? '模型' : '程序'} · ${fieldChoices.market_type[p.market]}`
}
</script>

<template>
  <section class="predictions" aria-label="判断档案">
    <div class="controls">
      <button type="button" class="btn btn--sm" :aria-expanded="expanded" @click="expanded ? expanded = false : load()">
        {{ expanded ? '收起判断' : requestId ? '查看本轮判断' : '回查参考判断' }}
      </button>
      <button v-if="expanded" type="button" class="btn btn--sm btn--quiet" :aria-disabled="loading || !!marking" @click="load">重新查询</button>
      <span v-if="requestId" class="text-2 num">调用编号 {{ requestId }}</span>
    </div>
    <div v-if="expanded" :aria-busy="loading">
      <p v-if="loading" role="status">正在读取本机档案…</p>
      <p v-else-if="error && !rows.length" class="alert alert--warn" role="alert">{{ error }}</p>
      <p v-else-if="!rows.length" role="status">本轮没有已存判断。</p>
      <p v-if="requestId && !loading" class="text-2">
        <template v-if="rows.length">标记参考只记录首次标记时间。登记已成交的注单，请点「记一笔」。</template>
        <template v-else>归档默认关闭。仍可在<RouterLink class="link" to="/records?create=1">注单记录中手填</RouterLink>。</template>
      </p>
      <article v-for="p in rows" :key="p.id">
        <strong>{{ label(p) }} · {{ decisions[p.decision] }}<template v-if="p.side"> {{ fieldChoices.side[p.side] }} {{ p.line ?? '—' }}</template></strong>
        <div class="text-2 num">美东 {{ p.game_date }} · 北京 {{ cashTime(p.locked_at) }} 锁定<template v-if="p.book"> · {{ p.book }}</template></div>
        <div class="text-2">判断编号 {{ p.id }}<template v-if="!requestId"> · 调用编号 {{ p.request_id }}</template></div>
        <div class="controls">
          <span v-if="p.first" class="tag">首次</span><span v-if="p.final" class="tag">最终</span>
          <span v-if="!p.eligible" class="warning">未纳入赛前判断 · {{ exclusions[p.exclusion ?? ''] ?? '无有效赛前记录' }}</span>
          <span v-if="p.marked_at" role="status">{{ p.marked_pregame ? '赛前已标记' : '非赛前标记' }} · 北京 {{ cashTime(p.marked_at) }}</span>
          <template v-if="requestId && p.eligible">
            <button v-if="!p.marked_at" type="button" class="btn btn--sm" :aria-disabled="!!marking" @click="mark(p)">{{ marking === p.id ? '标记中…' : '标记参考' }}<span class="sr-only"> {{ label(p) }}</span></button>
            <RouterLink class="btn btn--sm" :to="{ name: 'records', query: { create: '1', prediction_id: p.id } }">记一笔<span class="sr-only"> {{ label(p) }}</span></RouterLink>
          </template>
        </div>
        <template v-if="!requestId">
          <span v-if="!placedAt" class="warning">缺少成交时间，不参与严格对比。</span>
          <span v-else-if="Date.parse(p.locked_at) >= Date.parse(placedAt)" class="warning">判断未早于成交，不参与严格对比。</span>
        </template>
      </article>
      <p v-if="error && rows.length" class="alert alert--warn" role="alert">{{ error }}</p>
    </div>
  </section>
</template>

<style scoped>
.predictions { margin-top: 14px; font-size: 13px; line-height: 1.75; overflow-wrap: anywhere; }
.controls { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
article { padding-block: 10px; border-top: 1px solid var(--line); }
article .controls { margin-top: 6px; }
.warning { color: var(--amber); }
@media (max-width: 700px) { .controls .btn { min-height: 44px; } }
</style>
