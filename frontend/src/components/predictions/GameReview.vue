<script setup lang="ts">
import { markets, points, signed, type Review } from '@/api/learning'
defineProps<{ review:Review }>()
const sides = { home:'主队', away:'客队' }
const verdicts:Record<string,string> = {win:'命中',loss:'未中',push:'走盘'}
</script>

<template>
  <section class="review">
    <h3>赛后复盘 <strong v-if="review.score">主 {{ review.score[0] }} ∶ {{ review.score[1] }} 客 {{ review.overtime ? ' · 含加时' : '' }}</strong></h3>
    <p v-if="review.status !== 'final'">{{ review.status === 'canceled' ? '取消或延期，本次不评分。' : review.status === 'missed' ? '没有合格的赛前记录，不参与学习。' : '等待核实终场。' }}</p>
    <template v-else>
      <div class="metrics">
        <span>项目</span><span>原始</span><span>正式</span><span>试算</span><span>实际</span><span>正式偏差</span>
        <template v-for="(label,key) in markets" :key="key">
          <b>{{ label }}</b><span>{{ points(review.markets[key].base.estimate) }}</span>
          <span>{{ points(review.markets[key].estimate) }}</span><span>{{ points(review.markets[key].trial?.estimate) }}</span>
          <span>{{ review.markets[key].actual }}</span><strong>{{ signed(review.markets[key].error) }}</strong>
        </template>
      </div>
      <p v-if="review.teams">预计主 {{ points(review.teams[0].estimate) }} 分（{{ signed(review.teams[0].error) }}） · 客 {{ points(review.teams[1].estimate) }} 分（{{ signed(review.teams[1].error) }}）</p>
      <p v-for="(label,key) in markets" :key="key">{{ label }} · {{ verdicts[review.markets[key].verdict ?? ''] ?? '不计胜负' }}　{{ review.markets[key].reason }}</p>
      <details>
        <summary>出场、技术统计和当日反思</summary>
        <p v-if="review.baseline">赛前场均回合（主 / 客）{{ review.baseline.pace.map(points).join(' / ') }} · 有效命中率（%）{{ review.baseline.efg.map(points).join(' / ') }}</p>
        <p v-if="review.extra.stats">估计 {{ review.extra.stats.possessions }} 回合 · 有效命中率（主 / 客）{{ review.extra.stats.efg.join('% / ') }}%</p>
        <p v-else>回合数与投篮效率未知。</p>
        <template v-if="review.extra.stats?.offense">
          <p>全场每百回合（主 / 客） · 得分 {{ review.extra.stats.offense.map(points).join(' / ') }} · 失分 {{ review.extra.stats.defense?.map(points).join(' / ') }}</p>
          <p>失误率 {{ review.extra.stats.turnover_pct?.map(points).join(' / ') }}% · 前场篮板率 {{ review.extra.stats.offensive_rebound_pct?.map(points).join(' / ') }}% · 对手三分命中率 {{ review.extra.stats.opponent_three_pct?.map(points).join(' / ') }}%</p>
          <p v-if="review.overtime">全场统计含加时。缺少分节数据，无法单独计算常规时间效率。</p>
        </template>
        <p v-for="(label,side) in sides"  :key="side">{{ label }}出场分钟 · {{ review.extra[side]?.map(p => p.player+' '+p.minutes).join('、') || '未知' }}</p>
        <p>CBS Sports 单一来源只确认有出场记录的球员。未列出不代表缺阵。</p>
        <p class="reflection">{{ review.reflection || '暂无有效 AI 总结。' }}</p>
      </details>
    </template>
  </section>
</template>

<style scoped>
.review { border-top:1px solid var(--line-2); padding-top:14px; color:var(--text-2); font-size:13px; line-height:1.7 }
h3 { font-size:15px; color:var(--text); margin:0 0 12px; display:flex; flex-wrap:wrap; gap:12px }
strong,summary { color:var(--cyan) }
summary { cursor:pointer }
.metrics { display:grid; grid-template-columns:1.5fr repeat(4,1fr) 1.4fr; gap:6px; font-variant-numeric:tabular-nums; text-align:right; max-width:650px }
.metrics b,.metrics span:first-child { text-align:left }
.reflection { white-space:pre-wrap }
@media(max-width:550px){ .metrics { font-size:11px; gap:3px } }
</style>
