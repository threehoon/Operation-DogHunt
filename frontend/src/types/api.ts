export interface HealthResponse {
  status: 'ok'
  app: string
  environment: 'development' | 'test' | 'production'
  version: string
}

export interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
}

export interface ModelStatus {
  configured: boolean
  model: string | null
  timeout_seconds: number
  /** 有分析卡时先做一次后台推演再生成回答，最长等待约为单次上限的两倍。 */
  analyst_pass: boolean
}

/** 服务端算好的一个玩法的倾向（match_analysis_v1），聊天流在文字之前发出。 */
export interface AnalysisLean {
  market: 'spread' | 'total'
  /** 球队英文全名，或 Over / Under。 */
  side: string
  /** 这一边的让分点（球队视角）或总分线。 */
  point: number | null
  book: string | null
  confidence: '高' | '中' | '低'
  confidence_reason: string
  weak: boolean
  /** 让分：主队净胜分范围；大小分：总分范围。 */
  expected: [number, number]
}

/** 让分估值、情景与区间一律按主队净胜分；盘口点仍按所选球队，观望时按主队。 */
export type AnalysisLeanV2 = Omit<AnalysisLean, 'side' | 'confidence' | 'expected'> & {
  estimate: number | null
  scenarios: { label: string; value: number }[]
  /** 历史滚动预测误差样本数；方向概率由残差估算，不是校准胜率。 */
  sample: number
  probability: number | null
  expected: [] | [number, number]
} & (
  | { status: 'pass'; side: 'Pass'; confidence: '未评级' }
  | { status: 'lean'; side: string; confidence: '低' }
)

interface CardBase {
  event_id: string
  home: string
  away: string
  commence_time: string
  book: string | null
  missing: string[]
}

export type AnalysisCard = CardBase & (
  | { version?: 'match_analysis_v1'; spread: AnalysisLean | null; total: AnalysisLean | null }
  | { version: 'match_analysis_v2'; evidence: string[]; spread: AnalysisLeanV2 | null; total: AnalysisLeanV2 | null }
)

export interface MarketOutlook {
  estimate: number
  confidence: '高' | '中' | '低'
  confidence_reason?: string
  support?: {
    level: '高' | '中' | '低'
    reason: string
    games?: number
    season_mae?: number
    recent_mae?: number
  }
  basis: string
  reversal: string
  comparison: 'current' | 'saved_only' | 'unpriced'
  side: 'home' | 'away' | 'over' | 'under' | null
  line: number | null
  book: string | null
}

export interface RecentGame {
  date: string
  home: boolean
  opponent: string
  scored: number
  allowed: number
  overtime: boolean
  back_to_back: boolean
}

export interface TeamEvidence {
  games: number
  rows: [string, string, string][]
  home: RecentGame[]
  away: RecentGame[]
}

export interface ChatOutlook {
  event_id: string
  evidence?: TeamEvidence
  spread?: MarketOutlook
  total?: MarketOutlook
}

export interface ChatResponse {
  outlook?: ChatOutlook | null
  /** 仅在完整接收 SSE 后附加，来自响应头。 */
  requestId?: string | null
  reply: string
  model: string
  usage?: { input_tokens: number; output_tokens: number } | null
  /** 本次回答用了多久（毫秒）；单次调用与老后端可能没有。 */
  elapsed_ms?: number | null
  /** 从发出到第一个字的毫秒数。 */
  first_token_ms?: number | null
  /** 模型跑了几轮（含作答轮）；Agent 模式关闭时没有。 */
  rounds?: number | null
  /** 这次回答真正调用的工具。 */
  tools?: { name: string; ok: boolean; ms: number }[]
}
