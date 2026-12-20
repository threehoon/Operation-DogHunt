// SSE 事件里各种数据的解析与校验：格式不对就丢弃，绝不让半截数据进界面。
import type { AnalysisCard, ChatOutlook, ChatResponse } from '@/types/api'
import type { ToolRun } from '@/components/chat/types'

export function isChatResponse(result: unknown): result is ChatResponse {
  return typeof result === 'object' && result !== null &&
    'reply' in result && typeof result.reply === 'string' && !!result.reply.trim() &&
    'model' in result && typeof result.model === 'string'
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function chatOutlook(data: unknown): ChatOutlook | undefined {
  if (!record(data) || typeof data.event_id !== 'string' || !(data.spread || data.total)) return
  for (const market of ['spread', 'total']) {
    const row = data[market]
    if (row == null) continue
    const sides = market === 'spread' ? ['home', 'away'] : ['over', 'under']
    if (!record(row) || !Number.isFinite(row.estimate) || typeof row.basis !== 'string' ||
      typeof row.reversal !== 'string' || !['高', '中', '低'].includes(String(row.confidence)) ||
      !['current', 'saved_only', 'unpriced'].includes(String(row.comparison)) ||
      (row.side === null ? row.line !== null : !sides.includes(String(row.side)) || !Number.isFinite(row.line))) return
    if (row.confidence_reason != null && typeof row.confidence_reason !== 'string') return
    const support = row.support
    if (support != null && (!record(support) || !['高', '中', '低'].includes(String(support.level)) ||
      typeof support.reason !== 'string' || (support.games != null &&
      ![support.games, support.season_mae, support.recent_mae].every(Number.isFinite)))) return
  }
  const ev = data.evidence
  if (ev != null && (!record(ev) || !Number.isSafeInteger(ev.games) || !Array.isArray(ev.rows) ||
    !ev.rows.every(r => strings(r) && r.length === 3) || ![ev.home, ev.away].every(games =>
      Array.isArray(games) && games.length <= 10 && games.every(g => record(g) &&
        typeof g.date === 'string' && typeof g.opponent === 'string' &&
        [g.home, g.overtime, g.back_to_back].every(v => typeof v === 'boolean') &&
        [g.scored, g.allowed].every(Number.isSafeInteger))))) {
    const { evidence: _invalid, ...rest } = data
    return rest as unknown as ChatOutlook
  }
  return data as unknown as ChatOutlook
}

function strings(value: unknown): boolean {
  return Array.isArray(value) && value.every(item => typeof item === 'string')
}

function isLeanV1(value: unknown): boolean {
  return value === null || (record(value) && typeof value.side === 'string' && typeof value.confidence === 'string' &&
    Array.isArray(value.expected) && value.expected.length === 2 && value.expected.every(Number.isFinite))
}

function isLeanV2(value: unknown, market: 'spread' | 'total', sides: string[]): boolean {
  if (value === null) return true
  if (!record(value) || value.market !== market || typeof value.confidence_reason !== 'string') return false
  const { status, side, confidence, expected, scenarios, sample, probability } = value
  const validSide = status === 'pass'
    ? side === 'Pass' && confidence === '未评级'
    : status === 'lean' && typeof side === 'string' && sides.includes(side) && confidence === '低'
  return validSide && (value.point === null || Number.isFinite(value.point)) &&
    (value.estimate === null || Number.isFinite(value.estimate)) &&
    Array.isArray(expected) && (expected.length === 0 || (expected.length === 2 && expected.every(Number.isFinite) && expected[0] <= expected[1])) &&
    Array.isArray(scenarios) && scenarios.every(s => record(s) && typeof s.label === 'string' && Number.isFinite(s.value)) &&
    typeof sample === 'number' && Number.isSafeInteger(sample) && sample >= 0 &&
    (probability === null || (typeof probability === 'number' && probability >= 0 && probability <= 1))
}

function isCard(card: unknown): card is AnalysisCard {
  if (!record(card) || typeof card.event_id !== 'string' || typeof card.home !== 'string' ||
    typeof card.away !== 'string' || !strings(card.missing)) return false
  if (card.version === 'match_analysis_v2') {
    if (typeof card.commence_time !== 'string' || !Number.isFinite(Date.parse(card.commence_time))) return false
    return strings(card.evidence) && isLeanV2(card.spread, 'spread', [card.home, card.away]) &&
      isLeanV2(card.total, 'total', ['Over', 'Under'])
  }
  return (card.version === undefined || card.version === 'match_analysis_v1') &&
    isLeanV1(card.spread) && isLeanV1(card.total)
}

/** analysis 事件（或存档里的分析卡）格式不对时整份丢弃，不影响文字回答。 */
export function analysisCards(data: unknown): AnalysisCard[] | null {
  return record(data) && Array.isArray(data.cards) && data.cards.every(isCard) ? data.cards : null
}

/** 一次工具调用的实时事件；格式不对就丢弃，不影响文字回答。 */
export function toolRun(data: unknown): ToolRun & { phase: 'start' | 'done' } | null {
  if (typeof data !== 'object' || data === null) return null
  if (!('phase' in data) || (data.phase !== 'start' && data.phase !== 'done')) return null
  if (!('name' in data) || typeof data.name !== 'string' || !data.name) return null
  return {
    phase: data.phase,
    name: data.name,
    index: 'index' in data && typeof data.index === 'number' ? data.index : null,
    ok: 'ok' in data && typeof data.ok === 'boolean' ? data.ok : undefined,
    ms: 'ms' in data && typeof data.ms === 'number' ? data.ms : null,
    error: 'error' in data && typeof data.error === 'string' ? data.error : null,
  }
}

export interface ChatHandlers {
  /** 每段文字；服务端常把整段一次发来，由调用方决定怎么显示。 */
  onText: (text: string) => void
  onAnalysis?: (cards: AnalysisCard[]) => void
  /** 工具调用的开始与结束，用于实时显示「正在查什么」。 */
  onTool?: (run: ToolRun) => void
}
