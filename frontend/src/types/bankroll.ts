import type { Overview } from './statistics'

export interface Thresholds {
  daily_count: number | null
  daily_risk: string | null
  game_share: number | null
}
export interface TradingDay {
  date: string
  count: number
  risk: string | null
  unknown_count: number
  change: string | null
  top_game: string
  game_share: number | null
  alerts: string[]
}
export type TransferKind = 'deposit' | 'withdrawal'
interface Transfer { kind: TransferKind; amount: string }
interface Settings { enabled: boolean; initial_balance: string | null; thresholds: Thresholds }
interface Ledger {
  deposits: string
  withdrawals: string
  net: string | null
  pending_risk: string | null
  unknown_count: number
  unconfirmed_count: number
  balance: string | null
  available: string | null
  transfers: (Transfer & { client_request_id: string; created_at: string })[]
}
export interface Bankroll extends Settings {
  as_of: string
  scope: Overview['scope']
  revision: number
  missing_placed_count: number
  days: TradingDay[]
  ledger: Ledger | null
}
export type BankrollChange = Transfer | ({ kind: 'settings' } & Settings)
export type BankrollRequest = BankrollChange & { client_request_id: string; revision: number }
export interface BankrollReceipt { client_request_id: string; revision: number; kind: BankrollChange['kind'] }
