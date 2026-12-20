import { getPredictionDay } from '@/api/predictions'
import { beijingDay, dateTime, team } from '@/components/odds/format'
import { marketOf, outcomeOf } from '@/components/odds/lines'
import { preferences } from '@/stores/preferences'
import { board, boardStale } from '@/stores/system'
import type { Selection } from '@/stores/oddsSelection'

export interface Fixture {
  tip: string | null
  label: string
  selection: Selection | null
  quote: string
}

export const listQuestion = /^(?:请|帮我)?(?:列出|列一下|看看|查一下|查看)?(?:北京(?:时间)?)?(今天|今日|明天|明日)?(?:的)?(?:有哪些|有什么|所有|全部)?(?:NBA\s*)?(?:比赛|赛程)(?:列表|有哪些|有什么)?[？?。]?$/i

export async function fixtures(dayWord?: string) {
  const day = await getPredictionDay(new AbortController().signal).catch(() => null)
  const now = Date.now()
  const date = dayWord ? beijingDay(new Date(now + (dayWord.startsWith('明') ? 86400000 : 0))) : null
  const events = board.data?.events ?? []
  const rows: Fixture[] = []
  const listed = new Set<string>()
  const matched = new Set<string>()
  const eastern = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York' })
  // Same rule as forecast.identity.compatible. Some books include ten minutes for tip-off.
  function compatible(tip: string, odds: string) {
    const delta = Date.parse(odds) - Date.parse(tip)
    return (delta === 0 || delta === 600000) && eastern.format(new Date(odds)) === eastern.format(new Date(tip))
  }
  function add(home: string, away: string, tip: string | null) {
    if (tip && Date.parse(tip) <= now) return
    if (date && (!tip || beijingDay(tip) !== date)) return
    const key = JSON.stringify([home, away, tip ? Date.parse(tip) : null])
    if (listed.has(key)) return
    listed.add(key)
    const label = [team(away)[0], 'vs', team(home)[0], '·', tip ? dateTime(tip) : '时间待定'].join(' ')
    // Never repoint an ordinal to a changed fixture or an ambiguous book.
    const matches = events.filter(e => tip && e.home_team === home && e.away_team === away && compatible(tip, e.commence_time))
    const event = matches.length === 1 ? matches[0] : undefined
    for (const match of matches) matched.add(match.id)
    const book = event?.bookmakers.find(b => b.key === preferences.bookmaker) ?? event?.bookmakers[0]
    if (!event || !book) {
      rows.push({ tip, label, selection: null, quote: '暂无可匹配的报价' })
      return
    }
    const spread = outcomeOf(marketOf(book, 'spreads'), home)?.point
    const total = outcomeOf(marketOf(book, 'totals'), 'Over')?.point
    const quote = [book.title, '主队让分 ' + (spread == null ? '—' : (spread > 0 ? '+' : '') + spread),
      '总分 ' + (total ?? '—'), boardStale.value ? '报价待更新' : '已保存'].join(' · ')
    rows.push({ tip: event.commence_time, label, quote, selection: { event_id: event.id, bookmaker_key: book.key, label: label + ' · ' + book.title } })
  }
  for (const game of day?.games ?? []) add(game.home, game.away, game.commence_time)
  for (const event of events) if (!matched.has(event.id)) add(event.home_team, event.away_team, event.commence_time)
  return rows.sort((a, b) => (a.tip ? Date.parse(a.tip) : Infinity) - (b.tip ? Date.parse(b.tip) : Infinity))
}

export function ordinal(text: string): number | undefined {
  const match = /^(?:请|帮我)?(?:选|选择|分析|看看|分析一下)?第\s*(\d+|[一二三四五六七八九十])\s*场(?:比赛)?(?:怎么选|怎么看)?[？?。]?$/.exec(text)
  if (!match) return
  return /^\d+$/.test(match[1]) ? Number(match[1]) : '零一二三四五六七八九十'.indexOf(match[1])
}
