// 回答末尾的两行机器记录（后端归档判断用）在正文里不显示，复制时也一起去掉。
export interface FinalDecision {
  market: 'spread' | 'total'
  /** 已选边的方向和盘口，例如“马刺 -4.5”“大 224.5”。 */
  side: string
  reason?: string
}

const LINE = /^(?:最终)?(?:结论[：:]\s*)?(让分|大小分|总分)\s*[：:]\s*(.+)$/
const PREFIX = /^(推荐|明确推荐|倾向|观望\s*[，,、]\s*倾向|观望|不推荐|资料不足|无倾向)\s*[：:]?\s*(.*)$/
const TRAILING_CONFIDENCE = /[，,；;]\s*把握\s*[：:]?\s*(?:高|中|低)\s*$/

/** 只解析回答末尾连续的记录行，最多两行（让分、大小分各一行）。 */
export function finalDecisions(content: string): FinalDecision[] {
  if (content.includes('```')) return []
  const lines = content.replace(/\r\n?/g, '\n').split('\n')
  const found: FinalDecision[] = []
  let index = lines.length - 1
  while (index >= 0) {
    const line = lines[index].trim()
    if (!line) {
      index -= 1
      continue
    }
    const decision = parseLine(line)
    if (!decision) break
    const duplicate = found.find(item => item.market === decision.market)
    if (duplicate) {
      duplicate.side = ''
      duplicate.reason = '最终结论有冲突'
    } else found.unshift(decision)
    index -= 1
  }
  return found
}

function parseLine(line: string): FinalDecision | null {
  const normalized = line.replaceAll('**', '').trim().replace(/^[-*•]\s+/, '').replace(/。$/, '')
    .replace(/[−－]/g, '-').replace(/＋/g, '+').replace(/([+-])\s+(?=\d)/g, '$1')
  const match = LINE.exec(normalized)
  if (!match) return null
  const detail = match[2].trim()
  const pick = PREFIX.exec(detail)
  if (!pick) return null
  const market = match[1] === '让分' ? 'spread' : 'total'
  const status = pick[1]
  const side = pick[2].replace(TRAILING_CONFIDENCE, '').trim()
  if (status.startsWith('观望') && status.includes('倾向')) {
    return { market, side: '', reason: '仍有条件待核' }
  }
  if (status === '倾向' || status === '推荐' || status === '明确推荐') {
    if (market === 'total') {
      const total = /^([大小])(?:分)?\s*(\d{1,3}(?:\.\d{1,3})?)$/.exec(side)
      if (total) return { market, side: `${total[1]}分 ${total[2]}` }
    } else {
      const spread = /^([^+\-\s，,；;]+?(?:\s+人)?)\s*([+-]?\d{1,3}(?:\.\d{1,3})?)$/.exec(side)
      if (spread) {
        const line = Number(spread[2])
        return { market, side: `${spread[1]} ${line > 0 ? '+' : ''}${line}` }
      }
    }
    return { market, side: '', reason: '方向或盘口线不完整' }
  }
  return { market, side: '', reason: status === '资料不足' ? '资料不足' : undefined }
}

/** 渲染正文和复制时，去掉末尾的机器记录行。只删连续的末尾记录行，正文中间不动。 */
export function withoutDecisionLines(content: string): string {
  const lines = content.replace(/\r\n?/g, '\n').split('\n')
  let index = lines.length - 1
  let removed = 0
  while (index >= 0) {
    const line = lines[index].trim()
    if (!line) {
      index -= 1
      continue
    }
    if (!parseLine(line)) break
    index -= 1
    removed += 1
  }
  if (!removed) return content
  // 兼容旧版记录标题。正文提到同一句话时保留，只清理紧邻记录的独立一行。
  if (index >= 0 && /^(?:#{1,6}\s*)?正式记录（通过风险复核才列方向）[：:]?$/.test(
    lines[index].replaceAll('**', '').trim(),
  )) index -= 1
  return lines.slice(0, index + 1).join('\n').replace(/\n+$/, '')
}
