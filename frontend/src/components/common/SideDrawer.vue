<script setup lang="ts">
// 侧边抽屉：从右侧滑出的详情面板。打开时把焦点关在面板里，Esc 或点击遮罩关闭，关闭后把焦点还给原来的按钮。
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'

const open = defineModel<boolean>('open', { required: true })
const props = defineProps<{
  label: string
  wide?: boolean
  dismissLocked?: boolean
  focusClose?: boolean
}>()
const emit = defineEmits<{ returned: [restored: boolean] }>()

const panel = ref<HTMLElement | null>(null)
const close = ref<HTMLButtonElement | null>(null)
let returnFocus: HTMLElement | null = null
let originalOverflow = ''

function dismiss() {
  if (!props.dismissLocked) open.value = false
}

function focusable(): HTMLElement[] {
  return Array.from(panel.value?.querySelectorAll<HTMLElement>('a[href], button, select, input, textarea, [tabindex="0"]') ?? [])
    .filter(node => node.tabIndex >= 0 && !node.matches(':disabled') && node.getClientRects().length > 0)
}

/** Tab 走到头时绕回另一头，不让焦点落到遮罩后面的页面上。 */
function onTab(event: KeyboardEvent): void {
  const items = focusable()
  if (!items.length) {
    event.preventDefault()
    return
  }
  const first = items[0]
  const last = items[items.length - 1]
  const outside = !panel.value?.contains(document.activeElement)
  if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.value || outside)) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (document.activeElement === last || outside)) {
    event.preventDefault()
    first.focus()
  }
}

function unlockScroll() {
  document.documentElement.style.overflow = originalOverflow
}

watch(open, async (value, previous) => {
  if (value) {
    originalOverflow = document.documentElement.style.overflow
    document.documentElement.style.overflow = 'hidden'
    returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    await nextTick()
    if (open.value) (props.focusClose ? close.value : panel.value)?.focus()
  } else if (previous) {
    unlockScroll()
    // A list refresh can remove the opening button while the drawer is open.
    if (returnFocus?.isConnected) returnFocus.focus()
    emit('returned', returnFocus !== null && document.activeElement === returnFocus)
    returnFocus = null
  }
}, { immediate: true })

onBeforeUnmount(() => { if (open.value) unlockScroll() })
</script>

<template>
  <Teleport to="body">
    <Transition name="drawer">
      <div v-if="open" class="drawer-layer" @mousedown.self="dismiss">
        <section ref="panel" class="drawer" :class="{ wide, 'drawer--workflow': focusClose }" role="dialog" aria-modal="true" :aria-label="label" tabindex="-1" @keydown.esc.stop="dismiss" @keydown.tab="onTab">
          <header class="drawer-head">
            <div class="drawer-title"><slot name="title" /></div>
            <button ref="close" type="button" class="icon-btn" aria-label="关闭" :aria-disabled="dismissLocked || undefined" @click="dismiss">
              <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M3 3l10 10M13 3L3 13" /></svg>
            </button>
          </header>
          <div class="drawer-body"><slot /></div>
          <footer v-if="$slots.footer" class="drawer-foot"><slot name="footer" /></footer>
        </section>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.drawer-layer { position: fixed; inset: 0; z-index: 70; display: flex; justify-content: flex-end; background: rgba(2, 4, 6, .66); }
.drawer { display: flex; flex-direction: column; width: 560px; max-width: 100%; height: 100%; border-left: 1px solid var(--line-2); background: var(--panel-solid); box-shadow: -24px 0 60px rgba(0, 0, 0, .5); outline: 0; }
.drawer.wide { width: 680px; }
.drawer-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding: 22px 22px 18px 26px; border-bottom: 1px solid var(--line); }
.drawer-title { min-width: 0; }
.drawer-body { flex: 1; min-height: 0; padding: 22px 26px 28px; overflow-y: auto; }
.drawer-foot { display: flex; align-items: center; justify-content: flex-end; gap: 10px; padding: 14px 26px calc(14px + env(safe-area-inset-bottom, 0px)); border-top: 1px solid var(--line); background: var(--bg-0); }

.drawer-enter-active { transition: opacity .18s ease; }
.drawer-enter-active .drawer { transition: transform .24s var(--ease-out); }
.drawer-leave-active { transition: opacity .14s ease; }
.drawer-leave-active .drawer { transition: transform .14s ease-in; }
.drawer-enter-from, .drawer-leave-to { opacity: 0; }
.drawer-enter-from .drawer, .drawer-leave-to .drawer { transform: translateX(24px); }
@media (max-width: 700px) {
  .drawer-head { padding: 18px 14px 14px 18px; }
  .drawer-body { padding: 18px 18px 24px; }
  .drawer-foot { padding-left: 18px; padding-right: 18px; }
  .drawer--workflow .drawer-head .icon-btn { flex: 0 0 44px; width: 44px; height: 44px; }
  .drawer--workflow .drawer-foot :slotted(.btn) { min-height: 44px; }
}
@media (prefers-reduced-motion: reduce) {
  .drawer-enter-active, .drawer-leave-active, .drawer-enter-active .drawer, .drawer-leave-active .drawer { transition: none; }
}
</style>
