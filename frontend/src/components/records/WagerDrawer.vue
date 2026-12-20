<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { correctWager, createWager, listWagerGames, readWager, settleWager, WagerApiError } from '@/api/wagers'
import { onBeforeRouteLeave } from 'vue-router'
import { lookupPredictions } from '@/api/references'
import { nbaTeams } from '@/components/odds/format'
import SideDrawer from '@/components/common/SideDrawer.vue'
import { wagerFields, wagerStatuses } from '@/types/wagers'
import type { BetRecord, CreateWager, WagerBoard, WagerFields as WagerValues, WagerGameInput, WagerStatus } from '@/types/wagers'
import WagerFields from './WagerFields.vue'
import WagerSnapshot from './WagerSnapshot.vue'
import { easternToday, fieldValue, statusLabel, tradeDraft, validateTrade } from './wagerDisplay'
import type { InputError } from './wagerDisplay'

type Mode = 'create' | 'detail' | 'correct' | 'settle'
type Source = 'saved' | 'board' | 'schedule' | 'manual'
type Feed = 'loading' | 'available' | 'empty' | 'unavailable' | 'error' | 'idle'
const open = defineModel<boolean>('open', { required: true })
const props = defineProps<{ row: BetRecord | null; predictionId?: string }>()
const emit = defineEmits<{
  saved: [row: BetRecord, message: string]
  reconcile: [row: BetRecord, revoke: boolean]
  returned: [restored: boolean]
  locked: [value: boolean]
}>()
const mode = ref<Mode>('create')
const source = ref<Source>('board')
const latest = ref<BetRecord | null>(null)
const trade = ref(tradeDraft())
const day = ref('')
const gameRef = ref('')
const away = ref('')
const home = ref('')
const settlement = ref<WagerStatus>('pending')
const games = ref<Awaited<ReturnType<typeof listWagerGames>>['games']>([])
const board = ref<WagerBoard | null>(null)
const scheduleState = ref<Feed>('idle')
const boardState = ref<Feed>('idle')
const errors = ref<InputError>({})
const message = ref('')
const messageTone = ref<'alert' | 'status'>('status')
const busy = ref(false)
const retryCreate = ref<CreateWager | null>(null)
const mustRead = ref(false)
const reviewed = ref(false)
const form = ref<HTMLFormElement | null>(null)
const feedback = ref<HTMLElement | null>(null)
const detailFocus = ref<HTMLButtonElement | null>(null)
const composing = ref(false)
let scheduleRequest: AbortController | null = null
let predictionRequest: AbortController | null = null
const prefilling = ref(false)
const prefillError = ref('')
const draftChanged = ref(false)

// 先核实编号再挂载表单，防止迟到的档案读取覆盖用户输入。
async function prefill() {
  if (!props.predictionId || prefilling.value || draftChanged.value) return
  const controller = new AbortController()
  predictionRequest = controller
  prefilling.value = true
  prefillError.value = ''
  try {
    const [p] = await lookupPredictions({ prediction_id: props.predictionId }, controller.signal)
    if (controller.signal.aborted || !open.value) return
    if (!p.eligible) throw new Error('该判断已不属于有效赛前记录。')
    if (![p.home_team, p.away_team].every(code => nbaTeams.some(team => team.code === code))) {
      throw new Error('档案球队与当前可选球队不匹配。')
    }
    source.value = 'manual'
    day.value = p.game_date
    away.value = p.away_team
    home.value = p.home_team
    trade.value.market_type = p.market
    trade.value.prediction_id = p.id
    inform('已带入比赛、规范玩法和参考判断编号。请核对实际成交信息后再保存。', 'status', false)
  } catch (cause) {
    if (!controller.signal.aborted) prefillError.value = cause instanceof Error ? cause.message : '参考判断读取失败。'
  } finally {
    if (!controller.signal.aborted) prefilling.value = false
  }
}

function manualEntry() {
  prefillError.value = ''
  source.value = 'manual'
  void nextTick(() => form.value?.querySelector<HTMLElement>('#wager-game_date')?.focus())
}

function canDiscard() {
  if (!open.value || !props.predictionId || mode.value !== 'create') return true
  if (dismissLocked.value) return false
  return !draftChanged.value || window.confirm('放弃这笔注单尚未保存的修改？')
}
onBeforeRouteLeave(canDiscard)

const dismissLocked = computed(() => busy.value || retryCreate.value !== null || mustRead.value)
watch(dismissLocked, value => emit('locked', value), { flush: 'sync' })
const title = computed(() => ({ create: '记一笔', detail: '注单详情', correct: '订正注单', settle: '标记结算' })[mode.value])
// A stale board cannot be saved: the matchup behind the reference may already have moved.
const boardBlocked = computed(() => source.value === 'board' && board.value?.stale === true)
const submitLabel = computed(() => {
  if (busy.value) return '保存中…'
  if (retryCreate.value) return '使用原请求重试'
  return mode.value === 'correct' ? '保存订正' : mode.value === 'settle' ? '保存结算状态' : '保存注单'
})

function inform(text: string, tone: 'alert' | 'status' = 'alert', focus = true) {
  message.value = text
  messageTone.value = tone
  if (focus) void nextTick(() => feedback.value?.focus())
}

// 一次请求同时带回归档赛程和盘口候选：两者同源读取，切来源不必再次请求。
async function loadOptions() {
  scheduleRequest?.abort()
  games.value = []
  board.value = null
  if (!open.value || (mode.value !== 'create' && mode.value !== 'correct')) {
    scheduleState.value = 'idle'
    boardState.value = 'idle'
    return
  }
  const controller = new AbortController()
  scheduleRequest = controller
  boardState.value = source.value === 'board' ? 'loading' : boardState.value
  scheduleState.value = source.value === 'schedule' ? 'loading' : scheduleState.value
  try {
    const response = await listWagerGames(day.value || easternToday(), controller.signal)
    if (controller.signal.aborted) return
    games.value = response.games
    scheduleState.value = response.availability
    board.value = response.board
    boardState.value = response.board.status
  } catch {
    if (controller.signal.aborted) return
    scheduleState.value = 'error'
    boardState.value = 'error'
  }
}

watch([source, day], ([next, nextDay], [previous, previousDay]) => {
  if (next !== previous) gameRef.value = ''
  else if (next === 'schedule' && nextDay !== previousDay) gameRef.value = ''
  // 盘口比赛自己带日期，选中后回填 day 不该再触发一次读取。
  const refetch = next !== previous ? next === 'board' || next === 'schedule' : next === 'schedule' && nextDay !== previousDay
  if (refetch && open.value && (mode.value === 'create' || mode.value === 'correct')) void loadOptions()
})

watch(open, (value) => {
  predictionRequest?.abort()
  prefilling.value = false
  prefillError.value = ''
  draftChanged.value = false
  if (!value) {
    scheduleRequest?.abort()
    return
  }
  latest.value = props.row
  mode.value = props.row ? 'detail' : 'create'
  source.value = props.row ? 'saved' : props.predictionId ? 'manual' : 'board'
  day.value = props.row?.game.game_date ?? easternToday()
  away.value = props.row?.game.away_team ?? ''
  home.value = props.row?.game.home_team ?? ''
  settlement.value = props.row?.status ?? 'pending'
  trade.value = tradeDraft(props.row ?? undefined)
  gameRef.value = ''
  errors.value = {}
  message.value = ''
  composing.value = false
  mustRead.value = false
  reviewed.value = false
  retryCreate.value = null
  board.value = null
  boardState.value = 'idle'
  scheduleState.value = 'idle'
  if (!props.row && props.predictionId) void prefill()
  else if (!props.row) void loadOptions()
})

function clearError(field: keyof InputError) { delete errors.value[field] }

async function chooseSource(next: Source) {
  if (next === source.value) return
  source.value = next
  for (const key of ['game_date', 'game_ref', 'away_team', 'home_team'] as const) clearError(key)
  if (next === 'saved') day.value = latest.value?.game.game_date ?? day.value
  await nextTick()
  const target = next === 'saved' ? '.field-actions button'
    : form.value?.querySelector('#wager-game_ref') ? '#wager-game_ref' : '#wager-game_date'
  form.value?.querySelector<HTMLElement>(target)?.focus()
}

async function changeMode(next: Mode) {
  if (dismissLocked.value || !latest.value) return
  mode.value = next
  source.value = 'saved'
  day.value = latest.value.game.game_date
  away.value = latest.value.game.away_team
  home.value = latest.value.game.home_team
  trade.value = tradeDraft(latest.value)
  settlement.value = latest.value.status
  message.value = ''
  errors.value = {}
  reviewed.value = false
  await nextTick()
  if (next === 'detail') detailFocus.value?.focus()
  else form.value?.querySelector<HTMLElement>(next === 'settle' ? '#wager-settlement' : '.field-actions button')?.focus()
}

function cancel() {
  if (dismissLocked.value) return
  if (mode.value === 'correct' || mode.value === 'settle') void changeMode('detail')
  else if (canDiscard()) open.value = false
}

function draftGame(error: InputError): WagerGameInput | undefined {
  if (source.value === 'saved') return
  if (source.value === 'board') {
    // 盘口比赛的日期和对阵由服务端按事件推导，这里只提交盘口本身。
    if (!board.value?.games.some(candidate => candidate.game_ref === gameRef.value)) error.game_ref = '请选择比赛与盘口里的比赛。'
    else return { game_ref: gameRef.value }
    return
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day.value)) error.game_date = '请选择美东比赛日。'
  if (source.value === 'manual') {
    if (!away.value) error.away_team = '请选择客队。'
    if (!home.value) error.home_team = '请选择主队。'
    else if (home.value === away.value) error.home_team = '主队和客队必须不同。'
    if (!error.game_date && !error.away_team && !error.home_team) {
      return { game_date: day.value, away_team: away.value, home_team: home.value }
    }
  } else if (!games.value.some(candidate => candidate.game_ref === gameRef.value && candidate.game_date === day.value)) {
    error.game_ref = '请选择比赛，或手动录入比赛。'
  } else {
    return { game_ref: gameRef.value }
  }
}

async function proceed() {
  if (busy.value || mustRead.value || composing.value || mode.value === 'detail') return
  if (boardBlocked.value) {
    inform('盘口快照已超过 15 分钟，不能按这场保存。请先在「比赛与盘口」更新盘口，或改用已存赛程、手动录入。')
    void loadOptions()
    return
  }
  const action = mode.value
  const old = latest.value
  let create = retryCreate.value
  let game: WagerGameInput | undefined
  const fields: WagerValues = {}
  if (!create && action !== 'settle') {
    errors.value = validateTrade(trade.value)
    game = draftGame(errors.value)
    if (Object.keys(errors.value).length) {
      message.value = ''
      await nextTick()
      form.value?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus()
      return
    }
    const original = old && tradeDraft(old)
    for (const field of wagerFields) {
      const value = fieldValue(field, trade.value[field])
      // 只提交真正改过的值，避免时区或精度格式差异使已核对记录失效。
      if (original ? fieldValue(field, original[field]) !== value : value !== null || field === 'currency' || field === 'odds_format') fields[field] = value
    }
    if (action === 'create' && game) {
      // Freeze the UUID and the normalized form payload together so an ambiguous write can be replayed exactly.
      if (!globalThis.crypto?.randomUUID) {
        inform('保存失败。请通过本机工作台地址打开此页面。')
        return
      }
      create = { client_request_id: crypto.randomUUID(), game, ...fields }
    } else if (action === 'correct' && !game && !Object.keys(fields).length) {
      inform('没有需要保存的订正。', 'status')
      return
    }
  }
  if (!create && !old) return
  busy.value = true
  message.value = ''
  const saveFocused = document.activeElement instanceof HTMLElement && document.activeElement.closest('#wager-form')
  if (saveFocused) await nextTick(() => document.querySelector<HTMLElement>('#wager-submit')?.focus())
  try {
    if (create) {
      const row = await createWager(create)
      finalized(row, '已保存注单')
    } else if (old && action === 'correct') {
      const row = await correctWager(old.id, { revision: old.revision, ...fields, ...(game ? { game } : {}) })
      finalized(row, '已保存订正')
    } else if (old && action === 'settle') {
      const row = await settleWager(old.id, { revision: old.revision, status: settlement.value })
      finalized(row, '已更新结算状态')
    }
  } catch (error) {
    recover(error, create)
  } finally {
    busy.value = false
  }
}

function finalized(row: BetRecord, status: string) {
  retryCreate.value = null
  open.value = false
  emit('saved', row, status)
}

function recover(error: unknown, create: CreateWager | null) {
  if (!(error instanceof WagerApiError) || error.outcomeUnknown) {
    if (create) {
      retryCreate.value = create
      inform('保存结果未确认。请使用原请求重试，以免重复记账。')
    } else {
      mustRead.value = true
      inform('保存结果未确认。请先读取最新记录并核对。')
    }
    return
  }
  if (error.code === 'idempotency_conflict') {
    retryCreate.value = null
    inform('保存失败。此请求号已用于不同的注单，请先核对台账。')
    return
  }
  if (error.code === 'odds_stale') {
    // Keep the draft: the same game may be back once the board is refreshed.
    inform(error.message)
    void loadOptions()
    return
  }
  if (error.code === 'game_stale') {
    retryCreate.value = null
    gameRef.value = ''
    inform('这场比赛的数据已更新，请重新选择比赛')
    void loadOptions()
    return
  }
  if (retryCreate.value) {
    // The replay itself was rejected outright, so sending it again cannot succeed.
    // The earlier attempt may still have committed, so the list is the source of truth.
    retryCreate.value = null
    inform(`这次重试被拒绝。${error.message} 上一笔是否已写入以列表为准，请刷新核对后再处理。`)
    return
  }
  if (error.code === 'revision_conflict') {
    mustRead.value = true
    inform('这笔注单已更新。请读取最新记录后核对，再保存。')
  } else {
    inform(`保存失败。${error.message}`)
  }
}

async function reloadLatest() {
  const old = latest.value
  if (!old || busy.value || !mustRead.value) return
  busy.value = true
  try {
    const current = await readWager(old.id)
    // Rebase untouched fields only. An intentional draft is kept for explicit review and resubmission.
    const before = tradeDraft(old)
    const after = tradeDraft(current)
    for (const field of wagerFields) {
      if (fieldValue(field, trade.value[field]) === fieldValue(field, before[field])) trade.value[field] = after[field]
    }
    latest.value = current
    reviewed.value = true
    mustRead.value = false
    inform('已读取最新记录。请与当前草稿核对后再保存。', 'status')
  } catch (error) {
    if (error instanceof WagerApiError && error.code === 'not_found') mustRead.value = false
    inform(error instanceof WagerApiError && error.code === 'not_found' ? '没有找到这笔注单。当前草稿已保留。' : '最新记录读取失败。当前草稿已保留，请重试。')
  } finally {
    busy.value = false
  }
}

onBeforeUnmount(() => {
  scheduleRequest?.abort()
  predictionRequest?.abort()
})

function dismiss() {
  if (canDiscard()) open.value = false
}
</script>

<template>
  <SideDrawer :open="open" @update:open="dismiss" :label="title" :dismiss-locked="dismissLocked" focus-close @returned="emit('returned', $event)">
    <template #title><h2 class="wager-drawer-title">{{ title }}</h2></template>
    <template v-if="mode === 'detail' && latest">
      <WagerSnapshot :row="latest" />
      <p v-if="latest.reconciliation && !latest.statistics.net_counted" class="alert alert--warn drawer-feedback">现金未入账：{{ latest.statistics.reasons.join('、') }}。</p>
      <p v-else-if="!latest.reconciliation" class="alert drawer-feedback">{{ latest.statistics.counted ? '已计入战绩。' : '待结算。' }}核对实际净额后即可查看盈亏。</p>
      <div class="page-actions cash-actions">
        <button type="button" class="btn btn--primary" @click="emit('reconcile', latest, false)">{{ latest.reconciliation ? (latest.statistics.net_counted ? '订正核对' : '补齐结算信息') : '核对结算，记录盈亏' }}</button>
        <button v-if="latest.reconciliation" type="button" class="btn btn--amber" @click="emit('reconcile', latest, true)">撤销核对</button>
      </div>
    </template>
    <p v-else-if="prefilling" role="status">正在核实参考判断…</p>
    <template v-else-if="prefillError">
      <p class="alert alert--warn drawer-feedback" role="alert">未带入参考判断。{{ prefillError }}</p>
      <div class="page-actions">
        <button type="button" class="btn" @click="prefill">重试读取判断</button>
        <button type="button" class="btn" @click="manualEntry">不关联，手动录入</button>
      </div>
    </template>
    <template v-else>
      <p v-if="message" ref="feedback" class="alert drawer-feedback" :class="messageTone === 'alert' ? 'alert--warn' : ''" :role="messageTone" tabindex="-1">{{ message }}</p>
      <p v-if="busy" class="text-2" role="status">{{ mustRead ? '正在读取最新记录…' : '正在等待本机服务确认写入…' }}</p>
      <button v-if="mustRead" type="button" class="btn latest-button" :aria-disabled="busy || undefined" @click="reloadLatest">读取最新记录</button>
      <div v-if="reviewed && latest" class="panel panel-pad last-saved"><WagerSnapshot :row="latest" heading="服务器已保存" /></div>
      <form id="wager-form" ref="form" novalidate @input="draftChanged = true" @change="draftChanged = true" @submit.prevent="proceed" @compositionstart="composing = true" @compositionend="composing = false">
        <fieldset class="form-body" :disabled="busy || retryCreate !== null">
          <h3 v-if="reviewed" class="section-title current-draft">当前草稿</h3>
          <p v-if="latest?.reconciliation" class="alert alert--warn drawer-feedback">更改结算结果或影响核算的原始字段后，战绩按新状态更新，盈亏需重新核对。仅改备注不受影响。</p>
          <p v-else-if="mode === 'settle'" class="alert drawer-feedback">标记结算后自动更新战绩。要记录盈亏，请回到详情核对实际净额和结算时间。</p>
          <div v-if="mode === 'settle'" class="settlement-field">
            <label for="wager-settlement">结算状态</label>
            <select id="wager-settlement" v-model="settlement" class="select"><option v-for="status in wagerStatuses" :key="status" :value="status">{{ statusLabel[status] }}</option></select>
          </div>
          <WagerFields v-else v-model:trade="trade" v-model:day="day" v-model:game-ref="gameRef" v-model:away="away" v-model:home="home" :source="source" :saved="latest?.game" :games="games" :schedule-state="scheduleState" :board="board" :board-state="boardState" :errors="errors" @source="chooseSource" @retry="loadOptions" @clear-error="clearError" />
        </fieldset>
      </form>
    </template>
    <template #footer>
      <template v-if="mode === 'detail'">
        <button ref="detailFocus" type="button" class="btn" @click="changeMode('correct')">订正</button>
        <button type="button" class="btn" @click="changeMode('settle')">标记结算</button>
      </template>
      <template v-else>
        <button type="button" class="btn" :aria-disabled="dismissLocked || undefined" @click="cancel">取消</button>
        <button v-if="!prefilling && !prefillError" id="wager-submit" type="submit" form="wager-form" class="btn btn--primary" :aria-disabled="busy || mustRead || boardBlocked || undefined">{{ submitLabel }}</button>
      </template>
    </template>
  </SideDrawer>
</template>

<style scoped>
.wager-drawer-title { margin: 2px 0 0; font-size: 20px; line-height: 1.4; }
.cash-actions { margin-top: 18px; }
.form-body { min-width: 0; margin: 0; padding: 0; border: 0; }
.drawer-feedback { margin-bottom: 14px; }
.latest-button, .last-saved, .current-draft { margin-bottom: 16px; }
.settlement-field { display: grid; gap: 8px; max-width: 240px; font-size: 13px; color: var(--text-2); }
.btn[aria-disabled='true'] { opacity: .65; cursor: not-allowed; }
@media (max-width: 700px) { .settlement-field .select { min-height: 44px; font-size: 16px; } }
</style>
