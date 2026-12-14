import { traceHeader } from './client'
import { decisions, engines } from './evaluation'
import type { Game, gameMarkets } from './timeline'

export const reviewCategories = {
  data: '数据', algorithm: '算法', model: '模型', interaction: '交互', incident: '突发事件', unknown: '暂不能判断',
}
export const reviewStatuses = { draft: '草稿', confirmed: '人工确认' }
export const reviewFields = {
  fact_note: '事实备注', hypothesis: '原因假设', support: '支持证据', counterexample: '反例', unknowns: '未知项', conclusion: '人工结论',
}
export type ReviewMarket = keyof typeof gameMarkets
export type ReviewScope = Pick<Game, 'game_id' | 'game_revision'> & { market: ReviewMarket }
export type ReviewText = Record<keyof typeof reviewFields, string | null>
export type ReviewDraft = ReviewText & { category: keyof typeof reviewCategories; evidence_ids: string[] }
export type ReviewRequest = ReviewScope & ReviewDraft & {
  expected_version: number; evidence_hash: string; client_request_id: string; status: keyof typeof reviewStatuses
}
export interface ReviewPrediction {
  id: string; prediction_id: string; source: 'chat' | 'daily'; engine: keyof typeof engines
  decision: keyof typeof decisions | 'unrecognized'; side: string | null; line: string | null
  locked_at: string; snapshot_hash: string; verdict: 'win' | 'loss' | 'push' | 'pending' | null
}
type Facts = Pick<Game, 'game_date' | 'away_team' | 'home_team' | 'commence_time' | 'away_score' | 'home_score' | 'result_revision'>
  & { predictions: ReviewPrediction[] }
export type Review = Omit<ReviewRequest, 'expected_version'> & { id: string; version: number; recorded_at: string; facts: Facts }
export type ReviewReport = ReviewScope & {
  version: number; evidence_hash: string; facts: Facts; can_save: boolean; reason: string | null; history: Review[]
}
export class ReviewError extends Error {
  constructor(message: string, readonly status: number, readonly uncertain = false) { super(message) }
}

const path = '/api/statistics/reviews'
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v: unknown): v is string => typeof v === 'string'
const optionalText = (v: unknown) => v === null || text(v)
const instant = (v: unknown) => text(v) && Number.isFinite(Date.parse(v))
const uuid = (v: unknown) => text(v) && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(v)
const digest = (v: unknown) => text(v) && /^[\da-f]{64}$/i.test(v)
const count = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const inScope = (v: Record<string, unknown>, q: ReviewScope) => v.game_id === q.game_id && v.game_revision === q.game_revision && v.market === q.market
function prediction(v: unknown): v is ReviewPrediction {
  return object(v) && uuid(v.prediction_id) && v.id === `prediction:${v.prediction_id}`
    && (v.source === 'daily' || v.source === 'chat') && text(v.engine) && Object.hasOwn(engines, v.engine)
    && text(v.decision) && (v.decision === 'unrecognized' || Object.hasOwn(decisions, v.decision))
    && optionalText(v.side) && optionalText(v.line) && instant(v.locked_at) && text(v.snapshot_hash)
    && [null, 'win', 'loss', 'push', 'pending'].some(item => item === v.verdict)
}
function facts(v: unknown, scope: ReviewScope): v is Facts {
  return object(v) && inScope(v, scope) && text(v.game_date) && text(v.home_team) && text(v.away_team)
    && (v.commence_time === null || instant(v.commence_time))
    && [v.away_score, v.home_score, v.result_revision].every(n => n === null || count(n))
    && Array.isArray(v.predictions) && v.predictions.every(prediction)
    && new Set(v.predictions.map(p => p.id)).size === v.predictions.length
}
function review(v: unknown, scope: ReviewScope): v is Review {
  if (!object(v) || !inScope(v, scope) || !uuid(v.id) || !uuid(v.client_request_id) || !instant(v.recorded_at)
    || !digest(v.evidence_hash) || !count(v.version) || !v.version || !facts(v.facts, scope)
    || !text(v.category) || !Object.hasOwn(reviewCategories, v.category)
    || !text(v.status) || !Object.hasOwn(reviewStatuses, v.status) || !Object.keys(reviewFields).every(k => optionalText(v[k]))) return false
  const allowed = new Set(v.facts.predictions.map(p => p.id))
  return Array.isArray(v.evidence_ids) && v.evidence_ids.length <= 32 && v.evidence_ids.every(id => allowed.has(id))
    && new Set(v.evidence_ids).size === v.evidence_ids.length
}
export function matchesReview(row: Review, input: ReviewRequest) {
  return row.client_request_id === input.client_request_id && row.version === input.expected_version + 1
    && row.evidence_hash === input.evidence_hash && row.category === input.category && row.status === input.status
    && row.evidence_ids.length === input.evidence_ids.length && row.evidence_ids.every(id => input.evidence_ids.includes(id))
    && (Object.keys(reviewFields) as (keyof ReviewText)[]).every(key => row[key] === input[key])
}
async function request<T>(url: string, valid: (v: unknown) => v is T, signal?: AbortSignal, body?: ReviewRequest): Promise<T> {
  const timeout = AbortSignal.timeout(15000)
  try {
    const response = await fetch(url, {
      cache: 'no-store', redirect: 'error', signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
      method: body ? 'POST' : 'GET', body: body ? JSON.stringify(body) : undefined,
      headers: body ? { 'Content-Type': 'application/json', Accept: 'application/json' } : { Accept: 'application/json' },
    })
    const trace = traceHeader(response)
    const info = trace ? ` 调用编号：${trace}` : ''
    const data: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      const detail = object(data) && text(data.detail) ? data.detail : ''
      const rejected = response.status >= 400 && response.status < 500 && detail && object(data) && text(data.code)
      throw new ReviewError((detail || `复盘服务返回 HTTP ${response.status}。`) + info, response.status, !!body && !rejected)
    }
    if (!valid(data)) throw new ReviewError('返回的比赛、复盘版本或依据与请求不符。' + info, response.status, !!body)
    return data
  } catch (e) {
    if (e instanceof ReviewError || signal?.aborted) throw e
    throw new ReviewError(timeout.aborted ? '复盘请求超时。' : '未收到本机复盘服务的响应。', 0, !!body)
  }
}
export function getReviews(scope: ReviewScope, signal: AbortSignal) {
  const params = new URLSearchParams({ ...scope, game_revision: String(scope.game_revision) })
  return request(`${path}?${params}`, (v): v is ReviewReport => {
    if (!object(v) || !inScope(v, scope) || !count(v.version) || !digest(v.evidence_hash) || !facts(v.facts, scope)
      || typeof v.can_save !== 'boolean' || !optionalText(v.reason) || !Array.isArray(v.history)) return false
    const version = v.version
    return v.history.length === version && v.history.every((row, i) => review(row, scope) && row.version === version - i)
  }, signal)
}
export function saveReview(input: ReviewRequest) {
  return request(path, (v): v is Review => review(v, input) && matchesReview(v, input), undefined, input)
}
