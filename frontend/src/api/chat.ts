import { getJson, postStream, TraceError } from './client'
import { analysisCards, isChatResponse, toolRun } from './chatEvents'
import type { ChatHandlers } from './chatEvents'
import type { ChatMessage, ChatResponse, ModelStatus } from '@/types/api'

export async function getModelStatus(): Promise<ModelStatus> {
  const result = await getJson('/model')
  if (
    typeof result !== 'object' || result === null ||
    !('configured' in result) || typeof result.configured !== 'boolean' ||
    !('model' in result) || (typeof result.model !== 'string' && result.model !== null) ||
    !('timeout_seconds' in result) || typeof result.timeout_seconds !== 'number' ||
    result.timeout_seconds < 5 || result.timeout_seconds > 300 ||
    !('analyst_pass' in result) || typeof result.analyst_pass !== 'boolean'
  ) throw new Error('模型配置状态格式不正确，请检查后端。')
  return result as ModelStatus
}

/**
 * 逐段接收回答：每段文字交给 handlers.onText（用于边收边显示），完整完成后返回最终回答。
 * 服务端在文字之前先发 analysis（每场一张分析卡）与 tool（每次工具调用的起止）。
 * sessionId 是本次对话的编号：同一次对话里追问沿用后端钉住的那份快照，换对话就传新的，服务端才重新取数。
 * 中途失败会抛错，已显示的文字和分析卡不算交付，调用方应丢弃。
 */
export async function streamChat(messages: ChatMessage[], timeoutSeconds: number, oddsSelection: { event_id: string; bookmaker_key: string } | null, handlers: ChatHandlers, sessionId: string | null = null, signal?: AbortSignal, onTrace?: (id: string) => void): Promise<ChatResponse> {
  let final: ChatResponse | null = null
  let failure = ''
  const trace = await postStream('/chat/stream', { messages, odds_selection: oddsSelection, session_id: sessionId }, (timeoutSeconds + 10) * 1000, ({ event, data }) => {
    if (event === 'analysis') {
      const cards = analysisCards(data)
      if (cards) handlers.onAnalysis?.(cards)
    } else if (event === 'tool') {
      const run = toolRun(data)
      if (run) handlers.onTool?.(run)
    } else if (event === 'delta' && typeof data === 'object' && data !== null && 'text' in data && typeof data.text === 'string') handlers.onText(data.text)
    else if (event === 'done' && isChatResponse(data)) final = data
    else if (event === 'error') failure = typeof data === 'object' && data !== null && 'detail' in data && typeof data.detail === 'string' ? data.detail : '模型回答失败，本次未交付结果，请手动重试。'
  }, signal, onTrace)
  if (failure) throw new TraceError(failure, trace)
  if (!final) throw new TraceError('与后端的连接提前结束，没有收到完整回答，请手动重试。', trace)
  return { ...(final as ChatResponse), requestId: trace }
}
