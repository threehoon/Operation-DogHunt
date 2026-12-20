<script setup lang="ts">
import { coverage, decisions, states, targets, type Group, type Score } from '@/api/evaluation'
import DecisionTrend from './DecisionTrend.vue'
import { percent } from '@/components/records/labels'
import { coverageRules, groupLabel, hit, pairLabels, rateText, reason, type Drill } from './evidence'

defineProps<{ group: Group; compact?: boolean }>()
const emit = defineEmits<{ inspect: [drill: Drill] }>()
const basic = ['home', 'away', 'margin', 'total'] as const
const market = ['paired', 'market'] as const
const results = (s: Score) => `${s.wins} 赢 / ${s.losses} 输 / ${s.pushes} 走盘 / ${s.pending} 待定`
const number = (value: number | null) => value === null ? '—' : value.toFixed(2)
</script>

<template>
  <article class="metrics" :class="{ compact }" :aria-label="groupLabel(group)">
    <header>
      <h3>{{ groupLabel(group) }}</h3>
      <button type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: 'all' })">{{ group.game_count }} 场 · 全部样本 ↗</button>
    </header>
    <p v-if="group.samples.every(s => s.state === 'disabled')" class="alert alert--warn">此组未启用，不计为观望。</p>
    <div class="figures">
      <button type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: 'recommend' })">
        推荐命中率<strong class="num-display">{{ percent(group.recommendations.hit_rate) }}</strong>
        <span>{{ group.recommendations.hit_rate === null ? '暂无可评样本' : `${group.recommendations.wins} / ${group.recommendations.wins + group.recommendations.losses} 赢` }}</span>
      </button>
      <button v-for="(name, k) in coverage" :key="k" type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: k })">
        {{ name }}<strong class="num-display">{{ percent(group.coverage[k].rate) }}</strong>
        <span>{{ group.coverage[k].numerator }} / {{ group.coverage[k].denominator }}</span>
        <span v-if="!group.coverage[k].denominator">{{ k === 'sampling' && group.source === 'chat' ? '无预登记' : '暂无可评样本' }}</span>
        <small v-if="!compact">{{ coverageRules[k] }}</small>
      </button>
    </div>
    <DecisionTrend v-if="!compact || group.source === 'chat'" :group="group" />
    <template v-if="!compact">
      <div class="row"><button v-for="(name, k) in states" :key="k" type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: k })">{{ name }} {{ group.counts[k] }}</button></div>
      <details><summary>核对协议与版本 · {{ group.protocol }}</summary><p>{{ group.version }}</p><p v-for="(value, name) in group.versions" :key="name">{{ name }}：{{ value ?? '—' }}</p></details>
      <h4>基础预测</h4>
      <button type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: 'winner' })">胜负准确率 {{ rateText(group.forecast.winner.rate) }}（{{ group.forecast.winner.numerator }} / {{ group.forecast.winner.denominator }}）</button>
      <p>误差为预测减实际，未输出或未有终场比分不计入。</p>
      <div class="grid"><button v-for="k in basic" :key="k" type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: k })">
        <b>{{ targets[k] }} · {{ group.forecast[k].count }} 场</b>平均绝对误差 {{ number(group.forecast[k].mae) }} · 平均偏差 {{ number(group.forecast[k].bias) }}
      </button></div>
      <h4>盘口判断</h4>
      <template v-if="group.simulation">
        <p>每条已结算方向模拟投入 1 单位，按锁定赔率计算，走盘退回本金。缺价、待定和无方向不计。</p>
        <p v-for="(item, kind) in group.simulation" :key="kind">{{ decisions[kind] }} · {{ item.settled }} 条 · 净收益 {{ number(item.net) }} 单位 · ROI {{ percent(item.roi) }}</p>
      </template>
      <p>标准全场含加时。{{ group.market === 'spread' ? '按所选队净胜分加带符号让分评分；误差按主队净胜分对照。' : '大分用总分减线，小分反向；误差按总分对照。' }}仅对照同场同时点的预测与共识。</p>
      <div class="grid"><button v-for="k in market" :key="k" type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: k })">
        <b>{{ targets[k] }} · {{ group.forecast[k].count }} 场</b>平均绝对误差 {{ number(group.forecast[k].mae) }} · 平均偏差 {{ number(group.forecast[k].bias) }}
      </button></div>
      <h4>推荐能力</h4>
      <p>命中率按赢 /（赢 + 输）计算。有倾向观望独立计分，未计入推荐。</p>
      <div class="grid"><button v-for="(name, k) in decisions" :key="k" type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: k })">
        <b>{{ name }} · {{ group.counts[k] }} 场</b>
        <template v-if="k === 'recommend'">{{ results(group.recommendations) }}<br>{{ hit(group.recommendations) }}</template>
        <template v-if="k === 'lean'">{{ results(group.leans) }}<br>{{ hit(group.leans) }}</template>
      </button></div>
      <h4>把握校准</h4>
      <p>仅看明确推荐。把握等级不是概率，样本少时不判断优劣。</p>
      <div class="grid"><button v-for="b in group.calibration" :key="b.confidence ?? 'none'" type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: 'calibration', confidence: b.confidence })">
        <b>{{ b.confidence ?? '未给出' }} · {{ b.count }} 场</b>{{ results(b) }}<br>{{ hit(b) }}<br>95% 区间 {{ b.lower === null ? '—' : `${percent(b.lower)} 至 ${percent(b.upper)}` }}
      </button></div>
      <h4>判断稳定性</h4>
      <p>同场同玩法比较首次与最终判断，实际参考不替代最终判断。两次均可评分才比较成绩。</p>
      <div class="row"><button v-for="(name, k) in pairLabels" :key="k" type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: k })">{{ name }} {{ group.stability[k === 'unpaired' ? 'excluded' : k] }}</button></div>
      <p v-if="group.stability.excluded">排除：<span v-for="(n, key) in group.stability.exclusions" :key="key">{{ reason(key) }} {{ n }} 场　</span></p>
      <button type="button" aria-haspopup="dialog" @click="emit('inspect', { metric: 'scored_pairs' })">
        首次 {{ results(group.stability.first) }} · {{ hit(group.stability.first) }}<br>最终 {{ results(group.stability.final) }} · {{ hit(group.stability.final) }}
      </button>
    </template>
  </article>
</template>

<style scoped>
.metrics { font-size: 13px; line-height: 1.65; font-variant-numeric: tabular-nums; color: var(--text-2); overflow-wrap: anywhere; }
header, .row { display: flex; align-items: center; flex-wrap: wrap; gap: 0 12px; }
header { justify-content: space-between; }
h3, h4, b { color: var(--text); margin: 0; font-size: 15px; }
h4 { padding-block-start: 14px; border-block-start: 1px solid var(--line); margin-block-start: 12px; }
b { display: block; font-size: 14px; }
p { margin: 5px 0; }
button, summary { min-block-size: 36px; padding: 7px 4px; border: 0; background: none; color: inherit; font-size: inherit; text-align: start; overflow-wrap: anywhere; cursor: pointer; }
button:hover, summary:hover { color: var(--cyan); background: var(--cyan-soft); }
header button { color: var(--cyan); }
.figures, .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 17rem), 1fr)); gap: 4px 12px; }
.figures { grid-template-columns: repeat(4, minmax(0, 1fr)); border-block: 1px solid var(--line); }
.figures button { display: grid; align-content: start; text-align: end; padding: 10px 6px; }
.figures strong { color: var(--text); font-size: clamp(20px, 2vw, 27px); }
small { font-size: 12px; }
@media (max-width: 1000px) { .figures { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.compact .figures { grid-template-columns: repeat(auto-fit, minmax(min(100%, 8rem), 1fr)); }
@media (max-width: 700px) { button, summary { min-block-size: 44px; } }
</style>
