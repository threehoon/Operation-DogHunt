import type { StatFilter } from '@/types/statistics'
import { wagerStatuses, type WagerStatus } from '@/types/wagers'
import type { Prediction } from './references'
import { traceHeader } from './client'

export const relations = { same: '方向一致', opposite: '方向相反', watch: 'AI 观望', unanalyzed: '未分析', incomparable: '无法比较' }
export const outcomes = { both_right: '双方正确', ai_only: '仅 AI 正确', personal_only: '仅个人正确', both_wrong: '双方错误', push: '走盘', excluded: '排除' }
export const sources = ['ai', 'personal', 'joint', 'external', 'unmarked'] as const
export type ComparisonFilter = StatFilter & {
  relation?: keyof typeof relations
  decision_source?: typeof sources[number]
  outcome?: keyof typeof outcomes
}
type Verdict = 'win' | 'loss' | 'push' | null
export interface ComparisonRow {
  wager_id: string
  revision: number
  game_id: string | null
  game_revision: number | null
  game_date: string
  home_team: string
  away_team: string
  placed_at: string | null
  market: Prediction['market'] | null
  side: Prediction['side']
  selection: string | null
  line: string | null
  odds: string | null
  odds_format: 'american' | 'decimal' | null
  stake: string | null
  currency: string | null
  amount_basis: 'risk' | 'to_win' | null
  status: WagerStatus
  decision_source: typeof sources[number]
  relation: keyof typeof relations
  outcome: keyof typeof outcomes
  reasons: string[]
  prediction_id: string | null
  engine: Prediction['engine'] | null
  source: string | null
  decision: Prediction['decision'] | null
  ai_market: Prediction['market'] | null
  ai_side: Prediction['side']
  ai_line: string | null
  book: string | null
  locked_at: string | null
  marked_at: string | null
  ai_verdict: Verdict
  personal_verdict: Verdict
  home_score: number | null
  away_score: number | null
  result_revision: number | null
  rule_confirmed: boolean
}
export interface ComparisonPage {
  scope: { from: string; to: string; timezone: 'America/New_York' }
  as_of: string
  version: string
  total: number
  next_cursor: string | null
  summary: Record<keyof typeof outcomes | 'wagers' | 'strict' | 'ai_games', number>
  items: ComparisonRow[]
}
export type RuleChange = Pick<ComparisonRow, 'wager_id' | 'revision'> & { confirmed: boolean; client_request_id: string }
export class ComparisonError extends Error {
  constructor(message: string, readonly stale = false, readonly uncertain = false) { super(message) }
}

const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v: unknown): v is string => typeof v === 'string'
const uuid = (v: unknown) => text(v) && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(v)
const day = (v: unknown) => text(v) && /^\d{4}-\d{2}-\d{2}$/.test(v) && Number.isFinite(Date.parse(v))
const instant = (v: unknown) => text(v) && Number.isFinite(Date.parse(v))
const count = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const choice = (v: unknown, ...options: string[]) => v === null || (text(v) && options.includes(v))
function row(v: unknown): v is ComparisonRow {
  return object(v) && uuid(v.wager_id) && count(v.revision) && v.revision > 0 && typeof v.rule_confirmed === 'boolean'
    && day(v.game_date) && text(v.away_team) && text(v.home_team) && (v.prediction_id === null || uuid(v.prediction_id))
    && (v.game_id === null ? v.game_revision === null : uuid(v.game_id) && count(v.game_revision) && v.game_revision > 0)
    && [v.source, v.book, v.selection, v.currency].every(x => x === null || text(x))
    && [v.line, v.ai_line, v.odds, v.stake].every(x => x === null || (text(x) && /^[+-]?\d+(\.\d+)?$/.test(x)))
    && [v.placed_at, v.locked_at, v.marked_at].every(x => x === null || instant(x))
    && [v.result_revision, v.home_score, v.away_score].every(x => x === null || count(x))
    && [v.side, v.ai_side].every(x => choice(x, 'home', 'away', 'over', 'under'))
    && [v.market, v.ai_market].every(x => choice(x, 'spread', 'total'))
    && [v.personal_verdict, v.ai_verdict].every(x => choice(x, 'win', 'loss', 'push'))
    && choice(v.odds_format, 'american', 'decimal') && choice(v.amount_basis, 'risk', 'to_win')
    && choice(v.engine, 'program', 'model') && choice(v.decision, 'recommend', 'lean', 'pass', 'insufficient', 'unrecognized')
    && wagerStatuses.some(s => s === v.status) && sources.some(s => s === v.decision_source)
    && text(v.outcome) && Object.hasOwn(outcomes, v.outcome) && text(v.relation) && Object.hasOwn(relations, v.relation)
    && Array.isArray(v.reasons) && v.reasons.every(text)
}
function page(v: unknown): v is ComparisonPage {
  if (!object(v) || !object(v.scope) || v.scope.timezone !== 'America/New_York' || !day(v.scope.from) || !day(v.scope.to)
    || !instant(v.as_of) || !text(v.version) || !v.version || !count(v.total) || !object(v.summary)
    || !(v.next_cursor === null || (text(v.next_cursor) && v.next_cursor.length > 0)) || !Array.isArray(v.items) || !v.items.every(row)) return false
  const s = v.summary
  return Object.values(s).every(count) && count(s.strict) && count(s.ai_games) && s.ai_games <= s.strict
    && s.wagers === v.total && count(s.excluded) && s.strict + s.excluded === s.wagers
    && [s.both_right, s.ai_only, s.personal_only, s.both_wrong, s.push].reduce<number>((n, x) => n + (count(x) ? x : NaN), 0) === s.strict
    && v.items.length <= v.total && !!v.items.length === !!v.total && new Set(v.items.map(w => w.wager_id)).size === v.items.length
}

async function request<T>(path: string, signal: AbortSignal, valid: (data: unknown) => data is T, change?: RuleChange): Promise<T> {
  const timeout = AbortSignal.timeout(15000)
  try {
    const response = await fetch(`/api/statistics/comparison${path}`, {
      method: change ? 'POST' : 'GET', cache: 'no-store', redirect: 'error', signal: AbortSignal.any([signal, timeout]),
      headers: { Accept: 'application/json', ...(change ? { 'Content-Type': 'application/json' } : {}) },
      body: change ? JSON.stringify(change) : undefined,
    })
    const data: unknown = await response.json().catch(() => null)
    const trace = traceHeader(response)
    const suffix = trace ? ` 调用编号：${trace}` : ''
    if (!response.ok) {
      const message = object(data) && text(data.detail) ? data.detail : `人机对比请求失败（HTTP ${response.status}）。`
      throw new ComparisonError(message + suffix, [404, 409].includes(response.status), !!change && response.status >= 500)
    }
    if (!valid(data)) throw new ComparisonError('返回的数据或版本与请求不符。' + suffix, false, !!change)
    return data
  } catch (error) {
    if (signal.aborted || error instanceof ComparisonError) throw error
    throw new ComparisonError(timeout.aborted ? '本机服务响应超时。' : '无法连接本机服务。', false, !!change)
  }
}

export function getComparison(filter: ComparisonFilter, signal: AbortSignal, next?: { cursor?: string; version: string }) {
  const params = new URLSearchParams({ ...filter, ...next, limit: '50' })
  return request(`?${params}`, signal, (data): data is ComparisonPage => page(data)
    && (!next || (data.version === next.version && data.next_cursor !== next.cursor)))
}
export function saveComparisonRule(change: RuleChange, signal: AbortSignal) {
  return request('/rule', signal, (data): data is Omit<RuleChange, 'client_request_id'> => object(data)
    && data.wager_id === change.wager_id && data.revision === change.revision && data.confirmed === change.confirmed, change)
}
