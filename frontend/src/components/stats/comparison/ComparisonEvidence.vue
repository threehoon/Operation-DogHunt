<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { ComparisonError, outcomes, relations, saveComparisonRule, type ComparisonRow, type RuleChange } from '@/api/comparison'
import { cashTime, fieldDisplay, statusLabel } from '@/components/records/wagerDisplay'

const props = defineProps<{ row: ComparisonRow }>()
const emit = defineEmits<{ refresh: [notice: string] }>()
const busy = defineModel<boolean>('busy', { required: true })
const checked = ref(false)
const error = ref('')
const conflict = ref(false)
const retry = shallowRef<RuleChange>()
const decisions = { recommend: '明确推荐', lean: '倾向', pass: '观望', insufficient: '资料不足', unrecognized: '未识别' }
const verdict = (result: ComparisonRow['ai_verdict']) => result ? statusLabel[result] : '—'
const controller = new AbortController()
onBeforeUnmount(() => controller.abort())
onBeforeRouteLeave(() => !busy.value)
onBeforeRouteUpdate(() => !busy.value)

let submitting = false
async function save() {
  if (submitting || busy.value || conflict.value || !checked.value) return
  if (!globalThis.crypto?.randomUUID) {
    error.value = '无法生成请求编号，请在安全的本机页面重试。'
    return
  }
  const { wager_id, revision, rule_confirmed } = props.row
  const change = retry.value ?? { wager_id, revision, confirmed: !rule_confirmed, client_request_id: crypto.randomUUID() }
  submitting = true
  busy.value = true
  error.value = ''
  try {
    const receipt = await saveComparisonRule(change, controller.signal)
    if (!controller.signal.aborted) emit('refresh', `注单 ${wager_id} 第 ${revision} 版${receipt.confirmed ? '已确认规则' : '已取消规则确认'}。`)
  } catch (e) {
    if (controller.signal.aborted) return
    conflict.value = e instanceof ComparisonError && e.stale
    retry.value = e instanceof ComparisonError && e.uncertain ? change : undefined
    error.value = e instanceof Error ? e.message : '规则更新失败。'
  } finally {
    submitting = false
    if (!controller.signal.aborted) busy.value = false
  }
}
</script>

<template>
  <section class="evidence num">
    <p>{{ relations[row.relation] }} · {{ outcomes[row.outcome] }} · 决策来源 {{ row.decision_source === 'unmarked' ? '未标记' : fieldDisplay('decision_source', row.decision_source) }}</p>
    <section v-if="row.reasons.length" class="reasons">
      <h4 class="section-title">排除原因</h4>
      <ul><li v-for="reason in row.reasons" :key="reason">{{ reason }}</li></ul>
    </section>
    <div class="pair">
      <section>
        <h4 class="section-title">参考判断</h4>
        <p v-if="!row.prediction_id">注单未关联判断。</p>
        <dl v-else>
          <dt>判断来源</dt><dd>{{ row.source === 'daily' ? '自主分析' : row.source === 'chat' ? '助手' : row.source ?? '—' }} · {{ row.engine === 'program' ? '程序' : row.engine === 'model' ? '模型' : '—' }}</dd>
          <dt>判断</dt><dd>{{ row.decision ? decisions[row.decision] : '—' }}</dd>
          <dt>玩法 / 方向</dt><dd>{{ fieldDisplay('market_type', row.ai_market) }} / {{ fieldDisplay('side', row.ai_side) }}</dd>
          <dt>盘口 / 公司</dt><dd>{{ row.ai_line ?? '—' }} / {{ row.book ?? '—' }}</dd>
          <dt>按终场复算</dt><dd>{{ verdict(row.ai_verdict) }}</dd>
          <dt>锁定（北京）</dt><dd>{{ cashTime(row.locked_at) }}</dd>
          <dt>标记（北京）</dt><dd>{{ cashTime(row.marked_at) }}</dd>
          <dt>判断编号</dt><dd>{{ row.prediction_id }}</dd>
        </dl>
      </section>
      <section>
        <h4 class="section-title">实际成交</h4>
        <dl>
          <dt>结算状态</dt><dd>{{ statusLabel[row.status] }}</dd>
          <dt>下注内容</dt><dd>{{ row.selection ?? '—' }}</dd>
          <dt>玩法 / 方向</dt><dd>{{ fieldDisplay('market_type', row.market) }} / {{ fieldDisplay('side', row.side) }}</dd>
          <dt>盘口 / 赔率</dt><dd>{{ row.line ?? '—' }} / {{ row.odds ?? '—' }}（{{ fieldDisplay('odds_format', row.odds_format) }}）</dd>
          <dt>按终场复算</dt><dd>{{ verdict(row.personal_verdict) }}</dd>
          <dt>成交（北京）</dt><dd>{{ cashTime(row.placed_at) }}</dd>
          <dt>金额</dt><dd>{{ row.stake ?? '—' }} {{ row.currency }} · {{ fieldDisplay('amount_basis', row.amount_basis) }}</dd>
          <dt>注单编号</dt><dd>{{ row.wager_id }}</dd>
        </dl>
      </section>
    </div>
    <p>终场（客 : 主） {{ row.away_score ?? '—' }} : {{ row.home_score ?? '—' }} · 比分版本 {{ row.result_revision ?? '—' }}</p>
    <form aria-labelledby="comparison-rule" method="post" action="/api/statistics/comparison/rule" :aria-busy="busy" @submit.prevent="save">
      <h4 id="comparison-rule" class="section-title">结算规则 · {{ row.rule_confirmed ? '已确认' : '未确认' }}</h4>
      <p>只对这笔注单第 {{ row.revision }} 版有效，订正后需重新确认。只影响严格对比，不改变结算或现金。</p>
      <label v-if="!conflict">
        <input v-model="checked" name="acknowledged" type="checkbox" required :disabled="busy || !!retry" />
        {{ row.rule_confirmed ? '取消本笔规则确认，将本笔移出严格对比' : '我确认本笔按标准全场（含加时）结算，且没有提前结算' }}
      </label>
      <p v-if="error" class="alert alert--bad" role="alert">{{ retry ? '保存结果未确认。' : '' }}{{ error }}</p>
      <div class="page-actions">
        <button v-if="!conflict" class="btn btn--primary" type="submit" :disabled="busy">{{ busy ? '保存中…' : retry ? '用原请求重试' : row.rule_confirmed ? '取消规则确认' : '确认本笔规则' }}</button>
        <button v-if="conflict || retry" class="btn" type="button" :disabled="busy" @click="emit('refresh', '请重新核对最新注单及规则状态。')">重读最新对比</button>
      </div>
    </form>
  </section>
</template>

<style scoped>
.evidence, form { display: grid; gap: 14px; font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
.pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; }
.pair section, form { border-top: 1px solid var(--line); padding-top: 14px; }
.reasons { color: var(--amber); }
p, ul, dl, dd { margin: 0; }
ul { padding-inline-start: 20px; }
dl { margin-top: 8px; display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 6px; }
dt, p { color: var(--text-2); }
dd { text-align: end; }
label { display: flex; align-items: center; min-height: 44px; gap: 10px; cursor: pointer; }
input { accent-color: var(--cyan); width: 18px; height: 18px; flex-shrink: 0; }
@media (max-width: 700px) { .pair { grid-template-columns: minmax(0, 1fr); } .btn { min-height: 44px; } }
</style>
