import type { Bankroll, BankrollReceipt, BankrollRequest } from '@/types/bankroll'
import type { StatFilter } from '@/types/statistics'
import { traceHeader } from './client'

const path = '/api/statistics/bankroll'
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v: unknown): v is string => typeof v === 'string'
const instant = (v: unknown) => text(v) && Number.isFinite(Date.parse(v))
const date = (v: unknown) => text(v) && /^\d{4}-\d{2}-\d{2}$/.test(v) && instant(v)
const count = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const amount = (v: unknown) => text(v) && /^-?\d+(\.\d+)?$/.test(v) && Number.isFinite(Number(v))
const optionalAmount = (v: unknown) => v === null || amount(v)
const share = (v: unknown) => v === null || (typeof v === 'number' && v >= 0 && v <= 1)

function bankroll(v: unknown): v is Bankroll {
  if (!object(v) || !instant(v.as_of) || !count(v.revision) || !count(v.missing_placed_count) || typeof v.enabled !== 'boolean'
    || !object(v.scope) || v.scope.timezone !== 'Asia/Shanghai' || ![v.scope.from, v.scope.to].every(d => d === null || date(d))
    || !optionalAmount(v.initial_balance) || !object(v.thresholds) || !optionalAmount(v.thresholds.daily_risk)
    || !(v.thresholds.daily_count === null || count(v.thresholds.daily_count)) || !share(v.thresholds.game_share)) return false
  if (!Array.isArray(v.days) || !v.days.every(day => object(day) && date(day.date) && count(day.count) && count(day.unknown_count)
    && optionalAmount(day.risk) && optionalAmount(day.change) && text(day.top_game) && share(day.game_share)
    && Array.isArray(day.alerts) && day.alerts.every(text))) return false
  const ledger = v.ledger
  if (!v.enabled) return ledger === null
  return amount(v.initial_balance) && object(ledger) && amount(ledger.deposits) && amount(ledger.withdrawals)
    && count(ledger.unknown_count) && count(ledger.unconfirmed_count)
    && [ledger.net, ledger.pending_risk, ledger.balance, ledger.available].every(optionalAmount)
    && (!ledger.unconfirmed_count || ledger.balance === null) && (ledger.balance !== null && !ledger.unknown_count || ledger.available === null)
    && Array.isArray(ledger.transfers) && ledger.transfers.every(row => object(row) && text(row.client_request_id)
      && (row.kind === 'deposit' || row.kind === 'withdrawal') && amount(row.amount) && instant(row.created_at))
}

export class BankrollError extends Error {
  constructor(message: string, readonly status: number, readonly uncertain = false) { super(message) }
}

async function request<T>(url: string, validate: (v: unknown) => v is T, signal?: AbortSignal, body?: BankrollRequest): Promise<T> {
  const timeout = AbortSignal.timeout(15000)
  try {
    const response = await fetch(url, {
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout, cache: 'no-store', redirect: 'error',
      method: body ? 'POST' : 'GET', body: body ? JSON.stringify(body) : undefined,
      headers: body ? { 'Content-Type': 'application/json', Accept: 'application/json' } : { Accept: 'application/json' },
    })
    const trace = traceHeader(response)
    const suffix = trace ? ` 调用编号：${trace}` : ''
    const data: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      const detail = object(data) && text(data.detail) ? data.detail : ''
      const rejected = response.status >= 400 && response.status < 500 && detail && object(data) && text(data.code)
      throw new BankrollError((detail || `账本服务返回 HTTP ${response.status}。`) + suffix, response.status, !!body && !rejected)
    }
    if (!validate(data)) throw new BankrollError('账本响应不匹配。' + suffix, response.status, !!body)
    return data
  } catch (error) {
    if (error instanceof BankrollError || signal?.aborted) throw error
    throw new BankrollError(timeout.aborted ? '账本请求超时。' : '未收到本机账本服务的响应。', 0, !!body)
  }
}

export function getBankroll(filter: StatFilter, signal: AbortSignal) {
  return request(`${path}?${new URLSearchParams(filter)}`, bankroll, signal)
}
export function saveBankroll(body: BankrollRequest) {
  return request(path, (v): v is BankrollReceipt => object(v) && v.client_request_id === body.client_request_id
    && v.kind === body.kind && v.revision === body.revision + 1, undefined, body)
}
