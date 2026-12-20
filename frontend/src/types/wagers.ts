export const wagerStatuses = ['pending', 'win', 'loss', 'push', 'void'] as const
export type WagerStatus = typeof wagerStatuses[number]

export const wagerFields = ['market', 'selection', 'line', 'odds', 'stake', 'currency', 'amount_basis', 'odds_format', 'placed_at', 'market_type', 'side', 'decision_source', 'prediction_id', 'notes'] as const
export const reconciliationLabel = { insufficient: '待补充', pending: '待核对', discrepancy: '存在差异', confirmed: '已核对' }
export interface ReconcileInput {
  full_game_ot?: boolean
  id: string
  revision: number
  action: 'confirm' | 'revoke'
  status?: Exclude<WagerStatus, 'pending'>
  actual_net?: string | null
  risk_amount?: string | null
  actual_settled_at?: string | null
  reason: string | null
}
export interface ReconcileRequest { client_request_id: string; mode: 'preview' | 'commit'; items: ReconcileInput[] }
export interface CashValues {
  currency: string | null
  status: WagerStatus
  actual_net: string | null
  risk_amount: string | null
  actual_settled_at: string | null
  calculated_net: string | null
  calculated_risk: string | null
  difference: string | null
  discrepancy: boolean
  reason: string | null
}
export interface CashEvent extends CashValues {
  version: number
  action: 'confirm' | 'revoke' | 'invalidate'
  actor: string
  confirmed_at: string
}
export interface ReconcileReceipt {
  mode: ReconcileRequest['mode']
  count: number
  total_net: string | null
  currency: string | null
  items: (CashValues & { score_status?: Exclude<WagerStatus, 'pending'> | null; score_warning?: string | null; id: string; revision: number; action: ReconcileInput['action'] })[]
}
export type WagerField = typeof wagerFields[number]
export type WagerFields = Partial<Record<WagerField, string | null>>

export interface WagerGame {
  game_ref: string | null
  game_date: string
  home_team: string
  away_team: string
  commence_time: string | null
  time_source: 'schedule' | 'odds' | null
}

export type WagerCandidate = WagerGame & { game_ref: string }
export type WagerGameInput = { game_ref: string } | { game_date: string; home_team: string; away_team: string }

/** 比赛与盘口页同一份盘口快照里的比赛，日期由开赛时间按美东推导。 */
export interface WagerBoard {
  status: 'available' | 'empty' | 'unavailable'
  fetched_at: string | null
  stale: boolean
  games: WagerCandidate[]
}

export interface WagerGamePage {
  game_date: string
  games: WagerCandidate[]
  availability: 'available' | 'empty' | 'unavailable'
  board: WagerBoard
}

export interface WagerStatistics {
  counted: boolean
  net_counted: boolean
  reasons: string[]
}

export interface BetRecord extends Required<WagerFields> {
  id: string
  revision: number
  status: WagerStatus
  game: WagerGame
  created_at: string
  updated_at: string
  settled_at: string | null
  reconciliation: CashEvent | null
  reconciliation_state: keyof typeof reconciliationLabel
  statistics: WagerStatistics
  history?: CashEvent[]
}

export interface WagerFilter {
  game_date: string
  status: WagerStatus | ''
  check: '' | 'unchecked' | 'confirmed' | 'unconfirmed'
}

export type CreateWager = WagerFields & { client_request_id: string; game: WagerGameInput }
export type CorrectWager = WagerFields & { revision: number; game?: WagerGameInput }
export type SettleWager = { revision: number; status: WagerStatus }
