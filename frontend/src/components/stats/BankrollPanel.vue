<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { BankrollError, getBankroll, saveBankroll } from '@/api/bankroll'
import type { Bankroll, BankrollChange, BankrollRequest, Thresholds } from '@/types/bankroll'
import SideDrawer from '@/components/common/SideDrawer.vue'
import { marketLabels, type StatFilter } from '@/types/statistics'
import { cashTime } from '@/components/records/wagerDisplay'
import { percent } from '@/components/records/labels'
import { scopeText, yuan } from './personal'

const props = defineProps<{ filter: StatFilter; refresh?: string }>()
const report = shallowRef<Bankroll>()
const ledger = computed(() => report.value?.ledger)
const market = ref('')
const loading = ref(false)
const failure = ref('')
let controller: AbortController | undefined
onBeforeUnmount(() => controller?.abort())
async function load() {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  const filter = props.filter
  loading.value = true
  failure.value = ''
  try {
    const result = await getBankroll(filter, signal)
    if (signal.aborted) return
    if (open.value && !locked.value && report.value?.revision !== result.revision) {
      conflict.value = true
      error.value = '资金账本已更新。请读取最新账本并对照草稿。'
    }
    report.value = result
    market.value = filter.market ? marketLabels[filter.market] : '全部玩法'
  } catch (error) {
    if (!signal.aborted) failure.value = error instanceof Error ? error.message : '账本读取失败。'
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
watch([() => JSON.stringify(props.filter), () => props.refresh], load, { immediate: true })

const titles = { limits: '设置风险提醒', enable: '开启资金账本', disable: '关闭资金账本', deposit: '记录转入', withdrawal: '记录转出' }
type Action = keyof typeof titles
const action = ref<Action>('limits')
const open = ref(false)
const saving = ref(false)
const composing = ref(false)
const pending = shallowRef<BankrollRequest>()
const verifyTransfer = ref('')
const heading = ref<HTMLElement>()
const feedback = ref<HTMLElement>()
const notice = ref('')
const error = ref('')
const conflict = ref(false)
const reviewed = ref(false)
const stale = computed(() => loading.value || !!failure.value)
const locked = computed(() => saving.value || !!pending.value)
const draft = ref({ count: '', risk: '', share: '', amount: '' })
const shareInput = (n: number | null) => n === null ? '' : String(Number((n * 100).toPrecision(14)))
function thresholdText(t: Thresholds) {
  return [t.daily_count && `单日 ${t.daily_count} 笔`, t.daily_risk && `单日风险额 ${yuan(t.daily_risk, false)}`,
    t.game_share && `单场占比 ${shareInput(t.game_share)}%`].filter(Boolean).join(' · ') || '未设置风险提醒'
}
function edit(mode: Action) {
  if (!report.value || stale.value || locked.value) return
  const t = report.value.thresholds
  draft.value = { count: String(t.daily_count ?? ''), risk: t.daily_risk ?? '', share: shareInput(t.game_share), amount: '' }
  error.value = notice.value = verifyTransfer.value = ''
  conflict.value = reviewed.value = composing.value = false
  action.value = mode
  open.value = true
}
const validAmount = (value: string, zero = false) => /^\d{1,12}(?:\.\d{1,2})?$/.test(value) && (zero || /[1-9]/.test(value))
function change(current: Bankroll): BankrollChange {
  const { count, risk, share, amount } = draft.value
  const mode = action.value
  if (mode === 'deposit' || mode === 'withdrawal') {
    if (!validAmount(amount)) throw new Error('请输入正数，整数最多 12 位，小数最多 2 位。')
    return { kind: mode, amount }
  }
  const settings = { kind: 'settings' as const, enabled: current.enabled, initial_balance: current.initial_balance, thresholds: current.thresholds }
  if (mode === 'limits') {
    if (count && (!/^\d+$/.test(count) || +count < 1 || +count > 100000)) throw new Error('单日笔数须为 1 至 100000 的整数。')
    if (risk && !validAmount(risk)) throw new Error('单日风险额须为正数，整数最多 12 位，小数最多 2 位。')
    if (share && (!/^\d+(?:\.\d+)?$/.test(share) || +share > 100 || +share / 100 <= 0)) throw new Error('单场占比须大于 0 且不超过 100。')
    settings.thresholds = { daily_count: count ? +count : null, daily_risk: risk || null, game_share: share ? +share / 100 : null }
  } else {
    settings.enabled = mode === 'enable'
    if (settings.enabled && settings.initial_balance === null) {
      if (!validAmount(amount, true)) throw new Error('初始余额不能为负，整数最多 12 位，小数最多 2 位。')
      settings.initial_balance = amount
    }
  }
  return settings
}
async function reload() {
  await load()
  if (stale.value) return
  if (verifyTransfer.value && ledger.value?.transfers.some(item => item.client_request_id === verifyTransfer.value)) {
    notice.value = `已在转账记录中核实请求 ${verifyTransfer.value}，无需再次提交。`
    verifyTransfer.value = ''
    open.value = false
    return
  }
  verifyTransfer.value = ''
  conflict.value = false
  reviewed.value = true
  error.value = ''
  await nextTick()
  feedback.value?.focus()
}
async function submit() {
  if (!report.value || saving.value || composing.value || conflict.value || (!pending.value && stale.value)) return
  saving.value = true
  error.value = ''
  let request = pending.value
  try {
    request ??= { ...change(report.value), revision: report.value.revision, client_request_id: crypto.randomUUID() }
    const receipt = await saveBankroll(request)
    pending.value = undefined
    open.value = false
    notice.value = `${titles[action.value]}成功。请求编号：${receipt.client_request_id}`
    await load()
  } catch (cause) {
    const api = cause instanceof BankrollError ? cause : null
    const message = cause instanceof Error ? cause.message : '请稍后重试。'
    if (api?.uncertain && request) {
      pending.value = request
      error.value = `保存结果未确认。${message} 请用原请求核实回执。`
    } else {
      if (pending.value && pending.value.kind !== 'settings') verifyTransfer.value = pending.value.client_request_id
      conflict.value = !!pending.value || api?.status === 409
      error.value = pending.value ? `${message} 请先对照最新账本核实请求 ${pending.value.client_request_id}，不要重复记账。` : message
      pending.value = undefined
    }
  } finally {
    saving.value = false
    await nextTick()
    if (open.value) feedback.value?.focus()
  }
}
</script>

<template>
  <section class="bank panel panel-pad num" :aria-busy="loading">
    <header>
      <h3 ref="heading" tabindex="-1" class="section-title">行为复盘 · 北京成交日 <small v-if="report">{{ scopeText(report.scope) }} · {{ market }}</small></h3>
      <button v-if="report" type="button" class="btn" aria-haspopup="dialog" :disabled="stale || locked" @click="edit('limits')">设置风险提醒</button>
    </header>
    <p v-if="notice" class="alert alert--ok" role="status">{{ notice }}</p>
    <p v-if="report" class="text-2">{{ thresholdText(report.thresholds) }}</p>
    <p v-if="loading" role="status">正在读取行为与账本…</p>
    <div v-if="failure" class="alert alert--bad" role="alert">{{ failure }} <button type="button" class="btn" @click="load">重试读取账本</button></div>
    <template v-if="report">
      <p v-if="loading || failure" role="status">显示上次读取结果：{{ cashTime(report.as_of) }}（北京）</p>
      <p v-if="report.missing_placed_count" class="alert alert--warn">缺实际成交时间 {{ report.missing_placed_count }} 笔，未归入成交日。</p>
      <div v-if="report.days.length" class="table-wrap" tabindex="0" role="region" aria-label="每日成交与风险提醒">
        <table class="table">
          <caption>单场集中度按同场最多笔数占当日笔数计算。任一日风险额不完整，不计算变化。</caption>
          <thead><tr><th scope="col">成交日</th><th scope="col" class="right">笔数</th><th scope="col" class="right">已知风险额</th><th scope="col" class="right">较上个成交日</th><th scope="col">最集中比赛</th><th scope="col" class="right">集中度</th><th scope="col">风险提醒</th></tr></thead>
          <tbody><tr v-for="day in report.days" :key="day.date">
            <th scope="row">{{ day.date }}</th><td class="right">{{ day.count }}</td>
            <td class="right">{{ yuan(day.risk, false) }}<small v-if="day.unknown_count">未知或非人民币 {{ day.unknown_count }} 笔</small></td>
            <td class="right">{{ yuan(day.change) }}</td><td>{{ day.top_game }}</td><td class="right">{{ percent(day.game_share) }}</td>
            <td :class="{ warning: day.alerts.length }">{{ day.alerts.join('、') || '—' }}</td>
          </tr></tbody>
        </table>
      </div>
      <p v-else>所选范围暂无已记录成交时间的注单。</p>
      <header class="account">
        <h3 class="section-title">资金账本 <small>{{ ledger ? '全部日期 · 全部玩法' : '未启用' }}</small></h3>
        <div class="page-actions">
          <template v-if="ledger">
            <button type="button" class="btn" aria-haspopup="dialog" :disabled="stale || locked" @click="edit('deposit')">记录转入</button>
            <button type="button" class="btn" aria-haspopup="dialog" :disabled="stale || locked" @click="edit('withdrawal')">记录转出</button>
          </template>
          <button type="button" class="btn" aria-haspopup="dialog" :disabled="stale || locked" @click="edit(ledger ? 'disable' : 'enable')">{{ ledger ? titles.disable : titles.enable }}</button>
        </div>
      </header>
      <p class="text-2">转入和转出只记入本机账本，不改变个人净盈亏或 ROI。</p>
      <template v-if="ledger">
        <dl>
          <div><dt>初始余额</dt><dd>{{ yuan(report.initial_balance, false) }}</dd></div>
          <div><dt>累计转入</dt><dd>{{ yuan(ledger.deposits, false) }}</dd></div>
          <div><dt>累计转出</dt><dd>{{ yuan(ledger.withdrawals, false) }}</dd></div>
          <div><dt>现金入账净额</dt><dd>{{ yuan(ledger.net) }}</dd></div>
          <div><dt>余额</dt><dd>{{ yuan(ledger.balance, false) }}</dd></div>
          <div><dt>已知待结算占用</dt><dd>{{ yuan(ledger.pending_risk, false) }}</dd></div>
          <div><dt>可用余额</dt><dd>{{ yuan(ledger.available, false) }}</dd></div>
        </dl>
        <p v-if="ledger.unconfirmed_count" class="warning">已结算中 {{ ledger.unconfirmed_count }} 笔未核对、缺净额或日期、或非人民币，余额和可用余额暂不可核算。</p>
        <p v-if="ledger.unknown_count" class="warning">待结算中 {{ ledger.unknown_count }} 笔风险未知或非人民币，无法计算可用余额。</p>
        <details><summary>转账记录（{{ ledger.transfers.length }} 笔）</summary>
          <p v-for="item in ledger.transfers" :key="item.client_request_id">{{ cashTime(item.created_at) }}（北京） · {{ item.kind === 'deposit' ? '转入' : '转出' }} {{ yuan(item.amount, false) }}<small>请求编号：{{ item.client_request_id }}</small></p>
        </details>
      </template>
    </template>
  </section>
  <SideDrawer v-if="report" v-model:open="open" :label="titles[action]" :dismiss-locked="locked" focus-close @returned="!$event && heading?.focus({ preventScroll: true })">
    <template #title><h2 id="bank-title" class="section-title">{{ titles[action] }}</h2></template>
    <form id="bank-form" method="post" action="/api/statistics/bankroll" autocomplete="off" aria-labelledby="bank-title"
      @submit.prevent="submit" @compositionstart="composing = true" @compositionend="composing = false">
      <div ref="feedback" tabindex="-1">
        <p v-if="error" class="alert alert--warn" role="alert">{{ error }}</p>
        <p v-if="pending">请求编号：{{ pending.client_request_id }}</p>
        <p v-if="failure" role="alert">{{ failure }}</p>
        <p v-if="reviewed" role="status">已保留草稿，请比对最新结果：{{ thresholdText(report.thresholds) }}；账本{{ ledger ? `余额 ${yuan(ledger.balance, false)}，转入 ${yuan(ledger.deposits, false)}，转出 ${yuan(ledger.withdrawals, false)}` : '未启用' }}。</p>
      </div>
      <fieldset :disabled="locked">
        <template v-if="action === 'limits'">
          <legend>达到以下任一数值时提醒，留空关闭该项。提醒不受账本开关影响。</legend>
          <label>单日成交笔数（1–100000）<input v-model.trim="draft.count" name="daily_count" inputmode="numeric" class="input num" /></label>
          <label>单日已知风险额（元）<input v-model.trim="draft.risk" name="daily_risk" inputmode="decimal" class="input num" /></label>
          <label>单场成交笔数占比（%）<input v-model.trim="draft.share" name="game_share" inputmode="decimal" class="input num" /></label>
        </template>
        <template v-else-if="action === 'enable'">
          <legend>初始余额会加上全部历史现金入账净额。开启后初始余额固定，不能修改。</legend>
          <label v-if="report.initial_balance === null">初始余额（元，必填，可为 0）<input v-model.trim="draft.amount" name="initial_balance" required inputmode="decimal" class="input num" /></label>
          <p v-else>沿用初始余额 {{ yuan(report.initial_balance, false) }} 和全部转账记录。</p>
        </template>
        <legend v-else-if="action === 'disable'">关闭后保留初始余额和转账记录，不影响风险提醒、净盈亏或 ROI。</legend>
        <template v-else>
          <legend>仅记录已发生的转账，不会划转真实资金。确认前请核对方向和金额。</legend>
          <label>{{ action === 'deposit' ? '转入' : '转出' }}金额（元，必填）<input v-model.trim="draft.amount" name="amount" required inputmode="decimal" class="input num" /></label>
          <p v-if="!ledger" role="alert">资金账本已关闭，请取消后重新开启。</p>
        </template>
      </fieldset>
    </form>
    <template #footer>
      <button type="button" class="btn" :disabled="locked" @click="open = false">取消</button>
      <button v-if="!pending && (conflict || failure)" type="button" class="btn" :disabled="loading" @click="reload">读取最新账本</button>
      <button v-else type="submit" form="bank-form" class="btn btn--primary" :disabled="saving || (!pending && (loading || (!ledger && (action === 'deposit' || action === 'withdrawal'))))">
        {{ saving ? '保存中…' : pending ? '用原请求核实回执' : action === 'limits' ? '保存提醒' : `确认${titles[action]}` }}
      </button>
    </template>
  </SideDrawer>
</template>

<style scoped>
.bank { min-width: 0; overflow-wrap: anywhere; font-size: 13px; line-height: 1.7; }
header, .section-title, .alert { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
header { justify-content: space-between; }
.account { margin-top: 20px; padding-top: 16px; border-top: 1px solid var(--line); }
.table-wrap { max-height: 26rem; margin-block: 12px; }
caption { color: var(--text-2); text-align: left; }
td { min-width: 7rem; }
.warning { color: var(--amber); }
dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr)); gap: 12px 18px; }
dl div { text-align: right; }
dt, small { display: block; color: var(--text-2); }
dd { margin: 0; font-size: 16px; }
summary { cursor: pointer; padding-block: 10px; }
form { line-height: 1.7; font-size: 14px; overflow-wrap: anywhere; }
fieldset { min-width: 0; padding: 0; border: none; margin: 0; }
legend { padding: 0; color: var(--text-2); }
label { display: grid; gap: 6px; margin-block-start: 16px; }
.input { min-width: 0; width: 100%; font-size: 1rem; }
.btn { white-space: normal; height: auto; min-height: 34px; }
@media (max-width: 700px) {
  .bank { padding: 16px; }
  .btn, .input { min-height: 44px; }
  dl div { display: flex; justify-content: space-between; gap: 8px; }
}
</style>
