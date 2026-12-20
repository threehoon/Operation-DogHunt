import { dateTime, nbaTeams } from '@/components/odds/format'
import { wagerFields } from '@/types/wagers'
import type { BetRecord, WagerField, WagerFilter, WagerGame, WagerStatus } from '@/types/wagers'

export const statusLabel: Record<WagerStatus, string> = { pending: '待结算', win: '赢', loss: '输', push: '走盘', void: '作废' }
export const statusTone: Partial<Record<WagerStatus, string>> = { pending: 'tag--warn', win: 'tag--ok', loss: 'tag--bad' }
export const fieldLabel: Record<WagerField, string> = {
  market: '玩法', selection: '下注内容', line: '盘口', odds: '成交赔率', stake: '金额', currency: '币种', notes: '备注',
  amount_basis: '金额含义', odds_format: '赔率格式', placed_at: '成交时间（北京）', market_type: '规范玩法',
  side: '方向', decision_source: '决策来源', prediction_id: '参考判断 ID',
}
export const fieldChoices = {
  amount_basis: { risk: '实际风险额', to_win: '目标净盈利' }, odds_format: { american: '美式', decimal: '十进制' },
  market_type: { spread: '让分', total: '大小分' }, side: { home: '主队', away: '客队', over: '大分', under: '小分' },
  decision_source: { personal: '个人', ai: 'AI', joint: '人机共同', external: '外部' },
}
export const checkFilters = { '': '全部核对状态', unchecked: '待核对（已结算）', unconfirmed: '未核对（含待结算）', confirmed: '已核对' }

// datetime-local 不带时区，输入和显示均固定为北京时间，绝不使用浏览器的本地偏移。
export function beijingInput(value: string | null) {
  if (!value) return ''
  const local = new Date(Date.parse(value) + 8 * 3600_000).toISOString().slice(0, 23)
  return local.endsWith(':00.000') ? local.slice(0, 16) : local.replace(/\.000$/, '')
}
export const cashTime = (value: string | null) => value ? beijingInput(value).replace('T', ' ') : '—'
export function fieldDisplay(field: WagerField, value: string | null) {
  if (field === 'placed_at') return cashTime(value)
  if (!value) return '—'
  const options: Record<string, string> | undefined = fieldChoices[field as keyof typeof fieldChoices]
  return options?.[value] ?? value
}
export const fieldLimit = { market: 80, selection: 160, notes: 2000 } as const

const easternDate = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' })
export function easternToday(): string {
  const parts = easternDate.formatToParts(new Date())
  return ['year', 'month', 'day'].map(key => parts.find(part => part.type === key)?.value).join('-')
}

function teamLabel(code: string): string {
  const team = nbaTeams.find(candidate => candidate.code === code)
  return team ? `${team.label}（${code}）` : code
}

export function wagerMatch(game: Pick<WagerGame, 'away_team' | 'home_team'>): string {
  return `${teamLabel(game.away_team)} vs ${teamLabel(game.home_team)}`
}
export const matchupTime = (game: WagerGame) => game.commence_time ? `${dateTime(game.commence_time)}（北京时间）` : '开赛时间未记录'
export const wagerAmount = (row: BetRecord) => [row.stake ?? '—', row.currency].filter(Boolean).join(' ')
export const detailLabel = (row: BetRecord) => `详情 ${wagerMatch(row.game)}（注单 ${row.id}）`
export const filterLabel = (scope: WagerFilter) => `${scope.game_date ? `${scope.game_date}（美东）` : '全部日期'} · ${scope.status ? statusLabel[scope.status] : '全部状态'} · ${checkFilters[scope.check]}`

export type TradeDraft = Record<WagerField, string>
export type InputError = Partial<Record<WagerField | 'game_date' | 'game_ref' | 'away_team' | 'home_team', string>>

export function tradeDraft(row?: BetRecord): TradeDraft {
  return {
    market: row?.market ?? '', selection: row?.selection ?? '', line: row?.line ?? '', odds: row?.odds ?? '',
    stake: row?.stake ?? '', currency: row ? row.currency ?? '' : 'CNY', notes: row?.notes ?? '',
    placed_at: beijingInput(row?.placed_at ?? null), odds_format: row ? row.odds_format ?? '' : 'american',
    amount_basis: row?.amount_basis ?? '', market_type: row?.market_type ?? '', side: row?.side ?? '',
    decision_source: row?.decision_source ?? '', prediction_id: row?.prediction_id ?? '',
  }
}

export function validateTrade(draft: TradeDraft): InputError {
  const errors: InputError = {}
  for (const field of wagerFields) {
    const value = draft[field].trim()
    if (!value) continue
    if (field === 'market' || field === 'selection' || field === 'notes') {
      if ([...value].length > fieldLimit[field]) errors[field] = `最多填写 ${fieldLimit[field]} 个字符。`
    } else if (field === 'currency') {
      if (!/^[A-Z]{3}$/.test(value)) errors.currency = '请输入三个大写英文字母。'
    } else if (field === 'prediction_id') {
      if (!/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(value)) errors.prediction_id = '请输入完整的判断 UUID。'
    } else if (field === 'placed_at') {
      if (!Number.isFinite(Date.parse(`${value}+08:00`))) errors.placed_at = '请填写有效的北京时间。'
    } else if (field in fieldChoices) {
      if (field === 'side' && draft.market_type && (draft.market_type === 'spread') !== ['home', 'away'].includes(value)) errors.side = '方向与规范玩法不匹配。'
    } else if (!/^[+-]?\d{1,12}(?:\.\d{1,6})?$/.test(value)) {
      errors[field] = '请输入普通小数，整数最多 12 位，小数最多 6 位。'
    } else if (field === 'odds' && Number(value) === 0) {
      errors.odds = '成交赔率不能为零。'
    } else if (field === 'stake' && (!/^\d/.test(value) || Number(value) <= 0)) {
      errors.stake = '请输入不带符号且大于零的金额。'
    }
  }
  return errors
}

export function fieldValue(field: WagerField, value: string): string | null {
  const trimmed = value.trim()
  if (!trimmed) return null
  if (field === 'placed_at') return `${trimmed}+08:00`
  if (field === 'line' || field === 'odds' || field === 'stake') {
    // 只做字符串归一，避免浮点数丢掉成交值的有效位。
    const sign = trimmed.startsWith('-') ? '-' : ''
    const [integer, fraction] = trimmed.replace(/^[+-]/, '').split('.')
    const whole = integer.replace(/^0+(?=\d)/, '')
    const decimals = fraction?.replace(/0+$/, '') ?? ''
    if (whole === '0' && !decimals) return '0'
    return sign + whole + (decimals ? `.${decimals}` : '')
  }
  return trimmed
}

/* —— 盈亏展示与效果统计入账（口径以后端 statistics 字段为准，前端不重复判定） —— */
export function signedMoney(value: string, currency: string | null = 'CNY'): string {
  const amount = Number(value)
  if (!Number.isFinite(amount)) return `${value}${currency ? ' ' + currency : ''}`
  const formatted = Math.abs(amount).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  const sign = amount > 0 ? '+' : amount < 0 ? '-' : ''
  return `${sign}${formatted}${currency ? ' ' + currency : ''}`
}

export function confirmedNetTotals(rows: BetRecord[]): { currency: string; total: number; count: number }[] {
  const totals = new Map<string, { total: number; count: number }>()
  for (const row of rows) {
    const net = row.reconciliation?.actual_net
    if (net === null || net === undefined) continue
    const currency = row.reconciliation?.currency || row.currency || '币种不明'
    const current = totals.get(currency) ?? { total: 0, count: 0 }
    current.total += Number(net)
    current.count += 1
    totals.set(currency, current)
  }
  return [...totals].map(([currency, value]) => ({ currency, ...value }))
}

export function statisticsTotals(rows: BetRecord[]): { counted: number; netCount: number; net: number | null } {
  const counted = rows.filter(row => row.statistics.counted).length
  const netRows = rows.filter(row => row.statistics.net_counted)
  return {
    counted,
    netCount: netRows.length,
    net: netRows.length ? netRows.reduce((sum, row) => sum + Number(row.reconciliation?.actual_net ?? '0'), 0) : null,
  }
}

const completableReasons = new Set(['缺少实际结算时间', '缺少已确认的实际净额'])

/** 已核对但未入账，且缺的只是结算时间或净额，可以在核对抽屉里补齐。 */
export function canCompleteStatistics(row: BetRecord): boolean {
  return !!row.reconciliation && !row.statistics.net_counted && row.reconciliation.currency === 'CNY'
    && row.statistics.reasons.length > 0 && row.statistics.reasons.every(reason => completableReasons.has(reason))
}

export function exclusionSummary(rows: BetRecord[]): string {
  const counts = new Map<string, number>()
  for (const row of rows) {
    for (const reason of row.reconciliation && !row.statistics.net_counted ? row.statistics.reasons : []) {
      counts.set(reason, (counts.get(reason) ?? 0) + 1)
    }
  }
  return [...counts].map(([reason, count]) => `${reason} ${count} 笔`).join('；')
}
