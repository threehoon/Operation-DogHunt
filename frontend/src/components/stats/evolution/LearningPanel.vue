<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'
import { getLearning, decide, markets, signed, points, percent, type Learning, type Experiment } from '@/api/learning'

const data = shallowRef<Learning>()
const error = ref('')
const busy = ref(false)
const period = ref('7')
const day = ref('')
const actor = ref('')
const reason = ref('')
const active = ref('')
const action = ref('')
const controller = new AbortController()
const report = computed(() => data.value?.reports.find(r => r.day === day.value))
const states:Record<string,string> = {validate:'验证中',holdout:'独立考试',pending:'待确认',active:'已批准',invalid:'证据变化，已停用',replaced:'已替代',rejected:'未采用',failed:'未通过',withdrawn:'已撤回'}
const actions:Record<string,string> = { approve:'确认启用', reject:'暂不采用', withdraw:'撤回修正' }
const ai:Record<string,string> = {reserved:'本日已预留一次调用',failed:'AI 未完成，保留数字报告',stale:'资料已修订，旧总结已失效'}
const stages = {validate:'验证',holdout:'独立考试'}
const windows = [['7','近 7 天'],['30','近 30 天'],['0','全部']]
const daily = computed(() => {
  if (!data.value) return []
  const after = Date.parse(data.value.today) - (Number(period.value)-1)*86400000
  return data.value.reports.filter(r=>r.finals && (period.value==='0'||Date.parse(r.day)>=after)).reverse()
})
function chart(key:keyof typeof markets) {
  const values = daily.value.flatMap(r=>r.markets[key].bias==null ? [] : [r.markets[key].bias])
  const limit = Math.max(1,...values.map(Math.abs))
  return values.map((v,i)=>[3+i*294/Math.max(1,values.length-1),28-24*v/limit].join(',')).join(' ')
}
const reviewing = computed(() => data.value?.experiments.filter(e=>['validate','holdout','pending'].includes(e.state)).length)
function choose(item:Experiment, key:string) {
  active.value = item.id
  action.value = key
  reason.value = ''
}
async function load(item?:Experiment) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (item) await decide(controller.signal,item,action.value,actor.value.trim(),reason.value.trim())
    active.value = ''
    data.value = await getLearning(controller.signal)
    if (!report.value) day.value = data.value.reports[0]?.day ?? ''
  } catch (e) {
    error.value = e instanceof Error ? e.message : '学习记录读取失败'
  } finally { busy.value = false }
}
onBeforeUnmount(()=>controller.abort())
void load()
</script>

<template>
  <section class="learning panel panel-pad" aria-label="每日学习" :aria-busy="busy">
    <header>
      <h2 class="section-title">每日学习</h2>
      <button class="btn btn--sm" :disabled="busy" @click="load()">刷新记录</button>
    </header>
    <p v-if="error" role="alert" class="alert alert--bad">{{ error }}</p>
    <p v-if="busy" role="status">核对学习记录中…</p>
    <template v-if="data">
      <p>自动复盘{{ data.enabled ? '已开启' : '未开启' }} · {{ data.enabled && data.fetch ? '自动查分' : '只读本机比分' }} · AI 总结{{ data.enabled && data.ai ? (data.ai_block ? '已暂停' : '已开启（美东每天最多 1 次）') : '未开启' }}</p>
      <p v-if="data.enabled && data.ai_block" class="note">{{ data.ai_block }}</p>
      <p v-if="!data.journal" class="notice">审核簿未连接。仍可积累案例，连接后才能登记试算和启用经验。</p>
      <h3>知识库增长</h3>
      <div class="grid counts">
        <div><b>{{ data.total }}</b> 比赛案例</div>
        <div><b>{{ reviewing }}</b> 候选经验</div>
        <div><b>{{ data.experiments.filter(e=>e.effective).length }}</b> 正在生效</div>
      </div>
      <header>
        <h3>每日学习报告</h3>
        <select v-if="data.reports.length" v-model="day" class="select" aria-label="美东比赛日">
          <option v-for="r in data.reports" :key="r.day" :value="r.day">{{ r.day }} 美东</option>
        </select>
      </header>
      <template v-if="report">
        <p>{{ report.complete ? '已核实' : '等待终场' }} · 已复盘 {{ report.finals }} / {{ report.games }} 场 · 取消或延期 {{ report.canceled }} 场 · 缺赛前记录 {{ report.missed }} 场</p>
        <p v-for="(label,key) in markets" :key="key">{{ label }} · 平均偏差 <strong>{{ signed(report.markets[key].bias) }}</strong> 分 · 高估 {{ report.markets[key].high }} 场，低估 {{ report.markets[key].low }} 场</p>
        <p class="note">{{ report.text || ai[report.ai ?? ''] || '暂无 AI 总结。' }}</p>
      </template>
      <p v-else>暂无复盘。首场赛前留档与终场匹配后，这里会显示当天的误差与反例。</p>
      <header><h3>预测偏差趋势</h3>
        <div class="buttons">
          <button v-for="[value,label] in windows" :key="value" class="btn btn--sm" :aria-pressed="period===value" @click="period=value">{{ label }}</button>
        </div>
      </header>
      <div class="grid metrics">
        <div v-for="(label,key) in markets" :key="key">
          <strong>{{ label }}</strong> · {{ data.trend[period][key].n }} 场
          <p><b>{{ signed(data.trend[period][key].bias) }}</b> 分　平均绝对误差 {{ points(data.trend[period][key].mae) }}</p>
          <svg v-if="daily.length>1 && chart(key)" viewBox="0 0 300 56" role="img" :aria-label="label+'逐日平均偏差，中线为零，上方高估、下方低估'">
            <path d="M0,28 H300" stroke="var(--line-3)" stroke-dasharray="3 3" />
            <polyline :points="chart(key)" fill="none" stroke="var(--cyan)" stroke-width="1.7" />
          </svg>
          <p v-if="daily.length>1">{{ daily[0].day.slice(5) }} → {{ daily[daily.length-1].day.slice(5) }} · 虚线为零，两图分别缩放</p>
          <p>命中 {{ percent(data.trend[period][key].hit) }} · 观望 {{ percent(data.trend[period][key].pass_rate) }} · 走盘 {{ data.trend[period][key].push }} 场</p>
        </div>
      </div>
      <p>偏差为正式预测减实际值，正数表示高估。只统计赛前 60 分钟档，观望与走盘不计命中率。</p>
      <h3>新旧策略对比 · 待确认升级</h3>
      <p v-if="!data.experiments.length">先积累至少 120 场、12 个比赛日。验证与独立考试均通过后才能启用。</p>
      <article v-for="item in data.experiments" :key="item.id">
        <header><strong>{{ item.title }}</strong><span class="notice">{{ item.effective ? '生效中' : item.state==='active' ? '已批准，当前未生效' : states[item.state] }}</span></header>
        <p>版本 {{ item.id.slice(0,8) }} · 支持 {{ item.support.length }} 场 · 反例 {{ item.counter.length }} 场</p>
        <template v-for="(title,key) in stages" :key="key">
          <div v-if="item.stages[key]" class="stage">
            <strong>{{ title }} · {{ item.stages[key]?.start }} 起</strong>　{{ item.stages[key]?.shared ?? 0 }} 场 / {{ item.stages[key]?.shared_days ?? 0 }} 天 · 覆盖 {{ percent(item.stages[key]?.coverage) }}
            <p>平均绝对误差　原始 {{ points(item.stages[key]?.base?.mae) }} → 试算 {{ points(item.stages[key]?.trial?.mae) }} · 较盘口改善 {{ signed(item.stages[key]?.gains?.market.points) }} 分</p>
            <p>命中 {{ percent(item.stages[key]?.current?.hit) }} → {{ percent(item.stages[key]?.trial?.hit) }} · 观望 {{ percent(item.stages[key]?.current?.pass_rate) }} → {{ percent(item.stages[key]?.trial?.pass_rate) }} · 走盘 {{ item.stages[key]?.current?.push ?? 0 }} → {{ item.stages[key]?.trial?.push ?? 0 }}</p>
            <details v-if="item.stages[key]?.evidence?.length">
              <summary>逐场对照 · 原始 / 试算 / 实际 / 盘口基准</summary>
              <div class="cases">
                <p v-for="r in item.stages[key]?.evidence" :key="r.game_id">{{ r.day }} · {{ r.away }} @ {{ r.home }}　{{ r.base }} / {{ r.trial }} / {{ r.actual }} / {{ r.line }}</p>
              </div>
            </details>
          </div>
        </template>
        <details><summary>查看证据与版本历史</summary>
          <p v-for="h in item.history" :key="h.at">{{ h.at.slice(0,10) }} · {{ states[h.state] }} · {{ h.actor }} · {{ h.reason }}</p>
          <div class="cases"><p v-for="r in [...item.support,...item.counter]" :key="r.game_id">{{ r.day }} · {{ r.away }} @ {{ r.home }} · 偏差 {{ signed(r.error) }} 分</p></div>
        </details>
        <div v-if="item.state==='pending'" class="buttons">
          <button class="btn btn--primary" :disabled="!data.journal || !data.enabled || busy" @click="choose(item,'approve')">确认启用</button>
          <button class="btn" :disabled="busy" @click="choose(item,'reject')">暂不采用</button>
        </div>
        <button v-if="item.state==='active'" class="btn" :disabled="busy" @click="choose(item,'withdraw')">撤回修正</button>
        <form v-if="active===item.id" @submit.prevent="load(item)">
          <label>审核人 <input v-model="actor" class="input" required maxlength="60"></label>
          <label>理由 <input v-model="reason" class="input" required maxlength="240"></label>
          <div class="buttons"><button class="btn btn--primary" :disabled="busy || !actor.trim() || !reason.trim()">提交 · {{ actions[action] }}</button>
          <button class="btn" type="button" @click="active=''">取消</button></div>
        </form>
      </article>
    </template>
  </section>
</template>

<style scoped>
.learning,article,form { display:grid; gap:10px; grid-template-columns:minmax(0,1fr); overflow-wrap:anywhere }
header,.buttons { display:flex; gap:8px; align-items:center; flex-wrap:wrap }
header { justify-content:space-between }
h3 { margin:8px 0 0; color:var(--text); font-size:14px }
p { margin:0 }
.grid { display:grid; gap:8px }
.grid>div,.stage { padding:12px; border-radius:8px; background:var(--well); border:1px solid var(--line) }
.counts { grid-template-columns:repeat(3,minmax(0,1fr)) }
.metrics { grid-template-columns:repeat(auto-fit,minmax(min(250px,100%),1fr)) }
b { color:var(--cyan); font-size:20px; margin-right:6px }
strong { color:var(--text) }
.notice { color:var(--amber) }
.note { white-space:pre-wrap; border-left:2px solid var(--cyan-line); padding-left:10px }
button[aria-pressed=true] { color:var(--cyan); border-color:var(--cyan-line); background:var(--cyan-soft) }
article { border-top:1px solid var(--line-2); padding:14px 0; justify-items:start }
summary { cursor:pointer; color:var(--cyan) }
svg { width:100%; max-height:90px }
.cases { max-height:180px; overflow:auto }
input,select { max-width:100%; width:auto }
@media(max-width:540px){ .counts b { display:block } .counts>div { padding:8px; font-size:12px } }
</style>
