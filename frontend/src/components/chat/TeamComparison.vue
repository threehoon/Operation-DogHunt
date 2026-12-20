<script setup lang="ts">
import type { TeamEvidence } from '@/types/api'
import { team } from '@/components/odds/format'

defineProps<{ data: TeamEvidence; home: string; away: string }>()
const sides = ['home', 'away'] as const
</script>

<template>
  <details class="team-comparison">
    <summary>球队数据与逐场比分 <span>本季联盟 {{ data.games }} 场</span></summary>
    <p>得分 / 失分为场均值。偏差按对手与主客场校正，只统计有赛前估计的场次。得分为正表示多拿，失分为负表示少丢，净胜为正表示表现好于预期。</p>
    <table aria-label="两队数据对照">
      <thead><tr><th scope="col">指标</th><th scope="col">{{ home }} · 主</th><th scope="col">{{ away }} · 客</th></tr></thead>
      <tbody>
        <tr v-for="[label, h, a] in data.rows" :key="label">
          <th scope="row">{{ label }}</th><td>{{ h }}</td><td>{{ a }}</td>
        </tr>
      </tbody>
    </table>
    <p>样本有重叠。上场分钟如有记录，仅列核实到的最高三人，本场出战另核。以下按美东比赛日排列，本队得分在前。</p>
    <div class="logs">
      <table v-for="side in sides" :key="side">
        <caption>{{ side === 'home' ? home : away }} · 近 {{ data[side].length }} 场</caption>
        <thead><tr><th scope="col">日期</th><th scope="col">对手</th><th scope="col">比分</th></tr></thead>
        <tbody>
          <tr v-for="g in data[side]" :key="g.date + g.opponent">
            <th scope="row">{{ g.date.slice(5) }}</th>
            <td>{{ g.home ? '主' : '客' }} · {{ team(g.opponent)[0] }}<small v-if="g.back_to_back"> 背靠背</small></td>
            <td><small v-if="g.overtime">加时 </small>{{ g.scored }} – {{ g.allowed }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </details>
</template>

<style scoped>
.team-comparison { border-top: 1px solid var(--line); margin: 6px 0; padding-top: 5px; font-size: 12px; color: var(--text-2); }
summary { cursor: pointer; color: var(--cyan); }
summary span { display: inline-block; color: var(--text-2); margin-left: 8px; }
p { margin: 4px 0 9px; line-height: 1.6; }
table { border-collapse: collapse; table-layout: fixed; width: 100%; font-variant-numeric: tabular-nums; line-height: 1.45; margin-bottom: 10px; }
.logs th:first-child { width: 19%; }
.logs th:last-child { width: 32%; }
td { text-wrap: balance; }
th, td { padding: 5px 3px; font-weight: 400; text-align: right; overflow-wrap: anywhere; }
th:first-child, caption { text-align: left; }
caption { padding: 4px 2px; font-size: 13px; }
thead, caption { color: var(--cyan); }
tbody tr:nth-child(odd) { background: var(--cyan-soft); }
small { font-size: 11px; color: var(--amber); }
.logs { display: grid; gap: 12px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 270px), 1fr)); }
</style>
