<script setup lang="ts">
import LearningPanel from './LearningPanel.vue'
import AnalystReportPanel from '../analyst/AnalystReportPanel.vue'
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { getEvolution, getReleases, phases, releaseActions, type Bundle } from '@/api/evolution'
import { journalActions } from '@/api/candidates'
import { gameMarkets } from '@/api/timeline'
import { cashTime } from '@/components/records/wagerDisplay'
import { percent } from '@/components/records/labels'
import MarketStudy from './MarketStudy.vue'

function useReport<T>(request: (signal: AbortSignal) => Promise<T>) {
  const data = shallowRef<T>()
  const loading = ref(false)
  const error = ref('')
  const controller = new AbortController()
  const { signal } = controller
  onBeforeUnmount(() => controller.abort())
  async function load() {
    if (loading.value) return
    loading.value = true
    error.value = ''
    data.value = undefined
    try {
      const result = await request(signal)
      if (!signal.aborted) data.value = result
    } catch (e) {
      if (!signal.aborted) error.value = e instanceof Error ? e.message : '读取失败，请重试。'
    } finally {
      if (!signal.aborted) loading.value = false
    }
  }
  void load()
  return { data, loading, error, load }
}
const { data: report, loading, error, load } = useReport(getEvolution)
const { data: rehearsal, loading: waiting, error: issue, load: reload } = useReport(getReleases)
function describe(b: Bundle) {
  return `${gameMarkets[b.market]} · 算法 ${b.algorithm} · 把握 ${b.confidence} · 模型 ${b.model} · 提示词 ${b.prompt}`
}
</script>

<template>
  <div class="evolution num">
    <LearningPanel />
    <section aria-label="策略实验室研究报告" :aria-busy="loading">
      <header>
        <h2 class="section-title">策略实验室研究报告</h2>
        <button type="button" class="btn" :aria-disabled="loading" @click="load">{{ error ? '重试读取研究报告' : '刷新研究报告' }}</button>
      </header>
      <AnalystReportPanel />
      <p v-if="loading" role="status">正在读取本机报告…</p>
      <p v-else-if="error" class="alert alert--bad" role="alert">研究报告不可用。{{ error }}</p>
      <template v-else-if="report">
        <p v-if="report.tracking?.excluded_days?.length" class="alert" role="status">已隔离 {{ report.tracking.excluded_days.join('、') }} 的研究副本。锁定预测或快照未通过重放校验，不计入下方结果。</p>
        <p role="status">实验室对照保留 V2。研究协议 {{ report.protocol }} · {{ report.book }} · 前瞻主档赛前 {{ report.offset_minutes }} 分钟。研究结果不计入正式战绩。</p>
        <div class="panel panel-pad">
          <h3>前瞻样本门槛 · 美东比赛日</h3>
          <dl>
            <template v-for="(label, key) in phases" :key="key">
              <dt>{{ label }}</dt>
              <dd>{{ report.phases[key].start }} 至 {{ report.phases[key].end }} · 已收 {{ report.phases[key].games }} 场</dd>
              <dd>至少 {{ report.phases[key].min_games }} 场共同样本、{{ report.phases[key].min_days }} 个比赛日<template v-if="report.phases[key].min_coverage !== null">、覆盖 {{ percent(report.phases[key].min_coverage, 0) }}</template></dd>
            </template>
          </dl>
          <details>
            <summary>核对批次及报告摘要 · {{ Object.keys(report.batches).length }} 个完整前瞻日</summary>
            <p>历史对照批次 <code>{{ report.control_batch }}</code></p>
            <p v-for="(batch, day) in report.batches" :key="day">{{ day }} <code>{{ batch }}</code></p>
            <p>研究报告摘要 <code>{{ report.digest }}</code></p>
          </details>
          <MarketStudy v-for="study in report.markets" :key="study.task" :study="study" />
        </div>
        <section v-if="report.tracking" aria-label="影子实验跟踪">
          <h3>{{ report.tracking.task }} · 影子实验跟踪（只读）</h3>
          <p>仅授权美东 {{ report.tracking.date_et }} 单日，未授权长期采集。本页不能启动采样。</p>
          <p>实验室 {{ report.tracking.book === 'fanduel' ? 'FanDuel' : report.tracking.book }}：赛前 {{ report.tracking.offsets_minutes.join(' / ') }} 分钟。</p>
          <p>日常判断：赛前 240 / 60 / 15 分钟。即使输入相同，两个 60 分钟档也独立计样，不与让分试点合并。</p>
          <p>原单日上限 {{ report.tracking.credit_limit }} credits。实际费用、耗时均未提供，预扣不代表实际账单。</p>
          <template v-if="report.tracking.audit">
            <p v-if="report.tracking.audit.schedule_at">只读副本 · 最近赛程采集于 {{ cashTime(report.tracking.audit.schedule_at) }}（北京）。刷新只重读已接入的副本。</p>
            <p>已尝试 {{ report.tracking.audit.attempts }} 次 · 预扣 {{ report.tracking.audit.reserved_credits }} credits · {{ report.tracking.audit.final ? '终版报告' : '临时报告，不计入完整前瞻日' }}</p>
            <p>采样覆盖率 {{ percent(report.tracking.audit.sampling_coverage) }}（锁定 {{ report.tracking.audit.locked }} / 应采 {{ report.tracking.audit.expected }} 个时点）· 待采 {{ report.tracking.audit.pending }}</p>
            <p>错过窗口 {{ report.tracking.audit.missed }} · 资料缺失 {{ report.tracking.audit.missing }} · 未登记 {{ report.tracking.audit.unregistered }} · 待结算 {{ report.tracking.audit.awaiting_settlement }} 张 · 已评分 {{ report.tracking.audit.scored }} 张</p>
            <p>原实验批次 <code>{{ report.tracking.audit.batch_id }}</code></p>
            <details>
              <summary>分时点同场对照 · 仅比较两档都有评分的比赛</summary>
              <p v-if="!report.tracking.audit.paired.length">暂无配对数据。</p>
              <ul v-else>
                <li v-for="pair in report.tracking.audit.paired" :key="`${pair.market}-${pair.early}-${pair.late}`">
                  {{ gameMarkets[pair.market] }} · 赛前 {{ pair.early }} 与 {{ pair.late }} 分钟 · 共同 {{ pair.count }} 场
                  <template v-if="pair.count"> · MAE {{ pair.early_mae?.toFixed(2) ?? '—' }} / {{ pair.late_mae?.toFixed(2) ?? '—' }} 分 · 比赛编号 {{ pair.games.join('、') }}</template>
                  <template v-else> · 暂无共同可评样本</template>
                </li>
              </ul>
            </details>
          </template>
          <p v-else>暂无可核实的单日报告，预扣及采样进度未知。</p>
          <p v-if="report.tracking.reason">{{ report.tracking.reason }}</p>
          <p>停止条件：{{ report.tracking.stop_conditions.join('；') }}</p>
        </section>
        <details>
          <summary>P2-02 / P2-03 · 实验室审核事件（{{ report.review.available ? `${report.review.items.length} 条` : '不可用' }}）</summary>
          <p v-if="!report.review.available">{{ report.review.reason || '无法核实实验室审核簿。' }}</p>
          <p v-else-if="!report.review.items.length">暂无审核事件。</p>
          <template v-else>
            <p>同一假设可能有后续撤回。请按编号核对审核轨迹，批准不代表上线。</p>
            <ol>
              <li v-for="(item, i) in report.review.items" :key="i">{{ cashTime(item.recorded_at) }}（北京）· {{ gameMarkets[item.market] }} · {{ journalActions[item.action] }} · <code>{{ item.hypothesis_id }}</code></li>
            </ol>
          </template>
        </details>
      </template>
    </section>
    <section aria-label="版本演练" :aria-busy="waiting">
      <header>
        <h2 class="section-title">版本审批与回滚 · 隔离演练</h2>
        <button type="button" class="btn" :aria-disabled="waiting" @click="reload">{{ issue ? '重试读取演练记录' : '刷新演练记录' }}</button>
      </header>
      <p>演练组合与正式版本独立。正式发布需要另行授权。</p>
      <p v-if="waiting" role="status">正在读取演练记录…</p>
      <p v-else-if="issue" class="alert alert--bad" role="alert">演练记录不可用。{{ issue }}</p>
      <template v-else-if="rehearsal">
        <p v-if="!rehearsal.configured">未配置版本演练记录。</p>
        <template v-else>
          <p>演练当前组合：{{ rehearsal.current ? describe(rehearsal.current) : '尚无生效组合' }}</p>
          <details v-if="rehearsal.events.length">
            <summary>查看演练历史 · {{ rehearsal.events.length }} 条</summary>
            <ol>
              <li v-for="event in rehearsal.events" :key="event.sequence">
                <strong>第 {{ event.sequence }} 条 · {{ releaseActions[event.action] }}</strong> · {{ event.actor }} · {{ cashTime(event.recorded_at) }}（北京）
                <p>{{ describe(event.bundle) }}</p><p>原因：{{ event.reason }}</p>
                <p v-if="event.evidence_hash">证据摘要 <code>{{ event.evidence_hash }}</code></p>
              </li>
            </ol>
          </details>
          <p v-else>暂无演练历史。</p>
        </template>
      </template>
    </section>
  </div>
</template>

<style scoped>
.evolution, section, .panel { display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; }
.evolution { gap: 20px; margin-bottom: 24px; font-size: 13px; line-height: 1.7; color: var(--text-2); overflow-wrap: anywhere; }
header { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 8px; }
h2, h3, dt, strong { color: var(--text); }
h3, p, dl, dd { margin: 0; }
h3 { font-size: 14px; }
dl { display: grid; grid-template-columns: auto 1fr 1fr; gap: 6px 16px; }
summary { color: var(--cyan); cursor: pointer; padding-block: 6px; }
ol { list-style: none; padding: 0; margin: 0; }
li { border-top: 1px solid var(--line); padding-block: 8px; }
@media (max-width: 700px) {
  .panel-pad { padding: 14px; }
  button, summary { min-height: 44px; }
  summary { padding-block: 10px; }
  dl { grid-template-columns: 1fr; gap: 0; }
  dt { margin-block-start: 6px; }
}
</style>
