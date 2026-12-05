import type { SpreadPilotCandidates, SpreadPilotLedger, SpreadPilotPlan, SpreadPilotSource } from '@/types/spreadPilot'
import { getJson, postJson } from './client'

export async function getSpreadPilot(includeScoreStatus = false): Promise<SpreadPilotLedger> {
  const data = await getJson(includeScoreStatus ? '/predictions/spread-pilot?include_score_status=true' : '/predictions/spread-pilot')
  if (!data || typeof data !== 'object' || !('book' in data) || typeof data.book !== 'string'
    || !('method_version' in data) || typeof data.method_version !== 'string'
    || !('records' in data) || !Array.isArray(data.records)
    || !('days' in data) || !Array.isArray(data.days)
    || !('summary' in data) || !data.summary
    || !('freeze_coverage' in data) || !data.freeze_coverage) {
    throw new Error('试点台账数据格式异常，请重新读取。')
  }
  return data as SpreadPilotLedger
}

export async function getSpreadPilotCandidates(): Promise<SpreadPilotCandidates> {
  const data = await getJson('/predictions/spread-pilot/candidates')
  if (!data || typeof data !== 'object' || !('book' in data) || typeof data.book !== 'string'
    || !('events' in data) || !Array.isArray(data.events)
    || !('reasons' in data) || !Array.isArray(data.reasons)
    || !('reasons_text' in data) || !Array.isArray(data.reasons_text)) {
    throw new Error('试点候选数据格式异常，请重新读取。')
  }
  return data as SpreadPilotCandidates
}

export async function saveSpreadPilotPlan(day: string): Promise<SpreadPilotPlan> {
  const data = await postJson('/predictions/spread-pilot/plan', { day }, 15000, '保存清单超时，请稍后手动重试。')
  if (!data || typeof data !== 'object' || !('games' in data) || !Array.isArray(data.games)) {
    throw new Error('清单保存结果格式异常，请刷新后再看。')
  }
  return data as SpreadPilotPlan
}

export async function freezeSpreadPilotGame(eventId: string, odds: SpreadPilotSource, season: SpreadPilotSource): Promise<void> {
  await postJson(`/predictions/spread-pilot/games/${encodeURIComponent(eventId)}/freeze`, {
    expected_sources: { odds_sha256: odds.sha256, season_sha256: season.sha256 },
  }, 15000, '锁定超时，请刷新台账确认是否已经写进去。')
}

export async function settleSpreadPilotGame(eventId: string): Promise<'settled' | 'already_settled' | 'pending'> {
  const data = await postJson(`/predictions/spread-pilot/games/${encodeURIComponent(eventId)}/settle`, {}, 15000, '结算超时，请刷新台账确认。')
  const status = data && typeof data === 'object' && 'status' in data ? data.status : null
  if (status === 'settled' || status === 'already_settled' || status === 'pending') return status
  throw new Error('结算结果格式异常，请刷新台账再看。')
}
