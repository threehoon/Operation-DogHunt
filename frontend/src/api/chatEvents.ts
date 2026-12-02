// SSE 事件里各种数据的解析与校验：格式不对就丢弃，绝不让半截数据进界面。
import type { AnalysisCard, ChatResponse } from '@/types/api'
import type { ToolRun } from '@/components/chat/types'

export function isChatResponse(result: unknown): result is ChatResponse {
  return typeof result === 'object' && result !== null &&
    'reply' in result && typeof result.reply === 'string' && !!result.reply.trim() &&
    'model' in result && typeof result.model === 'string'
}

function isLean(value: unknown): boolean {
  return value === null || (typeof value === 'object' && 'side' in value && typeof value.side === 'string' &&
    'confidence' in value && typeof value.confidence === 'string' &&
    'expected' in value && Array.isArray(value.expected) && value.expected.length === 2)
}

/** analysis 事件（或存档里的分析卡）格式不对时整份丢弃，不影响文字回答。 */
export function analysisCards(data: unknown): AnalysisCard[] | null {
  if (typeof data !== 'object' || data === null || !('cards' in data) || !Array.isArray(data.cards)) return null
  const ok = data.cards.every((card: unknown) => typeof card === 'object' && card !== null &&
    'event_id' in card && typeof card.event_id === 'string' && 'home' in card && typeof card.home === 'string' &&
    'away' in card && typeof card.away === 'string' && 'spread' in card && isLean(card.spread) && 'total' in card && isLean(card.total))
  return ok ? data.cards as AnalysisCard[] : null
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
