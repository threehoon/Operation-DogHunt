<script setup lang="ts">
// 长期记忆：父块是目录，子块是具体条目。可以查看来源与有效期，修改、停用、确认、忘记（可撤销），并查看后台维护记录。
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { getMemory, getMemoryChild, mutateMemory } from '@/api/memory'
import type { MemoryMutation, MemoryTree } from '@/api/memory'
import EmptyState from '@/components/common/EmptyState.vue'
import { ACTION_LABEL, ACTION_TONE, recallable } from '@/components/memory/labels'
import MemoryInspector from '@/components/memory/MemoryInspector.vue'
import MemoryRack from '@/components/memory/MemoryRack.vue'
import { ago, dateTime } from '@/components/odds/format'
import { demoMemory } from '@/demo/memory'
import { now } from '@/stores/system'
import type { MaintenanceEntry, MemoryChild, MemoryParent } from '@/types/memory'

/** “忘记”之后多久内可以撤销。 */
const UNDO_MS = 8000

const parents = ref<MemoryParent[]>([])
const children = ref<MemoryChild[]>([])
const log = ref<MaintenanceEntry[]>([])
const selectedId = ref<string | null>(null)
const filter = ref<'all' | 'active' | 'candidate' | 'idle'>('all')
const search = ref('')
/** 刚刚被忘记、还能撤销的那一条，以及它原来的位置。 */
const forgotten = ref<{ child: MemoryChild; index: number } | null>(null)
let undoTimer = 0

const demo = ref(false)
const loading = ref(true)
const pending = ref(false)
const loadError = ref('')
const actionError = ref('')
const forgetDialog = ref<HTMLDialogElement | null>(null)
const forgetTarget = ref<MemoryChild | null>(null)
const rackRegion = ref<HTMLElement | null>(null)
let requestGeneration = 0
let detailGeneration = 0

function apply(data: MemoryTree): void {
  parents.value = data.parents
  children.value = data.children
  log.value = data.log
  if (!data.children.some((child) => child.id === selectedId.value)) {
    selectedId.value = data.children.find(recallable)?.id ?? data.children[0]?.id ?? null
  }
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : '记忆操作失败，请刷新后重试。'
}

async function load(): Promise<void> {
  const generation = ++requestGeneration
  loading.value = true
  loadError.value = ''
  try {
    const tree = await getMemory()
    if (generation === requestGeneration) apply(tree)
  } catch (error) {
    if (generation === requestGeneration) loadError.value = errorText(error)
  } finally {
    if (generation === requestGeneration) loading.value = false
  }
}

function switchMode(enabled: boolean): void {
  requestGeneration++
  detailGeneration++
  demo.value = enabled
  loadError.value = ''
  actionError.value = ''
  selectedId.value = null
  forgotten.value = null
  window.clearTimeout(undoTimer)
  if (enabled) {
    loading.value = false
    apply(demoMemory())
  } else {
    apply({ parents: [], children: [], log: [] })
    void load()
  }
}

async function selectChild(id: string): Promise<void> {
  selectedId.value = id
  actionError.value = ''
  if (demo.value || pending.value) return
  const generation = ++detailGeneration
  try {
    const child = await getMemoryChild(id)
    if (generation === detailGeneration && selectedId.value === id) replaceChild(child)
  } catch (error) {
    if (generation === detailGeneration) actionError.value = errorText(error)
  }
}

const selected = computed(() => children.value.find((child) => child.id === selectedId.value) ?? null)
type MemoryFilter = typeof filter.value

function matchesStatus(child: MemoryChild, status: MemoryFilter): boolean {
  const active = recallable(child)
  return status === 'all' || (status === 'active' && active) ||
    (status === 'candidate' && child.status === 'candidate') ||
    (status === 'idle' && !active && child.status !== 'candidate')
}

const counts = computed(() => ({
  all: children.value.length,
  active: children.value.filter((child) => matchesStatus(child, 'active')).length,
  candidate: children.value.filter((child) => matchesStatus(child, 'candidate')).length,
  idle: children.value.filter((child) => matchesStatus(child, 'idle')).length,
}))
const dimmed = computed(() => {
  const words = search.value.trim().toLowerCase()
  return new Set(children.value.filter((child) => {
    const inFilter = matchesStatus(child, filter.value)
    const inSearch = !words || `${child.id} ${child.title} ${child.body} ${child.source.label} ${child.scope}`.toLowerCase().includes(words)
    return !(inFilter && inSearch)
  }).map((child) => child.id))
})
const matched = computed(() => children.value.length - dimmed.value.size)

function replaceChild(child: MemoryChild, index = 0): void {
  const existing = children.value.findIndex((row) => row.id === child.id)
  children.value.splice(existing < 0 ? index : existing, existing < 0 ? 0 : 1, child)
}

function sampleMutation(child: MemoryChild, mutation: MemoryMutation): MemoryChild {
  const updatedAt = new Date().toISOString()
  switch (mutation.action) {
    case 'edit': return { ...child, title: mutation.title, body: mutation.body, version: child.version + 1, updatedAt }
    case 'confirm': return { ...child, status: 'active', kind: 'explicit', updatedAt }
    case 'disable': case 'forget': return { ...child, status: 'disabled', updatedAt }
    case 'restore': return { ...child, status: child.kind === 'inferred' ? 'candidate' : 'active', updatedAt }
  }
}

async function mutate(child: MemoryChild | null, mutation: MemoryMutation): Promise<void> {
  if (!child || pending.value) return
  pending.value = true
  detailGeneration++
  actionError.value = ''
  try {
    const updated = demo.value ? sampleMutation(child, mutation) : await mutateMemory(child.id, mutation)
    if (mutation.action === 'forget') {
      const index = children.value.findIndex((item) => item.id === child.id)
      if (index >= 0) children.value.splice(index, 1)
      selectedId.value = null
      forgotten.value = { child, index: Math.max(index, 0) }
      window.clearTimeout(undoTimer)
      undoTimer = window.setTimeout(() => { if (!pending.value) forgotten.value = null }, UNDO_MS)
      await nextTick()
      rackRegion.value?.focus()
    } else if (mutation.action === 'restore' && forgotten.value?.child.id === child.id) {
      const entry = forgotten.value
      window.clearTimeout(undoTimer)
      replaceChild(demo.value ? entry.child : updated, entry.index)
      selectedId.value = child.id
      forgotten.value = null
    } else {
      replaceChild(updated)
    }
    if (!demo.value) void load()
  } catch (error) {
    actionError.value = errorText(error)
  } finally {
    pending.value = false
  }
}

function save(body: string): void {
  const child = selected.value
  if (child) void mutate(child, { action: 'edit', title: child.title, body, version: child.version })
}

async function askForget(): Promise<void> {
  forgetTarget.value = selected.value
  await nextTick()
  const dialog = forgetDialog.value
  if (!dialog || dialog.open || !forgetTarget.value) return
  dialog.showModal()
  dialog.querySelector<HTMLElement>('[autofocus]')?.focus()
}

function confirmForget(): void {
  const target = forgetTarget.value
  forgetDialog.value?.close()
  void mutate(target, { action: 'forget' })
}

onMounted(() => void load())
onBeforeUnmount(() => {
  requestGeneration++
  detailGeneration++
  window.clearTimeout(undoTimer)
})
</script>

<template>
  <section class="page memory" aria-labelledby="memory-heading">
    <header class="page-head reveal">
      <div>
        <p class="overline"><b>05</b>机柜区</p>
        <h1 id="memory-heading" class="page-title">长期记忆</h1>
        <p class="page-sub">像一本有目录的笔记：父块组织主题，子块保存具体内容。</p>
      </div>
    </header>

    <aside v-if="demo" class="memory-notice panel" aria-label="演示数据说明">
      <span class="tag tag--warn">演示数据</span>
      <p>这些条目只用来试操作，不会写入本机记忆库。</p>
      <button type="button" class="btn btn--sm" :disabled="pending" @click="switchMode(false)">返回本机记忆</button>
    </aside>
    <p v-if="loading" class="memory-notice panel" role="status">正在读取本机记忆…</p>
    <aside v-if="loadError" class="memory-notice panel" role="alert">
      <p>{{ loadError }}</p>
      <button type="button" class="btn btn--sm" :disabled="pending" @click="load">重试</button>
      <button type="button" class="btn btn--sm btn--amber" :disabled="pending" @click="switchMode(true)">查看演示数据</button>
    </aside>
    <p v-if="actionError" class="memory-notice panel" role="alert">{{ actionError }}</p>
    <EmptyState v-if="!loading && !loadError && !children.length" title="还没有长期记忆">
      <p v-if="!demo">本机库暂时没有可见条目。聊天后的自动提取默认关闭；只有开启并成功保存后，新条目才会出现在这里。</p>
      <p v-else>演示条目已全部移除。返回本机记忆再进入演示，就能重新载入。</p>
      <template v-if="!demo" #actions>
        <button type="button" class="btn" :disabled="pending" @click="load">刷新本机记忆</button>
        <button type="button" class="btn btn--amber" :disabled="pending" @click="switchMode(true)">查看演示数据</button>
      </template>
    </EmptyState>

    <template v-if="parents.length">
      <div class="toolbar reveal" style="--i: 1">
        <div class="seg" role="group" aria-label="按状态筛选">
          <button v-for="option in [['all', '全部'], ['active', '生效中'], ['candidate', '候选'], ['idle', '不再召回']] as const" :key="option[0]" type="button" :aria-pressed="filter === option[0]" @click="filter = option[0]">{{ option[1] }}<span class="seg-count">{{ counts[option[0]] }}</span></button>
        </div>
        <input v-model="search" class="input search" type="search" placeholder="搜索记住的内容、来源或适用范围" aria-label="搜索记忆" />
        <span class="toolbar-count num" role="status">{{ parents.length }} 个父块 · {{ matched }} / {{ children.length }} 条子块</span>
        <button v-if="!demo && children.length" type="button" class="btn btn--sm" :disabled="loading || pending" @click="load">刷新</button>
      </div>

      <div ref="rackRegion" class="racks reveal" style="--i: 2" tabindex="-1" role="region" aria-label="记忆机柜">
        <MemoryRack v-for="(parent, index) in parents" :key="parent.id" :parent="parent" :index="index" :children="children.filter((child) => child.parentId === parent.id)" :selected="selectedId" :dimmed="dimmed" @select="selectChild" />
      </div>

      <div class="detail reveal" style="--i: 3">
        <MemoryInspector
          v-if="selected"
          :child="selected"
          :parent="parents.find((parent) => parent.id === selected!.parentId)"
          :successor="children.find((child) => child.id === selected!.supersededBy)"
          :predecessors="children.filter((child) => child.supersededBy === selected!.id)"
          :busy="pending || loading"
          @save="save"
          @status="mutate(selected, { action: $event === 'disabled' ? 'disable' : 'restore' })"
          @confirm="mutate(selected, { action: 'confirm' })"
          @forget="askForget"
          @jump="selectChild"
        />
        <div v-else class="detail-none panel"><p>在上面的机柜里点一条子块，查看它的内容、来源和有效期。</p></div>

        <article class="panel panel-pad log" aria-labelledby="log-heading">
          <h2 id="log-heading" class="section-title">维护记录<small>后台整理的动作，不是你的发言</small></h2>
          <ol>
            <li v-for="entry in log" :key="entry.id">
              <div class="log-head"><span class="tag" :class="ACTION_TONE[entry.action]">{{ ACTION_LABEL[entry.action] }}</span><time :datetime="entry.time" :title="dateTime(entry.time)">{{ ago(entry.time, now) }}</time></div>
              <p>{{ entry.detail }}</p>
              <div class="log-blocks">
                <template v-for="id in entry.blockIds" :key="id">
                  <button v-if="children.some((child) => child.id === id)" type="button" class="log-block" @click="selectedId = id">{{ id }}</button>
                  <span v-else class="log-block gone">{{ id }} 已忘记</span>
                </template>
              </div>
            </li>
          </ol>
        </article>
      </div>

      <ul class="notes">
        <li>只有“生效中”的子块会在回答时被取出来用。从单次行为推断出的偏好先作为候选，不会直接当成确定要求。</li>
        <li>有时效的内容（某场比赛的假设、待核实问题）到期后不再作为当前情况使用；盘口和伤病不靠长期记忆缓存。</li>
        <li>正式预测、盘口快照和结算记录独立保存，记忆的整理和忘记不会改写它们。访问密钥不会进入记忆。</li>
      </ul>
    </template>

    <dialog ref="forgetDialog" class="forget-dialog panel" aria-labelledby="forget-heading">
      <div v-if="forgetTarget">
        <h2 id="forget-heading" class="section-title">忘记这条记忆？</h2>
        <p>「{{ forgetTarget.title }}」将从列表隐藏，也不会用于以后的回答。原聊天存档不会删除。</p>
        <form method="dialog" class="memory-dialog-actions">
          <button type="submit" class="btn" autofocus>取消</button>
          <button type="button" class="btn forget-confirm" @click="confirmForget">确认忘记</button>
        </form>
      </div>
    </dialog>
    <div v-if="forgotten" class="toast">
      <span role="status">已忘记「{{ forgotten.child.title }}」。</span>
      <button type="button" class="btn btn--sm btn--primary" :disabled="pending" @click="mutate(forgotten.child, { action: 'restore' })">撤销</button>
    </div>
  </section>
</template>

<style scoped>
.memory-notice { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin: 0 0 18px; padding: 12px 16px; }
.memory-notice p { flex: 1 0 min(100%, 14rem); margin: 0; }
.forget-dialog { color: var(--text); background: var(--panel-solid); width: min(28rem, calc(100% - 32px)); padding: 22px; }
.forget-dialog::backdrop { background: var(--well); opacity: .78; }
.memory-dialog-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.forget-confirm { color: var(--red); border-color: var(--red); }
.toolbar { display: flex; align-items: center; gap: 10px 12px; flex-wrap: wrap; margin-bottom: 18px; }
.search { flex: 1 1 240px; max-width: 380px; }
.toolbar-count { margin-left: auto; font-size: 12px; color: var(--text-3); white-space: nowrap; }
.racks { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-bottom: 16px; }
.detail { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr); gap: 16px; align-items: start; }
.detail-none { display: grid; place-items: center; min-height: 220px; padding: 24px; border-style: dashed; font-size: 13px; text-align: center; color: var(--text-3); }
.detail-none p { margin: 0; }

/* 维护记录：一条竖线串起来的时间顺序。 */
.log ol { display: grid; gap: 0; margin: 16px 0 0; padding: 0; list-style: none; }
.log li { position: relative; padding: 0 0 18px 20px; border-left: 1px solid var(--line-2); }
.log li:last-child { padding-bottom: 0; }
.log li::before { content: ''; position: absolute; left: -3px; top: 8px; width: 5px; height: 5px; background: var(--text-3); }
.log-head { display: flex; align-items: center; gap: 10px; }
.log-head time { font-size: 12px; color: var(--text-3); }
.log p { margin: 7px 0 8px; font-size: 13px; line-height: 1.75; color: var(--text-2); }
.log-blocks { display: flex; gap: 6px; flex-wrap: wrap; }
.log-block { padding: 1px 8px; border: 1px solid var(--line-2); border-radius: var(--radius); background: transparent; font-family: var(--font-mono); font-size: 11px; color: var(--text-2); transition: color .14s, border-color .14s; }
button.log-block:hover { border-color: var(--cyan-line); color: var(--cyan); }
.log-block.gone { border-style: dashed; font-family: inherit; color: var(--text-3); }

.notes { display: grid; gap: 6px; margin: 28px 0 0; padding: 16px 0 0 18px; border-top: 1px solid var(--line); font-size: 12px; line-height: 1.8; color: var(--text-3); }

.toast { position: fixed; left: 50%; bottom: 28px; z-index: 60; display: flex; align-items: center; gap: 16px; max-width: calc(100vw - 32px); padding: 9px 9px 9px 18px; border: 1px solid var(--line-3); border-radius: var(--radius-lg); background: var(--panel-solid); box-shadow: var(--shadow-panel); font-size: 13px; transform: translateX(-50%); }
.toast-enter-active, .toast-leave-active { transition: opacity .18s ease; }
.toast-enter-from, .toast-leave-to { opacity: 0; }

@media (max-width: 1300px) {
  .racks { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 1000px) {
  .detail { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 700px) {
  .racks { grid-template-columns: minmax(0, 1fr); }
  .toolbar-count { margin-left: 0; }
  .toast { bottom: calc(76px + env(safe-area-inset-bottom, 0px)); }
}
</style>
