<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { engines } from '@/api/evaluation'
import { reviewCategories, reviewStatuses } from '@/api/review'
import { gameLimit, gameMarkets, gameResults, gameSources, getGames, getTimeline, TimelineError, type Game, type GameFilter, type GameList, type GameTarget, type Origin, type Timeline } from '@/api/timeline'
import { periods } from '@/types/statistics'
import { cashTime } from '@/components/records/wagerDisplay'
import EmptyState from '@/components/common/EmptyState.vue'
import { scopeText } from '../personal'
import TimelineEvents from './TimelineEvents.vue'
import ReviewNotes from '../review/ReviewNotes.vue'

const route = useRoute()
const router = useRouter()
const results = { ...gameResults, final: '已终场' }
const value = (key: string) => typeof route.query[key] === 'string' ? route.query[key] : ''
function option<T extends object>(key: string, choices: T): (keyof T & string) | '' {
  const item = value(key)
  return Object.hasOwn(choices, item) ? item as keyof T & string : ''
}
const statuses = { none: '无复盘', ...reviewStatuses }
function fields() {
  const review_status = option('review_status', statuses)
  return {
    review_status, review_category: review_status === 'none' ? '' as const : option('review_category', reviewCategories),
    preset: value('from') || value('to') ? 'custom' as const : option('preset', periods) || 'all' as const,
    from: value('from'), to: value('to'), team: value('team').toUpperCase(), source: option('source', gameSources),
    engine: option('engine', engines), market: option('market', gameMarkets), result: option('result', results),
  }
}
function filters({ preset, from, to, team, source, engine, market, result, review_status, review_category }: ReturnType<typeof fields>): GameFilter {
  const query: GameFilter = preset === 'custom' ? { from, to } : { preset }
  if (review_status) query.review_status = review_status
  if (review_category && review_status !== 'none') query.review_category = review_category
  if (source) query.source = source
  if (engine && source !== 'wager') query.engine = engine
  if (market) query.market = market
  if (team.trim()) query.team = team.trim().toUpperCase()
  if (result) query.result = result
  return query
}
const draft = ref(fields())
const filter = computed(() => filters(fields()))
const filtered = computed(() => !('preset' in filter.value && filter.value.preset === 'all' && Object.keys(filter.value).length === 1))
const offset = computed(() => {
  const n = Number(value('offset'))
  return Number.isSafeInteger(n) && n > 0 && n % gameLimit === 0 ? n : 0
})
const list = shallowRef<GameList>()
const report = shallowRef<Timeline>()
const title = ref<HTMLElement>()
const error = shallowRef<TimelineError>()
const loading = ref(false)
const match = (g: Game) => `${g.away_team} vs ${g.home_team}`
const gameKey = (g: Game) => `game-${g.game_id}-${g.game_revision}`
const score = (g: Game) => g.result === 'pending' ? gameResults.pending : `${g.away_score ?? '—'} : ${g.home_score ?? '—'} · ${gameResults[g.result]}`
const detail = computed(() => ['game_id', 'game_revision', 'prediction_id'].some(k => k in route.query))
const previous = computed(() => {
  const back = detail.value && window.history.state?.back
  if (typeof back !== 'string' || !/^\/statistics(?:\?|$)/.test(back)) return
  const { query } = router.resolve(back)
  if ('demo' in query || 'game_id' in query) return
  if (query.tab === 'comparison') return { name: '人机对比', origin: 'comparison' as Origin }
  if (query.tab === 'ai') return { name: 'AI 战绩', origin: 'evaluation' as Origin }
  if (query.tab === 'review') return { name: '比赛列表', origin: 'games' as Origin }
  if (!query.tab || query.tab === 'overview') return { name: '综合概览', origin: 'evaluation' as Origin }
})
function gameTarget(): GameTarget {
  const version = value('game_revision')
  return {
    game_id: value('game_id').toLowerCase(), game_revision: /^\d+$/.test(version) ? Number(version) : 0,
    prediction_id: 'prediction_id' in route.query ? value('prediction_id').toLowerCase() : null,
    origin: previous.value?.origin ?? 'games',
  }
}
function change(params: GameFilter, start = 0) {
  const query = { tab: 'review', ...params, offset: start || undefined }
  if (router.resolve({ query }).fullPath === route.fullPath) {
    draft.value = fields()
    void load(true)
  } else void router.replace({ query })
}
function back() {
  if (previous.value) router.back()
  else change(filter.value, offset.value)
}
let bookmark: { path: string; top: number; id: string } | undefined
function remember(game: Game, event: MouseEvent) {
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  bookmark = { path: route.fullPath, top: window.scrollY, id: gameKey(game) }
}
let controller: AbortController | undefined
onBeforeUnmount(() => controller?.abort())
async function load(focus: boolean) {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  list.value = undefined
  report.value = undefined
  error.value = undefined
  loading.value = true
  try {
    if (detail.value) {
      const data = await getTimeline(gameTarget(), signal)
      if (!signal.aborted) report.value = data
    } else {
      const data = await getGames(filter.value, offset.value, signal)
      if (!signal.aborted) list.value = data
    }
  } catch (e) {
    if (!signal.aborted) error.value = e instanceof TimelineError ? e : new TimelineError('读取失败。')
  } finally {
    if (!signal.aborted) loading.value = false
  }
  await nextTick()
  if (signal.aborted) return
  requestAnimationFrame(() => {
    if (signal.aborted) return
    // 渲染后用户可能已经打开某条判断，不能再把焦点拉回整行。
    if (report.value && document.activeElement?.closest('.timeline')) return
    if (list.value && bookmark?.path === route.fullPath) {
      const link = document.getElementById(bookmark.id)
      window.scrollTo(0, bookmark.top)
      bookmark = undefined
      if (link) {
        link.focus({ preventScroll: true })
        link.scrollIntoView({ block: 'nearest' })
        return
      }
    }
    const target = report.value?.prediction_id && document.getElementById(`judgment-${report.value.prediction_id}`)
    if (target) {
      target.focus({ preventScroll: true })
      target.scrollIntoView({ block: 'center' })
    } else if (focus || detail.value) title.value?.focus()
  })
}
watch(() => route.fullPath, (_, old) => {
  if (route.query.tab !== 'review') return
  draft.value = fields()
  void load(!!old)
}, { immediate: true })
</script>

<template>
  <section class="review" aria-label="比赛复盘" :aria-busy="loading">
    <header>
      <h2 ref="title" class="section-title" tabindex="-1">{{ report ? match(report.game) : detail ? '单场复盘' : '比赛列表' }}</h2>
      <button v-if="detail" type="button" class="btn" @click="back">返回{{ previous?.name ?? '比赛列表' }}</button>
    </header>
    <form v-if="!detail" action="/statistics" aria-label="筛选比赛" @submit.prevent="change(filters(draft))">
      <label>比赛日（美东）<select v-model="draft.preset" class="select" name="preset">
        <option v-for="(label, key) in periods" :key="key" :value="key">{{ label }}</option><option value="custom">自定义</option>
      </select></label>
      <template v-if="draft.preset === 'custom'">
        <label>开始日期<input v-model="draft.from" class="input" name="from" type="date" max="9999-12-31" required /></label>
        <label>结束日期<input v-model="draft.to" class="input" name="to" type="date" :min="draft.from" max="9999-12-31" required /></label>
      </template>
      <label>球队缩写<input v-model="draft.team" name="team" class="input team" maxlength="3" pattern="[a-zA-Z]{2,3}" placeholder="如 BOS" /></label>
      <label>赛果<select v-model="draft.result" name="result" class="select"><option value="">全部赛果</option><option v-for="(label, key) in results" :key="key" :value="key">{{ label }}</option></select></label>
      <label>来源<select v-model="draft.source" name="source" class="select" @change="draft.source === 'wager' && (draft.engine = '')"><option value="">全部来源</option><option v-for="(label, key) in gameSources" :key="key" :value="key">{{ label }}</option></select></label>
      <label>引擎<select v-model="draft.engine" name="engine" class="select" :disabled="draft.source === 'wager'"><option value="">{{ draft.source === 'wager' ? '不适用' : '全部引擎' }}</option><option v-for="(label, key) in engines" :key="key" :value="key">{{ label }}</option></select></label>
      <label>玩法<select v-model="draft.market" name="market" class="select"><option value="">全部玩法</option><option v-for="(label, key) in gameMarkets" :key="key" :value="key">{{ label }}</option></select></label>
      <label>复盘状态<select v-model="draft.review_status" name="review_status" class="select" @change="draft.review_status === 'none' && (draft.review_category = '')">
        <option value="">全部状态</option>
        <option v-for="(label, key) in statuses" :key="key" :value="key">{{ label }}</option>
      </select></label>
      <label>问题分类<select v-model="draft.review_category" name="review_category" class="select" :disabled="draft.review_status === 'none'">
        <option value="">{{ draft.review_status === 'none' ? '不适用' : '全部分类' }}</option>
        <option v-for="(label, key) in reviewCategories" :key="key" :value="key">{{ label }}</option>
      </select></label>
      <button class="btn" type="submit">应用筛选</button>
      <button class="btn" type="button" @click="change({ preset: 'all' })">清除筛选</button>
    </form>
    <p v-if="loading" role="status">正在读取{{ detail ? '时间线' : '比赛列表' }}…</p>
    <div v-else-if="error" class="alert alert--bad" role="alert">
      {{ error.message }}
      <button type="button" class="btn" @click="load(true)">重试</button>
      <RouterLink v-if="error.status === 404 && route.query.prediction_id" replace class="btn" :to="{ query: { ...route.query, prediction_id: undefined } }">只看本场</RouterLink>
    </div>
    <template v-else-if="list">
      <p role="status">美东比赛日 {{ scopeText(list.scope) }} · 共 {{ list.total }} 条赛程版本 · 北京时间 {{ cashTime(list.as_of) }} 读取</p>
      <EmptyState v-if="!list.items.length" :title="offset ? '本页已无记录' : filtered ? '没有符合筛选条件的比赛' : '暂无比赛档案'">
        <template #actions><button v-if="offset" type="button" class="btn" @click="change(filter)">返回首页</button></template>
      </EmptyState>
      <ul v-else class="panel panel-pad" role="list">
        <li v-for="game in list.items" :key="gameKey(game)">
          <div><strong>{{ match(game) }}</strong><p>{{ game.game_date }}（美东） · 赛程第 {{ game.game_revision }} 版{{ game.current_revision !== game.game_revision ? '（历史）' : '' }}</p></div>
          <div>
            {{ game.sources.map(s => gameSources[s]).join('、') || '暂无分析或注单' }}
            <p>判断 {{ game.prediction_count }} 条 · 注单 {{ game.wager_count }} 笔</p>
            <p v-if="game.review_status && game.review_category">最新复盘 · {{ reviewStatuses[game.review_status] }} · {{ reviewCategories[game.review_category] }}</p>
            <p v-else-if="filter.review_status === 'none'">{{ filter.market ? gameMarkets[filter.market] : '两种玩法均' }}无复盘</p>
          </div>
          <strong class="num">{{ score(game) }}</strong>
          <RouterLink class="btn" :id="gameKey(game)" :aria-label="`查看时间线 ${match(game)} ${game.game_date} 第 ${game.game_revision} 版`"
            :to="{ query: { ...route.query, game_id: game.game_id, game_revision: game.game_revision } }" @click="remember(game, $event)">查看时间线</RouterLink>
        </li>
      </ul>
      <footer v-if="list.items.length && (offset || list.next_offset !== null)">
        <button type="button" class="btn" :disabled="!offset" @click="change(filter, offset - gameLimit)">上一页</button>
        第 {{ offset / gameLimit + 1 }} 页
        <button type="button" class="btn" :disabled="list.next_offset === null" @click="change(filter, list.next_offset ?? 0)">下一页</button>
      </footer>
    </template>
    <template v-else-if="report">
      <div role="status">
        <p>{{ report.game.game_date }}（美东） · 赛程第 {{ report.game.game_revision }} 版<span v-if="report.game.game_revision !== report.game.current_revision" class="old">（历史，当前第 {{ report.game.current_revision }} 版）</span> · 客主比分 {{ score(report.game) }}</p>
        <p>北京时间 · 开赛 {{ cashTime(report.game.commence_time) }} · 读取 {{ cashTime(report.as_of) }} · 显示本版全部 {{ report.events.length }} 条记录</p>
      </div>
      <TimelineEvents v-if="report.events.length" :report="report" />
      <EmptyState v-else title="此赛程版本暂无关联记录" />
      <ReviewNotes :report="report" />
      <button class="btn return" type="button" @click="back">返回{{ previous?.name ?? '比赛列表' }}</button>
    </template>
  </section>
</template>

<style scoped>
.review { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; font-size: 13px; color: var(--text-2); overflow-wrap: anywhere; }
header, footer, form, .alert { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
header { justify-content: space-between; }
form { align-items: end; }
label { display: grid; gap: 5px; min-width: 0; max-width: 100%; }
.select, .input { min-width: 0; max-width: 100%; color-scheme: dark; }
.team { width: 7rem; text-transform: uppercase; }
.old { color: var(--amber); }
p, ul { margin: 0; line-height: 1.8; }
ul { list-style: none; padding-block: 0; }
li { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) max-content max-content; align-items: center; gap: 16px; padding-block: 16px; }
li + li { border-top: 1px solid var(--line); }
strong { color: var(--text); font-size: 14px; }
.num { text-align: right; }
footer { justify-content: end; }
.return { justify-self: start; }
@media (max-width: 700px) {
  label { flex: 1 1 9rem; }
  .team { width: 100%; }
  .btn, .select, .input { min-height: 44px; }
  li { grid-template-columns: minmax(0, 1fr); gap: 6px; }
  .num { text-align: start; }
}
</style>
