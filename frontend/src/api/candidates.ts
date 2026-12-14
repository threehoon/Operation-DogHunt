import { traceHeader } from './client'
import { reviewCategories, type ReviewMarket, type ReviewText } from './review'
import { gameMarkets, type Game } from './timeline'

export const caseRoles = { support: '支持异常', counterexample: '反例', missing: '缺失' }
export const journalStates = { absent: '未提议', proposed: '已提议', verified: '已复验', approved: '已批准', withdrawn: '已撤回' }
export type CandidateCase = Pick<Game, 'game_id' | 'game_revision' | 'game_date' | 'home_team' | 'away_team'>
  & Pick<ReviewText, 'support' | 'counterexample' | 'unknowns' | 'fact_note'>
  & { review_id: string; version: number; evidence_ids: string[]; role: keyof typeof caseRoles; reason: string | null }
export const journalActions = { propose: '提议', verify: '复验', approve: '批准', withdraw: '撤回' }
interface JournalEvent { action: keyof typeof journalActions; sequence: number; actor: string; recorded_at: string }
export interface JournalStatus {
  hypothesis_id: string; state: keyof typeof journalStates; events: JournalEvent[]; approval_hash: string | null
}
export interface CandidateGroup {
  hypothesis_id: string | null; market: ReviewMarket; category: keyof typeof reviewCategories
  statement: string | null; refutation: string | null; sample_n: number; unavailable: number; cases: CandidateCase[]
  can_submit: boolean; reasons: string[]; status: JournalStatus | null
}
export interface CandidateReport { as_of: string; journal_available: boolean; groups: CandidateGroup[] }
interface Receipt { created: boolean; status: JournalStatus }
export class CandidateError extends Error {
  constructor(message: string, readonly status = 0, readonly uncertain = false) { super(message) }
}

const path = '/api/statistics/candidates'
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v: unknown): v is string => typeof v === 'string'
const nullable = (v: unknown) => v === null || text(v)
const instant = (v: unknown) => text(v) && Number.isFinite(Date.parse(v))
const strings = (v: unknown) => Array.isArray(v) && v.every(text)
const count = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
export const hypothesisId = (v: unknown): v is string => text(v) && /^[a-f0-9]{64}$/.test(v)
function journalEvent(v: unknown): v is JournalEvent {
  return record(v) && count(v.sequence) && text(v.action) && Object.hasOwn(journalActions, v.action)
    && text(v.actor) && !!v.actor.trim() && instant(v.recorded_at)
}
function status(v: unknown, id: string): v is JournalStatus {
  if (!record(v) || v.hypothesis_id !== id || !Array.isArray(v.events) || !v.events.every(journalEvent)) return false
  let state: JournalStatus['state'] = 'absent'
  let previous: JournalEvent | undefined
  for (const event of v.events) {
    if (previous && (event.sequence <= previous.sequence || Date.parse(event.recorded_at) < Date.parse(previous.recorded_at))) return false
    if (event.action === 'propose' && state === 'absent') state = 'proposed'
    else if (event.action === 'verify' && state === 'proposed') state = 'verified'
    else if (event.action === 'approve' && state === 'verified') state = 'approved'
    else if (event.action === 'withdraw' && state !== 'absent' && state !== 'withdrawn') state = 'withdrawn'
    else return false
    previous = event
  }
  return v.state === state && (state === 'approved' ? hypothesisId(v.approval_hash) : v.approval_hash === null)
}
export function getCandidateStatus(id: string, signal: AbortSignal) {
  if (!hypothesisId(id)) throw new CandidateError('请填写 64 位小写十六进制假设编号。')
  return request(`${path}/${id}`, (v): v is JournalStatus => status(v, id), signal)
}
function evidence(v: unknown): v is CandidateCase {
  return record(v) && text(v.review_id) && count(v.version) && text(v.game_id) && count(v.game_revision)
    && text(v.game_date) && text(v.away_team) && text(v.home_team) && strings(v.evidence_ids)
    && text(v.role) && Object.hasOwn(caseRoles, v.role)
    && [v.support, v.counterexample, v.unknowns, v.fact_note, v.reason].every(nullable)
}
function group(v: unknown, market: ReviewMarket | ''): v is CandidateGroup {
  return record(v) && text(v.market) && Object.hasOwn(gameMarkets, v.market) && (!market || market === v.market)
    && text(v.category) && Object.hasOwn(reviewCategories, v.category) && nullable(v.statement) && nullable(v.refutation)
    && count(v.sample_n) && count(v.unavailable) && Array.isArray(v.cases) && v.cases.every(evidence)
    && v.sample_n === v.cases.filter(item => item.role !== 'missing').length && v.cases.length === v.sample_n + v.unavailable
    && typeof v.can_submit === 'boolean' && strings(v.reasons)
    && (v.hypothesis_id === null ? v.status === null : hypothesisId(v.hypothesis_id) && (v.status === null || status(v.status, v.hypothesis_id)))
}
async function request<T>(url: string, valid: (v: unknown) => v is T, signal: AbortSignal, body?: string): Promise<T> {
  const timeout = AbortSignal.timeout(15000)
  try {
    const response = await fetch(url, {
      signal: AbortSignal.any([signal, timeout]), cache: 'no-store', redirect: 'error', method: body ? 'POST' : 'GET', body,
      headers: body ? { 'Content-Type': 'application/json', Accept: 'application/json' } : { Accept: 'application/json' },
    })
    const trace = traceHeader(response)
    const suffix = trace ? ` 调用编号：${trace}` : ''
    const data: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      const detail = record(data) && text(data.detail) ? data.detail : `候选服务返回 HTTP ${response.status}。`
      throw new CandidateError(detail + suffix, response.status, !!body && ![400, 404, 409, 422].includes(response.status))
    }
    if (!valid(data)) throw new CandidateError('候选证据或假设编号无法核实。' + suffix, response.status, !!body)
    return data
  } catch (error) {
    if (signal.aborted || error instanceof CandidateError) throw error
    throw new CandidateError(timeout.aborted ? '候选请求超时。' : '未收到候选服务的响应。', 0, !!body)
  }
}
export function getCandidates(market: ReviewMarket | '', signal: AbortSignal) {
  return request(market ? `${path}?market=${market}` : path, (v): v is CandidateReport =>
    record(v) && instant(v.as_of) && typeof v.journal_available === 'boolean' && Array.isArray(v.groups)
    && v.groups.every(item => group(item, market)), signal)
}
export function proposeCandidate(id: string, actor: string, confirm: boolean, signal: AbortSignal) {
  if (!hypothesisId(id) || !actor.trim() || [...actor].length > 64 || !confirm) throw new CandidateError('请核对编号、提议人和确认选项。')
  return request(`${path}/propose`, (v): v is Receipt => record(v) && typeof v.created === 'boolean'
    && status(v.status, id) && v.status.state !== 'absent', signal, JSON.stringify({ hypothesis_id: id, actor: actor.trim(), confirm }))
}
