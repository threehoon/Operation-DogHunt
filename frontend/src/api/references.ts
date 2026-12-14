import { traceHeader } from './client'

export interface Prediction {
  id: string
  request_id: string
  game_date: string
  away_team: string
  home_team: string
  market: 'spread' | 'total'
  engine: 'program' | 'model'
  decision: 'recommend' | 'lean' | 'pass' | 'insufficient' | 'unrecognized'
  side: 'home' | 'away' | 'over' | 'under' | null
  line: string | null
  book: string | null
  locked_at: string
  eligible: boolean
  exclusion: string | null
  first: boolean
  final: boolean
  marked_at: string | null
  marked_pregame: boolean
}

const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const uuid = (value: unknown) => typeof value === 'string' && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(value)
const instant = (value: unknown) => typeof value === 'string' && Number.isFinite(Date.parse(value))
const team = (value: unknown) => typeof value === 'string' && /^[A-Z]{3}$/.test(value)

function prediction(p: unknown): p is Prediction {
  return object(p) && uuid(p.id) && typeof p.request_id === 'string'
    && typeof p.game_date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(p.game_date)
    && team(p.away_team) && team(p.home_team) && p.away_team !== p.home_team
    && (p.market === 'spread' || p.market === 'total') && (p.engine === 'program' || p.engine === 'model')
    && typeof p.decision === 'string' && ['recommend', 'lean', 'pass', 'insufficient', 'unrecognized'].includes(p.decision)
    && (p.side === null || p.side === 'home' || p.side === 'away' || p.side === 'over' || p.side === 'under')
    && (p.line === null || (typeof p.line === 'string' && /^-?\d+(\.\d+)?$/.test(p.line)))
    && [p.book, p.exclusion].every(v => v === null || typeof v === 'string')
    && instant(p.locked_at) && (p.marked_at === null || instant(p.marked_at))
    && [p.eligible, p.first, p.final, p.marked_pregame].every(v => typeof v === 'boolean')
}

async function request(path: string, signal: AbortSignal, markId?: string): Promise<unknown> {
  const timeout = AbortSignal.timeout(15000)
  try {
    const response = await fetch(`/api/statistics/${path}`, {
      cache: 'no-store', redirect: 'error', signal: AbortSignal.any([signal, timeout]),
      method: markId ? 'POST' : 'GET', body: markId ? JSON.stringify({ prediction_id: markId }) : undefined,
      headers: markId ? { 'Content-Type': 'application/json', Accept: 'application/json' } : { Accept: 'application/json' },
    })
    const data: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      const trace = traceHeader(response)
      const reason = object(data) && typeof data.detail === 'string' ? data.detail : `读取判断档案失败（HTTP ${response.status}）。`
      throw new Error(reason + (trace ? ` 调用编号：${trace}` : ''))
    }
    return data
  } catch (error) {
    if (signal.aborted) throw error
    if (timeout.aborted) throw new Error('本机档案服务响应超时。')
    if (error instanceof TypeError) throw new Error('无法连接本机档案服务。')
    throw error
  }
}

export async function lookupPredictions(query: { request_id: string } | { prediction_id: string }, signal: AbortSignal): Promise<Prediction[]> {
  if ('prediction_id' in query && !uuid(query.prediction_id)) throw new Error('参考判断编号格式不正确。')
  const data = await request(`predictions?${new URLSearchParams(query)}`, signal)
  if (!object(data) || !Array.isArray(data.items) || !data.items.every(prediction)) throw new Error('判断档案格式不正确。')
  const rows = data.items
  if ('prediction_id' in query) {
    if (rows.length !== 1 || rows[0].id !== query.prediction_id.toLowerCase()) throw new Error('未找到匹配的参考判断。')
  } else if (rows.some(p => p.request_id !== query.request_id)) throw new Error('判断档案与当前回答不匹配。')
  return rows
}

export async function markReference(item: Prediction, signal: AbortSignal): Promise<Prediction> {
  const data = await request('references', signal, item.id)
  if (!prediction(data) || data.id !== item.id || data.request_id !== item.request_id || !data.marked_at) {
    throw new Error('标记回执与当前判断不匹配，请重新查询。')
  }
  return data
}
