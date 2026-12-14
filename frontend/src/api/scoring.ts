import { traceHeader } from './client'

export interface ScoreAdvice {
  wager_id: string
  revision: number
  state: 'pending' | 'manual' | 'ready' | 'discrepancy'
  reason: string | null
  source: string | null
  source_id: string | null
  result_revision: number | null
  home_score: number | null
  away_score: number | null
  captured_at: string | null
  status: 'win' | 'loss' | 'push' | null
  calculated_net: string | null
  actual_net: string | null
  difference: string | null
  currency: string | null
  discrepancy: boolean
}

export interface ScoreRefresh {
  added: number
  revised: number
  withdrawn: number
  unchanged: number
  skipped: number
  scored: number
  captured_at: string
}

const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const count = (v: unknown) => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const instant = (v: unknown) => typeof v === 'string' && Number.isFinite(Date.parse(v))
const amount = (v: unknown) => v === null || (typeof v === 'string' && /^-?\d+(\.\d+)?$/.test(v) && Number.isFinite(Number(v)))

function advice(v: unknown): v is ScoreAdvice {
  return object(v) && typeof v.wager_id === 'string' && count(v.revision)
    && (v.state === 'pending' || v.state === 'manual' || v.state === 'ready' || v.state === 'discrepancy')
    && [v.reason, v.source, v.source_id, v.currency].every(s => s === null || typeof s === 'string')
    && [v.home_score, v.away_score, v.result_revision].every(n => n === null || count(n))
    && (v.captured_at === null || instant(v.captured_at)) && typeof v.discrepancy === 'boolean'
    && (v.status === null || v.status === 'win' || v.status === 'loss' || v.status === 'push')
    && [v.calculated_net, v.actual_net, v.difference].every(amount)
}

async function request<T>(path: string, signal: AbortSignal, validate: (v: unknown) => v is T, refresh = false): Promise<T> {
  const timeout = AbortSignal.timeout(15000)
  try {
    const response = await fetch(`/api/statistics/${path}`, {
      signal: AbortSignal.any([signal, timeout]), redirect: 'error', cache: 'no-store',
      method: refresh ? 'POST' : 'GET', body: refresh ? '{}' : undefined,
      headers: refresh ? { 'Content-Type': 'application/json', Accept: 'application/json' } : { Accept: 'application/json' },
    })
    const trace = traceHeader(response)
    const suffix = trace ? ` 调用编号：${trace}` : ''
    const data: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      const detail = object(data) && typeof data.detail === 'string' ? data.detail : `终场服务返回 HTTP ${response.status}。`
      throw new Error(detail + suffix)
    }
    if (!validate(data)) throw new Error('终场数据格式不匹配。' + suffix)
    return data
  } catch (error) {
    if (signal.aborted) throw error
    if (timeout.aborted) throw new Error('本机终场服务响应超时。')
    if (error instanceof TypeError) throw new Error('无法连接本机终场服务。')
    throw error
  }
}

export function getScoreAdvice(id: string, fullGameOT: boolean, signal: AbortSignal) {
  const rule = fullGameOT ? '?rule=full_game_ot' : ''
  return request(`suggestions/${encodeURIComponent(id)}${rule}`, signal,
    (v): v is ScoreAdvice => advice(v) && v.wager_id === id && (fullGameOT || v.status === null))
}

export function refreshLocalScores(signal: AbortSignal) {
  return request('results/refresh', signal, (v): v is ScoreRefresh => object(v) && instant(v.captured_at)
    && [v.added, v.revised, v.withdrawn, v.unchanged, v.skipped, v.scored].every(count), true)
}
