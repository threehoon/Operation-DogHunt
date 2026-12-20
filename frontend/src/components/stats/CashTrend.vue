<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { DayPoint, Overview } from '@/types/statistics'
import { money, tone, yuan } from './personal'

const props = defineProps<{ series: DayPoint[]; scope: Overview['scope']; calendar: boolean }>()
const emit = defineEmits<{ inspect: [date: string] }>()
const active = ref(0)
const month = ref('')
const table = ref(false)
const first = computed(() => props.scope.from ?? props.series[0]?.date ?? '')
const last = computed(() => props.scope.to ?? props.series.at(-1)?.date ?? '')
const current = computed(() => props.series[active.value])
const days = computed(() => new Map(props.series.map(day => [day.date, day])))
watch(() => props.series, series => {
  active.value = Math.max(0, series.length - 1)
  month.value = series.reduce((date, day) => day.count ? day.date : date, last.value).slice(0, 7)
}, { immediate: true })

// 坐标只对服务端日末累计值缩放；不从列表、图点或二进制浮点反推任何账面金额。
const chart = computed(() => {
  const values = props.series.flatMap(day => day.cumulative === null ? [] : [Number(day.cumulative)])
  if (!values.length) return null
  const high = Math.max(0, ...values)
  const low = Math.min(0, ...values)
  const origin = Date.parse(first.value) - 86400000
  const span = Date.parse(last.value) - origin
  const y = (n: number) => high === low ? 100 : 12 + (high - n) / (high - low) * 176
  const points = props.series.map(day => ({
    x: 1000 * (Date.parse(day.date) - origin) / span,
    y: day.cumulative === null ? null : y(Number(day.cumulative)),
  }))
  let path = `M0 ${y(0)}`
  for (const point of points) {
    if (point.y !== null) path += ` H${point.x} V${point.y}`
  }
  return { path: `${path} H1000`, zero: y(0), high, low, points }
})
function locate(event: MouseEvent) {
  if (!chart.value) return
  const box = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const x = 1000 * (event.clientX - box.left) / box.width
  const points = chart.value.points
  let left = 0
  let right = points.length - 1
  while (left < right) {
    const middle = Math.floor((left + right) / 2)
    if (x > (points[middle].x + points[middle + 1].x) / 2) left = middle + 1
    else right = middle
  }
  active.value = left
}
function click(event: MouseEvent) {
  if (event.detail) locate(event)
  if (current.value) emit('inspect', current.value.date)
}
const calendarDays = computed(() => {
  if (!month.value) return []
  const date = new Date(`${month.value}-01T00:00:00Z`)
  const offset = (date.getUTCDay() + 6) % 7
  date.setUTCMonth(date.getUTCMonth() + 1, 0)
  return Array.from({ length: date.getUTCDate() }, (_, i) => {
    const key = `${month.value}-${String(i + 1).padStart(2, '0')}`
    return { key, column: i ? undefined : offset + 1, point: days.value.get(key), disabled: key < first.value || key > last.value }
  })
})
function move(delta: number) {
  const date = new Date(`${month.value}-01T00:00:00Z`)
  date.setUTCMonth(date.getUTCMonth() + delta)
  month.value = date.toISOString().slice(0, 7)
}
</script>

<template>
  <section v-if="series.length" class="panel panel-pad panel--ticks">
    <header>
      <h3 class="section-title">累计现金净额（元）</h3>
      <button type="button" class="btn" :aria-expanded="table" @click="table = !table">{{ table ? '收起逐日表' : '查看逐日表' }}</button>
    </header>
    <template v-if="chart && current">
      <p class="num" aria-live="polite">{{ current.date }} · 当日 {{ yuan(current.net) }} · 日末累计 {{ yuan(current.cumulative) }}</p>
      <button type="button" class="chart" :aria-label="`查看 ${current.date} 结算明细，左右键切换日期`" aria-haspopup="dialog"
        @pointermove="locate" @click="click" @keydown.left.prevent="active = Math.max(0, active - 1)" @keydown.right.prevent="active = Math.min(series.length - 1, active + 1)">
        <svg viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true">
          <path class="zero" :d="`M0 ${chart.zero} H1000`" />
          <path :d="chart.path" />
          <path class="cursor" :d="`M${chart.points[active].x} 0 V200`" />
        </svg>
        <span v-if="chart.points[active].y !== null" class="marker" :style="{ left: `${chart.points[active].x / 10}%`, top: `${Number(chart.points[active].y) / 2}%` }" />
      </button>
      <div class="axis num"><span>{{ first }}</span><span v-if="last !== first">{{ last }}</span></div>
    </template>
    <p v-else class="text-2">暂无可累计的人民币净额。</p>
    <div v-if="table" class="table-wrap" role="region" aria-label="逐日盈亏" tabindex="0">
      <table class="table num">
        <caption>北京结算日 · 人民币元</caption>
        <thead><tr><th scope="col">日期</th><th scope="col" class="right">笔数</th><th scope="col" class="right">当日净额</th><th scope="col" class="right">日末累计</th></tr></thead>
        <tbody><tr v-for="day in series" :key="day.date">
          <th scope="row"><button class="link" @click="emit('inspect', day.date)">{{ day.date }}</button></th>
          <td class="right">{{ day.count }}</td><td class="right">{{ money(day.net) }}</td><td class="right">{{ money(day.cumulative) }}</td>
        </tr></tbody>
      </table>
    </div>
    <template v-if="calendar && month">
      <header class="month">
        <h3 class="section-title">盈亏日历 <small>{{ month }} · 元</small></h3>
        <div class="page-actions"><button class="btn" :disabled="month <= first.slice(0, 7)" @click="move(-1)">上月</button><button class="btn" :disabled="month >= last.slice(0, 7)" @click="move(1)">下月</button></div>
      </header>
      <div class="calendar num">
        <span v-for="day in '一二三四五六日'" :key="day">{{ day }}</span>
        <button v-for="(day, i) in calendarDays" :key="day.key" type="button" :style="{ gridColumn: day.column }" :disabled="day.disabled"
          :aria-label="`${day.key}，当日净额 ${yuan(day.point?.net ?? null)}`" @click="emit('inspect', day.key)">
          {{ i + 1 }}<strong v-if="!day.disabled" :class="tone(day.point?.net ?? null)">{{ money(day.point?.net ?? null) }}</strong>
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped>
header, .axis { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
.chart { position: relative; width: 100%; display: block; height: 190px; padding: 0; border: none; background: transparent; cursor: crosshair; }
svg { width: 100%; height: 100%; }
path { fill: none; stroke: var(--cyan); stroke-width: 2; vector-effect: non-scaling-stroke; }
.zero, .cursor { stroke: var(--line-3); stroke-width: 1; }
.marker { position: absolute; width: 9px; height: 9px; border-radius: 50%; transform: translate(-50%, -50%); background: var(--cyan); }
.axis, .calendar, caption { color: var(--text-2); font-size: 13px; }
.table-wrap { margin-top: 16px; max-height: 380px; }
.table { white-space: nowrap; }
.link { background: none; border: 0; padding: 6px; }
.month { margin: 20px 0 12px; padding-top: 14px; border-top: 1px solid var(--line); }
.calendar { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); text-align: right; }
.calendar > * { padding: 6px; }
.calendar button { background: none; border: 0; border-top: 1px solid var(--line); text-align: right; overflow-wrap: anywhere; min-height: 54px; }
.calendar button:hover:not(:disabled) { background: var(--cyan-soft); }
.calendar strong { display: block; font-weight: 500; }
@media (max-width: 700px) {
  .panel-pad { padding: 16px 12px; }
  .calendar > * { padding: 4px 1px; font-size: 12px; }
  .btn, .link { min-height: 44px; }
}
</style>
