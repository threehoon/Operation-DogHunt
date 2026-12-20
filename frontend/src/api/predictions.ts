import { traceHeader } from './client'

const DECISIONS = ['recommend', 'lean', 'pass', 'insufficient', 'unrecognized'] as const
const GAME_STATUSES = ['waiting', 'analyzing', 'completed', 'failed', 'not_generated'] as const
const SIDES = ['home', 'away', 'over', 'under'] as const
const REFRESH_STATUSES = ['ok', 'failed', 'cooldown'] as const
const REFRESH_SOURCES = ['auto', 'manual'] as const
const COUNT_KEYS = [
  'planned', 'total', 'completed', 'waiting', 'analyzing', 'not_generated', 'failed',
  'ai_done', 'ai_failed', 'ai_pending', 'ai_disabled', 'ai_missed', 'ai_late',
] as const

export type PredictionDecision = (typeof DECISIONS)[number]
export type PredictionGameStatus = (typeof GAME_STATUSES)[number]
export type PredictionSide = (typeof SIDES)[number]

export interface PredictionMarket {
  decision: PredictionDecision
  decision_label: string
  side: PredictionSide | null
  side_label: string | null
  line: number | null
  line_display: string | null
  book: string | null
  confidence: string | null
  confidence_label: string | null
  probability: number | null
  estimate: number | null
  eligible: boolean
  exclusion: string | null
  exclusion_label: string | null
}

export interface PredictionRules {
  status: PredictionGameStatus
  label: string
  message: string | null
  reason: string | null
  markets: { spread: PredictionMarket | null; total: PredictionMarket | null }
  generated_at: string | null
  message_for_game: string | null
}

export interface PredictionAi {
  state: string
  state_label: string
  message: string | null
  will_use_ai: boolean
  enabled: boolean
  ready: boolean
  blocked_reason: string | null
  blocked_message: string | null
  generated_at: string | null
  outcome: string | null
  model: string | null
  prompt_version: string | null
  prompt_sha256: string | null
  knowledge: Record<string, unknown> | null
  answer: string | null
  markets: { spread: PredictionMarket | null; total: PredictionMarket | null }
}

export interface PregameMarket {
  decision: PredictionDecision
  side: PredictionSide | null
  line: number | null
  estimate: number | null
  quote_at: string | null
}

export interface PregameJudgment {
  markets: Record<'spread' | 'total', PregameMarket>
  injuries: string[]
}

export interface PregamePreview extends PregameJudgment {
  at: string
  odds_at: string | null
  evidence: string[]
  missing: string[]
  disclosures: string[]
  selection: { event_id: string; bookmaker_key: string } | null
}

export interface PregameComparison {
  initial: (PregameJudgment & { at: string }) | null
  current: PregameJudgment
  chat: {
    at: string
    markets: Partial<Record<'spread' | 'total', Pick<PregameMarket, 'decision' | 'side' | 'line'> & { book: string | null }>>
  } | null
}

export interface PredictionGame {
  review?: import('./learning').Review | null
  preview?: PregamePreview | null
  comparison?: PregameComparison | null
  source_id: number | string
  event_id: string | null
  game_id: string | null
  home: string
  away: string
  home_code: string
  away_code: string
  commence_time: string | null
  analyze_at: string | null
  status: PredictionGameStatus
  status_label: string
  message: string | null
  reason: string | null
  rules: PredictionRules
  ai: PredictionAi
  generated_at: string | null
  updated_at: string | null
  has_eligible: boolean
}

export type PredictionPhase = 'active' | 'waiting'

export interface PredictionClosedDay {
  day: string
  games: number
  terminal_games: number
  evidence_at: string
  closed_at: string
}

export interface PredictionProgress {
  phase: PredictionPhase
  active_day: string | null
  closed_through: string | null
  waiting_reason: string | null
  message: string | null
  remaining_games: number | null
  total_games: number | null
  finished_games: number | null
  checked_at: string
  last_closed: PredictionClosedDay | null
}

export interface PredictionDay {
  day: string | null
  timezone: 'America/New_York'
  timezone_label: string
  now: string
  is_today: boolean
  schedule_available: boolean
  games: PredictionGame[]
  message: string | null
  progress: PredictionProgress
}

export interface PredictionStatus {
  now: string
  timezone: 'America/New_York'
  day: string | null
  progress: PredictionProgress
  scheduler: { enabled: boolean; running: boolean; interval_seconds: number }
  last_tick: null | {
    at: string
    day: string | null
    ok: boolean
    elapsed_ms: number
    refreshed: boolean
    refresh_status: string | null
    dispatched: number
    skipped: number
    model_ready: number
    problem: string | null
    error: string | null
  }
  last_refresh: null | {
    at: string
    status: (typeof REFRESH_STATUSES)[number]
    message: string
    source: (typeof REFRESH_SOURCES)[number]
  }
  model: {
    enabled: boolean
    blocked_reason: string | null
    blocked_message: string | null
    provider: string
    model: string | null
    currency: string
    limit_mode?: 'calls'
    max_calls: number
    max_cost: string | null
    used_calls: number
    used_cost: string | null
    remaining_calls: number
    remaining_cost: string | null
    limit_reached: boolean
    approval_ref_set: boolean
  }
  today: Record<(typeof COUNT_KEYS)[number], number>
}

export interface PredictionRefresh {
  ok: true
  message: string
  refreshed: boolean
  at: string
  tick: Record<string, unknown> | null
}

export interface PredictionHistoryDayOption {
  day: string
  game_count: number
}

export interface PredictionHistoryDays {
  read_only: true
  timezone: 'America/New_York'
  timezone_label: string
  days: PredictionHistoryDayOption[]
}

export interface PredictionHistoryReport {
  day: string
  timezone: 'America/New_York'
  timezone_label: string
  read_only: true
  games: PredictionGame[]
  message: string | null
}

type Fields = Record<string, unknown>
const isObject = (value: unknown): value is Fields => !!value && typeof value === 'object' && !Array.isArray(value)
const isText = (value: unknown): value is string => typeof value === 'string'
const isBool = (value: unknown): value is boolean => typeof value === 'boolean'
const isFiniteNumber = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)
const isCount = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
const isNullableCount = (value: unknown): value is number | null => value === null || isCount(value)
const isNullableText = (value: unknown): value is string | null => value === null || isText(value)
const isDecimal = (value: unknown): value is string => isText(value) && /^-?\d+(?:\.\d+)?$/.test(value) && Number.isFinite(Number(value))
const isInstant = (value: unknown): value is string => isText(value) && Number.isFinite(Date.parse(value))
const isNullableInstant = (value: unknown): value is string | null => value === null || isInstant(value)
const isOneOf = <T extends string>(values: readonly T[], value: unknown): value is T => isText(value) && (values as readonly string[]).includes(value)

function isDay(value: unknown): value is string {
  if (!isText(value) || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false
  const [year, month, day] = value.split('-').map(Number)
  const calendar = new Date(Date.UTC(year, month - 1, day))
  return calendar.getUTCFullYear() === year && calendar.getUTCMonth() === month - 1 && calendar.getUTCDate() === day
}

function isNullableDay(value: unknown): value is string | null {
  return value === null || isDay(value)
}

function isClosedDay(value: unknown): value is PredictionClosedDay {
  return isObject(value) && isDay(value.day) && isCount(value.games) && isCount(value.terminal_games)
    && value.terminal_games <= value.games && isInstant(value.evidence_at) && isInstant(value.closed_at)
}

function isProgress(value: unknown): value is PredictionProgress {
  if (!isObject(value) || !isOneOf(['active', 'waiting'] as const, value.phase)) return false
  const activeMatches = value.phase === 'active' ? isDay(value.active_day) : value.active_day === null
  return activeMatches && isNullableDay(value.closed_through) && isNullableText(value.waiting_reason)
    && isNullableText(value.message) && isNullableCount(value.remaining_games)
    && isNullableCount(value.total_games) && isNullableCount(value.finished_games) && isInstant(value.checked_at)
    && (value.last_closed === null || isClosedDay(value.last_closed))
}

function isMarket(value: unknown): value is PredictionMarket {
  return isObject(value) && isOneOf(DECISIONS, value.decision) && isText(value.decision_label)
    && (value.side === null || isOneOf(SIDES, value.side))
    && isNullableText(value.side_label) && (value.line === null || isFiniteNumber(value.line))
    && isNullableText(value.line_display) && isNullableText(value.book)
    && isNullableText(value.confidence) && isNullableText(value.confidence_label)
    && (value.probability === null || isFiniteNumber(value.probability))
    && (value.estimate === null || isFiniteNumber(value.estimate))
    && isBool(value.eligible) && isNullableText(value.exclusion) && isNullableText(value.exclusion_label)
}

function isMarketPair(value: unknown): value is { spread: PredictionMarket | null; total: PredictionMarket | null } {
  return isObject(value)
    && (value.spread === null || isMarket(value.spread)) && (value.total === null || isMarket(value.total))
}

function isRules(value: unknown): value is PredictionRules {
  return isObject(value) && isOneOf(GAME_STATUSES, value.status) && isText(value.label)
    && isNullableText(value.message) && isNullableText(value.reason) && isMarketPair(value.markets)
    && isNullableInstant(value.generated_at) && isNullableText(value.message_for_game)
}

function isAi(value: unknown): value is PredictionAi {
  return isObject(value) && isText(value.state) && isText(value.state_label) && isNullableText(value.message)
    && isBool(value.will_use_ai) && isBool(value.enabled) && isBool(value.ready)
    && isNullableText(value.blocked_reason) && isNullableText(value.blocked_message)
    && isNullableInstant(value.generated_at) && isNullableText(value.outcome)
    && isNullableText(value.model) && isNullableText(value.prompt_version) && isNullableText(value.prompt_sha256)
    && (value.knowledge === null || isObject(value.knowledge)) && isNullableText(value.answer)
    && isMarketPair(value.markets)
}

const isStringList = (value: unknown): value is string[] => Array.isArray(value) && value.every(isText)
const isOptionalNumber = (value: unknown): boolean => value === null || isFiniteNumber(value)

function isPregameMarket(value: unknown): boolean {
  return isObject(value) && isOneOf(DECISIONS, value.decision)
    && (value.side === null || isOneOf(SIDES, value.side)) && isOptionalNumber(value.line)
}

function isJudgment(value: unknown): value is PregameJudgment & Fields {
  return isObject(value) && isStringList(value.injuries) && isObject(value.markets)
    && ['spread', 'total'].every((key) => {
      const market = (value.markets as Fields)[key]
      return isObject(market) && isPregameMarket(market) && isOptionalNumber(market.estimate) && isNullableInstant(market.quote_at)
    })
}

function isPregamePreview(value: unknown): value is PregamePreview {
  return isJudgment(value) && isInstant(value.at) && isNullableInstant(value.odds_at)
    && isStringList(value.evidence) && isStringList(value.missing) && isStringList(value.disclosures)
    && (value.selection === null || (isObject(value.selection) && isText(value.selection.event_id) && isText(value.selection.bookmaker_key)))
}

function isComparison(value: unknown): value is PregameComparison {
  if (!isObject(value) || !isJudgment(value.current)) return false
  if (value.initial !== null && (!isJudgment(value.initial) || !isInstant(value.initial.at))) return false
  if (value.chat === null) return true
  return isObject(value.chat) && isInstant(value.chat.at) && isObject(value.chat.markets)
    && Object.values(value.chat.markets).every((row) => isObject(row) && isPregameMarket(row) && isNullableText(row.book))
}

function isGame(value: unknown): value is PredictionGame {
  if (!isObject(value)) return false
  const source = value.source_id
  return ((isText(source) && source.length > 0) || (isFiniteNumber(source) && Number.isSafeInteger(source)))
    && isNullableText(value.event_id) && isNullableText(value.game_id)
    && isText(value.home) && isText(value.away) && isText(value.home_code) && isText(value.away_code)
    && isNullableInstant(value.commence_time) && isNullableInstant(value.analyze_at)
    && isOneOf(GAME_STATUSES, value.status) && isText(value.status_label)
    && isNullableText(value.message) && isNullableText(value.reason)
    && isRules(value.rules) && isAi(value.ai)
    && (value.preview == null || isPregamePreview(value.preview))
    && (value.comparison == null || isComparison(value.comparison))
    && isNullableInstant(value.generated_at) && isNullableInstant(value.updated_at) && isBool(value.has_eligible)
}

function isDayReport(value: unknown): value is PredictionDay {
  if (!isObject(value) || !isProgress(value.progress)) return false
  const dayMatches = value.progress.phase === 'active' ? isDay(value.day) : value.day === null
  return dayMatches && value.timezone === 'America/New_York'
    && isText(value.timezone_label) && isInstant(value.now) && isBool(value.is_today)
    && isBool(value.schedule_available) && Array.isArray(value.games) && value.games.every(isGame)
    && isNullableText(value.message)
}

function isLastTick(value: unknown): boolean {
  return value === null || (isObject(value) && isInstant(value.at) && isNullableDay(value.day) && isBool(value.ok)
    && isFiniteNumber(value.elapsed_ms) && value.elapsed_ms >= 0 && isBool(value.refreshed)
    && isNullableText(value.refresh_status) && isCount(value.dispatched) && isCount(value.skipped)
    && isCount(value.model_ready) && isNullableText(value.problem) && isNullableText(value.error))
}

function isStatus(value: unknown): value is PredictionStatus {
  if (!isObject(value) || !isInstant(value.now) || value.timezone !== 'America/New_York') return false
  const scheduler = value.scheduler
  const refresh = value.last_refresh
  const model = value.model
  const today = value.today
  return isNullableDay(value.day) && isProgress(value.progress)
    && isObject(scheduler) && isBool(scheduler.enabled) && isBool(scheduler.running)
    && isFiniteNumber(scheduler.interval_seconds) && scheduler.interval_seconds > 0
    && isLastTick(value.last_tick)
    && (refresh === null || (isObject(refresh) && isInstant(refresh.at) && isOneOf(REFRESH_STATUSES, refresh.status)
      && isOneOf(REFRESH_SOURCES, refresh.source) && isText(refresh.message)))
    && isObject(model) && isBool(model.enabled) && isNullableText(model.blocked_reason) && isNullableText(model.blocked_message)
    && isText(model.provider) && isNullableText(model.model) && isText(model.currency) && model.currency.length > 0
    && isCount(model.max_calls) && isCount(model.used_calls) && isCount(model.remaining_calls)
    && (model.limit_mode === 'calls'
      ? model.max_cost === null && model.used_cost === null && model.remaining_cost === null
      : isDecimal(model.max_cost) && isDecimal(model.used_cost) && isDecimal(model.remaining_cost))
    && isBool(model.limit_reached) && isBool(model.approval_ref_set)
    && isObject(today) && COUNT_KEYS.every((key) => isCount(today[key]))
}

function isRefresh(value: unknown): value is PredictionRefresh {
  return isObject(value) && value.ok === true && isText(value.message) && isBool(value.refreshed)
    && isInstant(value.at) && (value.tick === null || isObject(value.tick))
}

function isHistoryDayOption(value: unknown): value is PredictionHistoryDayOption {
  return isObject(value) && isDay(value.day) && isCount(value.game_count) && value.game_count > 0
}

function isHistoryDays(value: unknown): value is PredictionHistoryDays {
  return isObject(value) && value.read_only === true && value.timezone === 'America/New_York'
    && isText(value.timezone_label) && Array.isArray(value.days) && value.days.every(isHistoryDayOption)
}

function isHistoryReport(value: unknown): value is PredictionHistoryReport {
  return isObject(value) && isDay(value.day) && value.timezone === 'America/New_York'
    && isText(value.timezone_label) && value.read_only === true
    && Array.isArray(value.games) && value.games.every(isGame) && isNullableText(value.message)
}

async function request<T>(path: string, method: 'GET' | 'POST', check: (value: unknown) => value is T, signal: AbortSignal): Promise<T> {
  const timeout = AbortSignal.timeout(method === 'POST' ? 45000 : 15000)
  let response: Response
  try {
    const headers: Record<string, string> = { Accept: 'application/json' }
    if (path.startsWith('/preview/')) headers['Content-Type'] = 'application/json'
    response = await fetch(`/api/v1/predictions${path}`, {
      method, headers, signal: AbortSignal.any([signal, timeout]), cache: 'no-store', redirect: 'error',
    })
  } catch {
    if (signal.aborted) throw new Error('请求已取消。')
    if (timeout.aborted) throw new Error(method === 'POST' ? '更新请求超时，结果尚未确认；请稍后重试并查看最新状态。' : '读取预测超时，请确认后端正在运行后重试。')
    throw new Error(method === 'POST' ? '无法连接后端，尚未确认更新是否生效；请确认后端正在运行后重试。' : '无法连接后端，请确认后端正在运行。')
  }
  const trace = traceHeader(response)
  const suffix = trace ? ` 调用编号：${trace}` : ''
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const fallback = method === 'POST' ? `更新请求失败（HTTP ${response.status}）。` : `预测读取失败（HTTP ${response.status}）。`
    const message = isObject(body) && isText(body.detail) && body.detail.trim() ? body.detail : fallback
    throw new Error(message + suffix)
  }
  if (!check(body)) {
    throw new Error(`${method === 'POST' ? '更新响应' : '预测数据'}格式不正确，请稍后重试。` + suffix)
  }
  return body
}

export function getPredictionDay(signal: AbortSignal): Promise<PredictionDay> {
  return request('/today', 'GET', isDayReport, signal)
}

export function getPredictionStatus(signal: AbortSignal): Promise<PredictionStatus> {
  return request('/status', 'GET', isStatus, signal)
}

export function refreshPredictions(signal: AbortSignal): Promise<PredictionRefresh> {
  return request('/refresh', 'POST', isRefresh, signal)
}

export function getPredictionHistoryDays(signal: AbortSignal): Promise<PredictionHistoryDays> {
  return request('/history/days', 'GET', isHistoryDays, signal)
}

export function getPredictionHistoryDay(day: string, signal: AbortSignal): Promise<PredictionHistoryReport> {
  return request(`/history?day=${encodeURIComponent(day)}`, 'GET', isHistoryReport, signal)
}

export function analyzePregame(sourceId: number, day: string, signal: AbortSignal): Promise<PregamePreview> {
  return request(`/preview/${sourceId}?day=${encodeURIComponent(day)}`, 'POST', isPregamePreview, signal)
}
