<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { readWager, reconcile, WagerApiError } from '@/api/wagers'
import SideDrawer from '@/components/common/SideDrawer.vue'
import ScoreRefresh from '@/components/stats/ScoreRefresh.vue'
import ScoreSuggestion from './ScoreSuggestion.vue'
import type { BetRecord, ReconcileInput, ReconcileReceipt, ReconcileRequest } from '@/types/wagers'
import { beijingInput, cashTime, fieldDisplay, statusLabel, wagerAmount, wagerMatch } from './wagerDisplay'

const open = defineModel<boolean>('open', { required: true })
const props = defineProps<{ rows: BetRecord[]; revoke: boolean }>()
const emit = defineEmits<{ saved: [message: string]; returned: [restored: boolean] }>()
function draft(row: BetRecord) {
  const prior = row.reconciliation
  return { row, fullGameOt: false, status: row.status === 'pending' ? '' as const : row.status,
    net: prior?.actual_net ?? '', risk: prior?.risk_amount ?? '', settled: beijingInput(prior?.actual_settled_at ?? null), reason: '' }
}
const drafts = ref<ReturnType<typeof draft>[]>([])
const sharedReason = ref('')
function applySharedReason() {
  for (const item of drafts.value) item.reason = sharedReason.value
  invalidate()
}
function savedMessage(result: ReconcileReceipt): string {
  if (props.revoke) return '已撤销核对，保留战绩，不再计入已核对净额或现金统计。'
  const confirmed = result.items.filter(item => item.actual_net !== null && item.currency === 'CNY')
  const included = confirmed.filter(item => item.actual_settled_at !== null).length
  return `已核对 ${result.count} 笔注单，其中 ${confirmed.length} 笔计入人民币净额，${included} 笔现金已入账。`
}
const title = computed(() => props.revoke ? '撤销核对' : drafts.value.length > 1 ? '批量核对' : drafts.value[0]?.row.reconciliation ? '订正核对' : '核对结算')
const preview = ref<ReconcileReceipt>()
const request = ref<ReconcileRequest>()
const busy = ref(false)
const conflict = ref(false)
const uncertain = ref(false)
const reviewed = ref(false)
const error = ref('')
const feedback = ref<HTMLElement>()
const composing = ref(false)
const dates = computed(() => [...new Set(drafts.value.map(item => item.row.game.game_date))].sort().join('、'))
const blocked = computed(() => {
  if (!preview.value) return ''
  if (drafts.value.length > 1 && preview.value.items.some(item => item.discrepancy)) return '存在差异，请返回列表逐笔核对。'
  if (drafts.value.length > 1 && preview.value.total_net === null) return '合计不明确。请补齐净额或按同一币种分批核对。'
  if (preview.value.items.some(item => item.discrepancy && !item.reason)) return '请填写差异理由并重新预览。'
  return ''
})
function invalidate() {
  preview.value = undefined
  request.value = undefined
  error.value = ''
}
watch(open, value => {
  if (!value) return
  drafts.value = props.rows.map(draft)
  sharedReason.value = ''
  conflict.value = reviewed.value = uncertain.value = composing.value = false
  invalidate()
})
function toInput(item: ReturnType<typeof draft>): ReconcileInput {
  const { row, net, risk, status, settled, reason } = item
  const base = { id: row.id, revision: row.revision, reason: reason.trim() || null }
  if (props.revoke) return { ...base, action: 'revoke' }
  if (!status) throw new Error('请选择结算结果。')
  const original = row.reconciliation?.actual_settled_at ?? null
  const instant = settled === beijingInput(original) ? original : settled ? `${settled}+08:00` : null
  return { ...base, full_game_ot: item.fullGameOt, action: 'confirm', status, actual_net: net.trim() || null, risk_amount: risk.trim() || null,
    actual_settled_at: instant }
}
async function reload() {
  if (busy.value) return
  busy.value = true
  try {
    const latest = await Promise.all(drafts.value.map(item => readWager(item.row.id)))
    latest.forEach((row, index) => { drafts.value[index].row = row; drafts.value[index].fullGameOt = false })
    reviewed.value = true
    conflict.value = false
    invalidate()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取失败，请重试。'
  } finally {
    busy.value = false
    await nextTick()
    feedback.value?.focus()
  }
}
async function submit(commit: boolean) {
  if (busy.value || conflict.value || composing.value || (!commit && uncertain.value) || (commit && (!request.value || blocked.value))) return
  busy.value = true
  error.value = ''
  try {
    if (!commit) {
      invalidate()
      const body: ReconcileRequest = { mode: 'preview', client_request_id: crypto.randomUUID(), items: drafts.value.map(toInput) }
      preview.value = await reconcile(body)
      request.value = { ...body, mode: 'commit' }
    } else if (request.value) {
      const result = await reconcile(request.value)
      uncertain.value = false
      open.value = false
      emit('saved', savedMessage(result))
    }
  } catch (cause) {
    const api = cause instanceof WagerApiError ? cause : null
    const message = cause instanceof Error ? cause.message : '请稍后重试。'
    if (commit && (!api || api.outcomeUnknown)) {
      uncertain.value = true
      error.value = `核对结果未确认。${message} 请用原请求核实回执。`
    } else {
      const previousUnknown = uncertain.value
      uncertain.value = false
      conflict.value = previousUnknown || api?.code === 'revision_conflict' || api?.code === 'idempotency_conflict'
      invalidate()
      error.value = `${message}${conflict.value ? ' 请读取最新记录并核对当前草稿。' : ''}`
    }
  } finally {
    busy.value = false
    await nextTick()
    if (open.value) feedback.value?.focus()
  }
}
</script>

<template>
  <SideDrawer v-model:open="open" :label="title" wide focus-close :dismiss-locked="busy || uncertain" @returned="emit('returned', $event)">
    <template #title><h2 class="section-title">{{ title }}</h2></template>
    <div ref="feedback" tabindex="-1" class="feedback">
      <p v-if="error" class="alert alert--warn" role="alert">{{ error }}</p>
      <button v-if="conflict" class="btn" :disabled="busy" @click="reload">读取最新记录</button>
      <p v-if="reviewed" role="status">已读取最新记录，草稿仍保留。请与服务器记录比对后再预览。</p>
      <p v-if="revoke" class="alert alert--warn">撤销后，保留战绩和核对历史，不再计入已核对净额或现金统计。</p>
      <p v-else class="text-2">净额不含返还本金。核对后汇总人民币净额，填写实际结算时间后才计入现金统计。未确认风险额不计 ROI。</p>
      <ScoreRefresh v-if="open && !revoke && drafts.length > 1 && !uncertain" :disabled="busy" @busy="busy = $event" @refreshed="invalidate" />
      <p v-if="preview" class="num" role="status">美东比赛日 {{ dates }} · {{ preview.count }} 笔<span v-if="!revoke"> · 实际净额合计 {{ preview.total_net ?? '—' }} {{ preview.currency }}</span></p>
      <p v-if="blocked" class="alert alert--warn" role="alert">{{ blocked }}</p>
    </div>
    <form id="cash-form" @submit.prevent="submit(false)" @compositionstart="composing = true" @compositionend="composing = false" @input="invalidate" @change="invalidate">
      <label v-if="!revoke && drafts.length > 1" class="shared-reason">本批统一理由（可选）<input v-model="sharedReason" class="input" maxlength="500" placeholder="填写后应用到本批每一笔，也可在下方逐笔修改" @input="applySharedReason" /></label>
      <fieldset v-for="(item, i) in drafts" :key="item.row.id" :disabled="busy || uncertain">
        <legend>{{ i + 1 }}. {{ wagerMatch(item.row.game) }} · {{ item.row.game.game_date }}（美东）</legend>
        <p class="text-2">{{ item.row.selection ?? item.row.market ?? '下注内容未填写' }} · {{ statusLabel[item.row.status] }} · {{ wagerAmount(item.row) }}（{{ fieldDisplay('amount_basis', item.row.amount_basis) }}） · 赔率 {{ item.row.odds ?? '—' }}</p>
        <small>注单 {{ item.row.id }} · 版本 {{ item.row.revision }}</small>
        <p v-if="item.row.reconciliation" class="num">已核对净额 {{ item.row.reconciliation.actual_net ?? '—' }} · 风险额 {{ item.row.reconciliation.risk_amount ?? '—' }} · 结算（北京）{{ cashTime(item.row.reconciliation.actual_settled_at) }}</p>
        <ScoreSuggestion v-if="open && !revoke && drafts.length === 1" :key="item.row.revision" :row="item.row" v-model:full-game-ot="item.fullGameOt" @update:full-game-ot="invalidate" />
        <label v-else-if="!revoke"><input type="checkbox" v-model="item.fullGameOt" /> 确认本笔为标准全场含加时，非提前结算</label>
        <div class="fields">
          <template v-if="!revoke">
            <label>结算结果<select v-model="item.status" class="select" required><option value="">请选择</option><option value="win">赢</option><option value="loss">输</option><option value="push">走盘</option><option value="void">作废</option></select></label>
            <label>实际结算时间（北京）<input v-model="item.settled" type="datetime-local" step="any" class="input num" /></label>
            <label>实际净额<input v-model="item.net" class="input num" type="text" placeholder="未填写不计盈亏" /></label>
            <label>确认风险额<input v-model="item.risk" class="input num" type="text" inputmode="decimal" placeholder="可不填" /></label>
          </template>
          <label class="reason">{{ revoke ? '撤销理由' : '差异或订正理由' }}<input v-model="item.reason" class="input" maxlength="500" :required="revoke || !!item.row.reconciliation" /></label>
        </div>
        <template v-if="preview && !revoke">
          <p v-if="preview.items[i].score_status">终场核算为{{ statusLabel[preview.items[i].score_status!] }}</p>
          <p v-if="preview.items[i].score_warning" class="alert alert--warn">{{ preview.items[i].score_warning }}</p>
          <p class="num">按填写结果计算净额 {{ preview.items[i].calculated_net ?? '—' }} · 程序风险额 {{ preview.items[i].calculated_risk ?? '—' }} · 差额 {{ preview.items[i].difference ?? '—' }} <span v-if="preview.items[i].discrepancy" class="tag tag--warn">存在差异</span></p>
          <p v-if="!item.net.trim()" class="alert alert--warn">尚未填写实际净额，本次只确认结果，不计现金。</p>
          <button v-if="preview.items[i].calculated_net !== null || preview.items[i].calculated_risk !== null" type="button" class="btn" @click="item.net = preview.items[i].calculated_net ?? item.net; item.risk = preview.items[i].calculated_risk ?? item.risk; invalidate()">填入程序核算值</button>
        </template>
      </fieldset>
    </form>
    <template #footer>
      <button class="btn" :disabled="busy || uncertain" @click="open = false">取消</button>
      <button v-if="preview && !blocked" class="btn btn--primary" :disabled="busy" @click="submit(true)">{{ busy ? '提交中…' : uncertain ? '用原请求核实回执' : revoke ? '确认撤销' : '确认核对' }}</button>
      <button v-else form="cash-form" type="submit" class="btn btn--primary" :disabled="busy || conflict">{{ busy ? '读取中…' : revoke ? '预览撤销' : '预览核对' }}</button>
    </template>
  </SideDrawer>
</template>

<style scoped>
.feedback, fieldset { overflow-wrap: anywhere; font-size: 13px; line-height: 1.7; }
.shared-reason { margin-top: 14px; }
fieldset { min-width: 0; margin: 20px 0 0; border: 0; border-top: 1px solid var(--line); padding: 0; }
legend { font-size: 15px; font-weight: 600; padding: 0 8px 0 0; }
small { color: var(--text-2); }
.fields { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 12px; margin: 14px 0; }
label { display: grid; gap: 6px; min-width: 0; color: var(--text-2); }
.reason { grid-column: 1/-1; }
.input, .select { min-width: 0; width: 100%; min-height: 36px; }
@media (max-width: 700px) {
  .fields { grid-template-columns: minmax(0,1fr); }
  .input, .select { min-height: 44px; font-size: 16px; }
}
</style>
