import { analysisCards, chatOutlook } from '@/api/chatEvents'
import { getTrace } from '@/api/logs'
import { validSelection } from '@/stores/oddsSelection'
import { MAX_QUESTIONS, SELECTION_MARK, type Turn } from './types'

const storageKey = 'doghunt:chat:v1'
type Snapshot = { turns: Turn[]; session: string | null; draft: string; interrupted: boolean; trace: string | null }
const validTurns = (items: unknown): items is Turn[] => Array.isArray(items) && items.every((item, i) =>
  item?.role === (i % 2 ? 'assistant' : 'user') && typeof item.content === 'string' && item.content.trim())

export function readChat(): Snapshot | null {
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey) ?? 'null')
    return saved && validTurns(saved.turns) && saved.turns.length % 2 === 0 && typeof saved.draft === 'string' ? saved : null
  } catch { return null }
}

export function saveChat(data: Snapshot): boolean {
  try {
    sessionStorage.setItem(storageKey, JSON.stringify(data))
    return true
  } catch {
    try { sessionStorage.removeItem(storageKey) } catch { /* storage disabled */ }
    return false
  }
}

// Keep complete recent pairs and verbatim excerpts from older user requests.
// Never summarize old model statements into new evidence or change the final question.
export function contextFor(turns: Turn[], question: Turn) {
  const messages = [{ role: question.role, content: question.content }]
  let remaining = 60000 - question.content.length
  let i = turns.length
  while (i >= 2 && messages.length < 2 * MAX_QUESTIONS) {
    const user = turns[i-2].content
    const answer = turns[i-1].content
    const size = user.length + answer.length
    if (user.length > 12000 || answer.length > 12000 || size > remaining || (i > 2 && size > remaining - 3000)) break
    messages.unshift({ role: 'user', content: user }, { role: 'assistant', content: answer })
    remaining -= size
    i -= 2
  }
  if (i) {
    if (messages.length > 39) {
      messages.splice(0, 2)
      i += 2
    }
    const older = turns.slice(0, i).filter(t => t.role === 'user')
    const excerpts = older.map(t => t.content.split(SELECTION_MARK)[0].slice(0, 350))
    const constraints = older.flatMap(t => t.content.split(SELECTION_MARK)[0].split(/[。！？\n]/))
      .filter(s => /不要|不能|必须|只看|禁止|仅限|务必|记住|请用|不联网/.test(s))
    const offline = older.some(t => /不要联网|不联网|别联网|仅本地|离线|不要搜索|禁止联网|不要上网|不要查网/.test(t.content))
    const summary = [offline ? '不要联网。' : '', '以下是早期提问摘录，已省略部分上下文。历史盘口不可当作当前报价。',
      excerpts[0], ...constraints.slice(-8), ...excerpts.slice(1).slice(-5)].join('\n').slice(0, 2800)
    messages.unshift({ role: 'user', content: summary }, { role: 'assistant', content: '（早期回答已折叠）' })
  }
  return messages
}

export async function archivedChat(id: string) {
  const { archive: a, summary } = await getTrace(id)
  const request = a?.request as Record<string, unknown> | undefined
  const messages = request?.messages
  if (summary.kind !== 'chat' || a?.trace_id !== id || a.outcome !== 'done' || a.reply_complete !== true ||
    typeof a.reply !== 'string' || !a.reply.trim() || !validTurns(messages) || messages.length % 2 !== 1) {
    throw new Error('尚无可恢复的完整回答。可稍后再查，未重新请求模型。')
  }
  const raw = request?.odds_selection as Record<string, unknown> | null
  const label = messages.at(-1)?.content.split(SELECTION_MARK)[1] || raw?.bookmaker_key
  const selection = raw ? { ...raw, label } : null
  if (selection && !validSelection(selection)) throw new Error('历史选场不完整，请重新选择比赛。')
  const cards = a.analysis_cards && typeof a.analysis_cards === 'object' ? analysisCards({ cards: Object.values(a.analysis_cards) }) : null
  const answer: Turn = { role: 'assistant', content: a.reply, outlook: chatOutlook(a.outlook), analysis: cards ?? undefined,
    meta: { requestId: id, model: String(a.model ?? '历史回答'), seconds: (summary.duration_ms ?? 0) / 1000, usage: null } }
  return { turns: [...messages.map(({ role, content }) => ({ role, content })), answer], selection, session: request?.session_id }
}
