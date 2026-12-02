<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { getJson, postJson, TraceError } from '@/api/client'

const endpoint = '/model/settings'
const protocols = {
  responses: 'OpenAI Responses',
  chat_completions: 'OpenAI Chat Completions',
  anthropic_messages: 'Anthropic Messages',
} as const

type Protocol = keyof typeof protocols
type Profile = { id: string; label: string; provider: string; base_url: string; protocol: Protocol; model: string }
type Settings = { active_id: string | null; fallback: { model: string | null; configured: boolean }; profiles: Profile[] }
type Action =
  | ({ action: 'save'; id?: string; api_key?: string } & Omit<Profile, 'id'>)
  | { action: 'activate'; id: string | null }
  | { action: 'delete'; id: string }
type Preset = { id: string; name: string; mark: string; note: string; baseUrl?: string; protocol?: Protocol }

const providerGroups: { name: string; tone: string; presets: Preset[] }[] = [
  { name: '模型服务商', tone: 'cyan', presets: [
    { id: 'openai', name: 'OpenAI', mark: 'OA', note: 'GPT', baseUrl: 'https://api.openai.com/v1', protocol: 'responses' },
    { id: 'anthropic', name: 'Anthropic', mark: 'A', note: 'Claude', baseUrl: 'https://api.anthropic.com/v1', protocol: 'anthropic_messages' },
    { id: 'gemini', name: 'Google Gemini', mark: 'G', note: 'Gemini API · OpenAI 兼容', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai', protocol: 'chat_completions' },
    { id: 'xai', name: 'Grok / xAI', mark: 'X', note: 'Grok', baseUrl: 'https://api.x.ai/v1', protocol: 'chat_completions' },
    { id: 'deepseek', name: 'DeepSeek', mark: 'DS', note: 'DeepSeek API', baseUrl: 'https://api.deepseek.com', protocol: 'chat_completions' },
    { id: 'kimi', name: 'Kimi', mark: 'K', note: '月之暗面 · 中国站', baseUrl: 'https://api.moonshot.cn/v1', protocol: 'chat_completions' },
    { id: 'glm', name: '智谱 GLM', mark: 'Z', note: '智谱 AI 开放平台', baseUrl: 'https://open.bigmodel.cn/api/paas/v4', protocol: 'chat_completions' },
    { id: 'minimax', name: 'MiniMax', mark: 'M', note: 'MiniMax · 国际站', baseUrl: 'https://api.minimax.io/v1', protocol: 'chat_completions' },
  ] },
  { name: '云平台与模型聚合', tone: 'violet', presets: [
    { id: 'groq', name: 'Groq', mark: 'GQ', note: 'GroqCloud', baseUrl: 'https://api.groq.com/openai/v1', protocol: 'chat_completions' },
    { id: 'openrouter', name: 'OpenRouter', mark: 'OR', note: '多模型聚合', baseUrl: 'https://openrouter.ai/api/v1', protocol: 'chat_completions' },
    { id: 'siliconflow', name: '硅基流动', mark: 'SF', note: 'SiliconFlow · 中国站', baseUrl: 'https://api.siliconflow.cn/v1', protocol: 'chat_completions' },
    { id: 'aliyun', name: '阿里云百炼', mark: '云', note: '按工作空间填写地址', protocol: 'chat_completions' },
  ] },
  { name: '中转与自定义', tone: 'amber', presets: [
    { id: 'link42', name: 'LINK42', mark: '42', note: '按服务商提供的信息填写' },
    { id: 'custom', name: '自定义', mark: '+', note: '手动填写兼容接口' },
  ] },
]

const providerNames = new Map(providerGroups.flatMap(group => group.presets.map(preset => [preset.id, preset.name])))
const emit = defineEmits<{ changed: [] }>()
const settings = ref<Settings | null>(null)
const loading = ref(true)
const pending = ref<Action['action'] | null>(null)
const loadError = ref('')
const actionError = ref('')
const dialogError = ref('')
const notice = ref('')
const current = computed(() => settings.value?.profiles.find(profile => profile.id === settings.value?.active_id))
const usingFallback = computed(() => settings.value?.active_id === null)

const dialog = ref<HTMLDialogElement | null>(null)
const dialogTitle = ref<HTMLElement | null>(null)
const dialogBody = ref<HTMLElement | null>(null)
const dialogErrorMessage = ref<HTMLElement | null>(null)
const addButton = ref<HTMLButtonElement | null>(null)
const cancelDelete = ref<HTMLButtonElement | null>(null)
const activeSource = ref<HTMLElement | null>(null)
let opener: HTMLElement | null = null
const mode = ref<'choose' | 'form' | 'delete'>('choose')
const editing = ref<Profile | null>(null)
const deleting = ref<Profile | null>(null)
const draft = ref({ label: '', provider: '', base_url: '', protocol: '' as Protocol | '', model: '', api_key: '' })
const title = computed(() => {
  if (mode.value === 'delete') return '删除模型配置'
  if (mode.value === 'choose') return '选择模型服务商'
  return editing.value ? '编辑模型配置' : '新增模型配置'
})

function stripTrailingSlash(url: string) {
  return url.trim().replace(/\/+$/, '')
}

const needsKey = computed(() => !editing.value
  || draft.value.provider !== editing.value.provider
  || stripTrailingSlash(draft.value.base_url) !== editing.value.base_url
  || draft.value.protocol !== editing.value.protocol)

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isProtocol(value: unknown): value is Protocol {
  return typeof value === 'string' && Object.hasOwn(protocols, value)
}

function parseSettings(value: unknown): Settings {
  const invalid = () => new Error('后端返回的模型配置格式不正确。')
  if (!isRecord(value) || !isRecord(value.fallback) || !Array.isArray(value.profiles)) throw invalid()
  const { active_id, fallback, profiles: rawProfiles } = value
  const { model, configured } = fallback
  if ((active_id !== null && typeof active_id !== 'string')
    || (model !== null && typeof model !== 'string') || typeof configured !== 'boolean') throw invalid()
  const profiles = rawProfiles.map((item: unknown): Profile => {
    if (!isRecord(item)) throw invalid()
    const { id, label, provider, base_url, protocol, model } = item
    if (typeof id !== 'string' || typeof label !== 'string' || typeof provider !== 'string'
      || typeof base_url !== 'string' || !isProtocol(protocol) || typeof model !== 'string') throw invalid()
    return { id, label, provider, base_url, protocol, model }
  })
  if (active_id !== null && !profiles.some(profile => profile.id === active_id)) throw invalid()
  return { active_id, fallback: { model, configured }, profiles }
}

async function loadSettings() {
  if (pending.value) return
  loading.value = true
  loadError.value = ''
  actionError.value = ''
  try {
    settings.value = parseSettings(await getJson(endpoint))
  } catch (error) {
    loadError.value = error instanceof Error && !(error instanceof SyntaxError) ? error.message : '无法读取模型配置。'
  } finally {
    loading.value = false
  }
}

onMounted(loadSettings)

async function mutate(action: Action, success: string) {
  if (pending.value || loading.value) return false
  pending.value = action.action
  dialogError.value = ''
  actionError.value = ''
  notice.value = ''
  try {
    settings.value = parseSettings(await postJson(endpoint, action, 5000, '操作结果未确认，请重新读取配置后再试。'))
    notice.value = success
    emit('changed')
    return true
  } catch (error) {
    // 只展示本机 API 已脱敏的错误。请求未获确认时，提示先读取当前状态。
    const message = error instanceof TraceError ? error.message : '未能确认操作结果，请取消后重新读取配置。'
    if (dialog.value?.open) showDialogError(message)
    else actionError.value = message
    return false
  } finally {
    pending.value = null
  }
}

async function openDialog(nextMode: typeof mode.value, event: MouseEvent, profile?: Profile) {
  if (pending.value || loading.value || !dialog.value || dialog.value.open) return
  opener = event.currentTarget instanceof HTMLElement ? event.currentTarget : null
  mode.value = nextMode
  dialogError.value = ''
  editing.value = nextMode === 'form' && profile ? profile : null
  deleting.value = nextMode === 'delete' && profile ? profile : null
  draft.value = editing.value ? { ...editing.value, api_key: '' } : {
    label: '', provider: '', base_url: '', protocol: '', model: '', api_key: '',
  }
  await nextTick()
  dialog.value?.showModal()
  if (mode.value === 'delete') cancelDelete.value?.focus()
  else focusDialogTitle()
}

function focusDialogTitle() {
  dialogTitle.value?.focus({ preventScroll: true })
  if (dialogBody.value) dialogBody.value.scrollTop = 0
}

async function chooseProvider(preset: Preset) {
  if (draft.value.provider !== preset.id) {
    draft.value = {
      label: editing.value ? draft.value.label : preset.name, provider: preset.id, base_url: preset.baseUrl ?? '',
      protocol: preset.protocol ?? '', model: '', api_key: '',
    }
  }
  mode.value = 'form'
  await nextTick()
  focusDialogTitle()
}

async function backToProviders() {
  draft.value.api_key = ''
  dialogError.value = ''
  mode.value = 'choose'
  await nextTick()
  focusDialogTitle()
}

function closeDialog() {
  if (!pending.value) dialog.value?.close()
}

function showDialogError(message: string) {
  dialogError.value = message
  void nextTick(() => {
    if (dialog.value?.open) dialogErrorMessage.value?.scrollIntoView({ block: 'nearest' })
  })
}

function onDialogClose() {
  draft.value.api_key = ''
  deleting.value = null
  editing.value = null
  if (opener?.isConnected) opener.focus({ preventScroll: true })
  else addButton.value?.focus()
  opener = null
}

function isBaseUrl(rawUrl: string) {
  if (!/^https:\/\/[^/]/i.test(rawUrl) || /[\s\\?#]/.test(rawUrl)) return false
  try {
    const url = new URL(rawUrl)
    return /^[a-z0-9.-]+$/.test(url.hostname) && url.port !== '0'
      && !rawUrl.slice(8).split('/')[0]?.includes('@')
      && !/\/(responses|chat\/completions|messages)$/i.test(url.pathname.replace(/\/+$/, ''))
  } catch {
    return false
  }
}

async function save() {
  const { provider, protocol } = draft.value
  const label = draft.value.label.trim()
  const model = draft.value.model.trim()
  const base_url = stripTrailingSlash(draft.value.base_url)
  const api_key = draft.value.api_key.trim()
  if (!label || !model || /[\s\x00-\x1f\x7f]/.test(model) || !protocol) {
    showDialogError('请输入配置名称和无空格的模型 ID，并选择接口协议。')
    return
  }
  if (!isBaseUrl(base_url)) {
    showDialogError('请输入 HTTPS API 基础地址。保留供应商要求的路径前缀，移除具体端点、认证信息和查询参数。')
    return
  }
  if (needsKey.value && !api_key) {
    showDialogError('请输入与此地址和协议匹配的 API 密钥。')
    return
  }
  const id = editing.value?.id
  const saved = await mutate({
    action: 'save', label, provider, base_url, protocol, model,
    ...(id ? { id } : {}), ...(api_key ? { api_key } : {}),
  }, '已保存并启用模型配置。')
  if (saved) {
    draft.value.api_key = ''
    closeDialog()
  }
}

async function activate(id: string | null) {
  const applied = await mutate({ action: 'activate', id }, id === null ? '已恢复环境默认。' : '已启用模型配置。')
  if (applied) {
    await nextTick()
    activeSource.value?.focus({ preventScroll: true })
  }
}

async function confirmDelete() {
  if (!deleting.value) return
  const id = deleting.value.id
  const removed = await mutate({ action: 'delete', id }, id === settings.value?.active_id
    ? '已删除配置并恢复环境默认。' : '已删除模型配置。')
  if (removed) closeDialog()
}
</script>

<template>
  <section class="panel panel-pad model-settings" aria-labelledby="model-settings-title">
    <header class="settings-heading">
      <h2 id="model-settings-title" class="section-title">聊天模型服务商</h2>
      <button ref="addButton" type="button" class="btn btn--primary" :disabled="!settings || !!loadError || loading || !!pending"
        @click="openDialog('choose', $event)">
        <span aria-hidden="true">＋</span> 新增模型配置
      </button>
    </header>
    <p class="settings-note">后续聊天会使用当前默认配置，并将问题与相关上下文发送给对应的服务商或中转。此页只管理本机后台的配置，保存和切换时不会测试连接或调用模型。</p>

    <p v-if="loading" class="muted" role="status">正在读取模型配置…</p>
    <div v-if="loadError || actionError" class="settings-error">
      <p class="alert alert--bad" role="alert">{{ loadError || actionError }}</p>
      <button type="button" class="btn btn--sm" :disabled="loading || !!pending" @click="loadSettings">重新读取配置</button>
    </div>

    <template v-if="settings && !loadError">
      <article class="current-source">
        <div class="source-details">
          <h3 ref="activeSource" class="label" tabindex="-1">当前默认来源</h3>
          <strong>{{ current?.label ?? '环境默认' }}</strong>
          <p v-if="current">{{ providerNames.get(current.provider) ?? current.provider }} · <span class="mono">{{ current.model }}</span></p>
          <p v-else>{{ settings.fallback.model ?? '后台环境配置' }}</p>
        </div>
        <span v-if="usingFallback && !settings.fallback.configured" class="tag tag--warn">环境尚未配置</span>
        <span v-else class="tag tag--info"><i class="dot" aria-hidden="true"></i>当前默认</span>
      </article>

      <div class="settings-heading profiles-heading">
        <h3 class="section-title">已保存配置 <small>{{ settings.profiles.length }} 项</small></h3>
        <button v-if="!usingFallback" type="button" class="btn btn--sm" :disabled="loading || !!pending"
          @click="activate(null)">恢复环境默认</button>
      </div>
      <p v-if="!settings.profiles.length" class="empty-profiles">还没有保存的模型配置。新增配置后，可在这里切换服务商或模型。</p>
      <ul v-else class="profile-list">
        <li v-for="profile in settings.profiles" :key="profile.id" class="profile-row">
          <div class="profile-details">
            <div class="profile-name">
              <strong>{{ profile.label }}</strong>
              <span v-if="profile.id === settings.active_id" class="tag tag--info">当前默认</span>
            </div>
            <p>{{ providerNames.get(profile.provider) ?? profile.provider }} · <span class="mono">{{ profile.model }}</span></p>
            <p class="profile-address"><span class="mono">{{ profile.base_url }}</span> · {{ protocols[profile.protocol] }}</p>
          </div>
          <div class="profile-actions">
            <button v-if="profile.id !== settings.active_id" type="button" class="btn btn--sm btn--primary"
              :aria-label="`启用：${profile.label}`" :disabled="loading || !!pending" @click="activate(profile.id)">启用</button>
            <button type="button" class="btn btn--sm" :aria-label="`编辑：${profile.label}`" :disabled="loading || !!pending"
              @click="openDialog('form', $event, profile)">编辑</button>
            <button type="button" class="btn btn--sm btn--quiet danger" :aria-label="`删除：${profile.label}`" :disabled="loading || !!pending"
              @click="openDialog('delete', $event, profile)">删除</button>
          </div>
        </li>
      </ul>
    </template>
    <p class="notice" role="status">{{ notice }}</p>

    <dialog ref="dialog" class="model-dialog" :class="{ 'model-dialog--confirm': mode === 'delete' }"
      aria-labelledby="model-dialog-title" @close="onDialogClose" @cancel.prevent="closeDialog">
      <div class="dialog-layout">
        <header class="dialog-head">
          <h3 id="model-dialog-title" ref="dialogTitle" tabindex="-1">{{ title }}</h3>
          <button type="button" class="icon-btn dialog-close" aria-label="关闭" :disabled="!!pending" @click="closeDialog">×</button>
        </header>

        <div ref="dialogBody" class="dialog-body">
          <template v-if="mode === 'choose'">
            <p class="muted chooser-intro">选择预设以带入接口信息，再填写模型 ID 和密钥。各项信息可在保存前核对。</p>
            <section v-for="group in providerGroups" :key="group.name" class="provider-group" :data-tone="group.tone">
              <h4>{{ group.name }}</h4>
              <div class="provider-grid">
                <button v-for="preset in group.presets" :key="preset.id" type="button" class="provider-card" @click="chooseProvider(preset)">
                  <span class="provider-mark" aria-hidden="true">{{ preset.mark }}</span>
                  <span class="provider-text"><strong>{{ preset.name }}</strong><small>{{ preset.note }}</small></span>
                </button>
              </div>
            </section>
          </template>

          <form v-else-if="mode === 'form'" id="model-profile-form" @submit.prevent="save">
            <div class="form-provider">
              <span class="label">服务商 <strong>{{ providerNames.get(draft.provider) ?? draft.provider }}</strong></span>
              <button type="button" class="btn btn--sm" :disabled="!!pending" @click="backToProviders">重新选择</button>
            </div>
            <fieldset class="model-fields" :disabled="!!pending">
              <label>
                <span>配置名称</span>
                <input v-model="draft.label" class="input" type="text" maxlength="80" required autocomplete="off">
              </label>
              <label>
                <span>接口协议</span>
                <select v-model="draft.protocol" class="select" required>
                  <option value="" disabled>选择服务商支持的协议</option>
                  <option v-for="(label, protocol) in protocols" :key="protocol" :value="protocol">{{ label }}</option>
                </select>
              </label>
              <label class="wide-field">
                <span>API 基础地址</span>
                <input v-model="draft.base_url" class="input mono" type="url" maxlength="500" required autocomplete="off"
                  autocapitalize="off" spellcheck="false" placeholder="https://api.example.com/v1" aria-describedby="model-url-hint">
                <small id="model-url-hint">填写 HTTPS 地址与所需 API 前缀，例如 <code>/v1</code>。后台会拼接具体端点。</small>
              </label>
              <label class="wide-field">
                <span>模型 ID</span>
                <input v-model="draft.model" class="input mono" maxlength="200" required autocomplete="off" autocapitalize="off"
                  spellcheck="false" placeholder="填入服务商提供的模型 ID">
              </label>
              <label class="wide-field">
                <span>API 密钥</span>
                <input v-model="draft.api_key" class="input" type="password" maxlength="2048" :required="needsKey"
                  autocomplete="new-password" autocapitalize="off" spellcheck="false" aria-describedby="model-key-hint"
                  :placeholder="needsKey ? '输入对应的 API 密钥' : '留空保留现有密钥'">
                <small id="model-key-hint">{{ needsKey ? '密钥仅提交给本站后台。' : '留空保留原密钥。更改服务商、地址或协议时需要输入对应的密钥。' }}</small>
              </label>
            </fieldset>
            <p class="alert alert--warn">保存后立即设为聊天默认来源。后续聊天的上下文将发送到上面填写的 API 地址。</p>
          </form>

          <div v-else-if="deleting" class="delete-copy">
            <p>确定删除「{{ deleting.label }}」及其保存的密钥？</p>
            <p v-if="deleting.id === settings?.active_id">删除后，聊天将恢复使用后台环境默认配置。<template v-if="!settings?.fallback.configured">环境尚未配置，聊天暂不可用。</template></p>
          </div>
          <p v-if="dialogError" ref="dialogErrorMessage" class="alert alert--bad dialog-error" role="alert">{{ dialogError }}</p>
        </div>

        <footer v-if="mode === 'form'" class="dialog-footer">
          <button type="button" class="btn" :disabled="!!pending" @click="closeDialog">取消</button>
          <button type="submit" form="model-profile-form" class="btn btn--solid" :disabled="!!pending">{{ pending ? '正在保存…' : '保存并启用' }}</button>
        </footer>
        <footer v-else-if="mode === 'delete'" class="dialog-footer">
          <button ref="cancelDelete" type="button" class="btn" :disabled="!!pending" @click="closeDialog">取消</button>
          <button type="button" class="btn danger danger--confirm" :disabled="!!pending" @click="confirmDelete">{{ pending ? '正在删除…' : '确认删除' }}</button>
        </footer>
      </div>
    </dialog>
  </section>
</template>

<style scoped>
.model-settings { margin-top: 22px; min-width: 0; }
.settings-heading, .current-source, .profile-row, .profile-name, .profile-actions, .form-provider {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.settings-heading, .current-source, .profile-row, .form-provider { justify-content: space-between; }
.settings-note, .muted, .source-details p, .profile-details p, .empty-profiles {
  color: var(--text-3);
  font-size: 13px;
  line-height: 1.7;
}
.settings-note { margin: 10px 0 16px; }
.settings-error { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 14px; }
.current-source {
  padding: 14px 16px;
  border: 1px solid var(--cyan-line);
  border-radius: var(--radius-lg);
  background: var(--cyan-soft);
}
.source-details, .profile-details { min-width: 0; overflow-wrap: anywhere; }
.source-details h3 { margin: 0 0 4px; font-weight: 400; }
.source-details strong { font-size: 17px; font-weight: 600; }
.source-details p, .profile-details p { margin: 2px 0 0; }
.profiles-heading { margin: 19px 0 8px; }
.empty-profiles { margin: 0; padding: 12px 0 0; border-top: 1px solid var(--line); }
.profile-list { margin: 0; padding: 0; list-style: none; }
.profile-row { padding: 12px 0; border-top: 1px solid var(--line); }
.profile-details { flex: 1 1 260px; }
.profile-name strong { font-size: 14px; font-weight: 600; }
.profile-details .profile-address { font-size: 12px; }
.danger { color: var(--red); }
.danger:hover:not(:disabled), .danger--confirm { background: var(--red-soft); border-color: var(--red); color: var(--red); }
.notice { margin: 0; font-size: 12px; color: var(--green); }
.notice:not(:empty) { margin-top: 8px; }

.model-dialog {
  width: min(790px, calc(100% - 32px));
  max-width: none;
  max-height: calc(100dvh - 32px);
  padding: 0;
  overflow: hidden;
  border: 1px solid var(--line-3);
  border-radius: var(--radius-lg);
  background: var(--panel-solid);
  color: var(--text);
  box-shadow: var(--shadow-panel);
}
.model-dialog--confirm { width: min(460px, calc(100% - 32px)); }
.model-dialog::backdrop { background: rgba(3, 6, 9, .77); }
.dialog-layout { display: flex; flex-direction: column; max-height: calc(100dvh - 34px); }
.dialog-head, .dialog-footer { display: flex; align-items: center; gap: 10px; padding: 14px 22px; flex-shrink: 0; }
.dialog-head { justify-content: space-between; border-bottom: 1px solid var(--line); }
.dialog-head h3 { margin: 0; font-size: 18px; font-weight: 600; }
.dialog-close { font-size: 22px; line-height: 1; }
.dialog-body { min-height: 0; padding: 16px 22px 20px; overflow: auto; overscroll-behavior: contain; }
.dialog-footer { justify-content: flex-end; border-top: 1px solid var(--line); }
.chooser-intro { margin: 0 0 14px; }
.provider-group + .provider-group { margin-top: 20px; }
.provider-group h4 { margin: 0 0 8px; font-size: 13px; font-weight: 600; color: var(--text-2); }
.provider-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.provider-card {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
  min-height: 62px;
  padding: 8px 9px;
  border: 1px solid var(--line-2);
  border-radius: var(--radius);
  background: var(--panel-raised);
  text-align: left;
}
.provider-card:hover { border-color: var(--cyan-line); background: var(--panel-hover); }
.provider-mark {
  display: grid;
  flex: 0 0 30px;
  place-items: center;
  height: 30px;
  border-radius: var(--radius);
  background: var(--cyan-soft);
  color: var(--cyan);
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 600;
}
[data-tone='violet'] .provider-mark { background: var(--violet-soft); color: var(--violet); }
[data-tone='amber'] .provider-mark { background: var(--amber-soft); color: var(--amber); }
.provider-text { display: grid; gap: 2px; min-width: 0; overflow-wrap: anywhere; }
.provider-text strong { font-size: 13px; font-weight: 600; }
.provider-text small, .model-fields small { color: var(--text-3); font-size: 12px; line-height: 1.5; }
.form-provider { min-height: 32px; margin-bottom: 12px; }
.form-provider strong { margin-left: .45em; font-size: 14px; color: var(--text); }
.model-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  min-width: 0;
  margin: 0 0 16px;
  padding: 0;
  border: 0;
}
.model-fields label { display: grid; align-content: start; gap: 5px; min-width: 0; color: var(--text-2); font-size: 13px; }
.model-fields :is(.input, .select) { width: 100%; min-width: 0; height: 36px; }
.wide-field { grid-column: 1 / -1; }
.delete-copy { font-size: 14px; overflow-wrap: anywhere; }
.delete-copy p { margin: 0; }
.delete-copy p + p { margin-top: 8px; color: var(--text-2); }
.dialog-error { margin-top: 12px; }

@media (max-width: 680px) {
  .provider-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .dialog-head, .dialog-body, .dialog-footer { padding-right: 16px; padding-left: 16px; }
}
@media (max-width: 420px) {
  .model-fields { grid-template-columns: 1fr; }
  .provider-card { padding: 7px; gap: 6px; }
  .provider-mark { flex-basis: 25px; height: 25px; }
}
</style>
