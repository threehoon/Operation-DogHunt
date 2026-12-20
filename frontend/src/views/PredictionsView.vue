<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import EmptyState from '@/components/common/EmptyState.vue'
import PredictionGameCard from '@/components/predictions/PredictionGameCard.vue'
import {
  getPredictionDay,
  getPredictionHistoryDay,
  getPredictionHistoryDays,
  getPredictionStatus,
  refreshPredictions,
  type PredictionDay,
  type PredictionGame,
  type PredictionHistoryDays,
  type PredictionHistoryReport,
  type PredictionStatus,
} from '@/api/predictions'

const weekdayFormatter = new Intl.DateTimeFormat('zh-CN', { weekday: 'short', timeZone: 'UTC' })

function errorMessage(error: unknown): string {
  return error instanceof Error && error.message ? error.message : '请求失败，请稍后重试。'
}

function timeLabel(value: string | null): string {
  if (!value || !Number.isFinite(Date.parse(value))) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(new Date(value))
}

function intervalLabel(seconds: number): string {
  if (seconds % 3600 === 0) return `${seconds / 3600} 小时`
  if (seconds % 60 === 0) return `${seconds / 60} 分钟`
  return `${seconds} 秒`
}

function formatDay(day: string): string {
  const [year, month, date] = day.split('-').map(Number)
  const weekday = weekdayFormatter.format(new Date(Date.UTC(year, month - 1, date, 12)))
  return `${year}年${month}月${date}日 · ${weekday}`
}

function historyGameKey(game: PredictionGame): string {
  return game.game_id ?? String(game.source_id)
}

type PredictionsView = 'current' | 'history'

const view = ref<PredictionsView>('current')
const report = ref<PredictionDay | null>(null)
const status = ref<PredictionStatus | null>(null)
const loading = ref(false)
const statusLoading = ref(false)
const loadError = ref('')
const statusError = ref('')
const refreshing = ref(false)
const refreshError = ref('')
const refreshNotice = ref('')

const currentDay = computed(() => report.value ? report.value.day : status.value?.day ?? null)
const dayTitle = computed(() => {
  if (currentDay.value) return formatDay(currentDay.value)
  return loading.value && !report.value ? '正在读取当前预测日…' : '尚未开放新的预测日'
})
const dayTag = computed(() => {
  const progress = report.value?.progress ?? status.value?.progress
  if (!progress) return null
  if (progress.phase === 'waiting') return { text: '等待核实', tone: 'tag--warn' }
  return { text: report.value?.is_today ? '今天' : '进行中', tone: 'tag--info' }
})
const waitingTitle = computed(() => {
  const reason = report.value?.progress.waiting_reason
  if (reason === 'next_day_unknown') return '等待下一比赛日赛程'
  if (reason === 'results_pending' || reason === 'results_unverified' || reason === 'past_day_unverified') {
    return '等待核实比赛结果'
  }
  if (reason === 'schedule_unverified') return '等待核实比赛日'
  return '等待可核验的赛程'
})

let reportSeq = 0
let statusSeq = 0
let reportAbort: AbortController | null = null
let statusAbort: AbortController | null = null
let refreshAbort: AbortController | null = null
let poll: number | undefined

const historyDays = ref<PredictionHistoryDays | null>(null)
const historyDaysLoading = ref(false)
const historyDaysError = ref('')
const selectedHistoryDay = ref('')
const historyReport = ref<PredictionHistoryReport | null>(null)
const historyLoading = ref(false)
const historyError = ref('')
const selectedHistoryGame = ref('')

let historyDaysSeq = 0
let historySeq = 0
let historyDaysAbort: AbortController | null = null
let historyAbort: AbortController | null = null

const visibleHistoryGames = computed(() => {
  const games = historyReport.value?.games ?? []
  if (!selectedHistoryGame.value) return games
  return games.filter((game) => historyGameKey(game) === selectedHistoryGame.value)
})

function resetHistoryResult(): void {
  historySeq += 1
  historyAbort?.abort()
  historyAbort = null
  historyLoading.value = false
  historyError.value = ''
  historyReport.value = null
  selectedHistoryGame.value = ''
}

function setView(next: PredictionsView): void {
  if (view.value === next) return
  view.value = next
  if (next === 'history' && historyDays.value === null && !historyDaysLoading.value) {
    void loadHistoryDays()
  }
}

async function loadHistoryDays(): Promise<void> {
  const sequence = ++historyDaysSeq
  historyDaysAbort?.abort()
  const controller = new AbortController()
  historyDaysAbort = controller
  historyDaysLoading.value = true
  historyDaysError.value = ''
  try {
    const data = await getPredictionHistoryDays(controller.signal)
    if (sequence !== historyDaysSeq) return
    historyDays.value = data
    if (selectedHistoryDay.value && !data.days.some((item) => item.day === selectedHistoryDay.value)) {
      resetHistoryResult()
      selectedHistoryDay.value = ''
    }
  } catch (error) {
    if (sequence !== historyDaysSeq) return
    historyDaysError.value = errorMessage(error)
  } finally {
    if (sequence === historyDaysSeq) {
      historyDaysLoading.value = false
      historyDaysAbort = null
    }
  }
}

function chooseHistoryDay(event: Event): void {
  const value = (event.target as HTMLSelectElement).value
  resetHistoryResult()
  selectedHistoryDay.value = value
}

async function loadHistoryDay(): Promise<void> {
  const day = selectedHistoryDay.value
  if (!day) return
  resetHistoryResult()
  const sequence = historySeq
  const controller = new AbortController()
  historyAbort = controller
  historyLoading.value = true
  try {
    const data = await getPredictionHistoryDay(day, controller.signal)
    if (sequence !== historySeq) return
    historyReport.value = data
  } catch (error) {
    if (sequence !== historySeq) return
    historyError.value = errorMessage(error)
  } finally {
    if (sequence === historySeq) {
      historyLoading.value = false
      historyAbort = null
    }
  }
}

async function loadReport(): Promise<void> {
  const sequence = ++reportSeq
  reportAbort?.abort()
  const controller = new AbortController()
  reportAbort = controller
  loading.value = true
  loadError.value = ''
  try {
    const data = await getPredictionDay(controller.signal)
    if (sequence !== reportSeq) return
    report.value = data
  } catch (error) {
    if (sequence !== reportSeq) return
    loadError.value = errorMessage(error)
  } finally {
    if (sequence === reportSeq) loading.value = false
  }
}

async function loadStatus(): Promise<void> {
  const sequence = ++statusSeq
  statusAbort?.abort()
  const controller = new AbortController()
  statusAbort = controller
  statusLoading.value = true
  statusError.value = ''
  try {
    const data = await getPredictionStatus(controller.signal)
    if (sequence !== statusSeq) return
    status.value = data
  } catch (error) {
    if (sequence !== statusSeq) return
    statusError.value = errorMessage(error)
  } finally {
    if (sequence === statusSeq) statusLoading.value = false
  }
}

async function manualRefresh(): Promise<void> {
  if (refreshing.value) return
  refreshAbort?.abort()
  const controller = new AbortController()
  refreshAbort = controller
  refreshing.value = true
  refreshError.value = ''
  refreshNotice.value = ''
  try {
    const result = await refreshPredictions(controller.signal)
    if (controller.signal.aborted) return
    refreshNotice.value = result.message
    await Promise.all([loadStatus(), loadReport()])
  } catch (error) {
    if (!controller.signal.aborted) refreshError.value = errorMessage(error)
  } finally {
    if (refreshAbort === controller) {
      refreshing.value = false
      refreshAbort = null
    }
  }
}

const schedulerText = computed(() => {
  const current = status.value
  if (!current) return statusLoading.value ? '正在读取调度状态…' : '调度状态暂不可用'
  const { enabled, running, interval_seconds: interval } = current.scheduler
  if (!enabled) return '自动调度已关闭'
  if (running) return `后台调度运行中 · 每 ${intervalLabel(interval)}`
  return `自动调度已启用，后台尚未运行 · 周期 ${intervalLabel(interval)}`
})

const schedulerTone = computed(() => {
  const current = status.value
  if (!current) return 'status-dot--muted'
  if (current.scheduler.enabled && current.scheduler.running) return 'status-dot--ok'
  if (current.scheduler.enabled) return 'status-dot--warn'
  return 'status-dot--muted'
})

const tickSummary = computed(() => {
  const current = status.value
  if (!current) return { text: '', warn: false }
  const tick = current.last_tick
  if (!tick) return { text: '尚无最近调度记录。', warn: false }
  if (tick.problem) return { text: `最近调度 ${timeLabel(tick.at)} 异常：${tick.problem}`, warn: true }
  if (tick.error) return { text: `最近调度 ${timeLabel(tick.at)} 异常：${tick.error}`, warn: true }
  if (!tick.ok) return { text: `最近调度 ${timeLabel(tick.at)} 未正常完成。`, warn: true }
  const refreshed = tick.refreshed ? '已取数' : `取数：${tick.refresh_status || '未执行'}`
  return {
    text: `最近调度 ${timeLabel(tick.at)} · ${refreshed} · 更新 ${tick.dispatched} 档 · 跳过 ${tick.skipped} 档`,
    warn: false,
  }
})

const callsHeadline = computed(() => {
  const model = status.value?.model
  if (!model) return statusLoading.value ? '正在读取 赛前 AI 复核…' : '赛前 AI 复核状态暂不可用'
  if (!model.enabled) return 'AI 复核已停用'
  return `剩余 ${model.remaining_calls} 次`
})

const callsDetail = computed(() => {
  const model = status.value?.model
  if (!model) return ''
  return `已用 ${model.used_calls} / ${model.max_calls} 次 · 美东零点重置`
})

const callsNote = computed(() => {
  const model = status.value?.model
  if (!model) return ''
  if (model.blocked_message) return model.blocked_message
  if (model.limit_reached) return '今天的复核次数已用完，后续场次仅显示规则结论。'
  return ''
})

const lastRefreshLabel = computed(() => {
  const refresh = status.value?.last_refresh
  if (!refresh) return '上次更新（北京时间）'
  return refresh.source === 'auto' ? '上次自动更新（北京时间）' : '上次手动更新（北京时间）'
})

const lastRefreshText = computed(() => {
  const refresh = status.value?.last_refresh
  if (!refresh) return statusLoading.value && !status.value ? '正在读取…' : '尚无更新记录。'
  return `${timeLabel(refresh.at)} · ${refresh.message}`
})

const lastRefreshWarn = computed(() => status.value?.last_refresh?.status === 'failed')

onMounted(() => {
  void loadReport()
  void loadStatus()
  poll = window.setInterval(() => {
    if (view.value !== 'current' || document.hidden) return
    if (!loading.value) void loadReport()
    if (!statusLoading.value) void loadStatus()
  }, 25_000)
})

onBeforeUnmount(() => {
  window.clearInterval(poll)
  reportSeq += 1
  statusSeq += 1
  historyDaysSeq += 1
  historySeq += 1
  reportAbort?.abort()
  statusAbort?.abort()
  refreshAbort?.abort()
  historyDaysAbort?.abort()
  historyAbort?.abort()
})
</script>

<template>
  <section class="page predictions-page">
    <header class="page-head">
      <div>
        <p class="overline"><b>02</b>一号工位</p>
        <h1 class="page-title">今日预测</h1>
        <p class="page-sub">默认展示当前开放的美东比赛日，以及每场赛前规则结论与 AI 复核；也可手动只读回看已保存的记录。本页不创建注单，也不改动现金账本。</p>
      </div>
      <div class="page-actions">
        <RouterLink
          class="btn"
          :to="{ path: '/statistics', query: { tab: 'ai', source: 'daily', phase: '60', engine: 'program', preset: 'all' } }"
        >
          效果统计 · 自主分析 <span aria-hidden="true">↗</span>
        </RouterLink>
      </div>
    </header>

    <div class="view-switch seg" role="group" aria-label="预测视图">
      <button type="button" :aria-pressed="view === 'current'" @click="setView('current')">当前预测日</button>
      <button type="button" :aria-pressed="view === 'history'" @click="setView('history')">手动查看 · 只读</button>
    </div>

    <template v-if="view === 'current'">
    <div class="day-bar panel">
      <div class="day-heading">
        <span class="day-kicker">当前预测日</span>
        <strong class="day-value">{{ dayTitle }}</strong>
        <span v-if="dayTag" class="tag" :class="dayTag.tone">{{ dayTag.text }}</span>
      </div>
      <p class="day-note">
        同一时刻只开放一个比赛日；全部比赛结束并核实后，才会进入下一个有比赛的比赛日。
      </p>
    </div>

    <section class="control-panel panel panel-pad" aria-label="预测状态与更新">
      <div class="control-grid">
        <div class="status-block">
          <span class="status-kicker">自动调度</span>
          <p class="status-main">
            <span class="dot status-dot" :class="schedulerTone" aria-hidden="true"></span>
            <span>{{ schedulerText }}</span>
          </p>
          <p class="status-sub" :class="{ 'status-sub--warn': tickSummary.warn }">{{ tickSummary.text }}</p>
        </div>

        <div class="status-block">
          <span class="status-kicker">赛前 AI 复核</span>
          <p class="status-main">
            <span>{{ callsHeadline }}</span>
            <span v-if="status?.model.limit_reached" class="tag tag--warn">次数已用完</span>
          </p>
          <p v-if="callsDetail" class="status-sub">{{ callsDetail }}</p>
          <p v-if="callsNote" class="status-sub status-sub--warn">{{ callsNote }}</p>
        </div>

        <div class="refresh-block">
          <p class="last-refresh" :class="{ 'last-refresh--warn': lastRefreshWarn }">
            <span class="last-refresh-label">{{ lastRefreshLabel }}</span>
            <span>{{ lastRefreshText }}</span>
          </p>
          <button
            type="button"
            class="btn btn--primary refresh-btn"
            :disabled="refreshing"
            :aria-busy="refreshing"
            aria-describedby="refresh-cost-note"
            @click="manualRefresh"
          >
            {{ refreshing ? '更新中…' : '立即更新' }}
          </button>
          <p id="refresh-cost-note" class="refresh-note">
            「立即更新」会重新取盘口并消耗额度；窗口内可能调用已授权模型，计入当天复核次数。
          </p>
        </div>
      </div>

      <div v-if="status?.day" class="counts-row" aria-label="当前预测日统计摘要">
        <span>当前预测日 <strong class="num">{{ status.today.total }}</strong> 场</span>
        <span>规则完成 <strong class="num">{{ status.today.completed }}</strong></span>
        <span>AI 完成 <strong class="num">{{ status.today.ai_done }}</strong></span>
        <span v-if="status.today.failed">规则失败 <strong class="num">{{ status.today.failed }}</strong></span>
        <span class="counts-note">仅统计当前开放的预测日。</span>
      </div>

      <p v-if="statusError" class="alert alert--warn control-alert" role="status">
        <span>调度状态读取失败：{{ statusError }}</span>
        <button type="button" class="inline-action" :disabled="statusLoading" @click="loadStatus">重试</button>
      </p>
    </section>

    <p v-if="refreshNotice" class="alert alert--ok feedback" role="status">{{ refreshNotice }}</p>
    <p v-if="refreshError" class="alert alert--bad feedback" role="alert">
      <span>更新未完成：{{ refreshError }}</span>
      <button type="button" class="inline-action" :disabled="refreshing" @click="manualRefresh">重试更新</button>
    </p>

    <div v-if="loadError" class="error-card panel panel-pad" role="alert">
      <p class="error-title">{{ report ? '预测刷新失败' : '预测读取失败' }}</p>
      <p class="error-text">{{ loadError }}</p>
      <div class="error-actions">
        <button type="button" class="btn btn--primary" :disabled="loading" @click="loadReport">
          {{ loading ? '读取中…' : '重试读取' }}
        </button>
      </div>
    </div>

    <div v-if="loading && !report" class="loading-state" aria-busy="true" aria-label="正在读取预测数据">
      <div class="skeleton-panel panel">
        <div class="skeleton skeleton-line skeleton-line--short"></div>
        <div class="skeleton skeleton-line"></div>
        <div class="skeleton skeleton-block"></div>
      </div>
      <div class="skeleton-panel panel">
        <div class="skeleton skeleton-line skeleton-line--short"></div>
        <div class="skeleton skeleton-line"></div>
        <div class="skeleton skeleton-block"></div>
      </div>
    </div>

    <template v-else-if="report">
      <template v-if="report.day">
        <div class="games-head">
          <h2 class="section-title">比赛预测</h2>
          <div class="games-meta">
            <span v-if="loading" class="updating-note" role="status">正在更新…</span>
            <span class="tag">{{ report.games.length }} 场</span>
          </div>
        </div>

        <p v-if="report.message && report.games.length" class="alert alert--warn feedback" role="status">
          {{ report.message }}
        </p>

        <EmptyState
          v-if="report.games.length === 0"
          :title="report.message?.includes('没有安排比赛') ? '这个比赛日没有安排比赛' : '当前预测日暂无可展示的预测'"
          :tone="report.schedule_available ? 'plain' : 'warn'"
        >
          <p>{{ report.message || '当前预测日尚无已登记的比赛或预测记录。' }}</p>
          <template #actions>
            <button type="button" class="btn" @click="loadReport">重新读取</button>
          </template>
        </EmptyState>

        <div v-else class="game-list">
          <PredictionGameCard
            v-for="game in report.games" :key="`${report.day}:${game.source_id}:${game.commence_time}`"
            :game="game" :active-day="report.day" :now="report.now"
            @previewed="(preview) => { game.preview = preview; void loadReport() }"
          />
        </div>

        <p class="report-foot">
          数据时点 {{ timeLabel(report.now) }}（北京时间） · {{ report.timezone_label }}比赛日 {{ report.day }}
        </p>
      </template>

      <EmptyState v-else :title="waitingTitle" tone="warn">
        <p>{{ report.message || '尚未开放新的预测日，等待后台核实赛程与全部比赛结果。' }}</p>
        <p v-if="report.progress.total_games !== null" class="waiting-progress">
          已确认结束 {{ report.progress.finished_games ?? 0 }} / {{ report.progress.total_games }} 场
          · 核实时间 {{ timeLabel(report.progress.checked_at) }}（北京时间）
        </p>
        <template #actions>
          <button type="button" class="btn" @click="loadReport">重新读取</button>
        </template>
      </EmptyState>
    </template>
    </template>

    <template v-else>
      <section class="history-panel panel panel-pad" aria-labelledby="history-heading">
        <div class="history-head">
          <div>
            <div class="history-title-row">
              <h2 id="history-heading" class="section-title">回看已保存的预测</h2>
              <span class="tag tag--info">只读</span>
            </div>
            <p class="history-note">
              选择已保存的比赛日（美东）与比赛，查看当时落库的赛前规则结论和 AI 复核。不会取数、调用模型，也不修改预测记录、调度状态或现金账本。
            </p>
          </div>
          <button type="button" class="btn btn--sm" :disabled="historyDaysLoading" @click="loadHistoryDays">
            {{ historyDaysLoading ? '读取中…' : '重读日期列表' }}
          </button>
        </div>

        <p v-if="historyDaysError" class="alert alert--warn history-alert" role="alert">
          <span>日期列表读取失败：{{ historyDaysError }}</span>
          <button type="button" class="inline-action" :disabled="historyDaysLoading" @click="loadHistoryDays">重试</button>
        </p>

        <p v-if="historyDaysLoading && !historyDays" class="history-loading" role="status">正在读取已保存的比赛日…</p>

        <template v-else-if="historyDays">
          <EmptyState v-if="!historyDays.days.length" title="还没有已保存的预测记录" tone="plain">
            <p>每日预测保存规则档位后，可在这里只读回看；此页不会主动启动预测。</p>
            <template #actions>
              <button type="button" class="btn" :disabled="historyDaysLoading" @click="loadHistoryDays">重读日期列表</button>
            </template>
          </EmptyState>

          <template v-else>
            <form class="history-controls" @submit.prevent="loadHistoryDay">
              <label class="history-field" for="history-day">
                <span class="history-label">比赛日（美东）</span>
                <select id="history-day" class="select" :value="selectedHistoryDay" @change="chooseHistoryDay">
                  <option value="" disabled>选择已保存的比赛日</option>
                  <option v-for="item in historyDays.days" :key="item.day" :value="item.day">
                    {{ formatDay(item.day) }} · {{ item.game_count }} 场
                  </option>
                </select>
              </label>
              <button
                type="submit"
                class="btn btn--primary"
                :disabled="!selectedHistoryDay || historyLoading"
                :aria-busy="historyLoading"
              >
                {{ historyLoading ? '读取中…' : '查看已保存记录' }}
              </button>
            </form>

            <div v-if="historyError" class="error-card history-error" role="alert">
              <p class="error-title">已保存预测读取失败</p>
              <p class="error-text">{{ historyError }}</p>
              <div class="error-actions">
                <button type="button" class="btn btn--primary" :disabled="historyLoading || !selectedHistoryDay" @click="loadHistoryDay">
                  {{ historyLoading ? '读取中…' : '重试读取' }}
                </button>
              </div>
            </div>

            <div v-else-if="historyLoading" class="history-loading-state" aria-busy="true">
              <p class="history-loading" role="status">正在读取已保存的预测…</p>
              <div class="skeleton-panel panel">
                <div class="skeleton skeleton-line skeleton-line--short"></div>
                <div class="skeleton skeleton-line"></div>
                <div class="skeleton skeleton-block"></div>
              </div>
            </div>

            <div v-else-if="historyReport" class="history-result">
              <div class="history-result-head">
                <div>
                  <h2 class="section-title">{{ formatDay(historyReport.day) }} · 已保存预测</h2>
                  <p class="history-result-sub">
                    共 {{ historyReport.games.length }} 场 · 以下为历史已保存内容，不会自动更新。
                  </p>
                </div>
                <label v-if="historyReport.games.length" class="history-field history-game-field" for="history-game">
                  <span class="history-label">比赛</span>
                  <select id="history-game" v-model="selectedHistoryGame" class="select">
                    <option value="">全部比赛（{{ historyReport.games.length }} 场）</option>
                    <option v-for="game in historyReport.games" :key="historyGameKey(game)" :value="historyGameKey(game)">
                      {{ game.away }} vs {{ game.home }}
                    </option>
                  </select>
                </label>
              </div>

              <p v-if="historyReport.message && historyReport.games.length" class="alert alert--warn feedback history-alert" role="status">
                {{ historyReport.message }}
              </p>

              <EmptyState v-if="!historyReport.games.length" title="这个比赛日没有已保存的预测" tone="plain">
                <p>{{ historyReport.message || '该比赛日没有已保存的预测记录。' }}</p>
              </EmptyState>

              <div v-else class="game-list">
                <PredictionGameCard
                  v-for="game in visibleHistoryGames"
                  :key="historyGameKey(game)"
                  :game="game"
                />
              </div>

              <p v-if="historyReport.games.length" class="report-foot">
                {{ historyReport.timezone_label }}比赛日 {{ historyReport.day }} · 只读回看已保存记录，未重新取数或调用模型
              </p>
            </div>
          </template>
        </template>
      </section>
    </template>
  </section>
</template>

<style scoped>
.predictions-page {
  display: grid;
  gap: 0;
}
.predictions-page > * {
  min-width: 0;
}
.page-actions .btn {
  gap: 9px;
}
.view-switch {
  margin-bottom: 14px;
}
.history-panel {
  display: grid;
  gap: 14px;
  margin-bottom: 18px;
}
.history-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 18px;
}
.history-head > div {
  flex: 1 1 300px;
  min-width: 0;
}
.history-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 9px;
}
.history-note {
  max-width: 82ch;
  margin: 8px 0 0;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.7;
}
.history-head .btn:disabled,
.history-controls .btn:disabled {
  cursor: progress;
  opacity: 0.64;
}
.history-alert {
  align-items: center;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px 12px;
  margin-bottom: 0;
}
.history-controls {
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 10px 12px;
  padding-top: 14px;
  border-top: 1px solid var(--line);
}
.history-field {
  display: grid;
  gap: 6px;
  min-width: 0;
}
.history-label {
  color: var(--text-3);
  font-size: 11px;
  letter-spacing: 0.08em;
}
.history-controls .select {
  min-width: 245px;
  max-width: 100%;
}
.history-loading {
  margin: 0;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.6;
}
.history-error {
  margin-bottom: 0;
}
.history-loading-state {
  display: grid;
  gap: 8px;
}
.history-result {
  display: grid;
  gap: 14px;
  padding-top: 14px;
  border-top: 1px solid var(--line);
}
.history-result-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 18px;
}
.history-result-head > div {
  flex: 1 1 260px;
  min-width: 0;
}
.history-result-sub {
  margin: 6px 0 0;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.6;
}
.history-game-field {
  flex: 0 1 260px;
}
.history-game-field .select {
  width: 100%;
  min-width: 0;
  max-width: 100%;
}
.history-result .report-foot {
  margin-top: 0;
}
.day-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 11px 18px;
  padding: 12px 16px;
  margin-bottom: 14px;
}
.day-heading {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px 9px;
  min-width: 0;
}
.day-note {
  flex: 1 1 280px;
  margin: 0;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.6;
  text-align: right;
}
.day-kicker {
  color: var(--text-3);
  font-size: 11px;
  letter-spacing: 0.08em;
}
.day-value {
  color: var(--text);
  font-size: 14px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.control-panel {
  display: grid;
  gap: 13px;
  margin-bottom: 18px;
  background: linear-gradient(180deg, rgba(17, 25, 32, 0.9), rgba(11, 16, 21, 0.92));
}
.control-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr) auto;
  align-items: start;
  gap: 14px 26px;
}
.status-block {
  min-width: 0;
}
.status-kicker {
  display: block;
  margin-bottom: 6px;
  color: var(--text-3);
  font-size: 11px;
  letter-spacing: 0.1em;
}
.status-main {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px 8px;
  margin: 0;
  color: var(--text);
  font-size: 13px;
  font-weight: 500;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.status-dot {
  margin-right: 1px;
}
.status-dot--ok {
  color: var(--green);
}
.status-dot--warn {
  color: var(--amber);
}
.status-dot--muted {
  color: var(--text-3);
}
.status-sub {
  margin: 5px 0 0;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.status-sub--warn {
  color: var(--amber);
}
.refresh-block {
  display: grid;
  justify-items: end;
  gap: 9px;
  min-width: 190px;
}
.last-refresh {
  display: grid;
  gap: 2px;
  margin: 0;
  max-width: 280px;
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
  text-align: right;
}
.last-refresh--warn {
  color: var(--amber);
}
.last-refresh-label {
  color: var(--text-3);
  font-size: 11px;
  letter-spacing: 0.04em;
}
.refresh-btn:disabled {
  cursor: progress;
  opacity: 0.64;
}
.refresh-note {
  max-width: 280px;
  margin: 0;
  color: var(--text-3);
  font-size: 11px;
  line-height: 1.5;
  text-align: right;
  overflow-wrap: anywhere;
}
.counts-row {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 18px;
  padding-top: 11px;
  border-top: 1px solid var(--line);
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.5;
}
.counts-row .num {
  color: var(--text);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.counts-note {
  margin-left: auto;
  color: var(--text-3);
  font-size: 11px;
}
.waiting-progress {
  margin-top: 6px !important;
  color: var(--text-3);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.control-alert {
  align-items: center;
  flex-wrap: wrap;
  justify-content: space-between;
}
.inline-action {
  padding: 0;
  border: 0;
  background: transparent;
  color: currentColor;
  font: inherit;
  font-size: 12px;
  text-decoration: underline;
  text-underline-offset: 3px;
  cursor: pointer;
}
.inline-action:disabled {
  cursor: progress;
  opacity: 0.6;
}
.inline-action:focus-visible {
  outline: 2px solid currentColor;
  outline-offset: 2px;
  border-radius: 2px;
}
.feedback {
  margin-bottom: 14px;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  overflow-wrap: anywhere;
}
.error-card {
  display: grid;
  gap: 8px;
  margin-bottom: 16px;
  border-color: rgba(225, 129, 117, 0.32);
  border-left: 2px solid var(--red);
  background: rgba(225, 129, 117, 0.06);
}
.error-title {
  margin: 0;
  color: var(--red);
  font-size: 14px;
  font-weight: 600;
}
.error-text {
  margin: 0;
  color: var(--text-2);
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}
.error-actions {
  margin-top: 4px;
}
.error-actions .btn:disabled {
  cursor: progress;
  opacity: 0.64;
}
.loading-state {
  display: grid;
  gap: 14px;
}
.skeleton-panel {
  display: grid;
  gap: 12px;
  padding: 18px 20px;
}
.skeleton-line {
  height: 12px;
  width: 72%;
}
.skeleton-line--short {
  width: 32%;
}
.skeleton-block {
  height: 62px;
  width: 100%;
}
.games-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin: 0 0 11px;
}
.games-meta {
  display: flex;
  align-items: center;
  gap: 9px;
}
.updating-note {
  color: var(--text-3);
  font-size: 12px;
}
.game-list {
  display: grid;
  gap: 14px;
}
.report-foot {
  margin: 14px 0 0;
  color: var(--text-3);
  font-size: 11px;
  line-height: 1.6;
  font-variant-numeric: tabular-nums;
}

@media (max-width: 980px) {
  .control-grid {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }
  .refresh-block {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 10px 16px;
    padding-top: 11px;
    border-top: 1px solid var(--line);
  }
  .last-refresh {
    max-width: none;
    text-align: left;
  }
  .refresh-note {
    flex-basis: 100%;
    max-width: none;
    text-align: left;
  }
}
@media (max-width: 700px) {
  .predictions-page {
    padding-bottom: calc(76px + env(safe-area-inset-bottom, 0px));
  }
  .page-actions {
    width: 100%;
  }
  .page-actions .btn {
    width: 100%;
  }
  .day-bar {
    align-items: flex-start;
    padding: 11px 12px;
  }
  .day-heading {
    width: 100%;
  }
  .day-note {
    text-align: left;
  }
}
@media (max-width: 560px) {
  .history-panel {
    padding: 15px 14px;
  }
  .history-head > .btn {
    flex: 1 1 auto;
  }
  .history-controls {
    align-items: stretch;
  }
  .history-field,
  .history-game-field {
    flex: 1 1 100%;
    width: 100%;
  }
  .history-controls .select,
  .history-controls .btn {
    width: 100%;
    min-width: 0;
  }
  .control-panel {
    padding: 15px 14px;
  }
  .control-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 13px;
  }
  .status-block + .status-block {
    padding-top: 12px;
    border-top: 1px solid var(--line);
  }
  .refresh-block {
    padding-top: 12px;
  }
  .refresh-btn {
    flex: 1 1 auto;
    min-height: 36px;
  }
  .counts-note {
    flex-basis: 100%;
    margin-left: 0;
  }
  .skeleton-panel {
    padding: 15px 14px;
  }
}
</style>
