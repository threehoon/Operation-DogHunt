import { getJson } from './client'
import type { ChatUsage } from '@/types/chatUsage'

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function numbers(value: unknown, keys: readonly string[], optional: boolean): boolean {
  return isRecord(value) && keys.every((key) => (optional && value[key] === null) || typeof value[key] === 'number')
}

/** 面板要的字段少一样就不要显示半张表：格式不对直接抛错，由页面显示错误态。 */
export async function getChatUsage(): Promise<ChatUsage> {
  const result = await getJson('/chat/usage')
  const ok = isRecord(result) && typeof result.answered === 'number' && typeof result.window === 'number' &&
    numbers(result.elapsed_ms, ['average', 'max'], true) &&
    numbers(result.first_token_ms, ['average'], true) &&
    numbers(result.tokens, ['input', 'output'], false) &&
    numbers(result.tool_calls, ['total'], false) && isRecord((result.tool_calls as Record<string, unknown>).by_name) &&
    typeof result.unreadable === 'number' &&
    (result.cost === null || (isRecord(result.cost) && typeof result.cost.total === 'number'))
  if (!ok) throw new Error('聊天用量数据格式异常，请检查后端。')
  return result as unknown as ChatUsage
}
