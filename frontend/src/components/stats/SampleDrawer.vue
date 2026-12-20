<script setup lang="ts">
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import SideDrawer from '@/components/common/SideDrawer.vue'
import { cashTime, statusLabel } from '@/components/records/wagerDisplay'
import { getSamples, StatisticsError } from '@/api/statistics'
import { dateSources, marketLabels, metrics, type Drill, type Inclusion, type SamplePage } from '@/types/statistics'
import { metricNotes, money, rates, scopeText } from './personal'

export interface SampleLocation { inclusion: Inclusion; cursors: (string | null)[]; id: string; top: number }
const props = defineProps<{ drill: Drill | null; resume?: SampleLocation; refreshing: boolean; refreshError: string }>()
defineEmits<{ close: []; returned: [restored: boolean]; refresh: []; remember: [location: SampleLocation] }>()
const choices = { all: '全部', included: '纳入', excluded: '排除' }
const inclusion = ref<Inclusion>('all')
const cursors = ref<(string | null)[]>([null])
const page = shallowRef<SamplePage>()
const failure = ref('')
const stale = ref(false)
const loading = ref(false)
const retry = ref(0)
const body = ref<HTMLElement>()
const notice = ref<HTMLElement>()
const title = computed(() => props.drill ? `${metrics[props.drill.metric]} · 样本明细` : '样本明细')
const matchup = computed(() => {
  const [date, home, away] = props.drill?.game?.split(':') ?? []
  return date ? `${date}（美东） · ${away} vs ${home}` : ''
})
const calculation = computed(() => {
  if (!page.value) return ''
  const { metric, summary } = page.value
  if (metric === 'records') return `计入战绩 ${summary.count} 笔 · ${summary.wins} 赢 / ${summary.losses} 输 / ${summary.pushes} 走盘 / ${summary.voids} 作废`
  if (metric === 'pending' || metric === 'unchecked') return '全部未处理 · 不限结算日期'
  return `${rates(summary)[metric]} · ${metricNotes(summary)[metric]}`
})
let restore: SampleLocation | undefined
watch(() => props.drill, drill => {
  restore = drill ? props.resume : undefined
  inclusion.value = restore?.inclusion ?? (drill?.metric === 'confirmed_net' || drill?.metric === 'records' ? 'included' : 'all')
  cursors.value = restore?.cursors ?? [null]
}, { immediate: true })
watch([() => props.drill, inclusion, cursors, retry], async ([drill, mode, trail], _, cleanup) => {
  page.value = undefined
  failure.value = ''
  stale.value = false
  if (!drill) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  loading.value = true
  try {
    const result = await getSamples(drill, mode, trail.at(-1) ?? null, controller.signal)
    if (controller.signal.aborted) return
    page.value = result
    loading.value = false
    await nextTick()
    if (controller.signal.aborted) return
    const scroller = body.value?.parentElement
    if (scroller) scroller.scrollTop = restore?.top ?? 0
    if (restore) {
      const link = body.value?.querySelector<HTMLElement>(`[data-wager="${restore.id}"]`)
      ;(link ?? notice.value)?.focus({ preventScroll: !!link })
      restore = undefined
    } else if (trail.length > 1) notice.value?.focus()
  } catch (error) {
    if (controller.signal.aborted) return
    failure.value = error instanceof Error ? error.message : '明细读取失败。'
    stale.value = error instanceof StatisticsError && error.stale
    loading.value = false
  }
}, { immediate: true })
function select(mode: Inclusion) {
  restore = undefined
  inclusion.value = mode
  cursors.value = [null]
}
</script>

<template>
  <SideDrawer :open="!!drill" :label="title" wide focus-close @update:open="$emit('close')" @returned="$emit('returned', $event)">
    <template #title><h2 class="section-title">{{ title }}</h2></template>
    <section v-if="drill" ref="body" class="samples" :aria-busy="loading || refreshing">
      <div class="seg" role="group" aria-label="样本范围">
        <button v-for="(label, key) in choices" :key="key" type="button" :aria-pressed="key === inclusion" @click="select(key)">{{ label }}</button>
      </div>
      <p v-if="loading || refreshing" role="status">正在读取明细…</p>
      <div v-else-if="failure || refreshError" class="alert alert--bad" role="alert">
        {{ refreshError || failure }}
        <button v-if="stale || refreshError" class="btn" @click="$emit('refresh')">刷新统计与明细</button>
        <button v-else class="btn" @click="retry++">重试读取明细</button>
      </div>
      <template v-else-if="page">
        <p class="text-2">{{ scopeText(page.scope) }} · {{ drill.market ? marketLabels[drill.market] : '全部玩法' }}<br v-if="matchup" />{{ matchup }}</p>
        <p class="num">{{ calculation }}</p>
        <p ref="notice" class="text-2" role="status" tabindex="-1">{{ choices[inclusion] }} {{ page.total }} 笔<span v-if="page.total"> · 第 {{ cursors.length }} 页</span></p>
        <p v-if="!page.total">没有符合条件的样本。</p>
        <article v-for="row in page.items" :key="row.id">
          <header>
            <strong>{{ row.away_team }} vs {{ row.home_team }} · {{ statusLabel[row.status] }}</strong>
            <span class="tag" :class="row.included ? 'tag--ok' : 'tag--warn'">{{ row.included ? '纳入' : '排除' }}</span>
          </header>
          <p>{{ marketLabels[row.market_type] }} · {{ row.market || '未填玩法' }} · {{ row.selection || '未填下注内容' }}</p>
          <p v-if="row.date_source">统计日 {{ row.stat_date }} · {{ dateSources[row.date_source] }}</p>
          <p>比赛日（美东）{{ row.game_date }} · 实际结算（北京）{{ cashTime(row.actual_settled_at) }}</p>
          <p class="num">{{ row.confirmed ? '已核对' : '未核对' }} · 净额 {{ money(row.net) }} · 风险额 {{ money(row.risk, false) }}（{{ row.currency ?? '币种未填' }}）</p>
          <p v-if="row.numerator !== null || row.denominator !== null" class="num">分子 {{ row.numerator ?? '—' }} · 分母 {{ row.denominator ?? '—' }}</p>
          <p v-if="row.reasons.length" class="reason">{{ row.reasons.join('、') }}</p>
          <RouterLink class="link" :to="{ path: '/records', query: { id: row.id } }" :data-wager="row.id"
            @click="$emit('remember', { id: row.id, top: body?.parentElement?.scrollTop ?? 0, inclusion, cursors })">查看注单 {{ row.id }}</RouterLink>
        </article>
      </template>
    </section>
    <template #footer>
      <button v-if="cursors.length > 1" type="button" class="btn" :disabled="loading" @click="cursors = cursors.slice(0, -1)">上一页</button>
      <button v-if="page?.next_cursor" type="button" class="btn" @click="cursors = [...cursors, page.next_cursor]">下一页</button>
      <button type="button" class="btn" @click="$emit('close')">返回统计</button>
    </template>
  </SideDrawer>
</template>

<style scoped>
.samples { font-size: 14px; overflow-wrap: anywhere; }
.seg button { outline-offset: -3px; color: var(--text-2); }
.alert { flex-wrap: wrap; margin-top: 16px; }
article { padding: 14px 0; border-top: 1px solid var(--line); }
header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
article p { margin: 6px 0; color: var(--text-2); font-size: 13px; }
.reason { color: var(--amber); }
.link { display: inline-block; padding: 8px 0; font-size: 13px; }
@media (max-width: 700px) { .seg button, .link, .btn { min-height: 44px; } .btn { padding: 0 10px; } }
</style>
