<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { CandidateError, getCandidates, journalStates, proposeCandidate, type CandidateGroup, type CandidateReport } from '@/api/candidates'
import { reviewCategories, type ReviewMarket } from '@/api/review'
import { gameMarkets } from '@/api/timeline'
import { cashTime } from '@/components/records/wagerDisplay'
import EmptyState from '@/components/common/EmptyState.vue'
import CandidateEvidence from './CandidateEvidence.vue'
import CandidateJournal from './CandidateJournal.vue'

const journal = ref<InstanceType<typeof CandidateJournal>>()
function syncStatus(id: string, status: CandidateGroup['status']) {
  const current = report.value
  if (!current || saving.value) return
  if (!status) {
    report.value = { ...current, journal_available: false, groups: current.groups.map(row => ({ ...row, status: null })) }
    return
  }
  report.value = { ...current, groups: current.groups.map(row => row.hypothesis_id === id ? { ...row, status } : row) }
}

const route = useRoute()
const router = useRouter()
const choices = { '': '全部玩法', ...gameMarkets }
const market = computed(() => {
  const key = route.query.market
  return key === 'spread' || key === 'total' ? key : ''
})
const report = shallowRef<CandidateReport>()
const error = ref('')
const loading = ref(false)
const saving = ref(false)
const selected = ref('')
const actor = ref('')
const confirmed = ref(false)
const proposalError = ref('')
const blocked = ref(false)
const notice = ref('')
const actorField = ref<HTMLInputElement>()
const heading = ref<HTMLElement>()
let controller: AbortController | undefined
onBeforeUnmount(() => controller?.abort())
function change(value: ReviewMarket | '') {
  if (!saving.value && value !== market.value) void router.replace({ query: { ...route.query, market: value || undefined } })
}
function reset() {
  selected.value = actor.value = proposalError.value = notice.value = ''
  confirmed.value = blocked.value = false
}
async function load(focus = false) {
  if (saving.value) return
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  reset()
  loading.value = true
  error.value = ''
  report.value = undefined
  if (focus) heading.value?.focus()
  try {
    const result = await getCandidates(market.value, signal)
    if (!signal.aborted) report.value = result
  } catch (e) {
    if (!signal.aborted) error.value = e instanceof CandidateError ? e.message : '读取候选报告失败。'
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
watch(market, () => void load(), { immediate: true })
function eligible(group: CandidateGroup) {
  return report.value?.journal_available && group.hypothesis_id && group.status?.state === 'absent'
    && group.can_submit && !group.reasons.length && group.sample_n >= 2 && group.cases.some(item => item.role === 'support')
}
async function start(group: CandidateGroup) {
  if (!eligible(group) || !group.hypothesis_id || saving.value) return
  journal.value?.clear()
  reset()
  selected.value = group.hypothesis_id
  await nextTick()
  actorField.value?.focus()
}
async function cancel() {
  if (saving.value) return
  if (blocked.value) return load(true)
  const id = selected.value
  reset()
  await nextTick()
  document.getElementById(`proposal-${id}`)?.focus()
}
async function propose(group: CandidateGroup) {
  const id = group.hypothesis_id
  if (!id || selected.value !== id || !eligible(group) || !controller || saving.value || blocked.value || !confirmed.value || !actor.value.trim()) return
  const { signal } = controller
  const scope = market.value
  saving.value = true
  proposalError.value = ''
  try {
    const result = await proposeCandidate(id, actor.value, confirmed.value, signal)
    if (signal.aborted || !report.value) return
    report.value = { ...report.value, groups: report.value.groups.map(row => row === group ? { ...row, status: result.status, can_submit: false } : row) }
    notice.value = result.created ? '已向实验室提交候选提议。' : '此编号已有审核记录，未重复提议。'
    await nextTick()
    document.getElementById(`status-${id}`)?.focus()
  } catch (e) {
    if (signal.aborted) return
    const problem = e instanceof CandidateError ? e : new CandidateError('未收到回执。', 0, true)
    blocked.value = problem.uncertain || problem.status === 409
    proposalError.value = (problem.uncertain ? '提议结果未确认，请刷新报告核实。' : '') + problem.message
    confirmed.value = false
  } finally {
    saving.value = false
    if (!signal.aborted && market.value !== scope) void load()
  }
}
</script>

<template>
  <section class="candidates" aria-label="重复异常报告" :aria-busy="loading">
    <header>
      <h2 class="section-title" ref="heading" tabindex="-1">重复异常报告</h2>
      <div class="page-actions">
        <div class="seg" role="group" aria-label="候选玩法">
          <button v-for="(label, key) in choices" :key="key" type="button" :disabled="saving" :aria-pressed="key === market" @click="change(key)">{{ label }}</button>
        </div>
        <button type="button" class="btn" :disabled="loading || saving" @click="load()">刷新报告</button>
      </div>
    </header>
    <CandidateJournal v-if="!loading" ref="journal" :disabled="!!selected && !notice" @sync="syncStatus" />
    <p v-if="loading" role="status">正在读取候选报告…</p>
    <div v-else-if="error" role="alert" class="alert alert--bad">{{ error }} <button type="button" class="btn" @click="load(true)">重试</button></div>
    <template v-else-if="report">
      <p role="status">{{ choices[market] }} · {{ report.groups.length }} 组待复查问题 · 北京时间 {{ cashTime(report.as_of) }} 读取</p>
      <p v-if="!report.journal_available" class="alert alert--warn" role="alert">无法核实实验室审核簿，已暂停提议。可继续查看本机案例，恢复后请刷新报告。</p>
      <EmptyState v-if="!report.groups.length" :title="market ? '该玩法暂无候选问题' : '暂无待复查问题'">
        仅汇总已人工确认且填写原因假设的复盘。
        <template v-if="market" #actions><button class="btn" type="button" @click="change('')">清除筛选</button></template>
      </EmptyState>
      <div v-else class="panel panel-pad">
        <p>按玩法、分类和原因假设汇总。至少两场独立比赛且有方向失误才可提议。失误只支持复查，不能证明原因。</p>
        <article v-for="(group, index) in report.groups" :key="group.hypothesis_id ?? index">
          <header>
            <h3>{{ gameMarkets[group.market] }} · {{ reviewCategories[group.category] }} · 有效 {{ group.sample_n }} 场</h3>
            <span class="tag" :class="{ 'tag--warn': !group.status || group.status.state === 'withdrawn' }">{{ !group.hypothesis_id ? '证据不足' : group.status ? journalStates[group.status.state] : '状态不可核实' }}</span>
          </header>
          <strong>{{ group.statement || '未填写原因假设' }}</strong>
          <p>证伪条件 · {{ group.refutation || '—' }}</p>
          <CandidateEvidence :group="group" />
          <div v-if="group.hypothesis_id" class="page-actions">
            <p>假设编号 <code>{{ group.hypothesis_id }}</code></p>
            <button class="btn" type="button" :disabled="!!selected && !notice" :aria-label="`查看审核轨迹 ${group.statement}`"
              @click="journal?.lookup(group.hypothesis_id)">查看审核轨迹</button>
          </div>
          <p v-if="group.reasons.length">{{ group.reasons.join(' ') }}</p>
          <p v-if="notice && selected === group.hypothesis_id" :id="`status-${selected}`" tabindex="-1" role="status">{{ notice }}</p>
          <template v-if="eligible(group)">
            <button v-if="selected !== group.hypothesis_id" class="btn" type="button" :id="`proposal-${group.hypothesis_id}`"
              :disabled="saving" :aria-label="`提议候选 ${group.statement}`" @click="start(group)">提议候选</button>
            <form v-else :aria-busy="saving" @submit.prevent="propose(group)" @keydown.esc="cancel">
              <label>提议人（1 至 64 字，请勿填写敏感信息）
                <input :ref="el => actorField = el as HTMLInputElement" class="input" v-model="actor" maxlength="64" required autocomplete="off" :disabled="saving || blocked" @input="confirmed = false" />
              </label>
              <label><input type="checkbox" v-model="confirmed" required :disabled="saving || blocked" /> 已核对本组案例，同意将此假设提交实验室审核。提议不会直接发布。</label>
              <p v-if="proposalError" class="alert alert--bad" role="alert">{{ proposalError }}</p>
              <div class="page-actions">
                <button v-if="blocked" type="button" class="btn" @click="load(true)">刷新并核实</button>
                <button v-else type="submit" class="btn btn--primary" :disabled="saving || !actor.trim() || !confirmed">{{ saving ? '正在提交…' : '确认提议' }}</button>
                <button type="button" class="btn" :disabled="saving" @click="cancel">取消</button>
              </div>
            </form>
          </template>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
.candidates, article, form { display: grid; grid-template-columns: minmax(0, 1fr); justify-items: start; gap: 8px; }
.candidates { gap: 14px; justify-items: stretch; font-size: 13px; line-height: 1.7; color: var(--text-2); overflow-wrap: anywhere; }
article { margin-top: 16px; border-top: 1px solid var(--line); padding-top: 16px; }
header, .alert { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
header { width: 100%; justify-content: space-between; }
h2, h3, strong { color: var(--text); }
h3, p { margin: 0; }
h3 { font-size: 14px; }
article > *, form > * { min-width: 0; max-width: 100%; }
article > details { width: 100%; }
form { gap: 12px; margin-top: 4px; }
.input { display: block; margin-top: 6px; width: min(100%, 24rem); }
@media (max-width: 700px) {
  .panel-pad { padding: 14px; }
  button, .seg button, .input { min-height: 44px; }
}
</style>
