<script setup lang="ts">
import { computed } from 'vue'
import { dateTime, nbaTeams } from '@/components/odds/format'
import { fieldChoices, fieldLabel, matchupTime, wagerMatch } from './wagerDisplay'
import type { InputError, TradeDraft } from './wagerDisplay'
import type { WagerBoard, WagerCandidate, WagerField, WagerGame } from '@/types/wagers'

const trade = defineModel<TradeDraft>('trade', { required: true })
const day = defineModel<string>('day', { required: true })
const gameRef = defineModel<string>('gameRef', { required: true })
const away = defineModel<string>('away', { required: true })
const home = defineModel<string>('home', { required: true })
const props = defineProps<{
  source: 'saved' | 'board' | 'schedule' | 'manual'
  saved?: WagerGame
  games: WagerCandidate[]
  scheduleState: 'loading' | 'available' | 'empty' | 'unavailable' | 'error' | 'idle'
  board: WagerBoard | null
  boardState: 'loading' | 'available' | 'empty' | 'unavailable' | 'error' | 'idle'
  errors: InputError
}>()
const emit = defineEmits<{
  source: [value: 'saved' | 'board' | 'schedule' | 'manual']
  retry: []
  clearError: [field: keyof InputError]
}>()
const fields = ['market', 'selection', 'line', 'odds', 'stake', 'currency'] as const satisfies readonly WagerField[]
const errorId = (field: keyof InputError, fallback?: string) => props.errors[field] ? `wager-error-${field}` : fallback
const sourceButtons = [
  { value: 'board', label: '比赛与盘口' },
  { value: 'schedule', label: '已存赛程' },
  { value: 'manual', label: '手动录入' },
] as const
const boardCount = computed(() => props.board?.games.length ?? 0)
const picked = computed(() => props.board?.games.find(candidate => candidate.game_ref === gameRef.value))
// 直接读选择框的值，不依赖 v-model 与 @change 的触发顺序。
const pickBoard = (event: Event) => {
  const value = (event.target as HTMLSelectElement).value
  const candidate = props.board?.games.find(game => game.game_ref === value)
  if (candidate) day.value = candidate.game_date
  emit('clearError', 'game_ref')
  emit('clearError', 'game_date')
}
</script>

<template>
  <div class="wager-fields">
    <fieldset class="field-block">
      <legend class="section-title">比赛</legend>
      <template v-if="source === 'saved' && saved">
        <p class="game-summary"><strong>{{ wagerMatch(saved) }}</strong><br /><span class="text-2 num">{{ saved.game_date }}（美东） · {{ matchupTime(saved) }}</span></p>
        <div class="field-actions"><button type="button" class="btn" @click="emit('source', 'schedule')">更换比赛</button><button type="button" class="btn" @click="emit('source', 'manual')">手动录入比赛</button></div>
      </template>
      <template v-else>
        <div class="seg" role="group" aria-label="比赛来源">
          <button v-for="option in sourceButtons" :key="option.value" type="button" :aria-pressed="source === option.value" @click="emit('source', option.value)">
            {{ option.label }}<span v-if="option.value === 'board' && boardCount" class="seg-count">{{ boardCount }}</span>
          </button>
        </div>
        <template v-if="source === 'board'">
          <div v-if="boardState === 'available'" class="form-item">
            <label for="wager-game_ref">选择比赛</label>
            <select id="wager-game_ref" v-model="gameRef" class="select" required :aria-invalid="!!errors.game_ref || undefined" :aria-describedby="errorId('game_ref')" @change="pickBoard">
              <option disabled value="">请选择客队 vs 主队</option>
              <option v-for="candidate in board?.games ?? []" :key="candidate.game_ref" :value="candidate.game_ref">{{ wagerMatch(candidate) }} · {{ matchupTime(candidate) }} · 美东 {{ candidate.game_date }}</option>
            </select>
            <small v-if="errors.game_ref" id="wager-error-game_ref" class="field-error">{{ errors.game_ref }}</small>
            <small v-if="picked" class="field-note num">比赛日（美东）：{{ picked.game_date }} · {{ matchupTime(picked) }}</small>
          </div>
          <p v-else-if="boardState === 'loading' || boardState === 'idle'" class="field-note" role="status">正在读取盘口…</p>
          <template v-else>
            <p class="field-note" role="status">
              <template v-if="boardState === 'empty'">还没有已开盘的比赛，先到「比赛与盘口」更新盘口。</template>
              <template v-else-if="boardState === 'unavailable'">还没有保存的盘口数据，先到「比赛与盘口」更新一次。</template>
              <template v-else>盘口读取失败，请重试；也可以从已存赛程或手动录入比赛。</template>
            </p>
            <small v-if="errors.game_ref" id="wager-error-game_ref" class="field-error">{{ errors.game_ref }}</small>
          </template>
          <p v-if="board?.stale && board.fetched_at" class="field-note num" role="status">盘口快照更新于 {{ dateTime(board.fetched_at) }}，已超过 15 分钟，不能按这场保存；先更新盘口，或改用已存赛程、手动录入</p>
        </template>
        <template v-else>
          <label class="form-item" for="wager-game_date">比赛日（美东）
            <input id="wager-game_date" v-model="day" type="date" class="input num" required :aria-invalid="!!errors.game_date || undefined" :aria-describedby="errorId('game_date')" @input="emit('clearError', 'game_date')" />
            <small v-if="errors.game_date" id="wager-error-game_date" class="field-error">{{ errors.game_date }}</small>
          </label>
          <template v-if="source === 'schedule'">
            <div class="form-item">
              <label for="wager-game_ref">选择比赛</label>
              <select id="wager-game_ref" v-model="gameRef" class="select" required :aria-disabled="scheduleState !== 'available' || undefined" :aria-invalid="!!errors.game_ref || undefined" :aria-describedby="errorId('game_ref')" @change="emit('clearError', 'game_ref')">
                <option disabled value="">请选择客队 vs 主队</option>
                <option v-for="candidate in games" :key="candidate.game_ref" :value="candidate.game_ref">{{ wagerMatch(candidate) }} · {{ matchupTime(candidate) }}</option>
              </select>
              <small v-if="errors.game_ref" id="wager-error-game_ref" class="field-error">{{ errors.game_ref }}</small>
            </div>
            <p v-if="scheduleState === 'loading'" class="field-note" role="status">正在读取赛程…</p>
            <p v-else-if="scheduleState === 'empty' || scheduleState === 'unavailable'" class="field-note" role="status">这一天暂无已保存赛程</p>
            <p v-else-if="scheduleState === 'error'" class="field-error" role="alert">赛程读取失败</p>
          </template>
          <div v-else class="team-fields">
            <label class="form-item" for="wager-away_team">客队
              <select id="wager-away_team" v-model="away" class="select" required :aria-invalid="!!errors.away_team || undefined" :aria-describedby="errorId('away_team')" @change="emit('clearError', 'away_team'); emit('clearError', 'home_team')">
                <option disabled value="">请选择客队</option>
                <option v-for="team in nbaTeams" :key="team.code" :value="team.code">{{ team.code }} · {{ team.label }}</option>
              </select>
              <small v-if="errors.away_team" id="wager-error-away_team" class="field-error">{{ errors.away_team }}</small>
            </label>
            <label class="form-item" for="wager-home_team">主队
              <select id="wager-home_team" v-model="home" class="select" required :aria-invalid="!!errors.home_team || undefined" :aria-describedby="errorId('home_team')" @change="emit('clearError', 'home_team')">
                <option disabled value="">请选择主队</option>
                <option v-for="team in nbaTeams" :key="team.code" :value="team.code">{{ team.code }} · {{ team.label }}</option>
              </select>
              <small v-if="errors.home_team" id="wager-error-home_team" class="field-error">{{ errors.home_team }}</small>
            </label>
          </div>
          <div class="field-actions">
            <button v-if="source === 'schedule' && scheduleState === 'error'" type="button" class="btn" @click="emit('retry')">重试读取赛程</button>
            <button v-if="source === 'schedule'" type="button" class="btn" @click="emit('source', 'manual')">手动录入比赛</button>
            <button v-else type="button" class="btn" @click="emit('source', 'schedule')">从赛程选择比赛</button>
            <button v-if="saved" type="button" class="btn" @click="emit('source', 'saved')">保留原比赛</button>
          </div>
        </template>
        <div v-if="source === 'board'" class="field-actions">
          <button v-if="boardState === 'error'" type="button" class="btn" @click="emit('retry')">重试读取盘口</button>
          <button v-if="boardState !== 'available'" type="button" class="btn" @click="emit('source', 'schedule')">改用已存赛程</button>
          <button v-if="saved" type="button" class="btn" @click="emit('source', 'saved')">保留原比赛</button>
        </div>
      </template>
    </fieldset>
    <fieldset class="field-block">
      <legend class="section-title">成交信息（选填）</legend>
      <div class="trade-fields">
        <div v-for="field in fields" :key="field" class="form-item">
          <label :for="`wager-${field}`">{{ fieldLabel[field] }}</label>
          <input :id="`wager-${field}`" v-model="trade[field]" class="input" :class="{ num: field === 'line' || field === 'odds' || field === 'stake' }" type="text" :inputmode="field === 'stake' ? 'decimal' : undefined" :spellcheck="field === 'currency' ? false : undefined" :aria-invalid="!!errors[field] || undefined" :aria-describedby="errorId(field, field === 'currency' ? 'wager-currency-hint' : undefined)" @input="emit('clearError', field)" />
          <small v-if="field === 'currency'" id="wager-currency-hint" class="field-note">三个大写英文字母</small>
          <small v-if="errors[field]" :id="`wager-error-${field}`" class="field-error">{{ errors[field] }}</small>
        </div>
        <div v-for="(options, key) in fieldChoices" :key="key" class="form-item">
          <label :for="`wager-${key}`">{{ fieldLabel[key] }}</label>
          <select :id="`wager-${key}`" v-model="trade[key]" class="select" :aria-invalid="!!errors[key]" :aria-describedby="errorId(key)" @change="emit('clearError', key); emit('clearError', 'side')">
            <option value="">未指定</option>
            <option v-for="(label, value) in options" :key="value" :value="value">{{ label }}</option>
          </select>
          <small v-if="key === 'amount_basis' && !trade.amount_basis" class="field-note">未指定时不按赔率推算风险额。</small>
          <small v-if="errors[key]" :id="`wager-error-${key}`" class="field-error">{{ errors[key] }}</small>
        </div>
        <label class="form-item">成交时间（北京）
          <input id="wager-placed_at" v-model="trade.placed_at" class="input num" type="datetime-local" step="any" :aria-invalid="!!errors.placed_at" :aria-describedby="errorId('placed_at')" @input="emit('clearError', 'placed_at')" />
          <small v-if="errors.placed_at" id="wager-error-placed_at" class="field-error">{{ errors.placed_at }}</small>
        </label>
        <label class="form-item">参考判断 ID
          <input id="wager-prediction_id" v-model.trim="trade.prediction_id" class="input" type="text" :aria-invalid="!!errors.prediction_id" :aria-describedby="errorId('prediction_id')" @input="emit('clearError', 'prediction_id')" />
          <small v-if="errors.prediction_id" id="wager-error-prediction_id" class="field-error">{{ errors.prediction_id }}</small>
        </label>
      </div>
    </fieldset>
    <div class="form-item">
      <label for="wager-notes">备注（选填）</label>
      <textarea id="wager-notes" v-model="trade.notes" class="input" rows="3" :aria-invalid="!!errors.notes || undefined" :aria-describedby="errorId('notes')" @input="emit('clearError', 'notes')" />
      <small v-if="errors.notes" id="wager-error-notes" class="field-error">{{ errors.notes }}</small>
    </div>
  </div>
</template>

<style scoped>
.wager-fields, .field-block, .form-item { display: grid; gap: 8px; min-width: 0; }
.wager-fields { gap: 22px; }
.field-block { margin: 0; padding: 0; border: 0; }
.field-block legend { padding: 0; margin-bottom: 12px; }
.form-item { align-content: start; font-size: 13px; color: var(--text-2); }
.form-item :is(.input, .select) { width: 100%; min-width: 0; min-height: 36px; }
.form-item textarea.input { min-height: 88px; padding-block: 8px; resize: vertical; }
.form-item [aria-invalid='true'] { border-color: var(--red); }
.trade-fields, .team-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.field-error, .field-note, .game-summary { margin: 0; overflow-wrap: anywhere; }
.field-error { color: var(--red); font-size: 12px; }
.field-note { color: var(--text-2); font-size: 12px; }
.game-summary { font-size: 13px; line-height: 1.7; }
.field-actions { display: flex; gap: 8px; flex-wrap: wrap; }
@media (max-width: 700px) {
  .trade-fields, .team-fields { grid-template-columns: minmax(0, 1fr); }
  .form-item :is(.input, .select) { min-height: 44px; font-size: 16px; }
}
</style>
