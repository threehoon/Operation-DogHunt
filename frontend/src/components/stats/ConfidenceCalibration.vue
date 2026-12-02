<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { getCalibration } from '@/api/calibration'
import { traceOf } from '@/api/client'
import type { CalibrationBucket, CalibrationReport } from '@/types/calibration'

const LEVELS = ['高', '中', '低'] as const
const MARKETS = [{ key: 'spread', label: '让分' }, { key: 'total', label: '总分' }] as const

const report = ref<CalibrationReport | null>(null)
const error = ref('')
const traceId = ref<string | null>(null)
const loading = ref(true)

function rate(value: number | null): string {
  return value === null ? '—' : `${Math.round(value * 100)}%`
}

function points(value: number | null): string {
  return value === null ? '—' : value.toFixed(1)
}

function rows(bucketOf: 'spread' | 'total'): CalibrationBucket[] {
  const market = report.value?.markets[bucketOf]
  if (!market) return []
  return [market, ...LEVELS.map(level => market.buckets[level])]
}

async function load() {
  loading.value = true
  error.value = ''
  traceId.value = null
  try {
    report.value = await getCalibration()
  } catch (failure) {
    report.value = null
    error.value = failure instanceof Error ? failure.message : '命中率暂时读不到。'
    traceId.value = traceOf(failure)
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="panel panel-pad calibration">
    <div class="section-head">
      <h2 class="section-title">按把握档位的命中率</h2>
      <span class="tag">聊天归档 × 赛季比分</span>
    </div>
    <p class="calibration-note">每张分析卡都标了高/中/低；这里把它和赛后比分对上，看高档位是不是真的更准。同一场被问多次只算最近一次。</p>
    <p v-if="loading" class="calibration-note">正在计算…</p>
    <p v-else-if="error" class="alert alert--warn">{{ error }}<template v-if="traceId">（调用编号 {{ traceId }}）</template></p>
    <p v-else-if="!report?.counts.settled" class="calibration-note">还没有能配到最终比分的样本：需要比赛已结束，且赛季快照里已有比分。</p>
    <template v-else>
      <div class="calibration-grid">
        <div v-for="market in MARKETS" :key="market.key" class="table-wrap">
          <table class="table">
            <thead><tr><th>{{ market.label }}</th><th>样本</th><th>命中率</th><th>平均误差</th></tr></thead>
            <tbody>
              <tr v-for="(row, index) in rows(market.key)" :key="`${market.key}-${index}`">
                <td class="mono">{{ index === 0 ? '合计' : LEVELS[index - 1] }}</td>
                <td>{{ row.samples }}</td>
                <td>{{ rate(row.hit_rate) }}<small v-if="row.wins + row.losses">（{{ row.wins }} 赢 / {{ row.losses }} 输<span v-if="row.pushes"> / {{ row.pushes }} 走</span>）</small></td>
                <td>{{ points(row.mae) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <ul v-if="report.warnings.length" class="calibration-warnings">
        <li v-for="line in report.warnings" :key="line" class="alert alert--warn">{{ line }}</li>
      </ul>
      <p class="calibration-note">共 {{ report.counts.traces }} 次归档、{{ report.counts.samples }} 条卡片样本，去重后 {{ report.counts.games }} 场（{{ report.counts.settled }} 条：每场最多让分与总分各一条）可结算<span v-if="report.season"> · 赛季 {{ report.season }}</span>。<template v-if="report.counts.missing_expected">其中 {{ report.counts.missing_expected }} 条缺预计区间，平均误差只覆盖其余样本。</template></p>
    </template>
  </section>
</template>

<style scoped>
.calibration { margin-bottom: 18px; }
.calibration-note { margin: 0 0 12px; font-size: 12px; line-height: 1.8; color: var(--text-3); }
.calibration-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; margin-bottom: 12px; }
.calibration-warnings { display: grid; gap: 8px; margin: 0 0 12px; padding: 0; list-style: none; }
/* 四列在 768 宽下刚好卡住：「合计」会被挤成上下两个字，档位名也一样，所以首列不换行。 */
.calibration-grid .table th:first-child,
.calibration-grid .table td:first-child { white-space: nowrap; }
/* 命中率格里的「（1 赢 / 0 输）」单独占一行，不然宽度不够时会从中间断开，行高忽高忽低。 */
.calibration-grid .table td:nth-child(3) small { display: block; white-space: nowrap; }
</style>
