<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { gameMarkets, gameSources, type Timeline } from '@/api/timeline'
import { engines } from '@/api/evaluation'
import { getReviews, matchesReview, reviewCategories, ReviewError, reviewFields, reviewStatuses, saveReview,
  type Review, type ReviewDraft, type ReviewMarket, type ReviewReport, type ReviewRequest, type ReviewText } from '@/api/review'
import { cashTime, fieldDisplay } from '@/components/records/wagerDisplay'
import { reason, verdicts } from '../evaluation/evidence'
import ReviewHistory from './ReviewHistory.vue'

const props = defineProps<{ report: Timeline }>()
const route = useRoute()
const market = ref<ReviewMarket>('spread')
const data = shallowRef<ReviewReport>()
const pending = shallowRef<ReviewRequest>()
const loading = ref(false)
const saving = ref(false)
const readError = ref('')
const error = ref('')
const notice = ref('')
const feedback = ref<HTMLElement>()
const compare = ref(false)
const composing = ref(false)
const proof = ['support', 'counterexample', 'unknowns'] as const
const fields = Object.keys(reviewFields) as (keyof ReviewText)[]
function fill(row?: Review): ReviewDraft {
  const item: ReviewDraft = { category: row?.category ?? 'unknown', evidence_ids: row?.evidence_ids.slice() ?? [],
    fact_note: null, hypothesis: null, support: null, counterexample: null, unknowns: null, conclusion: null }
  for (const key of fields) item[key] = row?.[key] ?? null
  return item
}
const draft = ref(fill())
const cache = new Map<ReviewMarket, { draft: ReviewDraft; base: ReviewReport; compare: boolean }>()
const outdated = computed(() => draft.value.evidence_ids.filter(id => !data.value?.facts.predictions.some(p => p.id === id)))
const timelineIds = computed(() => new Set(props.report.events.flatMap(e => e.kind === 'prediction' && e.market === market.value ? [e.prediction_id] : [])))
const locked = computed(() => loading.value || saving.value || !!pending.value)
function locate(id: string) {
  const row = document.getElementById(`judgment-${id}`)
  row?.focus({ preventScroll: true })
  row?.scrollIntoView({ block: 'center' })
}
function saved(row: Review) {
  notice.value = `已保存${gameMarkets[row.market]}复盘第 ${row.version} 版（${reviewStatuses[row.status]}）。`
  error.value = ''
  pending.value = undefined
  compare.value = false
  cache.delete(row.market)
}
let controller: AbortController | undefined
let disposed = false
onBeforeUnmount(() => {
  disposed = true
  controller?.abort()
})
async function load() {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  const { game_id, game_revision } = props.report.game
  loading.value = true
  readError.value = ''
  try {
    const result = await getReviews({ game_id, game_revision, market: market.value }, signal)
    if (signal.aborted) return
    const attempt = pending.value
    if (attempt) {
      const receipt = result.history.find(row => matchesReview(row, attempt))
      if (receipt) saved(receipt)
      else if (cache.get(result.market)?.compare) pending.value = undefined
      else error.value = '暂未找到这次请求的回执。请按原请求重试，不要重新录入。'
    }
    const previous = cache.get(result.market)
    if (!pending.value) {
      draft.value = previous?.draft ?? fill(result.history[0])
      compare.value = previous ? previous.compare || previous.base.version !== result.version || previous.base.evidence_hash !== result.evidence_hash
        : !!result.history.length && result.history[0].evidence_hash !== result.evidence_hash
    }
    data.value = result
  } catch (e) {
    if (!signal.aborted) readError.value = e instanceof Error ? e.message : '读取失败。'
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
function switchMarket(value: ReviewMarket) {
  if (locked.value || value === market.value) return
  if (data.value) cache.set(market.value, { draft: draft.value, base: data.value, compare: compare.value })
  market.value = value
  data.value = undefined
  notice.value = error.value = ''
  void load()
}
watch(() => props.report, report => {
  const selected = report.events.find(e => e.kind === 'prediction' && e.prediction_id === report.prediction_id)
  market.value = selected?.kind === 'prediction' ? selected.market : route.query.market === 'total' ? 'total' : 'spread'
  cache.clear()
  data.value = pending.value = undefined
  compare.value = saving.value = false
  notice.value = error.value = ''
  void load()
}, { immediate: true })
async function submit(status: ReviewRequest['status']) {
  const base = data.value
  if (!base || saving.value || loading.value || composing.value) return
  const retry = pending.value
  if (!retry && (!base.can_save || compare.value || readError.value || outdated.value.length)) return
  error.value = notice.value = ''
  const content = { ...draft.value, evidence_ids: draft.value.evidence_ids.slice() }
  for (const key of fields) content[key] = content[key]?.trim() || null
  if (!retry && !fields.some(key => content[key])) error.value = '请至少填写一项备注。'
  else if (!retry && content.hypothesis && proof.some(key => !content[key])) error.value = '提出假设时请填写支持证据、反例和未知项。没有资料时可写“未知”。'
  if (error.value) {
    await nextTick()
    feedback.value?.focus()
    return
  }
  const { game_id, game_revision, market, version, evidence_hash } = base
  const body = retry ?? { ...content, game_id, game_revision, market, expected_version: version, evidence_hash,
    status, client_request_id: crypto.randomUUID() }
  const report = props.report
  saving.value = true
  if (!retry) cache.delete(market)
  try {
    const receipt = await saveReview(body)
    if (disposed || report !== props.report) return
    saved(receipt)
    data.value = { ...base, version: receipt.version, history: [receipt, ...base.history] }
    await load()
  } catch (e) {
    if (disposed || report !== props.report) return
    const api = e instanceof ReviewError ? e : undefined
    error.value = api?.message ?? '未收到保存回执。'
    if (!api || api.uncertain) {
      pending.value = body
    } else if (retry || api.status === 409) {
      cache.set(market, { draft: draft.value, base, compare: true })
      await load()
    }
  } finally {
    if (report === props.report) {
      saving.value = false
      await nextTick()
      feedback.value?.focus()
    }
  }
}
</script>

<template>
  <section class="panel panel-pad notes" aria-label="人工复盘" :aria-busy="loading || saving">
    <header>
      <h3 class="section-title">人工复盘</h3>
      <div class="seg" role="group" aria-label="复盘玩法">
        <button v-for="(label, key) in gameMarkets" :key="key" type="button" :disabled="locked" :aria-pressed="market === key" @click="switchMarket(key)">{{ label }}</button>
      </div>
    </header>
    <p v-if="loading" role="status">正在读取{{ gameMarkets[market] }}复盘…</p>
    <p v-if="readError" role="alert" class="alert alert--warn">{{ readError }} <button type="button" class="btn" @click="load">重试读取</button></p>
    <template v-if="data">
      <p v-if="readError">仅显示上次读取的{{ gameMarkets[market] }}复盘（第 {{ data.version }} 版）。</p>
      <p v-if="!data.can_save" class="warning">{{ data.reason ?? '当前仅可查看。' }}</p>
      <form method="post" action="/api/statistics/reviews" aria-label="单场人工复盘" @submit.prevent="submit('draft')"
        @compositionstart="composing = true" @compositionend="composing = false" @input="error = notice = ''">
        <fieldset :disabled="locked || !!readError || !data.can_save">
          <legend>客观事实 · {{ gameMarkets[market] }}</legend>
          <p class="num">客 {{ data.facts.away_team }} {{ data.facts.away_score ?? '—' }} : {{ data.facts.home_score ?? '—' }} {{ data.facts.home_team }} 主 · 比分第 {{ data.facts.result_revision ?? '—' }} 版</p>
          <p v-if="data.facts.predictions.length">引用赛前判断（可选，已选 {{ draft.evidence_ids.length }} / 32）</p>
          <p v-else>暂无可引用的赛前判断。</p>
          <div v-for="p in data.facts.predictions" :key="p.id" class="line">
            <label class="check"><input v-model="draft.evidence_ids" type="checkbox" name="evidence_ids" :value="p.id" :disabled="draft.evidence_ids.length >= 32 && !draft.evidence_ids.includes(p.id)" />
              {{ cashTime(p.locked_at) }}（北京） · {{ gameSources[p.source] }} · {{ engines[p.engine] }} · {{ reason(p.decision) }} · {{ fieldDisplay('side', p.side) }} {{ p.line ?? '—' }} · 评分 {{ p.verdict ? verdicts[p.verdict] : '—' }}
            </label>
            <button v-if="timelineIds.has(p.prediction_id)" class="btn" type="button" @click="locate(p.prediction_id)">定位时间线判断</button>
          </div>
          <p v-if="outdated.length" class="warning">{{ outdated.length }} 条判断已不可用。<button type="button" class="btn" @click="draft.evidence_ids = draft.evidence_ids.filter(id => !outdated.includes(id))">移除失效引用</button></p>
          <template v-if="data.can_save || compare || pending">
            <p>至少填写一项，每项最多 500 字。只保存本场复盘，不调用模型或发布记忆。</p>
            <div class="columns">
              <label>事实备注<textarea v-model="draft.fact_note" name="fact_note" class="input" rows="4" maxlength="500" /></label>
              <label>原因假设<textarea v-model="draft.hypothesis" name="hypothesis" class="input" rows="4" maxlength="500" /></label>
              <label>人工结论<textarea v-model="draft.conclusion" name="conclusion" class="input" rows="4" maxlength="500" /></label>
            </div>
            <p>填写假设时，以下三项必填。资料不明可写“未知”。</p>
            <div class="columns">
              <label v-for="key in proof" :key="key">{{ reviewFields[key] }}<textarea v-model="draft[key]" class="input" :name="key" rows="3" :required="!!draft.hypothesis?.trim()" maxlength="500" /></label>
            </div>
            <label>问题分类<select v-model="draft.category" class="select" name="category">
              <option v-for="(label, key) in reviewCategories" :key="key" :value="key">{{ label }}</option>
            </select></label>
            <p v-if="data.history[0]?.status === 'confirmed'">保存新草稿后，本场当前状态将改为草稿，原确认版保留在历史中。</p>
            <div v-if="!pending" class="actions">
              <button type="submit" class="btn" :disabled="compare || !!outdated.length">保存草稿</button>
              <button type="button" class="btn btn--primary" :disabled="compare || !!outdated.length" @click="submit('confirmed')">确认复盘</button>
            </div>
          </template>
        </fieldset>
      </form>
      <div ref="feedback" tabindex="-1">
        <p v-if="saving || notice" role="status">{{ saving ? '正在保存复盘…' : notice }}</p>
        <p v-if="error" role="alert" class="alert alert--warn">{{ error }}</p>
        <div v-if="pending" class="actions">
          <p>保存结果未确认。请求编号 {{ pending.client_request_id }}</p>
          <button type="button" class="btn" :disabled="saving || loading" @click="load">查询保存记录</button>
          <button type="button" class="btn" :disabled="saving || loading" @click="submit(pending.status)">用原请求重试</button>
        </div>
        <label v-if="compare && data.can_save && !readError" class="check warning"><input type="checkbox" :disabled="locked" @change="compare = false; error = ''" />已核对最新事实和复盘历史，继续编辑当前内容</label>
      </div>
      <ReviewHistory :history="data.history" :evidence-hash="data.evidence_hash" :compare="compare" />
    </template>
  </section>
</template>

<style scoped>
.notes { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; font-size: 13px; line-height: 1.7; color: var(--text-2); overflow-wrap: anywhere; }
header, .line, .actions, .check { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px; }
header, .line { justify-content: space-between; }
p { margin: 4px 0; }
fieldset { min-width: 0; margin: 0; padding: 8px 0 0; border: 0; border-top: 1px solid var(--line); }
legend { padding-inline: 0 12px; color: var(--text); font-weight: 600; font-size: 14px; }
label:not(.check) { display: grid; min-width: 0; gap: 6px; }
.line { padding-block: 6px; border-bottom: 1px solid var(--line); }
.check { cursor: pointer; flex-wrap: nowrap; min-width: 0; }
input[type='checkbox'] { accent-color: var(--cyan); flex: none; }
.columns { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 14rem), 1fr)); gap: 12px; margin-block: 8px 14px; }
textarea.input { width: 100%; height: auto; padding: 8px 10px; font: inherit; resize: vertical; }
.select { justify-self: start; }
.actions { margin-top: 12px; }
.warning { color: var(--amber); }
@media (max-width: 700px) {
  .columns { grid-template-columns: minmax(0, 1fr); }
  .btn, .seg button, .check, .select { min-height: 44px; }
  textarea.input, .select { font-size: 1rem; }
}
</style>
