import type { CalibrationReport } from '@/types/calibration'
import { getJson } from './client'

const LEVELS = ['高', '中', '低'] as const

function isBucket(value: unknown): boolean {
  if (!value || typeof value !== 'object') return false
  const row = value as Record<string, unknown>
  return typeof row.samples === 'number' && typeof row.wins === 'number'
}

/** 每个市场都要有高中低三档，缺一档就当数据异常，别让页面显示成「0 条」。 */
function isMarket(value: unknown): boolean {
  if (!isBucket(value)) return false
  const buckets = (value as Record<string, unknown>).buckets
  return Boolean(buckets) && typeof buckets === 'object'
    && LEVELS.every(level => isBucket((buckets as Record<string, unknown>)[level]))
}

export async function getCalibration(): Promise<CalibrationReport> {
  const data = await getJson('/predictions/calibration')
  if (!data || typeof data !== 'object') throw new Error('命中率数据格式异常，请重新读取。')
  const row = data as Record<string, unknown>
  const markets = row.markets
  const counts = row.counts
  if (!markets || typeof markets !== 'object' || !isMarket((markets as Record<string, unknown>).spread)
    || !isMarket((markets as Record<string, unknown>).total) || !Array.isArray(row.warnings)
    || !counts || typeof counts !== 'object' || typeof (counts as Record<string, unknown>).games !== 'number') {
    throw new Error('命中率数据格式异常，请重新读取。')
  }
  return data as CalibrationReport
}
