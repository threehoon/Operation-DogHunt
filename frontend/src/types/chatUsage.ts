// 聊天用量面板的数据：后端只读归档里的最近若干次回答。
export interface ChatUsageTools {
  total: number
  by_name: Record<string, number>
}

export interface ChatUsageCost {
  input_per_million: number
  output_per_million: number
  total: number
}

export interface ChatUsage {
  window: number
  answered: number
  unreadable: number
  elapsed_ms: { average: number | null; max: number | null }
  first_token_ms: { average: number | null }
  tokens: { input: number; output: number }
  tool_calls: ChatUsageTools
  /** 没配置价格时为 null：页面只显示 token，不编钱数。 */
  cost: ChatUsageCost | null
}
