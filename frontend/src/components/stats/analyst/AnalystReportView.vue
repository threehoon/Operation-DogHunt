<script setup lang="ts">
import { computed, useId } from 'vue'
import type {
  AnalystGroup, AnalystMarket, AnalystMarketSection, AnalystPostgame, AnalystTrack,
} from '@/api/analyst'

const props = defineProps<{ group: AnalystGroup; predictionId?: string }>()
const uid = useId()
const metrics = { home: '主队得分', away: '客队得分', margin: '分差（主减客）', total: '总分' }
const recent = (game: NonNullable<AnalystGroup['context']>['home']) =>
  game.sample_n ? '近 ' + game.sample_n + ' 场，场均得 ' + num(game.scored, 1) + ' / 失 ' + num(game.allowed, 1) + ' 分' : '缺少已完赛记录'


const marketLabels: Record<AnalystMarket, string> = { spread: '让分', total: '总分' }
const engineLabels: Record<string, string> = { program: '程序引擎', model: '模型回答' }
const statusLabels: Record<string, string> = {
  recommend: '方向推荐', lean: '方向倾向', pass: '观望', insufficient: '资料不足', unrecognized: '不可识别',
}
const quoteStateLabels: Record<string, string> = {
  valid: '同书同侧同线', missing: '原快照无匹配报价', stale: '报价过期', conflict: '报价口径冲突',
  future: '报价时点越过证据时点', unknown: '报价时点不明',
}
const evidenceStateLabels: Record<string, string> = {
  stale: '资料已过期', valid: '时点已核对', late: '证据偏晚', not_applicable: '无统一判断时点', conflict: '时点冲突', missing: '缺少时点',
}
const precisionLabels: Record<string, string> = {
  exact: '精确时点', upper_bound: '仅知上界', lower_bound_only: '仅知下界', mixed: '来源精度不一', unknown: '未知',
}
const resultStateLabels: Record<string, string> = {
  superseded: '赛程已修订，本版失效', final: '终场已核', pending: '待终场核验', withdrawn: '比分已撤回，待核', not_started: '未到开赛', conflict: '终场记录冲突',
}
const lineResultLabels: Record<string, string> = {
  void: '作废', no_quote: '无有效报价', not_directional: '观望', win: '赢线', loss: '输线', push: '走线', pending: '未结算', not_applicable: '不适用', unknown: '无法判定',
  margin: '让分差', total: '总分',
}
const sideLabels: Record<string, string> = { home: '主队', away: '客队', over: '大分', under: '小分' }

const isControl = computed(() => props.group.source === 'control_r4' || props.group.origin.source === 'r4_control')
const identity = computed(() => props.group.identity)
const num = (value: number | null | undefined, digits = 2) => value === null || value === undefined || !Number.isFinite(value) ? '—' : value.toFixed(digits)
const signed = (value: number | null | undefined, digits = 2) => {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${value > 0 ? '+' : ''}${value.toFixed(digits)}`
}
const fmtTime = (value: string | null | undefined) => {
  if (!value) return '未知'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
}
const sideText = (side: string | null) => side ? sideLabels[side] ?? side : '无方向'
const trackSide = (track: AnalystTrack) => {
  if (!track.side) return '无方向'
  const team = track.side === 'home' ? identity.value.home : track.side === 'away' ? identity.value.away : ''
  const prefix = team ? `${team}（${sideText(track.side)}）` : sideText(track.side)
  return track.line === null ? prefix : `${prefix} ${signed(track.line)}`
}
const marketLine = (line: number | null | undefined) => line === null || line === undefined ? '—' : signed(line)
const trackEntries = (section: AnalystMarketSection) => {
  const result: Array<{ key: string; track: AnalystTrack }> = []
  for (const key of ['program', 'model']) {
    const track = section.tracks[key as 'program' | 'model']
    if (track) result.push({ key, track })
  }
  return result
}
// 原始核查项仍可展开。一个报价时间问题可能同时来自快照、原卡和两条归档记录。
function marketSummary(section: AnalystMarketSection): string[] {
  const notes = new Set<string>()
  const scenario = section.reasons.find(r => r.code.toLowerCase() === 'scenario')
  if (scenario) {
    const match = scenario.trigger.match(/^情景跨线：(.+) ([-.\d]+)，对照 ([-.\d]+)$/)
    const label = section.market === 'total' ? '总分' : '主队净胜'
    notes.add(match ? `按${match[1]}推算，${label} ${match[2]} 分，对照门槛 ${match[3]} 分。` : scenario.trigger)
  }
  const tracks = trackEntries(section).map(x => x.track)
  const hasEstimate = tracks.some(t => t.estimate.available)
  for (const reason of section.reasons) {
    const code = reason.code.toLowerCase()
    if (['stale_snapshot', 'stale_quote', 'quote_time', 'quote_time_unknown'].includes(code))
      notes.add('报价已过期或时间未核实，只按存档线比较。')
    else if (code === 'rotation' || code.startsWith('injury_'))
      notes.add('需确认轮换变化对比赛的影响。')
    else if (code === 'rest')
      notes.add('两队休息时间不同，体能影响尚未量化。')
    else if (code === 'scenario') continue
    else if (code === 'price_evidence')
      notes.add('历史误差尚不能证明这个价格有优势。')
    else if (code === 'estimate_missing' && !hasEstimate)
      notes.add('该玩法没有归档估分。')
    else if (code === 'movement')
      notes.add('市场共识线发生过变化。')
    else if (code !== 'estimate_missing')
      notes.add(reason.trigger)
  }
  return [...notes]
}

const estimateMain = (track: AnalystTrack) => {
  if (!track.estimate.available) return '—'
  return track.market === 'spread' ? num(track.estimate.margin) : num(track.estimate.total)
}
const estimateRange = (track: AnalystTrack) => {
  const est = track.estimate
  if (!est.available) return '不可用'
  const parts: string[] = []
  if (est.low !== null && est.low !== undefined && est.high !== null && est.high !== undefined) {
    parts.push(`区间 ${signed(est.low, 1)} 至 ${signed(est.high, 1)}`)
  }
  if (est.has_any_estimate && !est.available) parts.push('仅有另一玩法估分')
  return parts.join(' · ') || '原始估计'
}
const splitText = (track: AnalystTrack) => {
  const est = track.estimate
  const home = est.home_estimate ?? est.home_points ?? null
  const away = est.away_estimate ?? est.away_points ?? null
  if (home === null && away === null) return '—'
  return `主 ${num(home)} · 客 ${num(away)}`
}
const quoteLine = (track: AnalystTrack) => {
  const quote = track.market_quote
  return `${quote.book ?? '原快照未记录平台'} · ${marketLine(quote.line)}`
}
const bookQuoteText = (excerpt: { book_quote?: { outcomes?: Array<{ name?: string; point?: number; price?: number }> } | null } | null | undefined) => {
  const outcomes = excerpt?.book_quote?.outcomes ?? []
  if (!outcomes.length) return '未保存匹配报价'
  return outcomes.map(outcome => `${outcome.name ?? '选项'} ${marketLine(outcome.point)} @ ${outcome.price ?? '—'}`).join(' / ')
}
const v1Line = (excerpt: { side: string | null; line: number | null; home_line: number | null }) => {
  if (!excerpt.side) return '无方向'
  return `${sideText(excerpt.side)} ${marketLine(excerpt.line)}`
}
const quoteConsensus = (track: AnalystTrack) => {
  const quote = track.market_quote
  const consensus = track.market === 'spread' ? quote.consensus_home_point : quote.consensus_total
  if (!quote.consensus_available) return '共识不可用'
  return `共识 ${marketLine(consensus)}${quote.book_count == null ? '' : ' · ' + quote.book_count + ' 家'}`
}
const quoteLabel = (track: AnalystTrack) => quoteStateLabels[track.market_quote.checks.state] ?? track.market_quote.checks.state ?? '未核对'
const quoteValid = (track: AnalystTrack) => track.market_quote.checks.state === 'valid' && track.market_quote.checks.timing_state === 'valid'
const scenarioLabel = (item: Record<string, unknown>) => {
  const label = typeof item.label === 'string' ? item.label : '情景'
  const value = typeof item.value === 'number' ? signed(item.value, 1) : null
  const deviation = typeof item.deviation === 'number' ? signed(item.deviation, 1) : null
  return `${label}${value !== null ? `：${value}` : ''}${deviation !== null ? `（较原估分 ${deviation}）` : ''}`
}
const factorText = (factor: Record<string, unknown>) => {
  const label = typeof factor.label === 'string' ? factor.label : typeof factor.name === 'string' ? factor.name : '因素'
  const note = typeof factor.note === 'string' ? factor.note : typeof factor.text === 'string' ? factor.text : ''
  return note ? `${label}：${note}` : label
}
const evidenceRows = computed(() => props.group.evidence ?? [])
const time = computed(() => props.group.evidence_time)
const evaluationRows = (postgame: AnalystPostgame) => {
  const rows: Array<{ key: string; label: string; evaluation: NonNullable<AnalystPostgame['evaluations'][keyof AnalystPostgame['evaluations']]> }> = []
  const labels: Record<string, string> = { program: '程序引擎', model: '公开回答', historical_v1_excerpt: 'V1 历史摘录' }
  for (const key of ['program', 'model', 'historical_v1_excerpt'] as const) {
    const evaluation = postgame.evaluations[key as keyof AnalystPostgame['evaluations']]
    if (evaluation) rows.push({ key, label: labels[key], evaluation })
  }
  return rows
}
const factors = computed(() => props.group.factors ?? [])
const facts = computed(() => (props.group.facts ?? []).filter(item => typeof item === 'string' || typeof item === 'number').map(String))
const resultRows = (postgame: AnalystPostgame) => postgame.result_state === 'final' ? evaluationRows(postgame) : []
const originFile = computed(() => {
  const file = props.group.origin.file
  return typeof file === 'string' ? file : null
})
</script>

<template>
  <article class="analyst-report" :data-group-id="group.group_id">
    <header class="report-head">
      <div class="report-tags">
        <span class="tag tag--info">{{ isControl ? '固定 r4 冻结回放' : group.source === 'daily' ? '日常预测归档' : '普通聊天归档' }}</span>
        <span class="tag tag--warn">仅历史展示 · 不是新推荐</span>
        <span v-if="isControl" class="tag">V2 重放与 V1 摘录分开</span>
      </div>
      <h3>{{ identity.away }} @ {{ identity.home }}</h3>
      <p class="report-sub">
        美东日期 <span class="mono">{{ identity.date_et ?? '未知' }}</span>
        · 开赛时间（北京时间）<span class="mono">{{ fmtTime(identity.commence_time) }}</span>
        · 盘口开赛 {{ fmtTime(identity.event_commence_time) }}
        <span v-if="identity.tip_difference_seconds">（相差 {{ identity.tip_difference_seconds / 60 }} 分钟）</span>
        <span v-if="!identity.tip_compatible && identity.tip_compatible !== null" class="tag tag--bad">两处开赛时钟不一致</span>
      </p>
      <dl class="facts-line">
        <div><dt>比赛版本</dt><dd>{{ identity.game_id ?? '未知' }} · {{ identity.game_revision ?? '冻结赛程' }}</dd></div>
        <div><dt>原件摘要</dt><dd>{{ group.origin.snapshot_hash ?? group.origin.file_sha256 }}</dd></div>
        <div><dt>报告组</dt><dd class="mono">{{ group.group_id }}</dd></div>
        <div><dt>协议</dt><dd class="mono">{{ group.protocol }}</dd></div>
        <div><dt>来源</dt><dd>{{ group.origin.source ?? group.source }}<span v-if="originFile"> · <span class="mono">{{ originFile }}</span></span></dd></div>
        <div><dt>摘要</dt><dd class="mono" :title="group.digest">{{ group.digest.slice(0, 16) }}…</dd></div>
      </dl>
    </header>

    <p v-if="group.origin.note || group.status_note" class="alert alert--info">{{ group.origin.note ?? group.status_note }}</p>
    <div v-if="group.reasons.length" class="reason-block" role="alert">
      <p v-for="reason in group.reasons" :key="reason.code + reason.trigger" class="alert alert--warn">
        <span class="tag tag--warn">{{ reason.category }}</span>{{ reason.need }}。{{ reason.trigger }}
      </p>
    </div>

    <section v-for="(item, engine) in group.comparisons" :key="engine" class="comparison">
      <h4>{{ isControl ? 'V2 赛前资料重放' : '赛前原判断' }} · {{ engineLabels[engine] ?? engine }}</h4>
      <p v-if="item.estimate.margin == null && item.estimate.total == null" class="report-note">原档案未保存估计值。</p>
      <template v-else>
        <p class="report-note">分差与总分取原始值，主客得分为近似拆分。差异按估计减市场共识计算，单位为分。</p>
        <div class="metric-grid">
          <div v-for="(label, key) in metrics" :key="key" :class="{ largest: item.largest === key }">
            <small>{{ label }} · {{ key === 'home' || key === 'away' ? '近似拆分' : '原始' }}</small>
            <strong>{{ num(item.estimate[key]) }}</strong>
            <span>市场 {{ num(item.consensus[key]) }}</span>
            <span>差异 {{ signed(item.gap[key]) }} {{ item.largest === key ? ' · 最大' : '' }}</span>
          </div>
        </div>
        <p v-if="item.largest == null" class="report-note">估计或市场共识不全，无法比较双队得分。</p>
      </template>
    </section>
    <section v-if="group.context" class="comparison">
      <h4>近况交叉核对 · 冻结资料历史重算</h4>
      <p class="report-note">主队 {{ recent(group.context.home) }} · 客队 {{ recent(group.context.away) }}</p>
      <p class="report-note">有效命中率 · 主 {{ num(group.context.home.efg_pct, 1) }}% / 客 {{ num(group.context.away.efg_pct, 1) }}%。仅作核对，不重复计票。</p>
    </section>
    <p v-else class="report-note">未另算历史近况和同档对手，原卡如有记录可在公开事实中查看。未核实轮换分钟。</p>
    <section class="time-panel" :aria-labelledby="uid + '-time'">
      <div class="section-head">
        <h4 :id="uid + '-time'">证据时点与发布口径</h4>
        <span class="tag" :class="time.state === 'valid' ? 'tag--ok' : time.state === 'late' || time.state === 'conflict' ? 'tag--bad' : 'tag--warn'">
          {{ evidenceStateLabels[time.state] ?? time.state }}
        </span>
      </div>
      <dl class="time-grid">
        <div><dt>{{ isControl ? '重放截止时刻' : '原分析读取时刻' }}</dt><dd>{{ time.as_of ? fmtTime(time.as_of) : '未保存' }}</dd></div>
        <div><dt>最晚可得时点</dt><dd>{{ time.available_by ? fmtTime(time.available_by) : '未保存' }}</dd></div>
        <div><dt>时点精度</dt><dd>{{ precisionLabels[time.precision] ?? time.precision }}</dd></div>
        <div><dt>是否计为准时</dt><dd>{{ time.on_time === true ? '是' : time.on_time === false ? '否' : '不适用（未知不计为准时）' }}</dd></div>
      </dl>
      <p class="report-note">{{ time.note ?? '没有可核实的原始截止时点时，不推断发布时间。' }}</p>
      <details v-if="evidenceRows.length" class="fold">
        <summary>来源明细（{{ evidenceRows.length }} 项）</summary>
        <div class="table-wrap" tabindex="0" role="region" aria-label="报告明细，可左右滚动">
          <table class="table">
            <thead><tr><th>来源</th><th>状态</th><th>取数时点</th><th>采集完成时点</th><th>可得上界</th><th>精度</th><th>准时</th></tr></thead>
            <tbody>
              <tr v-for="(row, index) in evidenceRows" :key="`${row.source}-${index}`">
                <td data-label="来源" class="mono">{{ row.source }}<small class="cell-sub">{{ row.sample_n ?? '未知' }} {{ row.unit }} · {{ row.content_hash?.slice(0, 12) }}</small></td>
                <td data-label="状态">{{ evidenceStateLabels[row.state ?? ''] ?? row.state }}<small class="cell-sub">{{ row.reasons?.join('、') }}</small></td>
                <td data-label="取数时间" class="mono">{{ fmtTime(row.fetched_at) }}</td>
                <td data-label="完成时间" class="mono">{{ fmtTime(row.capture_completed_at) }}</td>
                <td data-label="可得上界" class="mono">{{ fmtTime(row.available_by) }}</td>
                <td data-label="精度">{{ precisionLabels[row.precision ?? 'unknown'] ?? row.precision ?? '未知' }}</td>
                <td data-label="准时">{{ row.on_time === true ? '是' : row.on_time === false ? '否' : '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>
    </section>

    <p class="report-note">
      当前展示 {{ group.counts.tracks }} 项判断 · 方向已结算 {{ group.counts.directional_settled }} 项 · 非方向 {{ group.counts.non_directional }} 项。
      胜负样本 {{ group.counts.hit_denominator }} 项，观望和走盘不进入命中率分母。
    </p>

    <section v-for="section in group.markets" :key="section.market" class="market-section" :aria-labelledby="`${uid}-market-${section.market}-title`">
      <div class="section-head">
        <h4 :id="`${uid}-market-${section.market}-title`">{{ marketLabels[section.market] }}</h4>
        <span class="tag" :class="section.available ? '' : 'tag--warn'">{{ section.available ? '有可核对记录' : '这一轮无记录' }}</span>
      </div>
      <p v-if="!section.available" class="alert alert--warn">这一轮归档没有{{ marketLabels[section.market] }}预测记录，不用其他轮次补齐。</p>
      <template v-if="section.available && section.reasons.length">
        <p v-if="marketSummary(section).length" class="report-note risk-summary">
          {{ marketSummary(section).slice(0, 2).join(' ') }}
        </p>
        <details class="fold review-reasons">
          <summary>查看核对明细（{{ section.reasons.length }} 条原始记录）</summary>
          <p v-if="section.primary_reason" class="report-note">首项核对 · {{ section.primary_reason.trigger }}</p>
          <p v-for="{ track } in trackEntries(section)" :key="track.engine" class="report-note">
            {{ engineLabels[track.engine] }} · {{ track.data_sufficient ? '资料可核' : '仍有缺口或阻断' }}
            <template v-if="track.counterexample">
              · {{ track.counterexample.selection === 'gap' ? '未解决缺口' : track.counterexample.selection === 'sensitivity' ? '偏离中心最大的原卡情景' : '最强反证情景' }}
              {{ scenarioLabel(track.counterexample) }}（{{ track.counterexample.reference }}）
            </template>
          </p>
          <ul class="reason-list">
            <li v-for="reason in section.reasons" :key="reason.code + reason.trigger">
              <span class="tag tag--warn">{{ reason.category }}</span>
              <span><strong>{{ reason.need }}</strong> — {{ reason.trigger }}</span>
            </li>
          </ul>
        </details>
      </template>

      <template v-if="section.tracks && trackEntries(section).length">
        <h5>{{ isControl ? 'V2 重放判断' : '原判断' }}与平台报价</h5>
        <div class="table-wrap" tabindex="0" role="region" aria-label="报告明细，可左右滚动">
          <table class="table track-table">
            <thead>
              <tr><th>来源</th><th>原判断</th><th>方向与线</th><th>{{ section.market === 'spread' ? '估分差' : '估分总分' }}</th><th>主客估分</th><th>置信 / 概率</th><th>平台报价</th><th>报价核对</th></tr>
            </thead>
            <tbody>
              <tr v-for="entry in trackEntries(section)" :key="entry.key">
                <td data-label="来源"><span v-if="predictionId && predictionId === entry.track.prediction_id" class="tag">所选判断</span><strong>{{ engineLabels[entry.track.engine] ?? entry.track.engine }}</strong><small class="cell-sub mono">{{ entry.track.strategy_version ?? '—' }}</small></td>
                <td data-label="原判断">{{ statusLabels[entry.track.original_status] ?? entry.track.original_status }}</td>
                <td data-label="方向与线">{{ trackSide(entry.track) }}<small v-if="entry.track.home_line !== null && entry.track.home_line !== undefined" class="cell-sub mono">主队让分 {{ signed(entry.track.home_line) }}</small></td>
                <td data-label="原估计" class="mono">{{ estimateMain(entry.track) }}<small class="cell-sub">{{ estimateRange(entry.track) }}</small></td>
                <td data-label="主客估分" class="mono">{{ splitText(entry.track) }}<small v-if="entry.track.estimate.derived" class="cell-sub">近似拆分</small></td>
                <td data-label="置信 / 概率">{{ entry.track.confidence ?? '—' }} / {{ entry.track.probability !== null && entry.track.probability !== undefined ? `${(entry.track.probability * 100).toFixed(1)}%` : '未给出' }}</td>
                <td data-label="平台报价">{{ quoteLine(entry.track) }}<small class="cell-sub">{{ quoteConsensus(entry.track) }}</small></td>
                <td data-label="报价核对">
                  <span class="tag" :class="quoteValid(entry.track) ? 'tag--ok' : entry.track.market_quote.checks.state === 'valid' ? 'tag--warn' : 'tag--bad'">{{ quoteLabel(entry.track) }}</span>
                  <small v-if="entry.track.market_quote.checks.timing_state && entry.track.market_quote.checks.state === 'valid'" class="cell-sub">{{ entry.track.market_quote.checks.timing_state === 'valid' ? '报价时点可用' : '报价时点未核' }}</small>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <details v-for="entry in trackEntries(section)" :key="`detail-${entry.key}`" class="fold">
          <summary>{{ engineLabels[entry.track.engine] ?? entry.track.engine }} · 核对明细</summary>
          <dl class="detail-grid">
            <div v-if="entry.track.prediction_id"><dt>原判断编号</dt><dd>{{ entry.track.prediction_id }}</dd></div>
            <div><dt>原始主客估分</dt><dd>{{ num(entry.track.recorded_team_scores?.home) }} / {{ num(entry.track.recorded_team_scores?.away) }}（未保存时留空）</dd></div>
            <div><dt>方向核对</dt><dd>{{ entry.track.direction_verified ? '同侧同线且在时点内' : '未通过方向核对' }}</dd></div>
            <div><dt>主队让分线</dt><dd class="mono">{{ marketLine(entry.track.home_line) }}</dd></div>
            <div><dt>总分线</dt><dd class="mono">{{ marketLine(entry.track.total_line) }}</dd></div>
            <div v-if="entry.track.exclusion"><dt>原档案排除原因</dt><dd>{{ entry.track.exclusion }}</dd></div>
            <div><dt>原置信度</dt><dd>{{ entry.track.confidence ?? '未给出' }}</dd></div>
            <div><dt>报价更新 / 本机取得</dt><dd>{{ fmtTime(entry.track.market_quote.quote_at) }}（{{ (entry.track.market_quote.quote_available_by ?? entry.track.market_quote.checks.quote_available_by) ? fmtTime((entry.track.market_quote.quote_available_by ?? entry.track.market_quote.checks.quote_available_by)) : '上界未保存' }}）</dd></div>
            <div v-if="entry.track.quote"><dt>平台双边报价</dt><dd>{{ bookQuoteText({ book_quote: entry.track.quote }) }}</dd></div>
            <div><dt>报价变动</dt><dd>{{ entry.track.market_quote.delta_state === 'observed' ? signed(Number(entry.track.market_quote.delta)) : '不足两个有效时点' }}</dd></div>
            <div v-if="entry.track.estimate.expected_text"><dt>预期区间口径</dt><dd>{{ entry.track.estimate.expected_text }}</dd></div>
            <div v-if="entry.track.estimate.confidence_reason"><dt>置信说明</dt><dd>{{ entry.track.estimate.confidence_reason }}</dd></div>
          </dl>
          <ul v-if="entry.track.reasons.length" class="reason-list">
            <li v-for="reason in entry.track.reasons" :key="reason.code + reason.trigger"><span class="tag tag--warn">{{ reason.category }}</span>{{ reason.need }}：{{ reason.trigger }}</li>
          </ul>
          <ul v-if="Array.isArray(entry.track.basis) && entry.track.basis.length" class="plain-list">
            <li v-for="(fact, index) in entry.track.basis" :key="index">{{ typeof fact === 'string' ? fact : JSON.stringify(fact) }}</li>
          </ul>
          <p v-else-if="entry.track.basis" class="report-note">原判断依据：{{ typeof entry.track.basis === 'string' ? entry.track.basis : JSON.stringify(entry.track.basis) }}</p>
          <div v-if="entry.track.scenarios.length" class="subblock">
            <h6>原情景与估分扰动</h6>
            <ul class="plain-list"><li v-for="(scenario, index) in entry.track.scenarios" :key="index">{{ scenarioLabel(scenario) }}</li></ul>
          </div>
          <div v-if="entry.track.counterexample" class="subblock">
            <h6>原反例 / 敏感性</h6>
            <p class="report-note">{{ scenarioLabel(entry.track.counterexample) }}</p>
          </div>
        </details>
      </template>

      <section v-if="section.historical_v1_excerpt" class="v1-excerpt" aria-label="V1 历史原始摘录">
        <h5>V1 历史摘录 <span class="tag">独立标注 · 不并入 V2 重放、命中或推荐</span></h5>
        <div class="table-wrap" tabindex="0" role="region" aria-label="报告明细，可左右滚动">
          <table class="table">
            <thead><tr><th>原判断</th><th>方向与线</th><th>历史估分</th><th>平台报价</th><th>市场共识</th><th>摘录说明</th></tr></thead>
            <tbody>
              <tr>
                <td data-label="原判断">{{ statusLabels[section.historical_v1_excerpt.original_status] ?? section.historical_v1_excerpt.original_status }}</td>
                <td data-label="方向与线">{{ v1Line(section.historical_v1_excerpt) }}<small v-if="section.historical_v1_excerpt.home_line !== null" class="cell-sub mono">主队让分 {{ signed(section.historical_v1_excerpt.home_line) }}</small></td>
                <td data-label="历史估分" class="mono">{{ section.historical_v1_excerpt.estimate.available ? num(section.market === 'spread' ? section.historical_v1_excerpt.estimate.margin : section.historical_v1_excerpt.estimate.total) : '未保存' }}</td>
                <td data-label="平台报价">{{ section.historical_v1_excerpt.book ?? '快照未记录' }} · {{ bookQuoteText(section.historical_v1_excerpt) }}</td>
                <td data-label="市场共识" class="mono">{{ section.historical_v1_excerpt.market_quote ? `${section.market === 'spread' ? '主队 ' + marketLine(section.historical_v1_excerpt.market_quote.consensus_home_point) : '总分 ' + marketLine(section.historical_v1_excerpt.market_quote.consensus_total)} · ${section.historical_v1_excerpt.market_quote.book_count ?? 0} 家` : '不可用' }}</td>
                <td data-label="摘录说明">{{ section.historical_v1_excerpt.note ?? '原 r4 历史摘录，与 V2 独立。' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="postgame" :aria-label="`${marketLabels[section.market]}赛后核对`">
        <div class="section-head">
          <h5>赛后核对</h5>
          <span class="tag" :class="section.postgame.result_state === 'final' ? 'tag--ok' : section.postgame.result_state === 'conflict' ? 'tag--bad' : 'tag--warn'">
            {{ resultStateLabels[section.postgame.result_state] ?? section.postgame.result_state }}
          </span>
        </div>
        <template v-if="section.postgame.result_state === 'final'">
          <p class="report-note">终场版本 {{ section.postgame.result_revision }} · {{ section.postgame.revised ? '已修订，旧核对失效' : '有效记录' }} · 全场含加时，加时状态未知</p>
          <p class="score-line">
            {{ isControl ? '冻结终场' : '终场' }} <strong>{{ section.postgame.away_score }} – {{ section.postgame.home_score }}</strong>
            <span class="report-note">（客 – 主）</span>
            · 实际分差 <span class="mono">{{ signed(section.postgame.actual_margin) }}</span>
            · 实际总分 <span class="mono">{{ section.postgame.actual_total ?? '—' }}</span>
            · 来源 <span class="mono">{{ section.postgame.source ?? '—' }}</span>
            · 采集于 {{ fmtTime(section.postgame.captured_at) }}
          </p>
          <div v-if="resultRows(section.postgame).length" class="table-wrap">
            <table class="table">
              <thead><tr><th>核对对象</th><th>线结果</th><th>估分误差（估−实）</th><th>主队误差</th><th>客队误差</th><th>说明</th></tr></thead>
              <tbody>
                <tr v-for="row in resultRows(section.postgame)" :key="row.key">
                  <td data-label="核对对象">{{ row.label }}</td>
                  <td data-label="方向结果"><small v-if="row.evaluation.archived_verdict" class="cell-sub">原评分 {{ lineResultLabels[row.evaluation.archived_verdict] }}</small>{{ lineResultLabels[row.evaluation.line_result] ?? row.evaluation.line_result }}<small class="cell-sub">{{ row.evaluation.settled ? '已结算' : '方向不适用' }}</small></td>
                  <td data-label="估分误差" class="mono">{{ signed(row.evaluation.estimate_error) }}<small class="cell-sub">绝对误差 {{ num(row.evaluation.absolute_error) }}</small></td>
                  <td data-label="主队误差" class="mono">{{ signed(row.evaluation.home_error) }}<small class="cell-sub">近似拆分 · 绝对误差 {{ num(row.evaluation.home_absolute_error) }}</small>
                    <small v-if="row.evaluation.recorded_team_errors?.home != null" class="cell-sub">原始估分误差 {{ signed(row.evaluation.recorded_team_errors.home) }}</small></td>
                  <td data-label="客队误差" class="mono">{{ signed(row.evaluation.away_error) }}<small class="cell-sub">近似拆分 · 绝对误差 {{ num(row.evaluation.away_absolute_error) }}</small>
                    <small v-if="row.evaluation.recorded_team_errors?.away != null" class="cell-sub">原始估分误差 {{ signed(row.evaluation.recorded_team_errors.away) }}</small></td>
                  <td data-label="说明"><small v-if="row.evaluation.error_identity.home_minus_away_equals_margin && row.evaluation.error_identity.home_plus_away_equals_total" class="cell-sub">双队误差已还原分差与总分误差</small>{{ row.evaluation.note ?? '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="report-note">可核实的阻断类别 · {{ section.postgame.evidence_categories?.join('、') || '未知' }}。实际偏差原因未证实。</p>
          <p v-for="note in section.postgame.reviews" :key="note.version" class="report-note">
            用户复盘第 {{ note.version }} 版 · {{ note.category }} · {{ note.current ? note.status : '依据已失效' }}
            {{ [note.fact_note, note.hypothesis, note.support, note.counterexample, note.unknowns, note.conclusion].filter(Boolean).join(' · ') }}
          </p>
          <p class="report-note">估分误差 = 估分 − 实际；方向试算和估分误差分别展示，V1 历史摘录不进入 V2 的命中、推荐或误差分母。</p>
        </template>
        <p v-else class="report-note">
          {{ section.postgame.result_state === 'superseded' ? '请查看新赛程版本，旧判断不重复结算。' : section.postgame.result_state === 'withdrawn' ? '终场记录已撤回，不展示旧比分，也不沿用被撤回的结果判定。' : section.postgame.result_state === 'conflict' ? `终场记录不能使用${section.postgame.result_reason ? `（${section.postgame.result_reason}）` : ''}。` : section.postgame.result_state === 'not_started' ? '比赛尚未开赛；赛前不展示任何终场字段。' : '暂时没有可核验的终场记录，保留待核。' }}
        </p>
      </section>
    </section>

    <details v-if="facts.length || factors.length" class="fold facts-fold">
      <summary>公开事实与核对因子（{{ facts.length + factors.length }} 项）</summary>
      <ul v-if="facts.length" class="plain-list"><li v-for="(fact, index) in facts" :key="`fact-${index}`">{{ fact }}</li></ul>
      <ul v-if="factors.length" class="plain-list">
        <li v-for="(factor, index) in factors" :key="`factor-${index}`">
          {{ factorText(factor) }}
          <small v-if="typeof factor.source === 'string'" class="cell-sub">来源：{{ factor.source }}<span v-if="typeof factor.grade === 'string'"> · 等级 {{ factor.grade }}</span></small>
        </li>
      </ul>
    </details>
  </article>
</template>

<style scoped>
.analyst-report, .market-section, .postgame, .v1-excerpt, .comparison, .report-head { min-width: 0; grid-template-columns: minmax(0, 1fr); overflow-wrap: anywhere; }
.analyst-report :where(section, div, details) { min-width: 0; }
.comparison h4 { margin: 0 0 8px; font-size: 15px; }
.metric-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(130px, 100%), 1fr)); gap: 8px; margin-top: 10px; }
.metric-grid > div { display: grid; gap: 5px; border: 1px solid var(--line); border-radius: var(--radius); padding: 12px; font-size: 13px; color: var(--text-2); }
.metric-grid strong { font-size: 21px; font-variant-numeric: tabular-nums; color: var(--text); }
.metric-grid .largest { border-color: var(--cyan); background: var(--cyan-soft); }
.metric-grid .largest span:last-child { color: var(--cyan); }

.analyst-report { container-type: inline-size; display: grid; gap: 18px; margin-top: 18px; }
.report-head { display: grid; gap: 8px; padding-bottom: 14px; border-bottom: 1px solid var(--line); }
.report-tags { display: flex; flex-wrap: wrap; gap: 8px; }
.report-head h3 { margin: 0; font-size: 20px; font-weight: 600; letter-spacing: .02em; }
.report-sub { margin: 0; color: var(--text-2); font-size: 13px; line-height: 1.8; }
.facts-line { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 8px 18px; margin: 4px 0 0; }
.facts-line div, .time-grid div, .detail-grid div { min-width: 0; }
.facts-line dt, .time-grid dt, .detail-grid dt { color: var(--text-3); font-size: 11px; letter-spacing: .08em; }
.facts-line dd, .time-grid dd, .detail-grid dd { margin: 2px 0 0; color: var(--text); font-size: 13px; overflow-wrap: anywhere; }
.reason-block { display: grid; gap: 8px; }
.time-panel { padding: 14px 16px; border: 1px solid var(--line); border-radius: var(--radius); background: var(--well); }
.section-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; margin-bottom: 10px; }
.section-head h4, .section-head h5, .market-section h5, .v1-excerpt h5, .subblock h6 { margin: 0; font-size: 14px; font-weight: 600; letter-spacing: .03em; }
.time-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px 18px; margin: 0; }
.report-note { margin: 0; font-size: 12px; line-height: 1.8; color: var(--text-2); }
.fold { margin-top: 10px; }
.fold summary { cursor: pointer; min-height: 36px; padding: 7px 0; color: var(--cyan); font-size: 13px; }
.fold summary:hover { color: var(--text); }
.market-section { padding-top: 16px; border-top: 1px solid var(--line); display: grid; gap: 12px; }
.market-section h4 { font-size: 16px; margin: 0; }
.reason-list, .plain-list { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; font-size: 13px; line-height: 1.7; }
.reason-list li { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: baseline; color: var(--text-2); }
.table-wrap { overflow-x: auto; border: 1px solid var(--line); border-radius: var(--radius); }
.track-table { min-width: 980px; }
.table { width: 100%; border-collapse: collapse; font-size: 13px; }
.table th { padding: 9px 12px; text-align: left; font-weight: 500; color: var(--text-3); white-space: nowrap; border-bottom: 1px solid var(--line-2); }
.table td { padding: 11px 12px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--line); color: var(--text); }
.table tr:last-child td { border-bottom: 0; }
.cell-sub { display: block; margin-top: 3px; font-size: 11px; color: var(--text-3); line-height: 1.6; font-weight: 400; }
.detail-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px 18px; margin: 0 0 10px; }
.subblock { display: grid; gap: 4px; margin-top: 10px; }
.v1-excerpt { padding: 12px 14px; border: 1px dashed var(--line-3); border-radius: var(--radius); display: grid; gap: 8px; }
.v1-excerpt h5 { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.postgame { padding: 12px 14px; border: 1px solid var(--line); border-radius: var(--radius); display: grid; gap: 8px; }
.score-line { margin: 0; font-size: 13px; line-height: 1.9; color: var(--text-2); }
.score-line strong { color: var(--text); font-size: 15px; }
.facts-fold { padding-top: 12px; border-top: 1px solid var(--line); }
.alert--info { border-left-color: var(--cyan); background: var(--cyan-soft); color: var(--text-2); }
@media (max-width: 700px) { .report-head h3 { font-size: 18px; } }
.table td { min-width: 90px; white-space: normal; overflow-wrap: break-word; }
.table td:last-child { min-width: 145px; }
@container (max-width: 760px) {
  .table-wrap { overflow: visible; }
  .table, .table tbody, .table tr { display: block; min-width: 0; }
  .table thead { position: absolute; clip-path: inset(50%); width: 1px; height: 1px; overflow: hidden; }
  .table tr + tr { border-top: 1px solid var(--line-2); }
  .table tr td { display: block; min-width: 0; padding: 7px 10px; line-height: 1.6; overflow-wrap: anywhere; }
  .table tr td::before { content: attr(data-label); color: var(--text-3); font-size: 12px; margin-right: 10px; }
  .table tr td .cell-sub { font-size: 12px; }
  .facts-line, .detail-grid, .time-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
