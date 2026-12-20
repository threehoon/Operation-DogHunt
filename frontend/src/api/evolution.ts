import { hypothesisId as digest, journalActions } from './candidates'
import { traceHeader } from './client'
import { gameMarkets } from './timeline'

export const phases = { train: '训练期', validate: '验证期', holdout: '未见测试期' }
export const conclusions = { insufficient_evidence: '证据不足', do_not_adopt: '不采用', candidate_for_manual_review: '待人工复核' }
export const releaseActions = { baseline: '登记基线', approve: '批准组合', activate: '切换版本', rollback: '回滚版本' }
export const references = { A: 'A', V2: 'V2', market: '市场' }
type Market = keyof typeof gameMarkets
type Reference = keyof typeof references
type Value = number | null
export interface Comparison {
  all: number; shared: number; shared_days: number
  missing: Record<Reference | 'actual' | 'candidate', number>
  metrics: Record<Reference | 'candidate', { mae: Value; bias: Value }>
  gains: Record<Reference, { points: Value; interval: [number, number] | null }>
  shadow: { quoted: number; directed: number; win: number; loss: number; push: number; hit_rate: Value }
  interval?: { inside: number; n: number }
}
interface ResearchGame {
  game_id: string; day: string; home: string; away: string; as_of: string | null
  candidate: Value; V2: Value; market: Value; actual: Value; shared: boolean
}
export interface Study {
  task: 'P1-06' | 'P2-01'; market: Market; engine: string; retain: 'V2'; status: keyof typeof conclusions
  candidate: string | null; minimum_gain: number; frozen_at: string | null; diagnostic: Comparison
  training: Record<string, { shared: number; shared_days: number; excluded: number; ready: boolean }>
  validation: Record<string, Comparison>; holdout: Comparison | null; games: ResearchGame[]
}
export interface Tracking {
  excluded_days?: string[]
  task: 'P0-08'; date_et: string; offsets_minutes: number[]; scope: 'single_day'; credit_limit: number
  can_start: false; stop_conditions: string[]; reason: string | null
  elapsed_ms: null; actual_cost: null; book: string
  audit: null | {
    schedule_at?: string; batch_id: string; final: boolean; attempts: number; reserved_credits: number; expected: number; locked: number; pending: number; sampling_coverage: Value
    missed: number; missing: number; unregistered: number; awaiting_settlement: number; scored: number
    paired: { market: Market; early: number; late: number; count: number; games: number[]; early_mae: Value; late_mae: Value }[]
  }
}
export interface Evolution {
  kind: 'research_only'; protocol: string; control_batch: string; digest: string; book: string; offset_minutes: number
  batches: Record<string, string>; markets: Study[]; tracking?: Tracking
  phases: Record<keyof typeof phases, { start: string; end: string; games: number; min_games: number; min_days: number; min_coverage: Value }>
  review: { available: boolean; reason: string | null; items: { hypothesis_id: string; market: Market; action: keyof typeof journalActions; recorded_at: string }[] }
}
export interface Bundle { algorithm: string; market: Market; confidence: string; model: string; prompt: string }
export interface Releases {
  configured: boolean; mode: 'rehearsal'; current: Bundle | null
  events: { sequence: number; action: keyof typeof releaseActions; actor: string; recorded_at: string; reason: string; bundle: Bundle; evidence_hash: string | null }[]
}

const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v: unknown): v is string => typeof v === 'string' && !!v.trim()
const instant = (v: unknown) => text(v) && Number.isFinite(Date.parse(v))
const date = (v: unknown) => text(v) && /^\d{4}-\d\d-\d\d$/.test(v) && instant(v)
const count = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const point = (v: unknown) => v === null || Number.isFinite(v)
const ratio = (v: unknown) => v === null || (typeof v === 'number' && v >= 0 && v <= 1)
const market = (v: unknown) => v === 'spread' || v === 'total'
const keys = Object.keys(references)
function comparison(v: unknown) {
  if (!record(v) || !count(v.all) || !count(v.shared) || v.shared > v.all || !count(v.shared_days)) return false
  const { missing, metrics, gains, shadow, interval } = v
  return record(missing) && count(missing.actual) && record(metrics) && record(gains)
    && ['candidate', ...keys].every(k => {
      const m = metrics[k]
      return count(missing[k]) && record(m) && point(m.mae) && point(m.bias)
    }) && keys.every(k => {
      const g = gains[k]
      return record(g) && point(g.points) && (g.interval === null || (Array.isArray(g.interval) && g.interval.length === 2 && g.interval.every(Number.isFinite)))
    }) && record(shadow) && [shadow.quoted, shadow.directed, shadow.win, shadow.loss, shadow.push].every(count) && ratio(shadow.hit_rate)
    && (interval === undefined || (record(interval) && count(interval.inside) && count(interval.n)))
}
function study(v: unknown): v is Study {
  return record(v) && market(v.market) && v.task === (v.market === 'total' ? 'P1-06' : 'P2-01')
    && v.retain === 'V2' && text(v.engine) && text(v.status) && Object.hasOwn(conclusions, v.status)
    && (v.candidate === null || text(v.candidate)) && Number.isFinite(v.minimum_gain) && (v.frozen_at === null || instant(v.frozen_at))
    && comparison(v.diagnostic) && record(v.training) && Object.values(v.training).every(t => record(t)
      && count(t.shared) && count(t.shared_days) && count(t.excluded) && typeof t.ready === 'boolean')
    && record(v.validation) && Object.values(v.validation).every(comparison) && (v.holdout === null || comparison(v.holdout))
    && Array.isArray(v.games) && v.games.every(g => record(g) && text(g.game_id) && date(g.day) && text(g.home) && text(g.away)
      && (g.as_of === null || instant(g.as_of)) && [g.candidate, g.V2, g.market, g.actual].every(point) && typeof g.shared === 'boolean')
}
function tracking(v: unknown) {
  if (!record(v) || v.task !== 'P0-08' || v.scope !== 'single_day' || v.can_start !== false) return false
  const a = v.audit
  return (v.excluded_days === undefined || (Array.isArray(v.excluded_days) && v.excluded_days.every(date)))
    && date(v.date_et) && text(v.book) && Array.isArray(v.offsets_minutes) && v.offsets_minutes.every(count) && count(v.credit_limit)
    && v.elapsed_ms === null && v.actual_cost === null && Array.isArray(v.stop_conditions) && v.stop_conditions.every(text)
    && (v.reason === null || text(v.reason)) && (a === null || (record(a) && digest(a.batch_id) && typeof a.final === 'boolean'
      && [a.attempts, a.reserved_credits, a.expected, a.locked, a.pending, a.missed, a.missing, a.unregistered, a.awaiting_settlement, a.scored].every(count)
      && ratio(a.sampling_coverage) && Array.isArray(a.paired) && a.paired.every(p => record(p)
        && market(p.market) && count(p.early) && count(p.late) && point(p.early_mae) && point(p.late_mae)
        && Array.isArray(p.games) && p.games.every(count) && p.count === p.games.length)))
}
function evolution(v: unknown): v is Evolution {
  if (!record(v) || v.kind !== 'research_only' || v.protocol !== '2026-12-13-v3-1' || v.offset_minutes !== 60) return false
  const { review, markets, phases: periods } = v
  return digest(v.control_batch) && digest(v.digest) && text(v.book) && record(v.batches)
    && Object.entries(v.batches).every(([day, id]) => date(day) && digest(id))
    && record(periods) && Object.keys(phases).every(key => {
      const p = periods[key]
      return record(p) && date(p.start) && date(p.end) && count(p.games) && count(p.min_games) && count(p.min_days) && ratio(p.min_coverage)
    }) && Array.isArray(markets) && markets.length === 2 && markets.every(study) && markets[0].task !== markets[1].task
    && record(review) && typeof review.available === 'boolean' && (review.reason === null || text(review.reason))
    && Array.isArray(review.items) && review.items.every(item => record(item) && digest(item.hypothesis_id) && market(item.market)
      && text(item.action) && Object.hasOwn(journalActions, item.action) && instant(item.recorded_at))
    && (v.tracking === undefined || tracking(v.tracking))
}
function bundle(v: unknown) {
  return record(v) && market(v.market) && [v.algorithm, v.confidence, v.model, v.prompt].every(text)
}
function releases(v: unknown): v is Releases {
  return record(v) && v.mode === 'rehearsal' && typeof v.configured === 'boolean' && (v.current === null || bundle(v.current))
    && Array.isArray(v.events) && v.events.every(e => record(e) && count(e.sequence) && text(e.action) && Object.hasOwn(releaseActions, e.action)
      && text(e.actor) && instant(e.recorded_at) && text(e.reason) && bundle(e.bundle) && (e.evidence_hash === null || digest(e.evidence_hash)))
}
async function read<T>(path: string, valid: (v: unknown) => v is T, signal: AbortSignal): Promise<T> {
  const response = await fetch(path, { signal, cache: 'no-store' }).catch(() => null)
  if (!response) throw new Error('本机服务未响应，请检查连接。')
  const id = traceHeader(response)
  const trace = id ? ` 调用编号 ${id}` : ''
  if (!response.ok) throw new Error(`暂时无法读取（${response.status}）。${trace}`)
  const result: unknown = await response.json().catch(() => null)
  if (!valid(result)) throw new Error(`数据不完整或协议不符，无法核实。${trace}`)
  return result
}
export const getEvolution = (signal: AbortSignal) => read('/api/statistics/evolution', evolution, signal)
export const getReleases = (signal: AbortSignal) => read('/api/statistics/releases', releases, signal)
