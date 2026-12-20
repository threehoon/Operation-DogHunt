<script setup lang="ts">
import { computed } from 'vue'
import { team } from '@/components/odds/format'
import type { ChatOutlook, MarketOutlook, RecentGame } from '@/types/api'

const props = defineProps<{ outlook: ChatOutlook; home: string; away: string }>()

function mean(games: RecentGame[], key: 'scored' | 'allowed') {
  return games.reduce((sum, g) => sum + g[key], 0) / games.length
}

// 对齐 Python round(value, 1)。二进制能精确表示的十分位中点只有 .25 和 .75，平局取偶。
function tenth(value: number) {
  if (Math.abs(value) % 1 === 0.25) return (Math.trunc(value) * 10 + Math.sign(value) * 2) / 10
  return Number(value.toFixed(1))
}

// 只用已展示的两队逐场比分复算，保留中间值，不用盘口或主判反推得分。
function cross(home: RecentGame[], away: RecentGame[]) {
  const hf = mean(home, 'scored'), ha = mean(home, 'allowed')
  const af = mean(away, 'scored'), aa = mean(away, 'allowed')
  const h = (hf + aa) / 2, a = (af + ha) / 2
  return { hf, ha, af, aa, h, a, spread: tenth(h - a), total: tenth(h + a) }
}

const windows = computed(() => {
  const data = props.outlook.evidence
  if (!data || ![data.home, data.away].every(log => log.length === 10 && log.every((g, i) =>
    g.scored > 0 && g.allowed > 0 && g.scored !== g.allowed && (!i || g.date < log[i-1]!.date)))) return
  return {
    all: cross(data.home, data.away),
    before: cross(data.home.slice(5), data.away.slice(5)),
    recent: cross(data.home.slice(0, 5), data.away.slice(0, 5)),
  }
})

function margin(value: number) {
  return value === 0 ? '持平' : `${value > 0 ? props.home : props.away}赢 ${Math.abs(value)} 分`
}

function compare(row: MarketOutlook, before: number, recent: number, spread = false) {
  if (row.comparison !== 'current') return ''
  const threshold = row.line === null ? row.estimate : row.side === 'home' ? -row.line : row.line
  const product = (before - threshold) * (recent - threshold)
  if (product > 0) return ''
  const line = spread ? `${props.home}净胜门槛 ${threshold} 分` : `总分 ${threshold} 分`
  const side = (value: number) => {
    if (value === threshold) return '压线'
    if (spread) return value > threshold ? `偏${props.home}` : `偏${props.away}`
    return value > threshold ? '偏大' : '偏小'
  }
  return `按当时盘口（${line}），此前五场${side(before)}，最近五场${side(recent)}。`
}

function example(log: RecentGame[]) {
  const gap = (g: RecentGame) => Math.abs(g.scored - g.allowed)
  const game = log.reduce((max, g) => gap(g) > gap(max) ? g : max)
  return `${game.date.slice(5)} ${game.home ? '主场' : '客场'}对${team(game.opponent)[0]} ${game.scored}–${game.allowed}${game.overtime ? '（含加时）' : ''}`
}
</script>

<template>
  <section class="score-check" aria-label="按逐场比分复算">
    <template v-if="windows">
      <strong>近十场攻防交叉</strong>
      <p>{{ home }}得分（{{ windows.all.hf }}）与{{ away }}失分（{{ windows.all.aa }}）取平均，得到 {{ windows.all.h.toFixed(2) }} 分。<br>
        {{ away }}得分（{{ windows.all.af }}）与{{ home }}失分（{{ windows.all.ha }}）取平均，得到 {{ windows.all.a.toFixed(2) }} 分。</p>
      <p v-if="outlook.spread"><strong>分差</strong>　两队相减，{{ margin(windows.all.spread) }}。此前五场为{{ margin(windows.before.spread) }}，最近五场为{{ margin(windows.recent.spread) }}。{{ compare(outlook.spread, windows.before.spread, windows.recent.spread, true) }}</p>
      <p v-if="outlook.total"><strong>总分</strong>　两队相加，{{ windows.all.total }} 分。此前五场为 {{ windows.before.total }} 分，最近五场为 {{ windows.recent.total }} 分。{{ compare(outlook.total, windows.before.total, windows.recent.total) }}</p>
      <p v-if="outlook.evidence">各队近十场分差最大的一场（美东）<br>{{ home }} {{ example(outlook.evidence.home) }}<br>{{ away }} {{ example(outlook.evidence.away) }}</p>
      <p>前后五场合起来就是近十场。以上复算保留原比分，未校正对手和主客场，供核对综合预测。</p>
    </template>
    <template v-else>
      <p>两队可核对的逐场记录不足，无法完整比较前后五场。</p>
      <p v-if="outlook.spread">分差 · {{ outlook.spread.basis }}</p>
      <p v-if="outlook.total">总分 · {{ outlook.total.basis }}</p>
    </template>
  </section>
</template>

<style scoped>
.score-check { padding-top: 8px; font-variant-numeric: tabular-nums; }
strong { color: var(--text); font-weight: 600; }
p { margin: 4px 0 10px; }
</style>
