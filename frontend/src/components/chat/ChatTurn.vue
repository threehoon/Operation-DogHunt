<script setup lang="ts">
// 单场预测先给结果卡，原回答可展开。其他回答直接显示正文。
import { computed, h, ref, type FunctionalComponent } from 'vue'
import ResultCard from './ResultCard.vue'
import PredictionLink from '@/components/records/PredictionLink.vue'
import ToolTrace from './ToolTrace.vue'
import { withoutDecisionLines } from './decisions'
import { blocks } from './markdown'
import { SELECTION_MARK, type ToolRun, type Turn } from './types'

const props = defineProps<{ turn: Turn; /** 回答还在逐段生成，不能复制。 */ streaming?: boolean; /** 生成过程中实时收到的工具调用；完成后改用 turn.meta.tools 里的记录。 */ tools?: ToolRun[] }>()

const toolRuns = computed<ToolRun[]>(() => props.tools?.length ? props.tools : props.turn.meta?.tools ?? [])

const compact = computed(() => {
  const { analysis, outlook } = props.turn
  return !props.streaming && analysis?.length === 1 && analysis[0].version === 'match_analysis_v2'
    && analysis[0].event_id === outlook?.event_id
})

// 仅当结果卡收到本场主判时去掉相应格式行。末行记录由后端归档。
const visible = computed(() => {
  const { content, role, outlook, analysis } = props.turn
  if (role !== 'assistant') return content
  const text = withoutDecisionLines(content)
  if (!outlook || !analysis?.some(card => card.event_id === outlook.event_id)) return text
  return text.split('\n').filter(line => {
    const row = line.replaceAll('**', '').trim().replace(/^[-*•]\s+/, '')
    return !(outlook.spread && /^分差主判\s*[:：]/.test(row) || outlook.total && /^总分主判\s*[:：]/.test(row))
  }).join('\n').trimEnd()
})

const parts = computed(() => {
  const split = props.turn.role === 'user' ? props.turn.content.indexOf(SELECTION_MARK) : -1
  return split < 0 ? { text: props.turn.content, selection: '' } : { text: props.turn.content.slice(0, split), selection: props.turn.content.slice(split + SELECTION_MARK.length) }
})

const Markdown: FunctionalComponent<{ text: string }> = (input) => h('div', { class: 'md' }, blocks(input.text))
Markdown.props = ['text']

const copied = ref(false)
let copyTimer = 0
// 用户发言只复制自己写的问题，不带选场标签；助手回答复制正文，不带末尾机器记录行。
async function copy(): Promise<void> {
  try {
    await navigator.clipboard.writeText(props.turn.role === 'user' ? parts.value.text : visible.value)
    copied.value = true
    window.clearTimeout(copyTimer)
    copyTimer = window.setTimeout(() => {
      copied.value = false
    }, 1600)
  } catch {
    // 浏览器不允许写剪贴板时不做任何事，文字仍可手动选中复制。
  }
}
</script>

<template>
  <article class="turn" :class="turn.role">
    <template v-if="turn.role === 'user'">
      <span class="turn-author">你</span>
      <div class="bubble">{{ parts.text }}</div>
      <div class="turn-foot">
        <span v-if="parts.selection" class="turn-selection"><span>选场</span>{{ parts.selection }}</span>
        <button type="button" class="btn btn--sm btn--quiet turn-copy" @click="copy">{{ copied ? '已复制' : '复制' }}</button>
      </div>
    </template>
    <template v-else>
      <header class="turn-head">
        <span class="turn-badge" aria-hidden="true"></span>
        <span class="turn-author">NBA 助手</span>
        <span v-if="turn.meta" class="turn-meta">
          {{ turn.meta.model }} · <template v-if="turn.meta.elapsedMs != null">服务端 {{ (turn.meta.elapsedMs / 1000).toFixed(1) }} 秒<template v-if="turn.meta.firstTokenMs != null">（首字 {{ (turn.meta.firstTokenMs / 1000).toFixed(1) }} 秒）</template></template><template v-else>{{ turn.meta.seconds.toFixed(1) }} 秒</template><template v-if="turn.meta.tools?.length"> · {{ turn.meta.tools.length }} 次工具</template><template v-if="turn.meta.rounds"> · {{ turn.meta.rounds }} 轮</template><template v-if="turn.meta.usage"> · 输入 {{ turn.meta.usage.input_tokens }} / 输出 {{ turn.meta.usage.output_tokens }} tokens</template>
        </span>
        <span v-if="streaming" class="turn-meta turn-live">生成中…</span>
        <button v-else type="button" class="btn btn--sm btn--quiet turn-copy" :title="compact ? '复制原回答' : undefined"
          @click="copy">{{ copied ? '已复制' : '复制' }}</button>
      </header>
      <ToolTrace v-if="!compact && toolRuns.length" :tools="toolRuns" />
      <ResultCard v-if="turn.analysis?.length" :cards="turn.analysis" :outlook="turn.outlook" :streaming="streaming"
        :compact="compact" :content="turn.content" :request-id="streaming ? null : turn.meta?.requestId">
        <template v-if="compact" #details>
          <ToolTrace v-if="toolRuns.length" :tools="toolRuns" />
          <Markdown v-if="visible" :text="visible" />
          <PredictionLink v-if="turn.meta?.requestId" :key="turn.meta.requestId" :request-id="turn.meta.requestId" />
        </template>
      </ResultCard>
      <Markdown v-if="!compact && visible" :text="visible" />
      <PredictionLink v-if="!compact && !streaming && turn.meta?.requestId" :key="turn.meta.requestId" :request-id="turn.meta.requestId" />
    </template>
  </article>
</template>

<style scoped>
.turn { display: flex; flex-direction: column; margin-bottom: 26px; animation: turn-in .22s ease both; }
@keyframes turn-in { from { opacity: 0; } to { opacity: 1; } }
.turn-author { font-size: 11px; letter-spacing: .14em; color: var(--text-3); }

/* 用户的问题：靠右的一小块受光面。 */
.turn.user { align-items: flex-end; }
.bubble { max-width: min(78%, 640px); margin-top: 6px; padding: 10px 15px; border: 1px solid rgba(134, 212, 221, .24); border-radius: var(--radius-lg); background: rgba(134, 212, 221, .08); font-size: 14px; line-height: 1.8; white-space: pre-wrap; overflow-wrap: anywhere; }
.turn-foot { display: flex; flex-direction: row-reverse; align-items: center; justify-content: flex-start; gap: 8px; max-width: min(78%, 640px); margin-top: 7px; }
.turn-selection { display: inline-flex; align-items: center; gap: 8px; min-width: 0; padding: 2px 10px 2px 3px; border: 1px solid var(--line-2); border-radius: var(--radius); font-size: 12px; color: var(--text-2); overflow-wrap: anywhere; }
.turn-selection span { flex: 0 0 auto; padding: 1px 6px; border-radius: 1px; background: var(--cyan-soft); font-size: 11px; letter-spacing: .08em; color: var(--cyan); }

/* 助手的回答：一页写好的分析，左侧一道亮线。 */
.turn.assistant { padding: 16px 22px 20px; border: 1px solid var(--line); border-left: 1px solid var(--cyan-line); border-radius: var(--radius-lg); background: linear-gradient(180deg, rgba(17, 25, 32, .86), rgba(11, 16, 21, .86)); box-shadow: inset 0 1px 0 rgba(200, 232, 238, .045); }
.turn-head { display: flex; align-items: center; gap: 10px; min-height: 28px; margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px solid var(--line); }
.turn-badge { width: 5px; height: 5px; background: var(--cyan); }
.turn-head .turn-author { color: var(--text); }
.turn-meta { min-width: 0; overflow: hidden; font-size: 11px; font-variant-numeric: tabular-nums; color: var(--text-3); text-overflow: ellipsis; white-space: nowrap; }
.turn-head .turn-copy, .turn-head .turn-live { margin-left: auto; }
.turn-live { color: var(--cyan); }
.turn-copy { flex: 0 0 auto; opacity: 0; transition: opacity .14s, color .14s, background .14s, border-color .14s; }
.turn:hover .turn-copy, .turn-copy:focus-visible { opacity: 1; }
@media (hover: none) { .turn-copy { opacity: 1; } }

/* —— 回答正文的排版 —— */
.md { font-size: 14.5px; line-height: 1.85; overflow-wrap: anywhere; }
.md :deep(p) { margin: 0 0 12px; white-space: pre-wrap; }
.md > :deep(:last-child) { margin-bottom: 0; }
.md :deep(h3) { margin: 22px 0 10px; font-size: 16px; font-weight: 600; letter-spacing: .04em; }
.md :deep(h4) { display: flex; align-items: center; gap: 10px; margin: 20px 0 10px; font-size: 14px; font-weight: 600; letter-spacing: .06em; color: var(--text); }
.md :deep(h4)::before { content: ''; width: 2px; height: 12px; background: var(--cyan); }
.md > :deep(:first-child) { margin-top: 0; }
.md :deep(strong) { font-weight: 600; color: #f4f8f9; }
.md :deep(ul), .md :deep(ol) { margin: 0 0 12px; padding-left: 22px; }
.md :deep(li) { margin: 3px 0; }
.md :deep(li)::marker { color: var(--cyan); font-variant-numeric: tabular-nums; }
.md :deep(li > ul), .md :deep(li > ol) { margin: 4px 0; }
.md :deep(a) { color: var(--cyan); text-decoration: underline; text-underline-offset: 3px; }
.md :deep(code) { padding: 1px 6px; border: 1px solid var(--line); border-radius: var(--radius); background: var(--well); font-family: var(--font-mono); font-size: .9em; }
.md :deep(pre) { margin: 0 0 12px; padding: 12px 14px; border: 1px solid var(--line); border-radius: var(--radius); background: var(--well); overflow-x: auto; }
.md :deep(pre code) { padding: 0; border: 0; background: none; }
.md :deep(blockquote) { margin: 0 0 12px; padding: 8px 14px; border-left: 2px solid var(--amber-line); background: rgba(211, 171, 111, .05); color: var(--text-2); }
.md :deep(hr) { margin: 18px 0; border: 0; border-top: 1px solid var(--line-2); }
.md :deep(.md-table) { margin: 0 0 14px; border: 1px solid var(--line); border-radius: var(--radius); overflow-x: auto; }
.md :deep(table) { width: 100%; border-collapse: collapse; font-size: 13.5px; }
.md :deep(th) { padding: 8px 14px; border-bottom: 1px solid var(--line-2); background: rgba(5, 8, 11, .4); font-size: 12px; font-weight: 400; letter-spacing: .06em; text-align: left; color: var(--text-3); white-space: nowrap; }
.md :deep(td) { padding: 8px 14px; border-bottom: 1px solid var(--line); }
.md :deep(tr:last-child td) { border-bottom: 0; }
.md :deep(.md-num) { font-family: var(--font-num); font-weight: 500; font-variant-numeric: tabular-nums; letter-spacing: .02em; white-space: nowrap; }
@media (max-width: 700px) {
  .turn.assistant { padding: 14px 14px 16px; }
  .bubble, .turn-foot { max-width: 90%; }
}
</style>
