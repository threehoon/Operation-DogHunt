import type { WagerStatus } from './wagers'

export const periods = { today: '今日', yesterday: '昨日', '7d': '近 7 天', '30d': '近 30 天', month: '本月', all: '全部' }
export const marketLabels = { spread: '让分', total: '大小分', other: '其他' }
export const metrics = { confirmed_net: '已核对净额', net: '现金入账', risk: '计入 ROI 的投入', roi: 'ROI', hit_rate: '命中率', pending: '待结算', unchecked: '待核对', records: '逐笔明细' }
export const dateSources = { settlement: '实际结算日（北京）', commence: '开球日（北京）', game: '比赛日（美东）' }
export type Metric = keyof typeof metrics
export type Market = keyof typeof marketLabels
export type StatFilter = ({ preset: keyof typeof periods } | { from: string; to: string }) & { market?: Market }
export interface Summary {
  count: number
  fallback_count: number
  confirmed_net: string | null
  confirmed_net_count: number
  net: string | null
  net_count: number
  risk: string | null
  roi_net: string | null
  roi_count: number
  roi: number | null
  missing_risk_count: number
  missing_risk_net: string | null
  wins: number
  losses: number
  pushes: number
  voids: number
  hit_rate: number | null
}
export interface DayPoint { date: string; net: string | null; cumulative: string | null; count: number }
export interface Group { key: string; label: string; summary: Summary }
interface Snapshot {
  as_of: string
  version: string
  summary: Summary
  scope: { from: string | null; to: string | null; timezone: 'Asia/Shanghai' }
}
export interface Overview extends Snapshot {
  today_date: string
  today: Summary
  personal_status: 'empty' | 'available'
  ai_status: 'disabled' | 'chat_archive'
  series: DayPoint[]
  markets: (Group & { key: Market })[]
  games: Group[]
  pending: { count: number; risk: string | null; unknown_count: number; unchecked_count: number; missing_date_count: number; missing_currency_count: number; missing_net_count: number }
  drawdown: { amount: string | null; peak_at: string | null; trough_at: string | null; recovered_at: string | null }
  streak: { wins: number | null; losses: number | null; current: 'win' | 'loss' | null; length: number | null }
}
export interface Sample {
  id: string
  revision: number
  game_date: string
  stat_date: string | null
  date_source: keyof typeof dateSources | null
  home_team: string
  away_team: string
  market: string | null
  market_type: Market
  selection: string | null
  status: WagerStatus
  confirmed: boolean
  actual_settled_at: string | null
  currency: string | null
  net: string | null
  risk: string | null
  included: boolean
  reasons: string[]
  numerator: string | null
  denominator: string | null
}
export interface SamplePage extends Snapshot {
  metric: Metric
  total: number
  next_cursor: string | null
  items: Sample[]
}
export type Drill = StatFilter & { version: string; metric: Metric; game?: string }
export type Inclusion = 'all' | 'included' | 'excluded'
