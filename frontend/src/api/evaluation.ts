import { traceHeader } from './client'
import type { StatFilter } from '@/types/statistics'

export const daily = { '240': '赛前 240 分钟', '60': '赛前 60 分钟 · 正式', '15': '赛前 15 分钟' }
export const chat = { first: '首次', final: '最终', reference: '实际参考' }
export const engines = { program: '程序', model: '模型' }
export const coverage = { sampling: '采样覆盖率', direction: '有效判断覆盖率', recommendation: '正式推荐覆盖率' }
export const targets = { home: '主队得分', away: '客队得分', margin: '主队净胜分', total: '总分', paired: '同场预测', market: '市场共识' }
export const decisions = { recommend: '明确推荐', lean: '有倾向观望', pass: '无倾向观望', insufficient: '资料不足' }
export const states = { expected: '应完成', completed: '已完成', pending: '待处理', missing: '漏采', late: '迟到', failed: '失败', disabled: '已关闭', unrecognized: '未识别', superseded: '已改期', excluded: '其他排除' }
export type Target = keyof typeof targets
export type Coverage = keyof typeof coverage
export type Phase = keyof typeof daily | keyof typeof chat
export const decisionOptions = { ...decisions, unrecognized: '未识别' }
export type EvalQuery = StatFilter & { decision?: keyof typeof decisionOptions; source: 'daily' | 'chat'; phase: Phase; engine?: keyof typeof engines; version?: string; market?: 'spread' | 'total' }
type Ratio = { numerator: number; denominator: number; rate: number | null }
export type Score = { wins: number; losses: number; pushes: number; pending: number; hit_rate: number | null }
type Verdict = 'win' | 'loss' | 'push' | 'pending' | null
type Values = Partial<Record<Target, number | null>>
type Side = 'home' | 'away' | 'over' | 'under' | null
export interface Sample {
  decimal_price?: number | null; simulated_units?: number | null
  game_id: string; game_revision: number; game_date: string; away_team: string; home_team: string
  commence_time: string; slot_id: string | null; prediction_id: string | null; run_id: string | null
  captured_at: string | null; deadline: string | null; staged_at: string | null; locked_at: string | null
  marked_at: string | null; snapshot_hash: string | null; result_revision: number | null
  home_score: number | null; away_score: number | null; book: string | null; side: Side; line: number | null
  decision: keyof typeof decisionOptions | null; confidence: string | null; state: string; reason: string | null; verdict: Verdict; eligible: boolean
  coverage: Record<Coverage, { numerator: boolean; denominator: boolean; reason: string | null }>
  forecast: { estimates?: Values; errors?: Values; winner_correct?: boolean | null }
  stability: {
    first_id: string | null; final_id: string | null; first_phase: Phase | null; final_phase: Phase | null
    first_side: Side; final_side: Side; first_line: number | null; final_line: number | null
    first_verdict?: Verdict; final_verdict?: Verdict; reversal: boolean; to_pass: boolean; line_changed: boolean
    followup: boolean; directional: boolean; scored: boolean; source_changes: string[]; reason: string | null
  }
}
export type Version = { version: string; versions: Record<string, unknown> }
export interface Group extends Version {
  source: EvalQuery['source']; phase: Phase; engine: keyof typeof engines; protocol: string; market: 'spread' | 'total'
  game_count: number; counts: Record<keyof typeof decisions | keyof typeof states, number>
  coverage: Record<Coverage, Ratio>; recommendations: Score; leans: Score
  calibration: (Score & { confidence: string | null; count: number; lower: number | null; upper: number | null })[]
  forecast: Record<Target, { count: number; mae: number | null; bias: number | null }> & { winner: Ratio }
  stability: {
    pairs: number; directional_pairs: number; scored_pairs: number; reversals: number; to_pass: number
    line_changes: number; followups: number; source_changes: number; first: Score; final: Score
    excluded: number; exclusions: Record<string, number>
  }
  simulation?: Record<'recommend' | 'lean', { settled: number; net: number | null; roi: number | null }>
  samples: Sample[]
}
export interface Evaluation {
  sources: { archive_enabled: boolean; manual_reviews: number; recent_reviews: {request_id: string; at: string}[]; chat_runs: number; daily_games: number }
  as_of: string; scope: { from: string | null; to: string | null; timezone: 'America/New_York' }
  game_count: number; available_versions: Version[]; groups: Group[]
}

const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const count = (v: unknown) => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const rate = (v: unknown) => v === null || (typeof v === 'number' && v >= 0 && v <= 1)
const version = (v: Version) => typeof v?.version === 'string' && /^[a-f0-9]{64}$/.test(v.version) && object(v.versions)
const score = (s: Score) => !!s && [s.wins, s.losses, s.pushes, s.pending].every(count) && rate(s.hit_rate)
const ratio = (r: Ratio) => !!r && count(r.numerator) && count(r.denominator) && r.numerator <= r.denominator && rate(r.rate)
function valid(report: Evaluation, query: EvalQuery) {
  return report?.scope?.timezone === 'America/New_York' && Number.isFinite(Date.parse(report.as_of))
    && typeof report.sources?.archive_enabled === 'boolean' && count(report.sources.chat_runs) && count(report.sources.daily_games)
    && count(report.sources.manual_reviews) && Array.isArray(report.sources.recent_reviews)
    && report.sources.recent_reviews.every(r => typeof r.request_id === 'string' && Number.isFinite(Date.parse(r.at)))
    && count(report.game_count) && Array.isArray(report.available_versions) && report.available_versions.every(version)
    && Array.isArray(report.groups) && report.groups.every(g => version(g) && g.source === query.source && g.phase === query.phase
      && g.protocol === `${query.source}-v1` && Object.hasOwn(engines, g.engine) && (!query.engine || query.engine === g.engine)
      && ['spread', 'total'].includes(g.market) && (!query.market || query.market === g.market) && (!query.version || query.version === g.version)
      && count(g.game_count) && Object.keys({ ...states, ...decisions }).every(k => count(g.counts?.[k as keyof Group['counts']]))
      && (Object.keys(coverage) as Coverage[]).every(k => ratio(g.coverage?.[k])) && ratio(g.forecast?.winner)
      && (Object.keys(targets) as Target[]).every(k => count(g.forecast[k]?.count) && [g.forecast[k].mae, g.forecast[k].bias].every(n => n === null || Number.isFinite(n)))
      && [g.recommendations, g.leans, g.stability?.first, g.stability?.final].every(score) && object(g.stability?.exclusions)
      && Array.isArray(g.calibration) && g.calibration.every(c => score(c) && count(c.count) && rate(c.lower) && rate(c.upper))
      && Array.isArray(g.samples) && g.samples.every(s => typeof s?.game_id === 'string' && typeof s.eligible === 'boolean'
        && object(s.forecast) && Array.isArray(s.stability?.source_changes) && (Object.keys(coverage) as Coverage[]).every(k =>
          typeof s.coverage?.[k]?.numerator === 'boolean' && typeof s.coverage[k].denominator === 'boolean')))
}

export async function getEvaluation(query: EvalQuery, signal: AbortSignal): Promise<Evaluation> {
  const timeout = AbortSignal.timeout(20000)
  const params = new URLSearchParams({ ...query, protocol: `${query.source}-v1` })
  const response = await fetch(`/api/statistics/evaluation?${params}`, {
    signal: AbortSignal.any([signal, timeout]), cache: 'no-store', redirect: 'error', headers: { Accept: 'application/json' },
  }).catch(() => { throw new Error(timeout.aborted ? 'AI 战绩读取超时。' : '无法连接本机统计服务。') })
  const id = traceHeader(response)
  const suffix = id ? ` 调用编号：${id}` : ''
  const body = await response.json().catch(() => null)
  if (!response.ok) throw new Error((typeof body?.detail === 'string' ? body.detail : `AI 战绩读取失败（HTTP ${response.status}）。`) + suffix)
  if (!valid(body, query)) throw new Error('AI 战绩格式或分组不匹配，请刷新。' + suffix)
  return body
}
