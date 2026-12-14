<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { coverage, decisionOptions, targets, type Coverage, type Group, type Sample } from '@/api/evaluation'
import SideDrawer from '@/components/common/SideDrawer.vue'
import { cashTime } from '@/components/records/wagerDisplay'
import { groupLabel, matches, metricName, phases, reason, sides, verdicts, type Drill, type SamplePosition } from './evidence'

const props = defineProps<{ group: Group; drill: Drill; scope: string; reviewEnabled?: boolean; restore?: SamplePosition }>()
const emit = defineEmits<{ close: [restored: boolean]; remember: [position: SamplePosition] }>()
const open = ref(true)
const title = computed(() => `${metricName(props.drill)} · 样本`)
const key = computed(() => Object.hasOwn(coverage, props.drill.metric) ? props.drill.metric as Coverage : null)
const filter = ref(props.restore?.filter ?? '')
const decision = ref(props.restore?.decision ?? '')
const limit = ref(20)
const body = ref<HTMLElement>()
const id = (s: Sample) => `${s.game_id}/${s.game_revision}`
const rows = computed(() => props.group.samples.filter(s => {
  if (decision.value && !(decision.value === 'unrecognized' ? s.reason === 'unrecognized' : s.eligible && s.decision === decision.value)) return false
  if (!filter.value) return true
  if (filter.value === 'numerator') return !!key.value && s.coverage[key.value].numerator
  return matches(s, props.drill) === (filter.value === 'included')
}))
const pairedSide = (side: Sample['side']) => side ? sides[side] : '无方向'
const verdict = (value?: Sample['verdict']) => value ? verdicts[value] : '—'
const pairs = ['first', 'final'] as const
onMounted(async () => {
  if (!props.restore) return
  const saved = props.restore.id
  limit.value = Math.max(20, rows.value.findIndex(row => id(row) === saved) + 1)
  await nextTick()
  const target = Array.from(body.value?.querySelectorAll<HTMLAnchorElement>('a[data-sample]') ?? []).find(a => a.dataset.sample === saved)
  target?.focus({ preventScroll: true })
  target?.scrollIntoView({ block: 'nearest' })
})
</script>

<template>
  <SideDrawer v-model:open="open" :label="title" wide focus-close @returned="emit('close', $event)">
    <template #title><h2 class="section-title">{{ title }}</h2></template>
    <div ref="body" class="samples">
      <p>{{ scope }}（美东） · {{ groupLabel(group) }}</p>
      <p v-if="key" class="num">分子 {{ group.coverage[key].numerator }} / 分母 {{ group.coverage[key].denominator }}</p>
      <div class="filters" @change="limit = 20">
        <label v-if="drill.metric !== 'all'">纳入情况 <select v-model="filter" class="select">
          <option value="">全部记录</option><option v-if="key" value="numerator">计入分子</option>
          <option value="included">{{ key ? '计入分母' : '符合指标' }}</option><option value="excluded">{{ key ? '未计入分母' : '其他记录' }}</option>
        </select></label>
        <label>判断 <select v-model="decision" class="select"><option value="">全部判断及状态</option><option v-for="(label, name) in decisionOptions" :key="name" :value="name">{{ label }}</option></select></label>
        <span role="status">符合 {{ rows.length }} 条</span>
      </div>
      <article v-for="s in rows.slice(0, limit)" :key="id(s)">
        <h3>{{ s.game_date }} · {{ s.away_team }} vs {{ s.home_team }} <small>赛程 v{{ s.game_revision }}</small></h3>
        <strong v-if="key">{{ s.coverage[key].numerator ? '计入分子和分母' : s.coverage[key].denominator ? '只计入分母' : '未计入分母' }}<template v-if="s.coverage[key].reason"> · {{ reason(s.coverage[key].reason) }}</template></strong>
        <strong v-else>{{ matches(s, drill) ? '符合指标' : '其他记录' }}</strong>
        <p>{{ reason(s.state) }}{{ s.reason ? ` · ${reason(s.reason)}` : '' }} · {{ s.decision ? decisionOptions[s.decision] : '未作判断' }} · 把握 {{ s.confidence ?? '—' }}</p>
        <p>{{ s.book ?? '未记录来源' }} · {{ pairedSide(s.side) }} {{ s.line ?? '—' }} · 结果 {{ verdict(s.verdict) }} · 终场（客 : 主）{{ s.away_score ?? '—' }} : {{ s.home_score ?? '—' }} <template v-if="s.result_revision">v{{ s.result_revision }}</template></p>
        <p v-if="s.forecast.winner_correct != null">胜负预测：{{ s.forecast.winner_correct ? '正确' : '错误' }}</p>
        <template v-for="(label, name) in targets" :key="name"><p v-if="s.forecast.estimates?.[name] != null">{{ label }} {{ s.forecast.estimates[name] }} · 误差 {{ s.forecast.errors?.[name] ?? '—' }}</p></template>
        <p v-if="s.stability.reason">未成对评分：{{ reason(s.stability.reason) }}</p>
        <template v-if="s.stability.reason !== 'no_pair'">
          <p v-for="k in pairs" :key="k">{{ phases[k] }} · {{ phases[s.stability[`${k}_phase`]!] }} · {{ pairedSide(s.stability[`${k}_side`]) }} {{ s.stability[`${k}_line`] ?? '—' }} · {{ verdict(s.stability[`${k}_verdict`]) }} · {{ s.stability[`${k}_id`] }}</p>
          <p>{{ [s.stability.reversal && '方向反转', s.stability.to_pass && '转观望', s.stability.line_changed && '盘口变化', s.stability.followup && '同会话追问', s.stability.source_changes.length && `资料变化：${s.stability.source_changes.join('、')}`].filter(Boolean).join(' · ') }}</p>
        </template>
        <p>北京时间 · 开赛 {{ cashTime(s.commence_time) }} · 锁定 {{ cashTime(s.locked_at) }}<template v-if="s.marked_at"> · 标记参考 {{ cashTime(s.marked_at) }}</template></p>
        <p v-if="s.slot_id">采集 {{ cashTime(s.captured_at) }} · 冻结 {{ cashTime(s.staged_at) }} · 截止 {{ cashTime(s.deadline) }}</p>
        <details><summary tabindex="0">核对编号与指纹</summary><p>比赛 {{ s.game_id }}<br>时点 {{ s.slot_id ?? '—' }}<br>分析 {{ s.run_id ?? '—' }}<br>判断 {{ s.prediction_id ?? '—' }}<br>快照 {{ s.snapshot_hash ?? '—' }}<br>版本 {{ group.version }}</p></details>
        <RouterLink v-if="reviewEnabled" :data-sample="id(s)" class="btn" :to="{ query: { tab: 'review', game_id: s.game_id, game_revision: s.game_revision, prediction_id: s.prediction_id ?? undefined } }" @click.exact="emit('remember', { id: id(s), filter, decision })">查看比赛复盘 ↗</RouterLink>
      </article>
      <button v-if="rows.length > limit" type="button" class="btn" @click="limit += 20">加载更多样本</button>
    </div>
  </SideDrawer>
</template>

<style scoped>
.samples { overflow-wrap: anywhere; font-size: 13px; line-height: 1.65; color: var(--text-2); font-variant-numeric: tabular-nums; }
.filters { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
article { padding-block: 14px; margin-block-start: 14px; border-block-start: 1px solid var(--line); }
h3 { font-size: 15px; color: var(--text); margin: 0 0 8px; }
p { margin: 5px 0; }
strong, summary { color: var(--cyan); }
summary { cursor: pointer; padding-block: 10px; }
@media (max-width: 700px) { .select, .btn, summary { min-block-size: 44px; } }
</style>
