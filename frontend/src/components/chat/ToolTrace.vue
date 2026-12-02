<script setup lang="ts">
// 一次回答里用到的工具：回答过程中显示「正在查」，完成后留下每次调用的耗时；失败的那次用警示色标出来。
import { computed } from 'vue'
import type { ToolRun } from './types'

const props = defineProps<{ tools: ToolRun[] }>()

/** 工具名是后端的英文标识，这里配成中文给人看；没配到的原样显示。 */
const LABELS: Record<string, string> = {
  market_board: '盘口总览',
  event_odds: '这场报价',
  analysis_card: '分析卡',
  team_form: '近期战绩',
  season_strength: '整季实力',
  team_efficiency: '攻防效率',
  injuries: '伤病名单',
  backtest: '回测',
  web_fact: '联网核实',
}

const rows = computed(() => props.tools.map((tool) => ({
  name: LABELS[tool.name] ?? tool.name,
  running: tool.ok === undefined,
  failed: tool.ok === false,
  ms: typeof tool.ms === 'number' ? tool.ms : null,
  error: tool.error ?? '',
})))
</script>

<template>
  <ul v-if="rows.length" class="tools" aria-label="本次回答用到的工具">
    <li v-for="(row, index) in rows" :key="index" class="tool" :class="{ 'tool--running': row.running, 'tool--failed': row.failed }">
      <span class="tool-dot" aria-hidden="true"></span>
      <span class="tool-name">{{ row.name }}</span>
      <span v-if="row.running" class="tool-note">正在查…</span>
      <span v-else-if="row.failed" class="tool-note" :title="row.error">没取到</span>
      <span v-else-if="row.ms !== null" class="tool-note">{{ row.ms === 0 ? '<1 ms' : row.ms + ' ms' }}</span>
    </li>
  </ul>
</template>

<style scoped>
.tools { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 10px; padding: 0; list-style: none; }
.tool { display: inline-flex; align-items: center; gap: 6px; padding: 2px 9px; border: 1px solid var(--line); border-radius: var(--radius); background: rgba(134, 212, 221, .04); font-size: 11px; color: var(--text-2); }
.tool-dot { width: 4px; height: 4px; background: var(--text-3); }
.tool-name { letter-spacing: .04em; }
.tool-note { font-variant-numeric: tabular-nums; color: var(--text-3); }
.tool--running { border-color: var(--cyan-line); }
.tool--running .tool-dot { background: var(--cyan); animation: tool-pulse 1.1s ease-in-out infinite; }
.tool--running .tool-note { color: var(--cyan); }
.tool--failed { border-color: rgba(214, 134, 122, .38); }
.tool--failed .tool-dot { background: #d6867a; }
.tool--failed .tool-note { color: #d6867a; }
@keyframes tool-pulse { 0%, 100% { opacity: 1; } 50% { opacity: .25; } }
@media (prefers-reduced-motion: reduce) {
  .tool--running .tool-dot { animation: none; }
}
</style>
