// 把预测记录导出成 CSV（可以用 Excel 打开的表格文件），内容与页面上筛选后的列表一致。
import { dateTime, team } from '@/components/odds/format'
import { settle } from '@/domain/settlement'
import type { PredictionRecord } from '@/types/records'
import { MARKET_LABEL, SOURCE_LABEL, STATE_LABEL, pickText, stateOf } from './labels'

/** 文件开头的字节顺序标记（BOM）和表格文件惯用的换行。 */
const BOM = String.fromCharCode(0xfeff)
const LINE_BREAK = String.fromCharCode(13, 10)

function cell(value: string | number | null): string {
  const raw = value == null ? '' : String(value)
  const text = typeof value === 'string' && /^\s*[=+@-]/.test(raw) && !/^[+-]?\d+(?:\.\d+)?$/.test(raw) ? "'" + raw : raw
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
}

export function recordsToCsv(records: PredictionRecord[], demo: boolean): string {
  const header = ['数据性质', '记录编号', '开赛时间（北京）', '客队', '主队', '玩法', '判断', '盘口数值', '十进制赔率', '参考平台', '生成时间（北京）', '锁定时间（北京）', '策略版本', '记录来源', '判断来源', '客队得分', '主队得分', '结果', '模拟盈亏（单位）']
  const rows = records.map((record) => {
    const settlement = settle(record)
    return [
      demo ? '演示数据（虚构）' : '真实记录',
      record.id,
      dateTime(record.commenceTime),
      team(record.awayTeam)[0],
      team(record.homeTeam)[0],
      MARKET_LABEL[record.market],
      pickText(record),
      record.line,
      record.price,
      record.bookmaker,
      dateTime(record.generatedAt),
      record.lockedAt ? dateTime(record.lockedAt) : '未锁定',
      record.strategy,
      SOURCE_LABEL[record.source],
      record.author === 'system' ? '系统判断' : '个人判断',
      record.final?.away ?? null,
      record.final?.home ?? null,
      STATE_LABEL[stateOf(record, settlement)],
      settlement?.pnl == null ? null : settlement.pnl.toFixed(2),
    ].map(cell).join(',')
  })
  // 开头的 BOM 让 Excel 按 UTF-8 打开，中文不会乱码。
  return BOM + [header.join(','), ...rows].join(LINE_BREAK)
}

export function downloadCsv(filename: string, content: string): void {
  const url = URL.createObjectURL(new Blob([content], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function evaluationCsv(report: import('@/api/evaluation').Evaluation): string {
  const header = ['比赛日（美东）','客队','主队','来源','档位','引擎','玩法','状态','判断','方向','盘口','平台','十进制赔率','把握','有效','原因','客分','主分','评分','模拟净收益（单位）','锁定时间','比赛编号','比赛版本','档位编号','预测编号','分析编号','比分版本','协议','版本','快照摘要','统计截至',
    '采样分子','采样分母','方向分子','方向分母','推荐分子','推荐分母',
    '预测主分','预测客分','预测主队净胜','预测总分','同场预测','市场共识',
    '主分误差','客分误差','净胜误差','总分误差','同场预测误差','市场误差','胜负正确']
  const metrics = ['home', 'away', 'margin', 'total', 'paired', 'market'] as const
  const rows = report.groups.flatMap(g => g.samples.map(s => [
    s.game_date,s.away_team,s.home_team,g.source,g.phase,g.engine,g.market,s.state,s.decision,s.side,s.line,s.book,
    s.decimal_price ?? null,s.confidence,s.eligible ? '是' : '否',s.reason,s.away_score,s.home_score,s.verdict,
    s.simulated_units ?? null,s.locked_at,s.game_id,s.game_revision,s.slot_id,s.prediction_id,s.run_id,s.result_revision,
    g.protocol,g.version,s.snapshot_hash,report.as_of,
    ...[s.coverage.sampling, s.coverage.direction, s.coverage.recommendation].flatMap(c => [+c.numerator, +c.denominator]),
    ...metrics.map(k => s.forecast.estimates?.[k] ?? null), ...metrics.map(k => s.forecast.errors?.[k] ?? null),
    s.forecast.winner_correct == null ? null : +s.forecast.winner_correct,
  ].map(cell).join(',')))
  return BOM + [header.join(','), ...rows].join(LINE_BREAK)
}

export function wagersCsv(records: import('@/types/wagers').BetRecord[]): string {
  const header = ['注单编号','版本','比赛日（美东）','客队','主队','玩法','选择','盘口','赔率','赔率格式','金额','金额口径','币种','下注时间','结果','核对状态','已核对实际净额','实际结算时间','计入战绩','净额入账','统计说明','关联预测']
  const rows = records.map(w => [
    w.id,w.revision,w.game.game_date,w.game.away_team,w.game.home_team,w.market,w.selection,w.line,w.odds,w.odds_format,
    w.stake,w.amount_basis,w.currency,w.placed_at,w.status,w.reconciliation_state,w.reconciliation?.actual_net ?? null,
    w.reconciliation?.actual_settled_at ?? null,w.statistics.counted ? '是' : '否',w.statistics.net_counted ? '是' : '否',
    w.statistics.reasons.join('、'),w.prediction_id,
  ].map(cell).join(','))
  return BOM + [header.join(','), ...rows].join(LINE_BREAK)
}
