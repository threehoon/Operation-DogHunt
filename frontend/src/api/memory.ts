import { getJson, postJson } from './client'
import type { MaintenanceAction, MaintenanceEntry, MemoryChild, MemoryParent } from '../types/memory'

const kinds = new Set<string>(['explicit', 'inferred', 'hypothesis', 'ai', 'observation'])
const statuses = new Set<string>(['active', 'candidate', 'superseded', 'expired', 'disabled', 'archived'])
const sources = new Set<string>(['chat', 'record', 'maintenance'])
const actions = new Set<string>(['merge', 'expire', 'conflict', 'archive', 'split', 'forget', 'rebuild', 'restore'] satisfies MaintenanceAction[])
const invalid = () => new Error('记忆接口返回了无法读取的数据，请刷新后重试。')

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function strings(row: Record<string, unknown>, ...keys: string[]): boolean {
  return keys.every((key) => typeof row[key] === 'string')
}

function member(value: unknown, allowed: ReadonlySet<string>): boolean {
  return typeof value === 'string' && allowed.has(value)
}

function nullable(value: unknown): boolean {
  return value === null || typeof value === 'string'
}

function parent(value: unknown): value is MemoryParent {
  return object(value) && strings(value, 'id', 'title', 'summary')
}

function child(value: unknown): value is MemoryChild {
  return object(value) && strings(value, 'id', 'parentId', 'title', 'body', 'scope', 'updatedAt') &&
    member(value.kind, kinds) && member(value.status, statuses) && object(value.source) &&
    member(value.source.kind, sources) && strings(value.source, 'label') &&
    nullable(value.expiresAt) && nullable(value.supersededBy) && nullable(value.sourceTraceId) &&
    typeof value.version === 'number' && Number.isSafeInteger(value.version) && value.version >= 1 &&
    typeof value.recalls === 'number' && Number.isSafeInteger(value.recalls) && value.recalls >= 0
}

function entry(value: unknown): value is MaintenanceEntry {
  return object(value) && strings(value, 'id', 'time', 'detail') && member(value.action, actions) &&
    Array.isArray(value.blockIds) && value.blockIds.every((id: unknown) => typeof id === 'string')
}

export interface MemoryTree {
  parents: MemoryParent[]
  children: MemoryChild[]
  log: MaintenanceEntry[]
}

export async function getMemory(): Promise<MemoryTree> {
  const value = await getJson('/memory?limit=500')
  if (!object(value) || !Array.isArray(value.parents) || !value.parents.every(parent) ||
    !Array.isArray(value.children) || !value.children.every(child) || !Array.isArray(value.log) || !value.log.every(entry)) throw invalid()
  return { parents: value.parents, children: value.children, log: value.log }
}

export async function getMemoryChild(id: string): Promise<MemoryChild> {
  const value = await getJson(`/memory/children/${encodeURIComponent(id)}`)
  if (!child(value)) throw invalid()
  return value
}

export type MemoryMutation = { action: 'disable' | 'forget' | 'restore' | 'confirm' } |
  { action: 'edit'; title: string; body: string; version: number }

export async function mutateMemory(id: string, mutation: MemoryMutation): Promise<MemoryChild> {
  const value = await postJson(`/memory/children/${encodeURIComponent(id)}/actions`, mutation, 8000,
    '未收到操作结果，请先刷新记忆库确认状态，不要重复提交。')
  if (!child(value)) throw invalid()
  return value
}
