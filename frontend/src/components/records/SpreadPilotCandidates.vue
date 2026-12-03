<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'
import { traceOf } from '@/api/client'
import { freezeSpreadPilotGame, getSpreadPilotCandidates, saveSpreadPilotPlan } from '@/api/spreadPilot'
import EmptyState from '@/components/common/EmptyState.vue'
import TraceLink from '@/components/logs/TraceLink.vue'
import { clockTime, dateTime, signed, team } from '@/components/odds/format'
import { STATE_LABEL } from './labels'
import type { SpreadPilotCandidate, SpreadPilotCandidates } from '@/types/spreadPilot'

/** 锁定后要重新读台账，这一页的汇总才会更新。 */
const emit = defineEmits<{ changed: [] }>()

const PHASE_LABEL = { waiting: '还没到窗口', ready: '可锁定', blocked: '条件不齐', closed: '已过期', frozen: '已锁定' } as const
const PHASE_TONE = { waiting: 'tag--info', ready: 'tag--ok', blocked: 'tag--warn', closed: 'tag--warn', frozen: 'tag--info' } as const

const data = shallowRef<SpreadPilotCandidates | null>(null)
const loading = ref(true)
const error = ref<{ message: string; trace: string | null } | null>(null)
const busy = ref<string | null>(null)
const notice = ref<string | null>(null)
const events = computed(() => data.value?.events ?? [])

/** 阻挡原因可能有好几条，状态列只留第一条，其余用计数带过。 */
function blockedText(event: SpreadPilotCandidate) {
  const [first, ...rest] = event.blocked_text
  return rest.length ? `${first}（另有 ${rest.length} 项）` : first
}

async function load() {
  loading.value = true
  error.value = null
  try {
    data.value = await getSpreadPilotCandidates()
  } catch (cause) {
    data.value = null
    error.value = { message: cause instanceof Error ? cause.message : '无法读取试点候选。', trace: traceOf(cause) }
  } finally {
    loading.value = false
  }
}

async function freeze(event: SpreadPilotCandidate) {
  busy.value = event.event_id
  notice.value = null
  try {
    await freezeSpreadPilotGame(event.event_id)
    notice.value = `已锁定 ${team(event.away)[0]} vs ${team(event.home)[0]}，日志台账已写入。`
    emit('changed')
    await load()
  } catch (cause) {
    notice.value = cause instanceof Error ? cause.message : '锁定没有写成。'
  } finally {
    busy.value = null
  }
}

async function savePlan() {
  if (!data.value) return
  busy.value = 'plan'
  notice.value = null
  try {
    const plan = await saveSpreadPilotPlan(data.value.today)
    notice.value = `已保存 ${data.value.today} 的清单，共 ${plan.games.length} 场；之后锁定的场次才算正式样本。`
    emit('changed')
    await load()
  } catch (cause) {
    notice.value = cause instanceof Error ? cause.message : '清单没有保存。'
  } finally {
    busy.value = null
  }
}

function margin(value: number | null | undefined) {
  return value == null ? '—' : signed(value)
}

onMounted(load)
</script>

<template>
  <section class="panel panel-pad candidates" aria-labelledby="pilot-candidates-title" :aria-busy="loading">
    <div class="candidates-head">
      <div>
        <h2 id="pilot-candidates-title" class="section-title">今日候选 <small v-if="data">{{ events.length }} 场</small></h2>
        <p v-if="data" class="candidates-caption">
          今天（美东）{{ data.today }} · 盘口快照 {{ data.odds_day ?? '未保存' }} · 赛程快照 {{ data.season_day ?? '未保存' }}
        </p>
      </div>
      <div class="candidates-actions">
        <button type="button" class="btn" :disabled="loading || !data || busy !== null" @click="load">{{ loading ? '读取中…' : '刷新候选' }}</button>
        <button type="button" class="btn btn--primary" :disabled="!data || busy !== null" @click="savePlan">
          {{ busy === 'plan' ? '保存中…' : '保存今日清单' }}
        </button>
      </div>
    </div>

    <p v-if="notice" class="candidates-note" role="status">{{ notice }}</p>

    <EmptyState v-if="error" title="试点候选读取失败" tone="warn">
      <p role="alert">{{ error.message }} <TraceLink v-if="error.trace" :id="error.trace" /></p>
      <template #actions><button type="button" class="btn" @click="load">重试</button></template>
    </EmptyState>
    <p v-else-if="loading && !data" class="candidates-note" role="status">正在读最近一次盘口快照。</p>
    <template v-else-if="data">
      <p v-if="data.reasons_text.length" class="candidates-note">{{ data.reasons_text.join('；') }}</p>
      <p v-if="!data.plan_saved" class="alert alert--warn candidates-plan">
        今天还没保存清单。先点「保存今日清单」再锁定：清单外的记录不算正式样本，而且同一天锁定之后就补不回清单了。
      </p>
      <p v-if="data.odds_day && data.odds_day !== data.today" class="alert alert--warn candidates-stale">
        最近一次盘口快照是 {{ data.odds_day }} 的，还不是今天。先到<RouterLink to="/matches">比赛页</RouterLink>更新盘口，今天的候选才会出现。
      </p>
      <div v-if="events.length" class="table-wrap" tabindex="0" role="region" aria-label="今日候选表">
        <table class="table">
          <thead>
            <tr>
              <th scope="col">比赛 / 开赛时间</th>
              <th scope="col">锁定窗口</th>
              <th scope="col" class="right">主队盘口</th>
              <th scope="col" class="right">我们估的主队分差</th>
              <th scope="col">判断</th>
              <th scope="col">状态</th>
              <th scope="col"><span class="sr-only">动作</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="event in events" :key="event.event_id">
              <td>
                <strong>{{ team(event.away)[0] }} vs {{ team(event.home)[0] }}</strong>
                <small class="record-meta num">{{ dateTime(event.starts_at) }}</small>
              </td>
              <td>
                <template v-if="event.cutoff_at && event.lock_closes_at">
                  <span class="num">{{ clockTime(event.cutoff_at) }} – {{ clockTime(event.lock_closes_at) }}</span>
                  <small class="record-meta">开赛前 60–45 分钟</small>
                </template>
                <span v-else>—</span>
              </td>
              <td class="right num">{{ event.quote ? signed(event.quote.home_handicap) : '—' }}</td>
              <td class="right num">{{ margin(event.estimate?.home_margin) }}</td>
              <td>
                <span v-if="event.decision" class="tag" :class="event.decision.status === 'lean' ? 'tag--ok' : event.decision.status === 'pass' ? '' : 'tag--warn'">
                  {{ event.decision.status === 'lean' ? '有方向' : STATE_LABEL[event.decision.status === 'pass' ? 'pass' : 'insufficient'] }}
                </span>
                <span v-else>—</span>
                <small v-if="event.decision?.edge_home_points != null" class="record-meta num">与盘口差 {{ signed(event.decision.edge_home_points) }}</small>
              </td>
              <td>
                <span class="tag" :class="PHASE_TONE[event.phase]">{{ PHASE_LABEL[event.phase] }}</span>
                <small v-if="event.blocked_text.length" class="record-meta">{{ blockedText(event) }}</small>
              </td>
              <td>
                <button v-if="event.phase === 'ready'" type="button" class="btn btn--sm" :disabled="busy !== null"
                  :aria-label="`锁定 ${team(event.away)[0]} vs ${team(event.home)[0]}`"
                  @click="freeze(event)">{{ busy === event.event_id ? '写入中…' : '锁定' }}</button>
                <span v-else class="record-meta">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="candidates-note">
        最近保存的盘口快照里没有比赛。先到<RouterLink to="/matches">比赛页</RouterLink>手动更新盘口，再回来这里锁定。
      </p>
    </template>
  </section>
</template>

<style scoped>
.candidates { margin-bottom: 18px; }
.candidates-head { display: flex; gap: 12px; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; margin-bottom: 12px; }
.candidates-caption { margin: 4px 0 0; font-size: 12px; color: var(--text-3); }
.candidates-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.candidates-note { margin: 0 0 12px; font-size: 12px; line-height: 1.8; color: var(--text-3); }
.candidates-note a { color: var(--text-1); text-decoration: underline; text-underline-offset: 3px; }
.candidates-stale { margin: 0 0 12px; }
.candidates-plan { margin: 0 0 12px; }
.candidates-stale a { color: inherit; text-decoration: underline; text-underline-offset: 3px; }
.record-meta { display: block; margin-top: 4px; font-size: 11px; color: var(--text-3); }
</style>
