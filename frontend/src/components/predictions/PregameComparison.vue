<script setup lang="ts">
import type { PregameComparison, PregameJudgment, PregameMarket } from '@/api/predictions'
import { dateTime } from '@/components/odds/format'

defineProps<{ judgment: PregameJudgment; comparison?: PregameComparison }>()

const markets = [{ key: 'spread', title: '让分', line: '主队盘口' }, { key: 'total', title: '大小分', line: '盘口' }] as const
const decisions = { recommend: '推荐', lean: '倾向', pass: '观望', insufficient: '资料不足', unrecognized: '资料不足' }
const sides = { home: '主队', away: '客队', over: '大分', under: '小分' }

function label(row: Pick<PregameMarket, 'side' | 'decision'>): string {
  return [decisions[row.decision], row.side && sides[row.side]].filter(Boolean).join(' ')
}

function line(value: number | null, signed: boolean): string {
  return value === null ? '待核实' : `${signed && value > 0 ? '+' : ''}${value}`
}
</script>

<template>
  <div class="comparisons">
    <p v-if="comparison" class="caption">赛前变化<template v-if="comparison.initial"> · 对照 {{ dateTime(comparison.initial.at) }} 的前期分析</template></p>
    <div class="market-grid">
      <div v-for="market in markets" :key="market.key" class="comparison-market">
        <strong>{{ market.title }}</strong>
        <template v-if="comparison?.initial">
          <span>{{ label(comparison.initial.markets[market.key]) }} → {{ label(judgment.markets[market.key]) }}</span>
          <span>{{ market.line }} {{ line(comparison.initial.markets[market.key].line, market.key === 'spread') }} → {{ line(judgment.markets[market.key].line, market.key === 'spread') }}</span>
        </template>
        <template v-else>
          <span>{{ label(judgment.markets[market.key]) }}</span>
          <span>{{ market.line }} {{ line(judgment.markets[market.key].line, market.key === 'spread') }}</span>
        </template>
        <span v-if="judgment.markets[market.key].estimate !== null || (comparison?.initial && comparison.initial.markets[market.key].estimate !== null)">
          {{ market.key === 'spread' ? '估主队净胜' : '估总分' }}
          <template v-if="comparison?.initial">{{ line(comparison.initial.markets[market.key].estimate, market.key === 'spread') }} → </template>
          {{ line(judgment.markets[market.key].estimate, market.key === 'spread') }}
        </span>
        <span v-if="comparison?.chat?.markets[market.key]" class="chat">
          聊天判断 {{ label(comparison.chat.markets[market.key]!) }}
          <template v-if="comparison.chat.markets[market.key]!.line !== null">
            {{ line(comparison.chat.markets[market.key]!.line, market.key === 'spread') }}
          </template>
        </span>
      </div>
    </div>
    <p v-if="comparison?.chat" class="caption">聊天结论归档于 {{ dateTime(comparison.chat.at) }}</p>
    <details v-if="comparison?.initial && (comparison.initial.injuries.length || judgment.injuries.length)">
      <summary>对照两次伤病资料</summary>
      <p>前期 · {{ comparison.initial.injuries.join('；') || '待核实' }}</p>
      <p>赛前 · {{ judgment.injuries.join('；') || '待核实' }}</p>
    </details>
  </div>
</template>

<style scoped>
.comparisons { display: grid; gap: 7px; }
.market-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr)); gap: 8px; }
.comparison-market { display: grid; align-content: start; gap: 4px; padding: 8px 10px; border: 1px solid var(--line); border-radius: var(--radius); overflow-wrap: anywhere; }
.comparison-market strong { color: var(--text); font-weight: 600; }
.comparison-market span, .caption, details { color: var(--text-2); font-size: 12px; }
.caption, details p { margin: 0; }
details p { padding: 5px 0 0 10px; }
summary { cursor: pointer; }
</style>
