import { traceHeader } from './client'
import { outcomes, relations, type ComparisonRow } from './comparison'
import { daily, decisions, engines, type Evaluation, type Sample } from './evaluation'
import { reviewCategories, reviewStatuses } from './review'
import { wagerStatuses, type WagerStatus } from '@/types/wagers'
import type { StatFilter } from '@/types/statistics'

export const gameSources = { daily: '自主分析', chat: '用户主动分析', wager: '个人注单' }
export const gameResults = { pending: '待终场', home_win: '主胜', away_win: '客胜' }
export const gameMarkets = { spread: '让分', total: '大小分' }
export const gameLimit = 50
export type Origin = 'games' | 'comparison' | 'evaluation'
type Source = keyof typeof gameSources
type Engine = keyof typeof engines
type GameFields = {
  source: Source; engine: Engine; market: keyof typeof gameMarkets; team: string; result: keyof typeof gameResults | 'final'
  review_category: keyof typeof reviewCategories; review_status: 'all' | 'none' | keyof typeof reviewStatuses
}
export type GameFilter = StatFilter & Partial<GameFields>
export interface Game {
  game_id: string; game_revision: number; current_revision: number; game_date: string
  away_team: string; home_team: string; commence_time: string | null; sources: Source[]
  prediction_count: number; wager_count: number; away_score: number | null; home_score: number | null
  result_revision: number | null; result: keyof typeof gameResults
  review_category?: keyof typeof reviewCategories | null; review_status?: keyof typeof reviewStatuses | null
}
export interface GameList {
  as_of: string; scope: Evaluation['scope']; filters: { [K in keyof GameFields]: GameFields[K] | null }
  items: Game[]; total: number; next_offset: number | null
}
type Run = { run_id: string | null; slot_id: string | null; source: 'daily' | 'chat'; phase: keyof typeof daily | 'chat'; snapshot_hash: string | null; book: string | null }
type Wager = Pick<ComparisonRow, 'wager_id' | 'revision' | 'placed_at' | 'market' | 'side' | 'line' | 'odds' | 'odds_format' | 'stake' | 'amount_basis' | 'currency' | 'decision_source' | 'prediction_id' | 'status' | 'relation' | 'outcome' | 'reasons' | 'rule_confirmed' | 'ai_verdict' | 'personal_verdict'>
export type TimelineEvent = { id: string; at: string | null } & (
  | { kind: 'slot'; slot_id: string; engine: Engine; phase: keyof typeof daily; state: string; deadline: string | null; locked_at: string | null; reason: string | null }
  | (Run & { kind: 'snapshot'; engine: Engine | null; captured_at: string | null; staged_at: string | null; sources: string[] })
  | (Run & { kind: 'prediction'; engine: Engine; prediction_id: string; market: keyof typeof gameMarkets; decision: keyof typeof decisions | 'unrecognized'; first: boolean; final: boolean; basis: string[]; missing: string[]; version: string | null } & Pick<Sample, 'side' | 'line' | 'confidence' | 'eligible' | 'reason' | 'verdict' | 'result_revision'>)
  | { kind: 'reference'; prediction_id: string; marked_pregame: boolean }
  | (Wager & { kind: 'wager' })
  | { kind: 'result'; withdrawn_at: string | null; result_revision: number; home_score: number; away_score: number; captured_at: string | null; current: boolean }
  | { kind: 'reconciliation'; wager_id: string; version: number; action: 'confirm' | 'revoke' | 'invalidate'; status: WagerStatus; actual_net: string | null; currency: string | null; actual_settled_at: string | null; current: boolean }
)
export type GameTarget = Pick<Game, 'game_id' | 'game_revision'> & { prediction_id: string | null; origin: Origin }
export type Timeline = Pick<GameTarget, 'origin' | 'prediction_id'> & { as_of: string; game: Game; events: TimelineEvent[] }
export class TimelineError extends Error {
  constructor(message: string, readonly status = 0) { super(message) }
}
const object = (x: unknown): x is Record<string, unknown> => !!x && typeof x === 'object' && !Array.isArray(x)
const text = (x: unknown): x is string => typeof x === 'string'
const texts = (x: unknown): x is string[] => Array.isArray(x) && x.every(text)
const uuid = (x: unknown) => text(x) && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(x)
const instant = (x: unknown) => text(x) && Number.isFinite(Date.parse(x))
const day = (x: unknown) => text(x) && /^\d{4}-\d{2}-\d{2}$/.test(x) && instant(x)
const count = (x: unknown): x is number => typeof x === 'number' && Number.isSafeInteger(x) && x >= 0
const revision = (x: unknown) => count(x) && x > 0
const key = (labels: object, x: unknown) => text(x) && Object.hasOwn(labels, x)
const decimal = (x: unknown) => x === null || (text(x) && /^[+-]?\d+(\.\d+)?$/.test(x))
const optional = (test: (x: unknown) => boolean) => (x: unknown) => x === null || test(x)
function game(v: unknown): v is Game {
  return object(v) && uuid(v.game_id) && revision(v.game_revision) && revision(v.current_revision) && day(v.game_date)
    && text(v.home_team) && text(v.away_team) && optional(instant)(v.commence_time) && texts(v.sources)
    && v.sources.every(s => key(gameSources, s)) && count(v.prediction_count) && count(v.wager_count)
    && key(gameResults, v.result) && [v.result_revision, v.home_score, v.away_score].every(optional(count))
    && ((v.review_status == null && v.review_category == null)
      || (key(reviewStatuses, v.review_status) && key(reviewCategories, v.review_category)))
}
function event(v: unknown): v is TimelineEvent {
  if (!object(v) || !text(v.id) || !optional(instant)(v.at)) return false
  switch (v.kind) {
    case 'slot': return text(v.slot_id) && key(engines, v.engine) && key(daily, v.phase) && text(v.state)
      && [v.deadline, v.locked_at].every(optional(instant)) && optional(text)(v.reason)
    case 'snapshot': case 'prediction':
      if (!(v.kind === 'snapshot' ? optional(text)(v.run_id) : text(v.run_id)) || ![v.slot_id, v.book, v.snapshot_hash].every(optional(text))
        || !(v.source === 'daily' ? key(daily, v.phase) : v.source === 'chat' && v.phase === 'chat')) return false
      if (v.kind === 'snapshot') return (v.engine === null || key(engines, v.engine)) && texts(v.sources)
        && [v.captured_at, v.staged_at].every(optional(instant))
      return uuid(v.prediction_id) && key(engines, v.engine) && key(gameMarkets, v.market)
        && (key(decisions, v.decision) || v.decision === 'unrecognized') && [v.first, v.final, v.eligible].every(x => typeof x === 'boolean')
        && texts(v.basis) && texts(v.missing) && [v.side, v.reason, v.confidence, v.version].every(optional(text))
        && (v.line === null || Number.isFinite(v.line)) && optional(count)(v.result_revision)
        && [null, 'win', 'loss', 'push', 'pending'].some(s => s === v.verdict)
    case 'reference': return uuid(v.prediction_id) && typeof v.marked_pregame === 'boolean'
    case 'wager': return uuid(v.wager_id) && revision(v.revision) && optional(instant)(v.placed_at) && optional(uuid)(v.prediction_id)
      && [v.odds, v.line, v.stake].every(decimal) && [v.market, v.side, v.odds_format, v.amount_basis, v.currency, v.decision_source].every(optional(text))
      && typeof v.rule_confirmed === 'boolean' && [v.ai_verdict, v.personal_verdict].every(x => [null, 'win', 'loss', 'push'].some(s => s === x))
      && wagerStatuses.some(s => s === v.status) && key(relations, v.relation) && key(outcomes, v.outcome) && texts(v.reasons)
    case 'result': return revision(v.result_revision) && count(v.home_score) && count(v.away_score)
      && optional(instant)(v.withdrawn_at) && optional(instant)(v.captured_at) && typeof v.current === 'boolean'
    case 'reconciliation': return uuid(v.wager_id) && revision(v.version) && wagerStatuses.some(s => s === v.status) && decimal(v.actual_net)
      && optional(text)(v.currency) && optional(instant)(v.actual_settled_at) && typeof v.current === 'boolean'
      && ['confirm', 'revoke', 'invalidate'].some(s => s === v.action)
    default: return false
  }
}
async function request<T>(suffix: string, signal: AbortSignal, valid: (v: unknown) => v is T): Promise<T> {
  const timeout = AbortSignal.timeout(15000)
  try {
    const response = await fetch(`/api/statistics/games${suffix}`, { cache: 'no-store', redirect: 'error', signal: AbortSignal.any([signal, timeout]), headers: { Accept: 'application/json' } })
    const trace = traceHeader(response)
    const info = trace ? ` 调用编号：${trace}` : ''
    if (!response.ok) {
      const messages: Record<number, string> = { 404: '找不到对应版本的比赛或判断。', 409: '档案摘要校验失败，无法展示这份记录。', 422: '请检查日期、球队缩写和比赛版本。' }
      throw new TimelineError((messages[response.status] ?? `读取比赛失败（HTTP ${response.status}）。`) + info, response.status)
    }
    const data: unknown = await response.json().catch(() => null)
    if (!valid(data)) throw new TimelineError('返回的比赛、版本或事件与请求不符。' + info)
    return data
  } catch (error) {
    if (signal.aborted || error instanceof TimelineError) throw error
    throw new TimelineError(timeout.aborted ? '读取比赛超时。' : '无法连接本机服务。')
  }
}
export function getGames(filter: GameFilter, offset: number, signal: AbortSignal) {
  const params = new URLSearchParams({ ...filter, limit: String(gameLimit), offset: String(offset) })
  return request(`?${params}`, signal, (v): v is GameList => {
    if (!object(v) || !instant(v.as_of) || !object(v.scope) || v.scope.timezone !== 'America/New_York'
      || !object(v.filters) || !count(v.total) || !Array.isArray(v.items) || !v.items.every(game)) return false
    const fields = v.filters
    const keys = ['source', 'engine', 'market', 'team', 'result'] as const
    return keys.every(k => fields[k] === (filter[k] ?? null))
      && (fields.review_category ?? null) === (filter.review_category ?? null)
      && (fields.review_status ?? null) === (filter.review_status ?? null)
      && [v.scope.from, v.scope.to].every(optional(day))
      && v.items.length === Math.min(gameLimit, Math.max(0, v.total - offset))
      && v.next_offset === (offset + gameLimit < v.total ? offset + gameLimit : null)
      && new Set(v.items.map(g => `${g.game_id}/${g.game_revision}`)).size === v.items.length
  })
}
export function getTimeline(target: GameTarget, signal: AbortSignal) {
  const { game_id, game_revision, prediction_id, origin } = target
  if (!uuid(game_id) || !revision(game_revision) || !optional(uuid)(prediction_id)) throw new TimelineError('请检查比赛编号、版本和判断编号。', 422)
  const params = new URLSearchParams({ game_revision: String(game_revision), origin })
  if (prediction_id) params.set('prediction_id', prediction_id)
  return request(`/${game_id}?${params}`, signal, (v): v is Timeline => object(v) && instant(v.as_of) && game(v.game)
    && v.game.game_id === game_id && v.game.game_revision === game_revision && v.origin === origin && v.prediction_id === prediction_id
    && Array.isArray(v.events) && v.events.every(event) && new Set(v.events.map(e => e.id)).size === v.events.length
    && (!prediction_id || v.events.some(e => e.kind === 'prediction' && e.prediction_id === prediction_id)))
}
