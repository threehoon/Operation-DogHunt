/** 按把握档位的命中率：后端读聊天归档的分析卡与赛季最终比分算出，只读。 */
export interface CalibrationBucket {
  samples: number
  wins: number
  losses: number
  pushes: number
  hit_rate: number | null
  mae: number | null
}

export interface CalibrationMarket extends CalibrationBucket {
  buckets: Record<'高' | '中' | '低', CalibrationBucket>
}

export interface CalibrationReport {
  cohort: string
  season: number | null
  season_fetched_at: string | null
  // settled 是「条」（每场最多让分 + 总分两条），games 才是场次。
  counts: { traces: number; unreadable: number; samples: number; duplicates: number; settled: number; games: number; missing_expected: number }
  markets: Record<'spread' | 'total', CalibrationMarket>
  warnings: string[]
}
