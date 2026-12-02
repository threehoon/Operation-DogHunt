<script setup lang="ts">
// 聊天的成本与延迟：最近若干次回答的平均耗时、首字延迟、token 与工具使用；没配置价格时只报 token。
import { computed, onMounted, ref } from 'vue'
import { getChatUsage } from '@/api/chatUsage'
import { traceOf } from '@/api/client'
import type { ChatUsage } from '@/types/chatUsage'

/** 工具名在后端是英文标识，这里换成中文；没配到的原样显示。 */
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

const report = ref<ChatUsage | null>(null)
const error = ref('')
const traceId = ref<string | null>(null)
const loading = ref(true)

function seconds(ms: number | null): string {
  return ms === null ? '—' : `${(ms / 1000).toFixed(1)} 秒`
}

function tokens(value: number): string {
  return value >= 1000 ? `${(value / 1000).toFixed(1)}k` : String(value)
}

const tools = computed(() => Object.entries(report.value?.tool_calls.by_name ?? {}).map(([name, count]) => ({ name: LABELS[name] ?? name, count })))

async function load() {
  loading.value = true
  error.value = ''
  traceId.value = null
  try {
    report.value = await getChatUsage()
  } catch (failure) {
    report.value = null
    error.value = failure instanceof Error ? failure.message : '聊天用量暂时读不到。'
    traceId.value = traceOf(failure)
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="panel panel-pad usage">
    <div class="section-head">
      <h2 class="section-title">聊天的成本与延迟</h2>
      <span class="tag">最近 {{ Math.min(report?.answered ?? 0, report?.window ?? 50) }} 次回答</span>
    </div>
    <p class="usage-note">延迟是整段回答的耗时，首字延迟是发出到看见第一个字；token 和工具次数都按归档统计，不含被中断的那几次。</p>
    <p v-if="loading" class="usage-note">正在读取…</p>
    <p v-else-if="error" class="alert alert--warn">{{ error }}<template v-if="traceId">（调用编号 {{ traceId }}）</template></p>
    <p v-else-if="!report?.answered" class="usage-note">还没有完成的对话：聊一次之后这里才有数据。</p>
    <template v-else>
      <dl class="usage-grid">
        <div><dt>回答数</dt><dd>{{ report.answered }}<small v-if="report.unreadable"> · {{ report.unreadable }} 份读不出</small></dd></div>
        <div><dt>平均耗时</dt><dd>{{ seconds(report.elapsed_ms.average) }}</dd></div>
        <div><dt>最慢一次</dt><dd>{{ seconds(report.elapsed_ms.max) }}</dd></div>
        <div><dt>首字延迟</dt><dd>{{ seconds(report.first_token_ms.average) }}</dd></div>
        <div><dt>输入 token</dt><dd>{{ tokens(report.tokens.input) }}</dd></div>
        <div><dt>输出 token</dt><dd>{{ tokens(report.tokens.output) }}</dd></div>
        <div><dt>工具调用</dt><dd>{{ report.tool_calls.total }} 次</dd></div>
        <div v-if="report.cost"><dt>折算成本</dt><dd>约 ¥{{ report.cost.total.toFixed(2) }}</dd></div>
      </dl>
      <ul v-if="tools.length" class="usage-tools">
        <li v-for="tool in tools" :key="tool.name">
          <span>{{ tool.name }}</span><span class="mono">{{ tool.count }}</span>
        </li>
      </ul>
      <p v-if="!report.cost" class="usage-note">后端没配置每百万 token 的价格，所以这里只报 token；填了价格才会折算成本。</p>
    </template>
  </section>
</template>

<style scoped>
.usage { margin-bottom: 18px; }
.usage-note { margin: 0 0 12px; font-size: 12px; line-height: 1.8; color: var(--text-3); }
.usage-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin: 0 0 12px; }
.usage-grid div { padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--radius); }
.usage-grid dt { margin-bottom: 4px; font-size: 11px; letter-spacing: .1em; color: var(--text-3); }
.usage-grid dd { margin: 0; font-size: 16px; font-variant-numeric: tabular-nums; color: var(--text); }
.usage-grid small { margin-left: 6px; font-size: 11px; color: var(--text-3); }
.usage-tools { display: flex; flex-wrap: wrap; gap: 8px; margin: 0; padding: 0; list-style: none; }
.usage-tools li { display: inline-flex; align-items: center; gap: 8px; padding: 3px 10px; border: 1px solid var(--line); border-radius: var(--radius); font-size: 12px; color: var(--text-2); }
</style>
