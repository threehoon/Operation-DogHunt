<script setup lang="ts">
import { chatOutlook } from '@/api/chatEvents'
// NBA 助手：聊天记录、发送与等待、新对话；右侧是这次提问会读到的资料。当前对话仅缓存在本标签页。
import { computed, nextTick, onActivated, onMounted, ref, watch } from 'vue'
import { streamChat } from '@/api/chat'
import { traceOf } from '@/api/client'
import ChatComposer from '@/components/chat/ChatComposer.vue'
import ChatContext from '@/components/chat/ChatContext.vue'
import ChatWaiting from '@/components/chat/ChatWaiting.vue'
import ChatTurn from '@/components/chat/ChatTurn.vue'
import ChatWelcome from '@/components/chat/ChatWelcome.vue'
import { archivedChat, contextFor, readChat, saveChat } from '@/components/chat/history'
import { fixtures, listQuestion, ordinal, type Fixture } from '@/components/chat/fixtureList'
import { board } from '@/stores/system'
import { listTraces } from '@/api/logs'
import type { TraceSummary } from '@/types/logs'
import { SELECTION_MARK, type ToolRun, type Turn } from '@/components/chat/types'
import type { AnalysisCard } from '@/types/api'
import { useTypewriter } from '@/composables/useTypewriter'
import SideDrawer from '@/components/common/SideDrawer.vue'
import TraceLink from '@/components/logs/TraceLink.vue'
import { demoTranscript } from '@/demo/transcript'
import { oddsSelection, sampleChatRequested } from '@/stores/oddsSelection'
import { checkModel, health, model, now } from '@/stores/system'

defineOptions({ name: 'ChatView' })

const saved = readChat()
const turns = ref<Turn[]>(saved?.turns ?? [])
const input = ref(saved?.draft ?? '')
const loading = ref(false)
const error = ref('')
/** 出错那次请求的调用编号；只跟着本页的发送错误显示，提示被清掉时一起清掉。 */
const errorTrace = ref<string | null>(null)
watch(error, (value) => { if (!value) errorTrace.value = null })
/** 正在等待回答的那个问题，以及发出的时刻。 */
const pending = ref<Turn | null>(null)
const startedAt = ref(0)
/** 正在逐段收到的回答；收到的文字按帧显示出来（上游常整段一次到达），完整完成前不进入聊天记录，失败时丢弃。 */
const { text: partial, push: pushText, flush: flushText, reset: resetText } = useTypewriter(() => {
  void followEnd()
})
/** 服务端在文字之前发来的分析卡；和 partial 一样，完整完成后才跟回答一起进入聊天记录。 */
const liveCards = ref<AnalysisCard[]>([])
/** 这一轮实时收到的工具调用：先按开始顺序排，结束时补上耗时与成败。 */
const liveTools = ref<ToolRun[]>([])
/** 当前显示的是示例对话（没有调用模型），不能接着提问。 */
const sample = ref(false)
const contextOpen = ref(false)
const scroller = ref<HTMLElement | null>(null)
const composer = ref<InstanceType<typeof ChatComposer> | null>(null)
/** 本次对话的编号：同一次对话里追问沿用后端钉住的那份快照，换对话就换编号，服务端重新取数。 */
const sessionId = ref<string | null>(saved?.session ?? null)
const choices = ref<Fixture[]>([])
function selectFixture(row: Fixture) {
  const selected = row.selection
  const event = board.data?.events.find(e => e.id === selected?.event_id && e.commence_time === row.tip)
  if (!selected || !event || Date.parse(event.commence_time) <= Date.now() ||
    !event.bookmakers.some(b => b.key === selected.bookmaker_key)) {
    error.value = '该场比赛没有可用的同平台报价，请重新查看赛程。'
    return
  }
  oddsSelection.value = selected
  choices.value = []
  input.value = ''
  error.value = ''
  notice.value = '已选场，请确认后再提问。'
  composer.value?.focus()
}

const historyOpen = ref(false)
const historyItems = ref<TraceSummary[]>([])
const historyError = ref('')
const reading = ref(false)
const trace = ref<string | null>(saved?.trace ?? null)
const storageFailed = ref(false)
const notice = ref(saved?.interrupted ? '上次生成中断，问题已保留，未自动重发。' :
  saved?.turns.length ? '已恢复本页对话。原快照可能已失效，请核对选场和报价时间。' : '')
let controller: AbortController | undefined

function persist() {
  storageFailed.value = !saveChat({
    turns: sample.value ? [] : turns.value, session: sessionId.value,
    draft: pending.value?.content.split(SELECTION_MARK)[0] ?? input.value,
    interrupted: !!pending.value || !!trace.value, trace: trace.value,
  })
}
watch([turns, input, pending, sessionId, trace, sample], persist, { deep: true })

async function showHistory() {
  historyOpen.value = true
  historyError.value = ''
  historyItems.value = []
  reading.value = true
  try {
    historyItems.value = (await listTraces({ days: 14, kind: 'chat', problemsOnly: false, q: 'POST /api/v1/chat' })).items
      .filter(item => item.http_status === 200 && item.status !== 'error')
  } catch {
    historyError.value = '暂时读不到本机聊天归档。'
  } finally { reading.value = false }
}

async function restore(id: string, interrupted = false) {
  if (reading.value || loading.value) return
  reading.value = true
  historyError.value = ''
  try {
    const result = await archivedChat(id)
    if (interrupted && (!sessionId.value || result.session !== sessionId.value)) throw new Error('会话已变化，请从历史记录核对。')
    if (interrupted) {
      turns.value.push(...result.turns.slice(-2))
      if (input.value.trim() === result.turns.at(-2)?.content.split(SELECTION_MARK)[0]) input.value = ''
    } else {
      if (!historyOpen.value) return
      choices.value = []
      turns.value = result.turns
      oddsSelection.value = result.selection
      sessionId.value = null
      input.value = ''
    }
    sample.value = false
    error.value = ''
    trace.value = null
    historyOpen.value = false
    notice.value = '已恢复完整回答。'
    void scrollToEnd()
  } catch (cause) {
    const message = cause instanceof Error ? cause.message : '归档暂不可用。'
    if (interrupted) error.value = message
    else historyError.value = message
  } finally { reading.value = false }
}

function newSessionId(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(16).slice(2)}`
}

// 从示例转到真实选场时恢复提问，虚构问答不能进入真实请求的历史。
// 取消选场也要换会话：那一轮的快照按球队裁剪过，不能接着钉住，服务端也会作废旧会话。
watch(oddsSelection, (selection) => {
  if (!selection) {
    sessionId.value = null
    return
  }
  if (!sample.value) return
  turns.value = []
  sample.value = false
  sessionId.value = null
  error.value = ''
})

const ready = computed(() => !!model.status?.configured && !sample.value)
const blockedReason = computed(() => {
  if (sample.value) return '这是示例对话，不能接着提问；点“新对话”后再开始。'
  if (model.checking) return '正在读取模型配置…'
  if (health.status === 'offline') return '后端未连接，暂时不能提问。'
  return '模型尚未配置。请在设置页添加并启用模型，或配置后台默认模型，再点“检查配置”。'
})
const modelTag = computed(() => {
  if (model.checking) return { tone: '', text: '读取模型配置…' }
  if (model.status?.configured) return { tone: 'tag--ok', text: `已配置 · ${model.status.model}` }
  return { tone: 'tag--warn', text: '模型尚未配置' }
})
const alert = computed(() => error.value || model.error)
/** 两段式分析最多含一次后台推演和一次最终回答，等待上限按单次上限的两倍计算。 */
const waitSeconds = computed(() => !model.status ? 0 : model.status.timeout_seconds * (model.status.analyst_pass ? 2 : 1))

async function scrollToEnd(): Promise<void> {
  await nextTick()
  scroller.value?.scrollTo({ top: scroller.value.scrollHeight, behavior: 'smooth' })
}

/** 逐段显示时，只有用户本来就停在底部附近才跟着滚动，避免打断往上翻看。 */
async function followEnd(): Promise<void> {
  const box = scroller.value
  if (!box || box.scrollHeight - box.scrollTop - box.clientHeight > 160) return
  await nextTick()
  box.scrollTop = box.scrollHeight
}

/** 工具事件合并进列表：同一个工具可能被调用多次，按到达顺序追加，结束时回填那一条。 */
function mergeTool(list: ToolRun[], run: ToolRun): ToolRun[] {
  const rest = list.slice()
  const paired = (item: ToolRun) => item.name === run.name &&
    (run.index === null || run.index === undefined ? item.index === null || item.index === undefined : item.index === run.index)
  const running = rest.findIndex((item) => paired(item) && item.ok === undefined)
  if (run.ok === undefined) rest.push({ name: run.name, index: run.index ?? null, ok: undefined, ms: null })
  else if (running >= 0) rest[running] = { ...rest[running], ok: run.ok, ms: run.ms ?? null, error: run.error ?? null }
  else rest.push({ name: run.name, index: run.index ?? null, ok: run.ok, ms: run.ms ?? null, error: run.error ?? null })
  return rest
}

async function send(): Promise<void> {
  const question = input.value.trim()
  if (!question || loading.value || reading.value || !ready.value || !model.status) return
  const listing = listQuestion.exec(question)
  if (listing) {
    reading.value = true
    error.value = ''
    try {
      choices.value = await fixtures(listing[1])
      notice.value = choices.value.length ? '' : '本机暂无符合条件的未开赛比赛。'
      input.value = ''
      void scrollToEnd()
    } finally { reading.value = false }
    return
  }
  const rank = ordinal(question)
  if (rank !== undefined) {
    const row = choices.value[rank - 1]
    if (row) selectFixture(row)
    else error.value = '没有对应的序号，请先输入“赛程”查看可选场次。'
    return
  }
  if (choices.value.length) {
    error.value = '请点选比赛、输入“第 2 场”或关闭赛程后再提问。'
    return
  }
  const selection = oddsSelection.value
  const userTurn: Turn = { role: 'user', content: selection ? `${question}${SELECTION_MARK}${selection.label}` : question }
  if (userTurn.content.length > 12000) {
    error.value = '加上选场信息后超过长度限制，请缩短问题。'
    return
  }
  controller = new AbortController()
  trace.value = null
  const history = contextFor(turns.value, userTurn)
  notice.value = history.length < turns.value.length + 1 || history[0].content !== (turns.value[0]?.content ?? userTurn.content)
    ? '本次只发送早期要求摘录与近期问答。完整记录仍在本页。' : ''
  // 发出去就清空输入框；请求失败时再把问题放回来。
  input.value = ''
  loading.value = true
  error.value = ''
  pending.value = userTurn
  startedAt.value = Date.now()
  resetText()
  liveCards.value = []
  liveTools.value = []
  await scrollToEnd()
  try {
    sessionId.value ??= newSessionId()
    const result = await streamChat(history, waitSeconds.value, selection ? { event_id: selection.event_id, bookmaker_key: selection.bookmaker_key } : null, {
      onText: (text) => { pushText(text) },
      onAnalysis: (cards) => {
        liveCards.value = cards
        void followEnd()
      },
      onTool: (run) => {
        liveTools.value = mergeTool(liveTools.value, run)
        void followEnd()
      },
    }, sessionId.value, controller.signal, id => { trace.value = id })
    trace.value = null
    // 回答已经完整到达：剩下的逐字动画一次补齐，再用最终记录替换，界面上的字不会跳。
    flushText()
    turns.value.push(userTurn, {
      role: 'assistant',
      content: result.reply,
      outlook: chatOutlook(result.outlook),
      analysis: liveCards.value.length ? liveCards.value : undefined,
      meta: {
        requestId: result.requestId,
        model: result.model,
        seconds: (Date.now() - startedAt.value) / 1000,
        usage: result.usage ?? null,
        tools: liveTools.value,
        rounds: result.rounds ?? null,
        firstTokenMs: result.first_token_ms ?? null,
        elapsedMs: result.elapsed_ms ?? null,
      },
    })
  } catch (cause) {
    // 失败时把问题放回输入框，由用户决定是否重发；不自动重试。
    if (!input.value) input.value = question
    error.value = cause instanceof Error ? cause.message : '发送失败，请手动重试。'
    errorTrace.value = traceOf(cause)
  } finally {
    controller = undefined
    loading.value = false
    pending.value = null
    resetText()
    liveCards.value = []
    liveTools.value = []
    await scrollToEnd()
  }
}

function newChat(): void {
  if (loading.value || reading.value) return
  choices.value = []
  trace.value = null
  notice.value = ''
  turns.value = []
  sample.value = false
  oddsSelection.value = null
  sessionId.value = null
  input.value = ''
  error.value = ''
}

function usePrompt(text: string): void {
  input.value = text
  composer.value?.focus()
}

/** 载入示例对话；已经有真实对话时不覆盖。 */
function loadSample(): void {
  if (loading.value || (turns.value.length && !sample.value)) return
  turns.value = demoTranscript()
  sample.value = true
  oddsSelection.value = null
  error.value = ''
}

/** 从演示盘口点“交给 AI 分析”过来时，展示示例对话。 */
function consumeSampleRequest(): void {
  if (!sampleChatRequested.value) return
  sampleChatRequested.value = false
  loadSample()
}

onMounted(() => {
  consumeSampleRequest()
  if (turns.value.length) void scrollToEnd()
})
onActivated(consumeSampleRequest)
</script>

<template>
  <section class="chat" aria-label="NBA 助手">
    <div class="chat-main">
      <header class="chat-head">
        <div class="chat-id">
          <h1 class="chat-title">NBA 助手</h1>
          <span class="tag" :class="modelTag.tone">{{ modelTag.text }}</span>
        </div>
        <div class="chat-actions">
          <button v-if="loading" type="button" class="btn btn--sm" @click="controller?.abort()">停止生成</button>
          <button v-else type="button" class="btn btn--sm" :disabled="reading" @click="showHistory">历史对话</button>
          <button type="button" class="btn btn--sm btn--quiet check-model" :disabled="model.checking || loading" @click="checkModel">检查配置</button>
          <button type="button" class="btn btn--sm" :disabled="loading || reading || (!turns.length && !input && !oddsSelection && !trace && !choices.length)" @click="newChat">新对话</button>
          <button type="button" class="btn btn--sm context-toggle" @click="contextOpen = true">本次资料</button>
        </div>
      </header>

      <div ref="scroller" class="chat-scroll">
        <ChatWelcome v-if="!turns.length && !loading && !choices.length" @prompt="usePrompt" @picked="composer?.focus()" @sample="loadSample" />
        <div v-else class="transcript" aria-live="polite" aria-label="聊天记录" :aria-busy="loading">
          <p v-if="sample" class="sample-note"><span>示例对话</span>没有调用模型；球队、盘口和结论都是虚构的，只用来预览排版。</p>
          <ChatTurn v-for="(turn, index) in turns" :key="index" :turn="turn" />
          <section v-if="choices.length" aria-label="本机赛程">
            <p>本机未开赛场次 · 北京时间 · 仅含已保存的赛程和盘口</p>
            <p class="history-note">点选或输入“第 2 场”。选场不会调用模型。</p>
            <button v-for="(row,i) in choices" :key="i" class="history-item" :disabled="!row.selection" @click="selectFixture(row)">
              第 {{ i+1 }} 场 · {{ row.label }}<small>{{ row.quote }}</small>
            </button>
            <button class="btn btn--sm" @click="choices = []; error = ''">关闭赛程</button>
          </section>
          <template v-if="loading && pending">
            <ChatTurn :turn="pending" />
            <ChatTurn v-if="partial || liveCards.length || liveTools.length" :turn="{ role: 'assistant', content: partial, analysis: liveCards }" :tools="liveTools" streaming />
            <ChatWaiting v-if="!partial && !liveTools.length" :elapsed-ms="Math.max(0, now - startedAt)" :timeout-seconds="waitSeconds" :analyst-pass="!!model.status?.analyst_pass" />
          </template>
        </div>
      </div>

      <div class="chat-dock">
        <p v-if="storageFailed" role="alert">浏览器存储不可用，刷新后可能丢失对话。</p>
        <p v-if="notice && !loading" class="history-note" role="status">{{ notice }}</p>
        <button v-if="trace && !loading" class="btn btn--sm" :disabled="reading" @click="restore(trace, true)">查询上次回答</button>
        <p v-if="alert" class="alert alert--bad" role="alert"><span>{{ alert }}<TraceLink v-if="error && errorTrace" :id="errorTrace" /></span></p>
        <ChatComposer ref="composer" v-model="input" :loading="loading" :ready="ready && !reading" :blocked-reason="blockedReason" :selection-label="oddsSelection?.label ?? ''" @send="send" @clear="oddsSelection = null" />
      </div>
    </div>

    <aside class="chat-aside" aria-label="本次资料">
      <ChatContext :turns="turns" :loading="loading" :sample="sample" />
    </aside>
    <SideDrawer v-model:open="historyOpen" label="历史对话">
      <template #title>历史对话</template>
      <p class="history-note">本机近 14 天，最多 50 次。选择完整回答将替换当前对话与草稿，追问时重新读取资料。</p>
      <p v-if="reading" role="status">读取中…</p>
      <p v-else-if="historyError" role="alert">{{ historyError }}</p>
      <p v-else-if="!historyItems.length">暂无聊天归档。</p>
      <button v-for="item in historyItems" :key="item.trace_id" class="history-item" :disabled="reading" @click="restore(item.trace_id)">
        <small>{{ new Date(item.started_at).toLocaleString() }} · {{ item.trace_id }}</small>{{ item.status === 'warning' ? '聊天回答 · 有提示' : '聊天回答' }}
      </button>
    </SideDrawer>
    <SideDrawer v-model:open="contextOpen" label="本次资料">
      <template #title><p class="overline">本次资料</p></template>
      <ChatContext class="drawer-context" :turns="turns" :loading="loading" :sample="sample" />
    </SideDrawer>
  </section>
</template>

<style scoped>
/* 聊天页占满状态条以下的整个高度：记录在中间滚动，输入区固定在底部。 */
.chat { display: grid; grid-template-columns: minmax(0, 1fr) 332px; height: calc(100dvh - var(--strip-height)); }
.chat-main { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
.chat-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 40px; border-bottom: 1px solid var(--line); }
.chat-id { display: flex; align-items: center; gap: 14px; min-width: 0; }
.chat-title { margin: 0; font-size: 16px; font-weight: 600; letter-spacing: .06em; line-height: 1.3; white-space: nowrap; }
.chat-actions { display: flex; align-items: center; gap: 8px; }
.context-toggle { display: none; }
.history-note { font-size: 12px; color: var(--text-2); line-height: 1.5; margin: 0 0 8px; }
.history-item { display: grid; width: 100%; gap: 5px; text-align: left; padding: 12px 4px; color: var(--text); border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
.history-item small { color: var(--text-3); }
.history-item:hover { color: var(--amber); }

.chat-scroll { display: flex; flex: 1; flex-direction: column; min-height: 0; padding: 0 40px; overflow-y: auto; }
.transcript { width: 100%; max-width: 860px; margin: 0 auto; padding: 28px 0 8px; }
.sample-note { display: flex; align-items: center; gap: 12px; margin: 0 0 22px; padding: 8px 12px; border: 1px solid rgba(211, 171, 111, .26); border-radius: var(--radius); background: var(--amber-soft); font-size: 13px; color: #dcc9a6; }
.sample-note span { flex: 0 0 auto; font-size: 12px; font-weight: 600; letter-spacing: .12em; color: var(--amber); }

.chat-dock { padding: 10px 40px 22px; }
.chat-dock > * { max-width: 860px; margin-left: auto; margin-right: auto; }
.chat-dock .alert { margin-bottom: 10px; }

.chat-aside { border-left: 1px solid var(--line); background: rgba(5, 8, 11, .55); overflow-y: auto; }
.drawer-context { margin: -22px -26px; }

@media (max-width: 1180px) {
  .chat { grid-template-columns: minmax(0, 1fr); }
  .chat-aside { display: none; }
  .context-toggle { display: inline-flex; }
}
@media (max-width: 1000px) {
  .chat-head { padding: 12px 24px; }
  .chat-scroll { padding: 0 24px; }
  .chat-dock { padding: 10px 24px 18px; }
}
@media (max-width: 700px) {
  /* 再减去底部标签栏的高度。 */
  .chat { height: calc(100dvh - var(--strip-height) - 62px - env(safe-area-inset-bottom, 0px)); }
  .chat-head { padding: 10px 12px; flex-wrap: wrap; gap: 6px; }
  .chat-actions { gap: 4px; flex-wrap: wrap; }
  .check-model { display: none; }
  .chat-id .tag { display: none; }
  .chat-scroll { padding: 0 16px; }
  .chat-dock { padding: 8px 12px 12px; }
  .drawer-context { margin: -18px; }
}
</style>
