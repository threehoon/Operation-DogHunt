import type { SpreadPilotLedger } from '@/types/spreadPilot'
import { getJson } from './client'

export async function getSpreadPilot(): Promise<SpreadPilotLedger> {
  const data = await getJson('/predictions/spread-pilot')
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
