import { reconciliationLabel, wagerFields, wagerStatuses } from '@/types/wagers'
import type { ReconcileRequest, ReconcileReceipt } from '@/types/wagers'
import { traceHeader } from './client'
import type { BetRecord, CorrectWager, CreateWager, SettleWager, WagerBoard, WagerCandidate, WagerFilter, WagerGame, WagerGamePage } from '@/types/wagers'

const BASE = '/api/wagers'
export const WAGER_PAGE_SIZE = 50

const object = (value: unknown): value is Record<string, unknown> => value !== null && typeof value === 'object' && !Array.isArray(value)
const text = (value: unknown): value is string => typeof value === 'string'
const optionalText = (value: unknown) => value === null || text(value)
const date = (value: unknown) => text(value) && /^\d{4}-\d{2}-\d{2}$/.test(value)
const instant = (value: unknown) => text(value) && Number.isFinite(Date.parse(value))
const positiveInteger = (value: unknown) => typeof value === 'number' && Number.isSafeInteger(value) && value > 0

function game(value: unknown): value is WagerGame {
  return object(value) && optionalText(value.game_ref) && date(value.game_date)
    && text(value.home_team) && text(value.away_team)
    && (value.commence_time === null ? value.time_source === null
      : instant(value.commence_time) && (value.time_source === 'schedule' || value.time_source === 'odds'))
}

function cash(value: unknown) {
  return object(value) && wagerStatuses.some(status => value.status === status)
    && ['actual_net', 'risk_amount', 'currency', 'calculated_net', 'calculated_risk', 'difference', 'reason'].every(key => optionalText(value[key]))
    && (value.actual_settled_at === null || instant(value.actual_settled_at)) && typeof value.discrepancy === 'boolean'
}
function cashEvent(value: unknown) {
  return object(value) && cash(value) && instant(value.confirmed_at) && positiveInteger(value.version)
    && text(value.actor) && ['confirm', 'revoke', 'invalidate'].some(action => value.action === action)
}
function record(value: unknown): value is BetRecord {
  return object(value) && text(value.id) && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(value.id)
    && positiveInteger(value.revision) && wagerStatuses.some(status => value.status === status)
    && game(value.game) && wagerFields.every(field => optionalText(value[field]))
    && (value.placed_at === null || instant(value.placed_at))
    && text(value.reconciliation_state) && Object.hasOwn(reconciliationLabel, value.reconciliation_state)
    && (value.reconciliation === null || cashEvent(value.reconciliation))
    && object(value.statistics) && typeof value.statistics.counted === 'boolean'
    && typeof value.statistics.net_counted === 'boolean'
    && Array.isArray(value.statistics.reasons) && value.statistics.reasons.every(reason => typeof reason === 'string')
    && (value.history === undefined || (Array.isArray(value.history) && value.history.every(cashEvent)))
    && instant(value.created_at) && instant(value.updated_at) && (value.settled_at === null || instant(value.settled_at))
}

export class WagerApiError extends Error {
  constructor(
    message: string,
    readonly code: string,
    readonly outcomeUnknown = false,
  ) { super(message) }
}

async function request<T>(path: string, decode: (value: unknown) => value is T, init: RequestInit = {}, signal?: AbortSignal): Promise<T> {
  const writing = init.method === 'POST' || init.method === 'PATCH'
  const controller = new AbortController()
  const abort = () => controller.abort()
  signal?.addEventListener('abort', abort, { once: true })
  if (signal?.aborted) abort()
  const timer = window.setTimeout(abort, 12_000)
  try {
    const response = await fetch(`${BASE}${path}`, {
      ...init, cache: 'no-store', redirect: 'error', signal: controller.signal,
      headers: writing ? { 'Content-Type': 'application/json', Accept: 'application/json' } : { Accept: 'application/json' },
    })
    const body: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      const code = object(body) && text(body.code) ? body.code : 'http_error'
      // 只有明确的 4xx 业务拒收才算「没写进去」。5xx 可能发生在事务提交之后，
      // 一律按结果未确认处理，避免客户端换新请求标识重试而写出两笔。
      const provenRejection = object(body) && text(body.detail) && response.status < 500 && code !== 'http_error'
      const messages: Record<string, string> = {
        storage_unavailable: '本机注单数据库暂不可用，请稍后重试。',
        validation_error: '请核对比赛与成交字段的格式。',
        local_only: '请从本机工作台访问注单。',
        not_found: '没有找到这笔注单。',
        game_stale: '赛程已更新，请重新选择比赛。',
        odds_stale: '盘口快照已超过 15 分钟，请先在「比赛与盘口」更新盘口，或改用已存赛程、手动录入。',
      }
      const trace = traceHeader(response)
      const detail = object(body) && text(body.detail) ? body.detail : `服务返回 HTTP ${response.status}，请稍后重试。`
      const conflicts = object(body) && Array.isArray(body.conflicts)
        ? body.conflicts.flatMap(row => object(row) && text(row.id) ? [row.id] : []) : []
      const message = path === '/reconciliations' ? detail : messages[code] ?? detail
      throw new WagerApiError(`${message}${conflicts.length ? ` 冲突注单：${conflicts.join('、')}` : ''}${trace ? ` 调用编号：${trace}` : ''}`, code, writing && !provenRejection)
    }
    if (!decode(body)) throw new WagerApiError('服务未返回可识别的注单数据。', 'invalid_response', writing)
    return body
  } catch (error) {
    if (error instanceof WagerApiError) throw error
    throw new WagerApiError('未收到本机注单服务的响应。', 'connection_error', writing)
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', abort)
  }
}

export function reconcile(body: ReconcileRequest) {
  return request('/reconciliations', (value): value is ReconcileReceipt => {
    if (!object(value) || value.mode !== body.mode || value.count !== body.items.length
      || !optionalText(value.total_net) || !optionalText(value.currency) || !Array.isArray(value.items)
      || value.items.length !== body.items.length) return false
    // 预览按原输入顺序逐笔比对；错序或错版本不可用于确认。
    return value.items.every((item, index) => {
      const expected = body.items[index]
      return object(item) && cash(item) && item.id === expected.id && item.action === expected.action
        && item.revision === expected.revision + (body.mode === 'commit' ? 1 : 0)
    })
  }, { method: 'POST', body: JSON.stringify(body) })
}

interface WagerPage { items: BetRecord[]; total: number }
export function listWagers(filter: WagerFilter, offset: number, signal?: AbortSignal) {
  const query = new URLSearchParams({ limit: String(WAGER_PAGE_SIZE), offset: String(offset) })
  if (filter.game_date) query.set('game_date', filter.game_date)
  if (filter.status) query.set('status', filter.status)
  if (filter.check === 'unchecked') query.set('unchecked', 'true')
  else if (filter.check) query.set('reconciled', String(filter.check === 'confirmed'))
  return request(`?${query}`, (value): value is WagerPage => object(value)
    && Array.isArray(value.items) && value.items.every(record)
    && typeof value.total === 'number' && Number.isSafeInteger(value.total) && value.total >= 0, {}, signal)
}

const candidates = (value: unknown): value is WagerCandidate[] => Array.isArray(value)
  && value.every(item => game(item) && text(item.game_ref))

const board = (value: unknown): value is WagerBoard => object(value)
  && (value.status === 'available' || value.status === 'empty' || value.status === 'unavailable')
  && (value.fetched_at === null || instant(value.fetched_at)) && typeof value.stale === 'boolean'
  && candidates(value.games)
  && (value.status === 'available' ? value.games.length > 0 : value.games.length === 0)

export function listWagerGames(gameDate: string, signal?: AbortSignal) {
  const query = new URLSearchParams({ game_date: gameDate })
  return request(`/games?${query}`, (value): value is WagerGamePage => object(value)
    && value.game_date === gameDate && candidates(value.games)
    // 盘口候选可跨日期：只有已存赛程必须落在请求日。
    && value.games.every(item => item.game_date === gameDate)
    && (value.availability === 'available' ? value.games.length > 0
      : (value.availability === 'empty' || value.availability === 'unavailable') && value.games.length === 0)
    && board(value.board), {}, signal)
}

const recordPath = (id: string) => `/${encodeURIComponent(id)}`
const recordFor = (id: string) => (value: unknown): value is BetRecord => record(value) && value.id === id
export const readWager = (id: string) => request(recordPath(id), recordFor(id))
export const createWager = (body: CreateWager) => request('', record, { method: 'POST', body: JSON.stringify(body) })
export const correctWager = (id: string, body: CorrectWager) => request(recordPath(id), recordFor(id), { method: 'PATCH', body: JSON.stringify(body) })
export const settleWager = (id: string, body: SettleWager) => request(`${recordPath(id)}/settlement`, recordFor(id), { method: 'PATCH', body: JSON.stringify(body) })
