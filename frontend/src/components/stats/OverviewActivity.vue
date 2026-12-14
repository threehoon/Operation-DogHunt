<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { getGames, type GameList } from '@/api/timeline'
import { getCandidates, type CandidateReport } from '@/api/candidates'
import type { StatFilter } from '@/types/statistics'

const props = defineProps<{ filter: StatFilter; refresh: number }>()
const games = shallowRef<GameList>()
const research = shallowRef<CandidateReport>()
const error = ref('')
const studyError = ref('')
const pending = computed(() => research.value?.groups.filter(g => g.status?.state === 'proposed' || g.status?.state === 'verified').length)
const scope = computed(() => {
  const { market, ...range } = props.filter
  return market === 'spread' || market === 'total' ? { ...range, market } : range
})
let reader: AbortController | undefined
function load() {
  reader?.abort()
  reader = new AbortController()
  const { signal } = reader
  games.value = research.value = undefined
  error.value = studyError.value = ''
  if (props.filter.market !== 'other') getGames(scope.value, 0, signal).then(v => {
    if (!signal.aborted) games.value = v
  }).catch(e => { if (!signal.aborted) error.value = e.message })
  getCandidates('', signal).then(v => {
    if (!signal.aborted) research.value = v
  }).catch(e => { if (!signal.aborted) studyError.value = e.message })
}
watch(() => [props.filter, props.refresh], load, { immediate: true })
onBeforeUnmount(() => reader?.abort())
</script>

<template>
  <div class="activity">
    <section class="panel panel-pad">
      <header><h3 class="section-title">最近比赛</h3><RouterLink :to="{ query: { ...scope, tab: 'review' } }">比赛复盘 ↗</RouterLink></header>
      <p v-if="error" role="alert">{{ error }} <button type="button" class="btn" @click="load">重试</button></p>
      <p v-else-if="filter.market === 'other'">最近比赛仅展示让分和大小分。</p>
      <p v-else-if="!games">正在读取比赛…</p>
      <template v-else-if="games.items.length">
        <RouterLink v-for="g in games.items.slice(0, 4)" :key="g.game_id + g.game_revision" class="fixture num" :to="{ query: { ...scope, tab: 'review', game_id: g.game_id, game_revision: g.game_revision } }">
          <span>{{ g.game_date.slice(5) }}</span><b>{{ g.away_team }} @ {{ g.home_team }}</b>
          <span>{{ g.result === 'pending' ? '待终场' : g.away_score + ' – ' + g.home_score }}</span><span>复盘 ↗</span>
        </RouterLink>
      </template>
      <p v-else>所选比赛日没有可复盘的记录。选好比赛完成分析后，可以在这里逐场查看判断和比分。</p>
    </section>
    <section class="panel panel-pad">
      <header><h3 class="section-title">研究与审核</h3><RouterLink to="/statistics?tab=evolution">系统进化 ↗</RouterLink></header>
      <p v-if="studyError" role="alert">{{ studyError }} <button type="button" class="btn" @click="load">重试</button></p>
      <template v-else-if="research">
        <div class="study"><span>当前策略 <b>V2</b></span><span>候选 <b>{{ research.groups.length }}</b></span><span>待审核 <b>{{ research.journal_available ? pending : '—' }}</b></span></div>
        <p>{{ research.journal_available ? '全期复盘候选需人工送审。实验室结果独立核验。' : '审核簿尚未启用，可先查看历史回放与研究进度。' }}</p>
      </template>
      <p v-else>正在读取研究记录…</p>
    </section>
  </div>
</template>

<style scoped>
.activity { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; font-size: 13px; }
header, .study { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }
header { margin-bottom: 16px; }
a { color: var(--cyan); }
a:hover { text-decoration: underline; }
p, .study, .fixture { color: var(--text-2); line-height: 1.7; margin: 0; }
.study { margin-bottom: 10px; }
.study b { color: var(--text); font-family: var(--font-num); font-size: 20px; margin-left: 4px; }
.fixture { display: grid; grid-template-columns: auto 1fr auto auto; gap: 12px; align-items: center; min-height: 44px; border-top: 1px solid var(--line); }
.fixture b { color: var(--text); }
.fixture span:last-child { color: var(--cyan); }
@media (max-width: 960px) { .activity { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 700px) { .panel-pad { padding: 16px 12px; } header a { padding-block: 12px; } }
</style>
