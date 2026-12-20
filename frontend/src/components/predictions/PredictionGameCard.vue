<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { analyzePregame, type PredictionGame, type PregamePreview } from '@/api/predictions'
import { dateTime, team } from '@/components/odds/format'
import { oddsSelection } from '@/stores/oddsSelection'
import GameReview from './GameReview.vue'
import MarketDecision from './MarketDecision.vue'
import PregameComparison from './PregameComparison.vue'

const props = defineProps<{ game: PredictionGame; activeDay?: string | null; now?: string }>()
const emit = defineEmits<{ previewed: [preview: PregamePreview] }>()
const error = ref('')
const busy = ref(false)
let request: AbortController | null = null

const canAnalyze = computed(() => props.activeDay && typeof props.game.source_id === 'number'
  && props.game.commence_time && Date.parse(props.game.commence_time) > Date.parse(props.now ?? ''))
const preview = computed(() => props.game.preview)
const details = computed(() => [...new Set([
  ...(preview.value?.evidence ?? []), ...(preview.value?.disclosures ?? []), ...(preview.value?.missing ?? []),
])])

async function analyze(): Promise<void> {
  const { source_id: id } = props.game
  if (busy.value || !props.activeDay || !canAnalyze.value || typeof id !== 'number') return
  const controller = new AbortController()
  request = controller
  busy.value = true
  error.value = ''
  try {
    const result = await analyzePregame(id, props.activeDay, controller.signal)
    if (!controller.signal.aborted) emit('previewed', result)
  } catch (cause) {
    if (!controller.signal.aborted) error.value = cause instanceof Error ? cause.message : '赛前分析暂时不可用。'
  } finally {
    request = null
    busy.value = false
  }
}

function selectForChat(): void {
  if (!preview.value?.selection) return
  oddsSelection.value = { ...preview.value.selection, label: `${away.value[0]} vs ${home.value[0]} · ${kickoffLabel()}` }
}

onBeforeUnmount(() => request?.abort())

const home = computed(() => team(props.game.home))
const away = computed(() => team(props.game.away))

const statusTone = computed(() => {
  switch (props.game.status) {
    case 'completed': return 'tag--ok'
    case 'failed': return 'tag--bad'
    case 'analyzing': return 'tag--info'
    case 'waiting': return 'tag--info'
    default: return ''
  }
})

const aiTone = computed(() => {
  switch (props.game.ai.state) {
    case 'done': return 'ai-panel--done'
    case 'pending': return 'ai-panel--pending'
    case 'failed':
    case 'timeout': return 'ai-panel--bad'
    default: return ''
  }
})

const notice = computed(() => props.game.message || props.game.rules.message || '')
const hasMarkets = computed(() => !!props.game.rules.markets.spread || !!props.game.rules.markets.total)
const hasAiAnswer = computed(() => typeof props.game.ai.answer === 'string' && props.game.ai.answer.trim().length > 0)
const aiIsLate = computed(() => props.game.ai.state === 'late')
const hasAiMarkets = computed(() => !!props.game.ai.markets.spread || !!props.game.ai.markets.total)
const aiModel = computed(() => props.game.ai.model || '')
const aiMessages = computed(() => [...new Set(
  [props.game.ai.message, props.game.ai.blocked_message].filter((item): item is string => Boolean(item)),
)])

function kickoffLabel(): string {
  const value = props.game.commence_time
  return value && Number.isFinite(Date.parse(value)) ? dateTime(value) : '开赛时间待定'
}
</script>

<template>
  <article class="game-card panel">
    <header class="game-head">
      <div class="matchup" :aria-label="`${home[0]} 对阵 ${away[0]}`">
        <div class="team team--home">
          <span class="team-code" :style="{ '--team': home[2] }">{{ game.home_code || home[1] }}</span>
          <span class="team-name">{{ game.home }}</span>
          <span class="team-side">主队</span>
        </div>
        <span class="matchup-vs" aria-hidden="true">VS</span>
        <div class="team team--away">
          <span class="team-code" :style="{ '--team': away[2] }">{{ game.away_code || away[1] }}</span>
          <span class="team-name">{{ game.away }}</span>
          <span class="team-side">客队</span>
        </div>
      </div>
      <div class="game-tags">
        <span class="tag" :class="statusTone">{{ game.status_label }}</span>
        <span v-if="game.has_eligible" class="tag tag--info">已入统计</span>
      </div>
    </header>

    <dl class="game-meta">
      <div>
        <dt>北京时间</dt>
        <dd>
          <time v-if="game.commence_time" :datetime="game.commence_time">{{ kickoffLabel() }}</time>
          <span v-else>{{ kickoffLabel() }}</span>
        </dd>
      </div>
      <div>
        <dt>规则生成</dt>
        <dd>{{ game.rules.generated_at ? dateTime(game.rules.generated_at) : '尚未生成' }}</dd>
      </div>
      <div>
        <dt>AI 复核</dt>
        <dd>{{ game.ai.generated_at ? dateTime(game.ai.generated_at) : '尚未生成' }}</dd>
      </div>
    </dl>

    <section v-if="canAnalyze || preview || busy || error" class="pregame-panel" aria-label="前期分析">
      <div class="block-head">
        <h2 class="block-title">前期分析</h2>
        <div class="pregame-actions">
          <RouterLink v-if="canAnalyze && preview?.selection" to="/" class="btn" @click="selectForChat">去聊天继续分析</RouterLink>
          <button v-if="canAnalyze || busy" type="button" class="btn btn--primary" :disabled="busy" @click="analyze">
            {{ busy ? '分析中…' : preview ? '重新分析' : '现在分析' }}
          </button>
        </div>
      </div>
      <p v-if="error" class="game-notice game-notice--bad" role="alert">{{ error }}</p>
      <template v-if="preview">
        <p class="block-empty">
          分析于 {{ dateTime(preview.at) }}<template v-if="preview.odds_at"> · 盘口快照 {{ dateTime(preview.odds_at) }}</template>
        </p>
        <PregameComparison :judgment="preview" />
        <details v-if="details.length" class="ai-details">
          <summary>查看依据与待确认资料</summary>
          <ul class="pregame-evidence"><li v-for="item in details" :key="item">{{ item }}</li></ul>
        </details>
      </template>
      <p v-else class="block-empty">用当前已保存的资料先做一轮分析。前期判断会保留给赛前自动复核参考。</p>
    </section>

    <p v-if="notice" class="game-notice" :class="{ 'game-notice--bad': game.status === 'failed' }">{{ notice }}</p>

    <section class="rules-block" aria-label="规则引擎结论">
      <div class="block-head">
        <h2 class="block-title">赛前自动分析</h2>
        <span class="block-note">{{ game.analyze_at ? `开赛前约 1 小时 · ${dateTime(game.analyze_at)} 截止` : '等待开赛时间' }}</span>
      </div>
      <div v-if="hasMarkets" class="market-grid">
        <MarketDecision title="让球" :market="game.rules.markets.spread" />
        <MarketDecision title="大小分" :market="game.rules.markets.total" />
      </div>
      <p v-else class="block-empty">规则引擎尚未给出让球和大小分结论。</p>
      <PregameComparison v-if="game.comparison" :judgment="game.comparison.current" :comparison="game.comparison" />
    </section>

    <section class="ai-panel" :class="aiTone" aria-label="AI 复核分析">
      <div class="block-head">
        <h2 class="block-title"><span class="ai-mark">AI</span> 复核分析</h2>
        <div class="ai-status">
          <span v-if="aiModel" class="ai-model">{{ aiModel }}</span>
          <span class="tag" :class="{ 'tag--violet': game.ai.state === 'done', 'tag--bad': game.ai.state === 'failed' || game.ai.state === 'timeout' }">
            {{ game.ai.state_label }}
          </span>
        </div>
      </div>
      <p v-for="message in aiMessages" :key="message" class="ai-message">{{ message }}</p>

      <details v-if="hasAiAnswer" class="ai-details">
        <summary>
          <span>查看 AI 分析正文</span>
          <span v-if="game.ai.generated_at" class="ai-summary-time">{{ dateTime(game.ai.generated_at) }}</span>
        </summary>
        <p v-if="aiIsLate" class="ai-warning">
          该分析晚于截止时间，未计入有效预测；请以规则结论和统计口径为准。
        </p>
        <div class="ai-answer">{{ game.ai.answer }}</div>
        <div v-if="hasAiMarkets" class="ai-markets">
          <div class="block-head">
            <h3 class="block-title">AI 提取结果</h3>
            <span class="block-note">仅供复核，不替代规则结论</span>
          </div>
          <div class="market-grid">
            <MarketDecision title="让球" :market="game.ai.markets.spread" />
            <MarketDecision title="大小分" :market="game.ai.markets.total" />
          </div>
        </div>
      </details>
      <p v-else-if="game.ai.state === 'done'" class="ai-message">AI 已完成分析，但未返回可展示的正文。</p>
    </section>
    <GameReview v-if="game.review" :review="game.review" />
  </article>
</template>

<style scoped>
.game-card {
  display: grid;
  gap: 15px;
  padding: 18px 20px 20px;
  min-width: 0;
}
.pregame-panel {
  display: grid;
  gap: 9px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
}
.pregame-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.pregame-evidence {
  margin: 0;
  padding: 8px 8px 8px 26px;
  color: var(--text-2);
}
.game-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 14px;
}
.matchup {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  min-width: 0;
}
.team {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.team-code {
  display: inline-grid;
  place-items: center;
  flex: 0 0 auto;
  min-width: 34px;
  height: 25px;
  padding: 0 6px;
  border: 1px solid var(--team, var(--line-2));
  border-radius: var(--radius);
  background: color-mix(in srgb, var(--team, var(--line-2)) 14%, transparent);
  color: var(--team, var(--text-2));
  font-family: var(--font-num);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
}
.team-name {
  color: var(--text);
  font-size: 15px;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.team-side {
  color: var(--text-3);
  font-size: 11px;
}
.matchup-vs {
  color: var(--text-3);
  font-family: var(--font-num);
  font-size: 11px;
  letter-spacing: 0.08em;
}
.game-tags,
.ai-status {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.game-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 24px;
  margin: 0;
  padding-top: 12px;
  border-top: 1px solid var(--line);
  color: var(--text-3);
  font-size: 12px;
}
.game-meta > div {
  display: flex;
  gap: 7px;
  min-width: 0;
}
.game-meta dt {
  color: var(--text-3);
}
.game-meta dd {
  margin: 0;
  color: var(--text-2);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.game-notice {
  margin: 0;
  padding: 8px 11px;
  border-left: 2px solid var(--amber);
  background: var(--amber-soft);
  color: var(--text-2);
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}
.game-notice--bad {
  border-left-color: var(--red);
  background: var(--red-soft);
}
.rules-block,
.ai-panel {
  display: grid;
  gap: 10px;
  min-width: 0;
}
.block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 5px 10px;
}
.block-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  margin: 0;
  color: var(--text-2);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.06em;
}
.block-note {
  color: var(--text-3);
  font-size: 11px;
}
.market-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.block-empty {
  margin: 0;
  color: var(--text-3);
  font-size: 13px;
  line-height: 1.65;
}
.ai-panel {
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-left: 2px solid var(--line-3);
  border-radius: var(--radius);
  background: color-mix(in srgb, var(--violet) 4%, var(--well));
}
.ai-panel--done {
  border-left-color: var(--violet);
}
.ai-panel--pending {
  border-left-color: var(--cyan);
}
.ai-panel--bad {
  border-left-color: var(--amber);
}
.ai-mark {
  display: inline-grid;
  place-items: center;
  height: 18px;
  padding: 0 5px;
  border: 1px solid var(--violet-line, var(--line-2));
  border-radius: var(--radius);
  color: var(--violet);
  font-family: var(--font-num);
  font-size: 10px;
  letter-spacing: 0.04em;
}
.ai-model {
  max-width: 220px;
  color: var(--text-3);
  font-family: var(--font-num);
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ai-message {
  margin: 0;
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}
.ai-details {
  border-top: 1px solid var(--line);
  padding-top: 9px;
}
.ai-details summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  color: var(--cyan);
  font-size: 12px;
  cursor: pointer;
  list-style-position: inside;
}
.ai-details summary:hover {
  color: var(--text);
}
.ai-summary-time {
  color: var(--text-3);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.ai-warning {
  margin: 9px 0 0;
  padding: 7px 9px;
  border-left: 2px solid var(--amber);
  background: var(--amber-soft);
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.6;
}
.ai-answer {
  margin-top: 10px;
  color: var(--text);
  font-size: 13px;
  line-height: 1.8;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.ai-markets {
  display: grid;
  gap: 9px;
  margin-top: 12px;
}
@media (max-width: 560px) {
  .game-card {
    padding: 15px 14px 16px;
  }
  .matchup {
    gap: 6px 9px;
  }
  .team-name {
    font-size: 14px;
  }
  .market-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .game-meta {
    display: grid;
    gap: 5px;
  }
}
</style>
