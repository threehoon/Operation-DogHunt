<script setup lang="ts">
import { computed } from 'vue'
import { caseRoles, type CandidateGroup } from '@/api/candidates'
import { reviewFields } from '@/api/review'

const props = defineProps<{ group: CandidateGroup }>()
const notes = ['fact_note', 'support', 'counterexample', 'unknowns'] as const
const support = computed(() => props.group.cases.filter(item => item.role === 'support').length)
</script>

<template>
  <details>
    <summary class="num">查看案例 · 支持 {{ support }} 场 · 反例 {{ group.sample_n - support }} 场 · 缺失 {{ group.unavailable }} 场</summary>
    <ul role="list">
      <li v-for="item in group.cases" :key="item.review_id">
        <header>
          <strong>{{ item.away_team }} vs {{ item.home_team }}</strong>
          <p>{{ item.game_date }}（美东） · 赛程第 {{ item.game_revision }} 版</p>
          <RouterLink class="link" target="_blank" rel="noopener"
            :aria-label="`查看比赛复盘 ${item.away_team} vs ${item.home_team} ${item.game_date}（新窗口）`"
            :to="{ path: '/statistics', query: { tab: 'review', game_id: item.game_id, game_revision: item.game_revision, market: group.market } }">查看比赛复盘 ↗</RouterLink>
        </header>
        <section aria-label="样本依据">
          <p><strong :class="{ missing: item.role === 'missing' }">{{ caseRoles[item.role] }}</strong> · {{ item.reason || '未提供原因' }}</p>
          <p>复盘第 {{ item.version }} 版 · {{ item.review_id }}</p>
          <p v-if="!item.evidence_ids.length">未引用判断</p>
          <p v-for="id in item.evidence_ids" :key="id">引用 {{ id }}</p>
          <details>
            <summary>人工备注（不计入证据）</summary>
            <dl>
              <template v-for="field in notes" :key="field">
                <dt>{{ reviewFields[field] }}</dt><dd>{{ item[field] || '—' }}</dd>
              </template>
            </dl>
          </details>
        </section>
      </li>
    </ul>
  </details>
</template>

<style scoped>
summary { cursor: pointer; padding-block: 8px; color: var(--cyan); }
ul, p, dl, dd { padding: 0; margin: 0; }
li { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); gap: 8px 20px; padding: 12px 0; border-top: 1px solid var(--line); }
strong { color: var(--text); }
.missing { color: var(--amber); }
dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 6px 12px; }
dd { white-space: pre-wrap; color: var(--text); }
.link { display: inline-block; padding-block: 6px; }
@media (max-width: 700px) {
  li { grid-template-columns: minmax(0, 1fr); }
  summary, .link { min-height: 44px; padding-block: 11px; }
}
</style>
