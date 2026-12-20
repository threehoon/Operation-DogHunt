import { ref, watch } from 'vue'

export type Selection = { event_id: string; bookmaker_key: string; label: string }
const key = 'doghunt:selection:v1'

export function validSelection(value: unknown): value is Selection {
  if (!value || typeof value !== 'object') return false
  return ['event_id', 'bookmaker_key', 'label'].every(field => {
    const text = (value as Record<string, unknown>)[field]
    return typeof text === 'string' && !!text.trim() && text.length <= (field === 'label' ? 600 : 200)
  })
}

function read(): Selection | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? 'null')
    return validSelection(value) ? value : null
  } catch { return null }
}

// 仅记本标签页的选择，不缓存报价。
export const oddsSelection = ref<Selection | null>(read())
watch(oddsSelection, value => {
  try {
    if (value) sessionStorage.setItem(key, JSON.stringify(value))
    else sessionStorage.removeItem(key)
  } catch { /* 禁用存储时仍可在当前页选场。 */ }
}, { flush: 'sync' })

export const sampleChatRequested = ref(false)
