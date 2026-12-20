// 聊天页内部用的一轮发言：在接口的 role / content 之外，多记一点只用于显示的信息。
import type { AnalysisCard, ChatMessage, ChatOutlook } from '@/types/api'

/** 一次工具调用：回答过程中实时显示，完整回答里随 meta 一起留下。 */
export interface ToolRun {
  name: string
  /** 第几次工具调用（服务端给的顺序号），配对开始与结束用；老事件没有就当 null。 */
  index?: number | null
  /** undefined 表示还在执行；false 表示这次调用失败。 */
  ok?: boolean
  ms?: number | null
  error?: string | null
}

export interface Turn extends ChatMessage {
  /** 助手回答附带的信息：用的模型、等了多久、token 用量、工具调用（后端返回时才有）。 */
  meta?: {
    requestId?: string | null
    model: string
    seconds: number
    usage: { input_tokens: number; output_tokens: number } | null
    tools?: ToolRun[]
    /** 模型一共跑了几轮（含作答轮）；单次调用路径为 null。 */
    rounds?: number | null
    /** 从发出到第一个字的毫秒数。 */
    firstTokenMs?: number | null
    /** 服务端记的本轮总耗时（含取数据与工具轮）；老后端或非流式断连时为 null。 */
    elapsedMs?: number | null
  }
  /** 服务端算好的分析卡，显示在回答正文上方；示例对话和旧回答没有。 */
  analysis?: AnalysisCard[]
  outlook?: ChatOutlook
}

/** 选场时附在用户问题末尾的标记；显示时拆出来做成一个标签，发给后端的内容保持原样。 */
export const SELECTION_MARK = '\n\n本次选场：'

/** 每次请求最多携带的历史轮数，另外保留本次提问。 */
export const MAX_QUESTIONS = 20
