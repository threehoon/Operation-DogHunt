import { traceHeader } from './client'
import { dateSources, marketLabels, type Drill, type Inclusion, type Overview, type SamplePage, type StatFilter } from '@/types/statistics'
import { wagerStatuses } from '@/types/wagers'

const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v: unknown): v is string => typeof v === 'string'
const date = (v: unknown) => text(v) && /^\d{4}-\d{2}-\d{2}$/.test(v) && Number.isFinite(Date.parse(v))
const instant = (v: unknown) => text(v) && Number.isFinite(Date.parse(v))
const amount = (v: unknown) => v === null || (text(v) && /^-?\d+(\.\d+)?$/.test(v) && Number.isFinite(Number(v)))
const count = (v: unknown) => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const market = (v: unknown) => text(v) && Object.hasOwn(marketLabels, v)

function summary(v: unknown) {
  return object(v) && ['count', 'fallback_count', 'confirmed_net_count', 'net_count', 'roi_count', 'missing_risk_count', 'wins', 'losses', 'pushes', 'voids'].every(k => count(v[k]))
    && ['confirmed_net', 'net', 'risk', 'roi_net', 'missing_risk_net'].every(k => amount(v[k]))
    && [v.hit_rate, v.roi].every(n => n === null || Number.isFinite(n))
}
function snapshot(v: unknown): v is Record<string, unknown> {
  return object(v) && text(v.version) && !!v.version && instant(v.as_of) && summary(v.summary)
    && object(v.scope) && v.scope.timezone === 'Asia/Shanghai' && [v.scope.from, v.scope.to].every(d => d === null || date(d))
}
function overview(v: unknown): v is Overview {
  if (!snapshot(v) || !date(v.today_date) || !summary(v.today) || (v.ai_status !== 'disabled' && v.ai_status !== 'chat_archive')
    || (v.personal_status !== 'available' && v.personal_status !== 'empty')) return false
  const { pending, streak, drawdown } = v
  return object(pending) && amount(pending.risk)
    && ['count', 'unknown_count', 'unchecked_count', 'missing_date_count', 'missing_currency_count', 'missing_net_count'].every(k => count(pending[k]))
    && object(streak) && [streak.wins, streak.losses, streak.length].every(n => n === null || count(n))
    && (streak.current === null || streak.current === 'win' || streak.current === 'loss')
    && object(drawdown) && amount(drawdown.amount) && [drawdown.peak_at, drawdown.trough_at, drawdown.recovered_at].every(t => t === null || instant(t))
    && Array.isArray(v.series) && v.series.every(d => object(d) && date(d.date) && amount(d.net) && amount(d.cumulative) && count(d.count))
    && [v.games, v.markets].every(rows => Array.isArray(rows) && rows.every(g => object(g) && text(g.key) && text(g.label) && summary(g.summary)))
    && Array.isArray(v.markets) && v.markets.every(g => market(g.key))
}
function sample(v: unknown) {
  return object(v) && text(v.id) && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(v.id) && count(v.revision)
    && date(v.game_date) && text(v.home_team) && text(v.away_team) && market(v.market_type)
    && [v.market, v.selection, v.currency].every(s => s === null || text(s)) && wagerStatuses.some(s => s === v.status)
    && typeof v.confirmed === 'boolean' && (v.actual_settled_at === null || instant(v.actual_settled_at))
    && (v.status === 'pending' ? v.stat_date === null && v.date_source === null
      : date(v.stat_date) && text(v.date_source) && Object.hasOwn(dateSources, v.date_source))
    && [v.net, v.risk, v.numerator, v.denominator].every(amount) && typeof v.included === 'boolean'
    && Array.isArray(v.reasons) && v.reasons.every(text)
}

export class StatisticsError extends Error {
  constructor(message: string, readonly stale = false) { super(message) }
}

async function read<T>(path: string, params: Record<string, string>, check: (v: unknown) => v is T, signal: AbortSignal): Promise<T> {
  const timeout = AbortSignal.timeout(15000)
  try {
    const response = await fetch(`/api/statistics/${path}?${new URLSearchParams(params)}`, {
      signal: AbortSignal.any([signal, timeout]), cache: 'no-store', redirect: 'error', headers: { Accept: 'application/json' },
    })
    const trace = traceHeader(response)
    const suffix = trace ? ` 调用编号：${trace}` : ''
    const body: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      const message = object(body) && text(body.detail) ? body.detail : `统计读取失败（HTTP ${response.status}）。`
      throw new StatisticsError(message + suffix, response.status === 409)
    }
    if (!check(body)) throw new StatisticsError('统计数据格式或版本不匹配，请刷新。' + suffix)
    return body
  } catch (error) {
    if (error instanceof StatisticsError || signal.aborted) throw error
    throw new StatisticsError(timeout.aborted ? '统计读取超时。' : '无法连接本机统计服务。')
  }
}

export const getOverview = (filter: StatFilter, signal: AbortSignal) => read('overview', filter, overview, signal)
export function getSamples(drill: Drill, inclusion: Inclusion, cursor: string | null, signal: AbortSignal) {
  const params = { ...drill, inclusion, ...(cursor ? { cursor } : {}) }
  return read('samples', params, (v): v is SamplePage => snapshot(v) && v.version === drill.version && v.metric === drill.metric
    && count(v.total) && (v.next_cursor === null || (text(v.next_cursor) && v.next_cursor !== cursor))
    && Array.isArray(v.items) && v.items.every(sample), signal)
}
