import { chat, coverage, daily, decisions, engines, states, targets, type Coverage, type Group, type Sample, type Score, type Version } from '@/api/evaluation'
import { percent } from '@/components/records/labels'
import { marketLabels } from '@/types/statistics'

export const phases = { ...daily, ...chat }
export const sides = { home: '主队', away: '客队', over: '大分', under: '小分' }
export const verdicts = { win: '赢', loss: '输', push: '走盘', pending: '待定' }
export const pairLabels = { pairs: '首次与最终', directional_pairs: '均有方向', scored_pairs: '共同可评分', reversals: '方向反转', to_pass: '转观望', line_changes: '盘口变化', source_changes: '资料变化', followups: '同会话追问', unpaired: '未成对评分' }
const paired = {
  pairs: (p: Pair) => p.reason !== 'no_pair', directional_pairs: (p: Pair) => p.directional,
  scored_pairs: (p: Pair) => p.scored, reversals: (p: Pair) => p.reversal, to_pass: (p: Pair) => p.to_pass,
  line_changes: (p: Pair) => p.line_changed, source_changes: (p: Pair) => !!p.source_changes.length,
  followups: (p: Pair) => p.followup, unpaired: (p: Pair) => !p.scored,
}
type Pair = Sample['stability']
const reasons: Record<string, string> = {
  ...decisions, ...states, locked: '按时锁定', not_registered: '没有预登记', pending_score: '尚未全部评分',
  missing_history: '缺少可复核的历史盘口', stale_quote: '报价超过 15 分钟', stale_snapshot: '盘口快照已过期',
  missing_quote: '缺少有效双边报价', ambiguous_quote: '双方报价不一致', invalid_source_time: '无法核实报价时间',
  late_source: '资料晚于锁定时间', line_mismatch: '推荐与当时盘口不一致', postgame: '已到开赛时间',
  engine_after_deadline: '回答写入时已过截止时间', model_disabled: '此档模型未开启', unknown_start: '开赛时间待确认',
  engine_not_completed: '引擎未能按时完成', registered_after_deadline: '登记时已过截止时间', schedule_withdrawn: '开赛时间已撤回',
  'odds:event_not_found': '盘口中未找到本次对阵', 'odds:odds_start_mismatch': '两家来源的开赛时间冲突',
  'odds:missing_or_unusable_fanduel': '固定平台未提供有效双边报价', 'odds:ambiguous_event': '有多个同日同队的对阵',
  no_pair: '缺少两次不同判断', no_paired_direction: '未同时给出方向', rescheduled: '赛程已变更',
  no_matching_prediction: '没有匹配的判断', no_line: '缺少盘口', no_quote: '缺少报价',
}
export const reason = (value: string | null) => value && Object.hasOwn(reasons, value) ? reasons[value] : value || '—'
export const rateText = (rate: number | null) => rate === null ? '暂无可评样本' : percent(rate)
export const hit = (s: Score) => `${rateText(s.hit_rate)}（${s.wins} / ${s.wins + s.losses}）`
export const versionName = (v: Version) => [v.versions.model, v.versions.algorithm, v.version.slice(0, 10)].filter(Boolean).join(' · ')
export const groupLabel = (g: Group) => `${marketLabels[g.market]} · ${engines[g.engine]} · ${phases[g.phase]} · ${versionName(g)}`
export const groupKey = (g: Group) => [g.protocol, g.phase, g.engine, g.market, g.version].join('/')
export const counts = { ...states, ...decisions }
export const coverageRules = {
  sampling: '合规采样时点 / 应采时点（含漏采）',
  direction: '明确方向 / 有效可判断（含观望）',
  recommendation: '明确推荐 / 完成分类（含资料不足）',
}
export type Metric = Coverage | keyof typeof counts | keyof typeof targets | 'winner' | 'all' | keyof typeof pairLabels | 'calibration'
export type SamplePosition = { id: string; filter: string; decision: string }
export type Drill = { metric: Metric; confidence?: string | null }
export const metricName = ({ metric, confidence }: Drill) => metric === 'calibration' ? `推荐把握 · ${confidence ?? '未给出'}`
  : { ...counts, ...coverage, ...targets, ...pairLabels, winner: '胜负准确率', all: '全部记录' }[metric]

// 匹配 API 的组内标记。筛选只改变明细列表，不用当前可见行反算评价分母。
export function matches(s: Sample, { metric, confidence }: Drill) {
  if (Object.hasOwn(coverage, metric)) return s.coverage[metric as Coverage].denominator
  if (Object.hasOwn(targets, metric)) return s.forecast.errors?.[metric as keyof typeof targets] != null
  if (Object.hasOwn(decisions, metric)) return s.eligible && s.decision === metric
  if (Object.hasOwn(paired, metric)) return paired[metric as keyof typeof paired](s.stability)
  switch (metric) {
    case 'all': return true
    case 'winner': return s.forecast.winner_correct != null
    case 'calibration': return s.coverage.recommendation.numerator && s.confidence === confidence
    case 'expected': return s.state !== 'disabled' && s.state !== 'superseded'
    case 'completed': return s.eligible
    case 'unrecognized': return !s.eligible && s.reason === metric
    default: return !s.eligible && s.reason !== 'unrecognized' && s.state === metric
  }
}
