<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { getControlEvents, getInventory, type AnalystInventory, type ControlEventList } from '@/api/analyst'
import AnalystDisclosure from './AnalystDisclosure.vue'

const inventory = shallowRef<AnalystInventory>()
const batch = shallowRef<ControlEventList>()
const error = ref('')
const open = ref(false)
let pending: AbortController | undefined
onBeforeUnmount(() => pending?.abort())
const time = (t: string | null) => t ? new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '时间缺失'
const state = (key: string) => ({ final: '终场已核', not_started: '未开赛', pending: '待核对', withdrawn: '已撤回', conflict: '冲突' }[key] ?? key)
const reasons = (values: Record<string, number>) => Object.entries(values).map(([key, n]) => key + ' × ' + n).join('、')
async function toggle(event: Event) {
  pending?.abort()
  batch.value = inventory.value = undefined
  error.value = ''
  open.value = (event.target as HTMLDetailsElement).open
  if (!open.value) return
  const { signal } = pending = new AbortController()
  const [list, stock] = await Promise.allSettled([getControlEvents(signal), getInventory(signal)])
  if (signal.aborted) return
  if (list.status === 'fulfilled') batch.value = list.value
  else error.value = '固定批次无法核验。' + list.reason.message
  if (stock.status === 'fulfilled') inventory.value = stock.value
  else error.value += ' 资料盘点暂不可用。'
}
</script>
<template>
  <details class="panel panel-pad analyst-panel" @toggle="toggle">
    <summary>分析师报告 · 本机资料与固定批次 r3</summary>
    <template v-if="open">
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-else-if="!inventory && !batch" role="status">正在核验本机资料…</p>
      <details v-if="inventory">
        <summary>资料就绪度与固定锚点 · {{ inventory.sources.length }} 类</summary>
        <p>目录数量只反映本机存量。下表按比赛统计。来源行的可核分指可用且已有终场，报价行只统计已核实的方向结果。</p>
        <div v-if="batch" class="table-wrap" tabindex="0" role="region" aria-label="按场次统计资料">
          <table class="table"><thead><tr><th>来源</th><th>应有</th><th>准时</th><th>可用</th><th>可核分</th><th>缺口</th></tr></thead>
            <tbody><tr v-for="(counts, key) in batch.readiness" :key="key">
              <td>{{ key }}</td><td>{{ counts.expected }}</td><td>{{ counts.on_time }}</td><td>{{ counts.valid }}</td><td>{{ counts.scorable }}</td><td>{{ reasons(counts.reasons) || '—' }}</td>
            </tr></tbody></table>
        </div>
        <p v-for="gap in inventory.gaps" :key="String(gap)">{{ gap }}</p>
        <details v-for="source in inventory.sources" :key="source.source">
          <summary>{{ source.label }} · 明确完成 {{ source.explicit_completed_files }} 份 / 目录 {{ source.files }} 份</summary>
          <p>最近原件 {{ source.latest?.id ?? '缺失' }} · {{ reasons(source.reasons) || '无异常记录' }}</p>
          <template v-for="anchor in inventory.anchors.filter(a => a.source === source.source)" :key="anchor.anchor_id">
            <p>固定锚点 {{ anchor.anchor_id }} · {{ anchor.readable ? '可读' : '缺失或无效' }} · 采集完成 {{ time(anchor.capture_completed_at ?? null) }}</p>
            <p>规模 {{ anchor.count ?? '未知' }} · SHA-256 {{ anchor.sha256 ?? '缺失' }}</p>
          </template>
        </details>
      </details>
      <template v-if="batch">
        <p>固定批次共 {{ batch.events.length }} 场 · 北京时间 · 仅展开时读取单场明细</p>
        <p class="mono">{{ batch.batch_id }}</p>
        <AnalystDisclosure v-for="event in batch.events" :key="event.event_id" control :event-id="event.event_id"
          :label="time(event.tip) + ' · ' + event.away + ' @ ' + event.home + ' · ' + state(event.state)" />
      </template>
    </template>
  </details>
</template>
<style scoped>
.analyst-panel { min-width: 0; overflow-wrap: anywhere; font-size: 13px; line-height: 1.7; }
summary { cursor: pointer; padding: 10px 0; color: var(--cyan); min-height: 44px; }
.analyst-panel > summary { color: var(--text); font-size: 15px; font-weight: 600; }
p { margin: 6px 0; color: var(--text-2); }
.analyst-fold { border-top: 1px solid var(--line); }
.table-wrap { overflow-x: auto; }
</style>
