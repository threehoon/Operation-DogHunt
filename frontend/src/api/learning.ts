type Metric = { estimate:number|null; actual:number; error:number|null; verdict:string|null; line:number|null }
type Markets<T> = { total:T; spread:T }
type Players = { player:string; minutes:number }[]
export interface Review {
  status:string
  score?:number[]
  overtime?:boolean
  teams?:Metric[]
  markets:Markets<Metric & {base:Metric; trial:Metric|null; reason?:string}>
  extra:{home?:Players; away?:Players; stats?:{
    possessions:number; efg:number[]; offense?:number[]; defense?:number[]; turnover_pct?:number[]
    offensive_rebound_pct?:(number|null)[]; opponent_three_pct?:(number|null)[]
  }}
  baseline?:{pace:(number|null)[]; efg:(number|null)[]; injuries:string[][][]}
  reflection?:string
}
interface Summary {
  n:number; mae:number|null; bias:number|null; hit:number|null; pass_rate:number|null
  high:number; low:number; win:number; loss:number; push:number
}
interface Report {
  day:string; complete:boolean; games:number; finals:number; missed:number; canceled:number
  ai:string|null; text:string|null; markets:Markets<Summary>
}
interface Stage {
  start:string; end?:string; shared?:number; shared_days?:number; coverage?:number
  evidence?:{ day:string; game_id:string; home:string; away:string; base:number; trial:number; actual:number; line:number }[]
  base?:Summary; trial?:Summary; current?:Summary
  gains?:Record<'V2'|'market',{points:number|null;interval:number[]|null}>
}
interface Evidence { game_id:string; day:string; home:string; away:string; error:number }
export interface Experiment {
  id:string; version:string; title:string; effective:boolean; state:string
  support:Evidence[]; counter:Evidence[]
  history:{at:string; state:string; actor:string; reason:string}[]
  stages:{validate:Stage; holdout?:Stage}
}
export interface Learning {
  ai_block?:string|null; today:string; total:number; enabled:boolean; fetch:boolean; ai:boolean; journal:boolean
  reports:Report[]; experiments:Experiment[]; trend:Record<string,Markets<Summary>>
}
export const markets = { total:'全场总分', spread:'主队净胜分' }
export const points = (v?:number|null) => v == null ? '—' : v.toFixed(1)
export const signed = (v?:number|null) => (v && v > 0 ? '+' : '') + points(v)
export const percent = (v?:number|null) => v == null ? '—' : (v*100).toFixed(1) + '%'

async function request(signal:AbortSignal, body?:object) {
  const response = await fetch('/api/statistics/learning'+(body?'/decision':''), {
    signal, cache:'no-store', method:body?'POST':'GET',
    headers:body?{'Content-Type':'application/json'}:{}, body:body?JSON.stringify(body):undefined,
  })
  const data = await response.json()
  if (!response.ok) throw new Error(data.message || data.detail || '无法读取学习记录')
  return data
}
export async function getLearning(signal:AbortSignal):Promise<Learning> {
  const data = await request(signal)
  if (!Array.isArray(data?.experiments) || !Array.isArray(data.reports) || !data.trend?.['7']) {
    throw new Error('学习记录格式异常，请核对服务版本。')
  }
  return data
}
export async function decide(signal:AbortSignal, item:Experiment, action:string, actor:string, reason:string) {
  await request(signal,{id:item.id,version:item.version,action,actor,reason})
}
