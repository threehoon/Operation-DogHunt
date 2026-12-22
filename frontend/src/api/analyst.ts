/** Read-only analyst reports. These endpoints live outside /api/v1 by design. */
export type AnalystMarket = 'spread' | 'total'
export interface AnalystReason { code: string; category: string; need: string; trigger: string; source?: string; market?: string }
export interface AnalystEstimate {
  available: boolean; has_any_estimate?: boolean; margin: number | null; total: number | null
  home_points?: number | null; away_points?: number | null; derived: boolean; split_method?: string
  possessions?: number | null; home_ppp?: number | null; away_ppp?: number | null
  low: number | null; high: number | null; home_estimate?: number | null; away_estimate?: number | null
  split_derived?: boolean; split_note?: string; expected_text?: unknown; range_kind?: string
  sample?: unknown; distribution?: unknown; confidence_reason?: unknown
}
export interface AnalystQuoteOutcome { name?: string; point?: number; price?: number }
export interface AnalystQuote { key?: string; last_update?: string; outcomes?: AnalystQuoteOutcome[] }
export interface AnalystQuoteChecks {
  state: string; timing_state?: string; timing_precision?: string; quote_at?: string | null
  quote_found?: boolean; same_line?: boolean; prices_valid?: boolean; age_seconds?: number | null
  line_matched?: boolean; book_match?: boolean; delta?: unknown; delta_state?: string
  quote_available_by?: string | null
}
export interface AnalystMarketQuote {
  book: string | null; line: number | null; home_point: number | null; total: number | null
  consensus_home_point: number | null; consensus_total: number | null; book_count: number | null
  quote_at: string | null; first_seen: Record<string, unknown> | null; move: Record<string, unknown> | null
  delta: unknown; delta_state: string; checks: AnalystQuoteChecks; consensus_available: boolean
  quote_available_by?: string | null
  quote_time_precision?: string
}
export interface AnalystScenario { label?: string; value?: number; result?: string; note?: string; [key: string]: unknown }
export interface AnalystTrack {
  recorded_team_scores?: { home: number | null; away: number | null }
  prediction_id?: string; data_sufficient: boolean; exclusion?: string | null
  engine: string; origin: string; track_kind?: string; strategy_version?: string; protocol?: string
  market: AnalystMarket; original_status: string; status: string; side: string | null
  line: number | null; home_line: number | null; total_line: number | null
  raw_side: string | null; raw_line: number | null; confidence: string | null
  probability: number | null; probability_available: boolean; book: string | null
  estimate: AnalystEstimate; direction_verified: boolean; reasons: AnalystReason[]
  primary_reason: AnalystReason | null; scenarios: AnalystScenario[]
  counterexample: Record<string, unknown> | null; basis: unknown; quote: AnalystQuote | null
  market_quote: AnalystMarketQuote; card?: Record<string, unknown> | null
}
export interface AnalystHistoricalExcerpt {
  market: AnalystMarket; availability: string; excerpt_version?: string; origin?: string
  original_status: string; status: string; side: string | null; line: number | null
  home_line: number | null; total_line: number | null; raw_side: string | null; raw_line: number | null
  book: string | null; confidence: string | null; expected: unknown; estimate: AnalystEstimate
  book_quote: AnalystQuote | null; market_quote: AnalystMarketQuote | null; reasons: AnalystReason[]
  primary_reason: AnalystReason | null; note?: string
}
export interface AnalystEvaluation {
  judgment: { original_status: string; side: string | null; line: number | null; home_line: number | null; total_line: number | null }
  recorded_team_errors?: { home?: number | null; away?: number | null }
  line_result: string; settled: boolean; absolute_error?: number | null; home_absolute_error?: number | null; away_absolute_error?: number | null; archived_verdict?: string
  estimate_error: number | null; home_error: number | null; away_error: number | null
  error_identity: { home_minus_away_equals_margin: boolean | null; home_plus_away_equals_total: boolean | null; reason?: string | null }
  note: string | null
}
export interface AnalystPostgame {
  revised?: boolean; result_hash?: string; scope?: string; evidence_categories?: string[]
  reviews?: { version: number; category: string; current: boolean; status: string; fact_note?: string; conclusion?: string; hypothesis?: string; support?: string; counterexample?: string; unknowns?: string }[]
  result_state: string; result_reason?: string | null; home_score?: number | null; away_score?: number | null
  actual_margin?: number | null; actual_total?: number | null; source?: string | null
  source_id?: string | null; captured_at?: string | null; result_revision?: string | number | null
  settled_count: number; evaluations: Partial<Record<'program' | 'model' | 'historical_v1_excerpt', AnalystEvaluation>>
  v2_occurrences?: number
}
export interface AnalystMarketSection {
  market: AnalystMarket; available: boolean; missing_track: string | null
  judgment: AnalystTrack | null; estimate: AnalystEstimate | null
  model_track: AnalystTrack | null; tracks: Partial<Record<'program' | 'model', AnalystTrack>>
  scenarios: AnalystScenario[]; counterexample: Record<string, unknown> | null
  reasons: AnalystReason[]; primary_reason: AnalystReason | null; postgame: AnalystPostgame
  historical_v1_excerpt?: AnalystHistoricalExcerpt | null
}
export interface AnalystEvidence {
  source: string; source_version?: string | null; content_hash?: string | null
  available_at?: string | null; available_by?: string | null; as_of?: string | null
  fetched_at?: string | null; capture_completed_at?: string | null; basis?: string | null
  state?: string; present?: boolean; reasons?: string[]; precision?: string
  timing_state?: string; on_time?: boolean | null; unit?: string | null; sample_n?: number | null
}
export interface AnalystEvidenceTime {
  state: string; precision: string; as_of: string | null; available_by: string | null
  basis?: string; on_time: boolean | null; note?: string
}
export interface AnalystIdentity {
  event_id: string; home: string; away: string; home_code?: string | null; away_code?: string | null
  date_et: string | null; commence_time: string | null; event_commence_time?: string | null
  tip_difference_seconds?: number; game_id?: string | null; game_revision?: number | null; home_match?: boolean | null
  away_match?: boolean | null; tip_compatible?: boolean | null; conflict?: boolean
}
type Values = Record<'home' | 'away' | 'margin' | 'total', number | null>
type Recent = { sample_n: number; scored: number | null; allowed: number | null; back_to_back: boolean | null; efg_pct: number | null }
export interface AnalystGroup {
  context?: { home: Recent; away: Recent }
  comparisons: Record<string, { estimate: Values; consensus: Values; gap: Values; largest: string | null }>
  kind: 'analyst_report'; format: string; group_id: string; source: string
  identity: AnalystIdentity; origin: Record<string, unknown>; protocol: string
  evidence: AnalystEvidence[]; evidence_time: AnalystEvidenceTime
  facts: unknown[]; factors: Array<Record<string, unknown>>; reasons: AnalystReason[]
  primary_reason: AnalystReason | null; status_note?: string | null; as_of?: string | null
  markets: AnalystMarketSection[]
  counts: { tracks: number; directional_settled: number; non_directional: number; missing_markets?: string[]; [key: string]: unknown }
  digest: string
}
export interface ControlEventItem { state: string; evidence_state: string; event_id: string; home: string; away: string; tip: string | null; as_of: string | null }
export interface ControlEventList {
  readiness: Record<string, { expected: number; on_time: number; valid: number; scorable: number; reasons: Record<string, number> }>
  batch_id: string; events: ControlEventItem[] }
export interface AnalystInventoryAnchor {
  anchor_id: string; source: string; path: string; exists: boolean; sha256?: string | null
  fetched_at?: string | null; capture_completed_at?: string | null; explicit_completion?: boolean
  count?: unknown; readable?: boolean; provider?: string | null
}
export interface AnalystInventorySource {
  source: string; label?: string; files?: number; explicit_completed_files?: number
  reasons: Record<string, number>; unreadable_files?: number; latest?: Record<string, unknown> | null
}
export interface AnalystInventory {
  kind: string; observed_at: string; anchors: AnalystInventoryAnchor[]
  sources: AnalystInventorySource[]; control: Record<string, unknown>
  capability_gaps: unknown[]; gaps: unknown[]; notes: string[]
}

export class AnalystApiError extends Error {
  constructor(message: string, readonly status: number, readonly code: string | null) {
    super(message)
    this.name = 'AnalystApiError'
  }
}

function object(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

function validPayload(path: string, data: unknown): boolean {
  if (!object(data)) return false
  if (path === '/inventory') return data.kind === 'analyst_inventory' &&
    Array.isArray(data.anchors) && data.anchors.every(object) && Array.isArray(data.gaps) &&
    Array.isArray(data.sources) && data.sources.every(s => object(s) && typeof s.source === 'string' && object(s.reasons))
  if (path === '/control') return typeof data.batch_id === 'string' && object(data.readiness) &&
    Object.values(data.readiness).every(r => object(r) && object(r.reasons)) &&
    Array.isArray(data.events) && data.events.every(e => object(e) && typeof e.event_id === 'string')
  if (data.kind !== 'analyst_report' || data.format !== 'analyst-v2' || typeof data.digest !== 'string' ||
      !/^[a-f0-9]{64}$/.test(data.digest) || !object(data.identity) || !object(data.origin) ||
      !object(data.counts) || !object(data.evidence_time) || !object(data.comparisons) ||
      ![data.reasons, data.factors, data.evidence].every(a => Array.isArray(a) && a.every(object)) ||
      !Array.isArray(data.facts) || !Array.isArray(data.markets) || !data.markets.length) return false
  if (Object.values(data.comparisons).some(item => !object(item) || !object(item.estimate) ||
      !object(item.consensus) || !object(item.gap))) return false
  if (data.context && (!object(data.context) || !object(data.context.home) || !object(data.context.away))) return false
  if (!Array.isArray(data.evidence) || data.evidence.some((row: AnalystEvidence) => row.reasons != null && !Array.isArray(row.reasons))) return false
  const [resource, query] = path.split('?')
  const id = decodeURIComponent(resource.split('/').pop() ?? '')
  const params = new URLSearchParams(query)
  if (params.has('request_id') && data.origin.request_id !== params.get('request_id')) return false
  if (resource.startsWith('/control/') && data.source !== 'control_r4') return false
  let found = false
  for (const section of data.markets) {
    if (!object(section) || !object(section.tracks) || !Array.isArray(section.reasons) ||
        !section.reasons.every(object) || !object(section.postgame) || !object(section.postgame.evaluations) ||
        !['spread', 'total'].includes(String(section.market)) ||
        (params.has('market') && section.market !== params.get('market'))) return false
    const post = section.postgame
    if (post.result_state === 'final' && (!Number.isInteger(post.home_score) || !Number.isInteger(post.away_score))) return false
    if (post.result_state !== 'final' && ('home_score' in post || 'away_score' in post)) return false
    if (!object(post.evaluations) || !Object.values(post.evaluations).every(e => object(e) && object(e.error_identity))) return false
    if (post.reviews && (!Array.isArray(post.reviews) || !post.reviews.every(object))) return false
    if (post.evidence_categories && !Array.isArray(post.evidence_categories)) return false
    const excerpt = section.historical_v1_excerpt
    if (excerpt && (!object(excerpt) || !object(excerpt.estimate))) return false
    for (const track of Object.values(section.tracks)) {
      if (!object(track) || !object(track.estimate) || !object(track.market_quote) ||
          !object(track.market_quote.checks) || !Array.isArray(track.reasons) || !track.reasons.every(object) ||
          !Array.isArray(track.scenarios) || !track.scenarios.every(object)) return false
      if (track.prediction_id === id) found = true
    }
  }
  return resource.startsWith('/predictions/') ? found : data.identity.event_id === id
}

async function reportRequest<T>(path: string, signal: AbortSignal): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api/statistics/analyst${path}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
      headers: { Accept: 'application/json' }, cache: 'no-store', redirect: 'error',
    })
  } catch (error) {
    if (signal.aborted) throw error
    throw new AnalystApiError('无法连接本地分析报告接口，请确认后端正在运行。', 0, null)
  }
  const data: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const body = data && typeof data === 'object' ? data as Record<string, unknown> : {}
    const detail = typeof body.detail === 'string' ? body.detail : `读取分析报告失败（HTTP ${response.status}）`
    const code = typeof body.code === 'string' ? body.code : null
    throw new AnalystApiError(detail, response.status, code)
  }
  if (!validPayload(path, data)) throw new AnalystApiError('分析报告返回格式无法识别。', response.status, null)
  return data as T
}

export function getControlEvents(signal: AbortSignal) {
  return reportRequest<ControlEventList>('/control', signal)
}
export function getControlReport(eventId: string, market: '' | AnalystMarket, signal: AbortSignal) {
  const query = market ? `?market=${market}` : ''
  return reportRequest<AnalystGroup>(`/control/${encodeURIComponent(eventId)}${query}`, signal)
}
export function getEventReport(eventId: string, requestId: string, market: '' | AnalystMarket, signal: AbortSignal) {
  const params = new URLSearchParams()
  if (requestId.trim()) params.set('request_id', requestId.trim())
  if (market) params.set('market', market)
  const query = params.toString()
  return reportRequest<AnalystGroup>(`/events/${encodeURIComponent(eventId.trim())}${query ? `?${query}` : ''}`, signal)
}
export function getJudgmentReport(predictionId: string, market: '' | AnalystMarket, signal: AbortSignal) {
  const query = market ? `?market=${market}` : ''
  return reportRequest<AnalystGroup>(`/predictions/${encodeURIComponent(predictionId.trim())}${query}`, signal)
}
export function getInventory(signal: AbortSignal) {
  return reportRequest<AnalystInventory>('/inventory', signal)
}
