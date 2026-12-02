export interface SpreadPilotSource {
  snapshot: string
  sha256: string
  fetched_at: string
  capture_completed_at: string | null
}

export interface SpreadPilotPrediction {
  event_id: string
  game_day: string
  home: string
  away: string
  starts_at: string
  frozen_at: string
  estimate: { home_margin: number; base_home_margin: number } | null
  decision: {
    status: 'lean' | 'pass' | 'insufficient_data'
    side?: 'home' | 'away'
    reasons?: string[]
    edge_home_points?: number
  }
  quote: {
    updated_at: string
    home_handicap: number
    away_handicap: number
    home_price: number
    away_price: number
    market_home_margin: number
  } | null
  sources: { odds: SpreadPilotSource; season: SpreadPilotSource | null }
}

export interface SpreadPilotSettlement {
  home_score: number
  away_score: number
  actual_home_margin: number
  market_result: 'home' | 'away' | 'push' | null
  result: 'win' | 'loss' | 'push' | 'no_action'
  simulated_units: number | null
  settled_at: string
  source: SpreadPilotSource
}

export interface SpreadPilotRecord {
  sample_status: 'official' | 'unplanned' | 'time_conflict'
  prediction: SpreadPilotPrediction
  settlement: SpreadPilotSettlement | null
}

export interface SpreadPilotPlanGame {
  score_game_id: number
  home: string
  away: string
  starts_at: string
  capture_opens_at: string
  cutoff_at: string
  lock_closes_at: string
  status: 'settled' | 'frozen_pending_settlement' | 'frozen_time_conflict' | 'awaiting_freeze' | 'missed_freeze'
  event_id?: string
}

interface SpreadPilotSummary {
  cohort: 'prospective'
  book: string
  method_version: string
  counts: Record<'locked' | 'settled' | 'pending' | 'insufficient_data' | 'pass' | 'lean', number>
  direction: {
    settled_leans: number
    wins: number
    losses: number
    pushes: number
    win_rate_excluding_pushes: number | null
    lean_coverage_of_locked: number | null
  }
  paired_mae: { games: number; method: number | null; unadjusted: number | null; market: number | null }
  simulation: { units_per_lean: number; net_units: number | null; return_on_staked_units: number | null }
}

export interface SpreadPilotLedger {
  book: string
  method_version: string
  records: SpreadPilotRecord[]
  days: {
    game_day: string
    counts: Record<'planned' | 'frozen' | 'settled' | 'awaiting_freeze' | 'missed_freeze' | 'frozen_time_conflict' | 'unplanned_frozen', number>
    games: SpreadPilotPlanGame[]
  }[]
  summary: SpreadPilotSummary
  freeze_coverage: { planned: number; frozen: number; rate: number | null }
}
