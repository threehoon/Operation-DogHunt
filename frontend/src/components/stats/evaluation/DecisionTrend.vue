<script setup lang="ts">
import { computed } from 'vue'
import type { Group } from '@/api/evaluation'
import { percent } from '@/components/records/labels'

const props = defineProps<{ group: Group }>()
const series = computed(() => {
  const days = new Map<string, { day: string; wins: number; losses: number; pushes: number; pending: number }>()
  for (const sample of props.group.samples) {
    if (!sample.coverage.recommendation.numerator) continue
    const day = sample.game_date
    const row = days.get(day) ?? { day, wins: 0, losses: 0, pushes: 0, pending: 0 }
    if (sample.verdict === 'win') row.wins++
    else if (sample.verdict === 'loss') row.losses++
    else if (sample.verdict === 'push') row.pushes++
    else row.pending++
    days.set(day, row)
  }
  return [...days.values()].sort((a, b) => b.day.localeCompare(a.day)).slice(0, 14).reverse()
    .map(day => ({ ...day, n: day.wins + day.losses, rate: day.wins + day.losses ? day.wins / (day.wins + day.losses) : null }))
})
</script>
<template>
  <figure v-if="series.length" class="trend">
    <figcaption>明确推荐 · 最近 {{ series.length }} 个有推荐的比赛日 <small>美东 · 赢 / 有胜负的样本</small></figcaption>
    <div class="scroll" tabindex="0" role="region" aria-label="推荐命中率与每日样本">
      <div v-for="row in series" :key="row.day" class="day num" :title="row.day">
        <strong>{{ percent(row.rate) }}</strong>
        <div class="bar" aria-hidden="true"><i v-if="row.rate !== null" :style="{ height: row.rate * 100 + '%' }" /></div>
        <span>{{ row.wins }} / {{ row.n }}</span>
        <time :datetime="row.day">{{ row.day.slice(5) }}</time>
        <small v-if="row.pending || row.pushes">{{ row.pending }} 待 · {{ row.pushes }} 走</small>
      </div>
    </div>
  </figure>
</template>
<style scoped>
.trend { margin: 12px 0; padding: 12px; background: var(--well); border: 1px solid var(--line); color: var(--text-2); }
figcaption { color: var(--text); margin-bottom: 10px; }
small, time { color: var(--text-2); font-size: 12px; }
.scroll { display: flex; align-items: flex-start; gap: 8px; overflow-x: auto; padding-bottom: 4px; }
.day { flex: 1 0 72px; max-width: 120px; display: grid; justify-items: center; gap: 4px; font-size: 13px; }
strong { color: var(--cyan); }
.bar { display: flex; align-items: flex-end; height: 40px; width: 65%; background: var(--cyan-soft); }
i { background: var(--cyan); width: 100%; }
</style>
