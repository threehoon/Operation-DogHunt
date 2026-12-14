import { percent, signedPercent } from '@/components/records/labels'
import { marketLabels, periods, type Overview, type StatFilter, type Summary } from '@/types/statistics'
import type { LocationQuery } from 'vue-router'

// 服务端返回十进制文本，展示不经浮点换算，保留超过两位的小数精度。
export function money(value: string | null, signed = true) {
  if (value === null) return '—'
  const [whole, fraction = ''] = value.replace(/^-/, '').split('.')
  const sign = !/[1-9]/.test(value) ? '' : value.startsWith('-') ? '−' : signed ? '+' : ''
  return `${sign}${whole}.${fraction.replace(/0+$/, '').padEnd(2, '0')}`
}
export const tone = (n: string | number | null) => Number(n) > 0 ? 'pos' : Number(n) < 0 ? 'neg' : ''
export const yuan = (n: string | null, signed = true) => n === null ? '—' : `${money(n, signed)} 元`
export const scopeText = ({ from, to }: Pick<Overview['scope'], 'from' | 'to'>) => from === to ? from ?? '全部日期' : `${from ?? '最早'} 至 ${to ?? '最新'}`
export const rates = (s: Summary) => ({
  net: yuan(s.net), risk: yuan(s.risk, false), roi: signedPercent(s.roi), hit_rate: percent(s.hit_rate),
})
export const metricNotes = (s: Summary) => ({
  net: `已核对 ${s.net_count} 笔`,
  risk: `计入 ROI ${s.roi_count} 笔`,
  roi: s.roi === null ? '无可用投入作分母' : `${money(s.roi_net)} ÷ ${money(s.risk, false)} 元`,
  hit_rate: s.hit_rate === null ? '暂无已核对的输赢' : `${s.wins} / ${s.wins + s.losses} 笔`,
})
export const coreMetrics = ['net', 'risk', 'roi', 'hit_rate'] as const
export function readFilter(query: LocationQuery): StatFilter {
  const { preset, from, to, market } = query
  const play = typeof market === 'string' && Object.hasOwn(marketLabels, market) ? { market: market as keyof typeof marketLabels } : {}
  if (typeof from === 'string' && typeof to === 'string') return { from, to, ...play }
  const key = typeof preset === 'string' && Object.hasOwn(periods, preset) ? preset as keyof typeof periods : '30d'
  return { preset: key, ...play }
}
