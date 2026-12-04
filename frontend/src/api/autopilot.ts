/** 全自动托管引擎（Autopilot）+ 写前冲突预检 + L3 远端记忆召回 API。 */
import { getJSON, postJSON } from './client'

export type GateReason = { code: string; label: string; detail: string }

export type AutopilotChapterRow = {
  chapter: number
  title: string
  chars: number
  status: 'queued' | 'running' | 'archived' | 'waiting_human' | 'skipped' | 'failed'
  stage: string
  repairs: number
  gate: 'auto' | 'human_gate' | ''
  reasons: GateReason[]
  error: string
  precheckCount?: number
  note?: string
}

export type AutopilotJob = {
  id: string
  bookId: string
  status: 'running' | 'paused' | 'waiting_human' | 'completed' | 'stopped' | 'failed'
  fromChapter: number
  toChapter: number
  currentChapter: number
  maxRepairs: number
  pauseOnGate: boolean
  autoArchiveNormal: boolean
  overwrite: boolean
  startedAt: string
  updatedAt: string
  endedAt: string | null
  error?: string
  note?: string
  chapters: AutopilotChapterRow[]
}

export type HumanQueueItem = {
  chapter: number
  title: string
  chars: number
  mode: 'auto' | 'human_gate'
  reasons: GateReason[]
}

export type AutopilotStatus = {
  running: boolean
  job: AutopilotJob | null
  humanQueue: HumanQueueItem[]
}

export type AutopilotStartInput = {
  fromChapter: number
  toChapter: number
  maxRepairs?: number
  pauseOnGate?: boolean
  autoArchiveNormal?: boolean
  overwrite?: boolean
}

export type PrecheckResult = {
  chapter: number
  hasOutline: boolean
  conflicts: Array<{ severity: string; code: string; message: string; hint?: string }>
  gate: { chapter: number; mode: 'auto' | 'human_gate'; reasons: GateReason[] }
}

export type RecallPreviewItem = {
  chapter: number
  title: string
  excerpt: string
  why: string[]
  score: number
  pinned: boolean
}

export type RecallPreview = {
  chapter: number
  window: number
  queries: Array<{ kind: string; label: string }>
  items: RecallPreviewItem[]
  chars: number
  budget: number
  dropped: number
  builtAt: string
  text: string
}

export type MemoryCoverageRibbon = {
  currentChapter: number
  targetChapters: number
  counts: { detail: number; oneLine: number; volume: number; missing: number; unwritten: number }
  indexBuiltAt: string
}

export const fetchAutopilotStatus = (dir: string) =>
  getJSON<AutopilotStatus>('/projects/autopilot/status', { dir })

export const startAutopilot = (dir: string, body: AutopilotStartInput) =>
  postJSON<{ ok: boolean; job: AutopilotJob }>('/projects/autopilot/start', body, { dir })

export const pauseAutopilot = (dir: string) =>
  postJSON<{ ok: boolean } & AutopilotStatus>('/projects/autopilot/pause', {}, { dir })

export const resumeAutopilot = (dir: string) =>
  postJSON<{ ok: boolean; job: AutopilotJob }>('/projects/autopilot/resume', {}, { dir })

export const stopAutopilot = (dir: string) =>
  postJSON<{ ok: boolean } & AutopilotStatus>('/projects/autopilot/stop', {}, { dir })

export const fetchChapterPrecheck = (dir: string, chapter: number) =>
  getJSON<PrecheckResult>(`/projects/chapters/${chapter}/precheck`, { dir })

export const fetchMemoryCoverage = (dir: string, chapter?: number) =>
  getJSON<MemoryCoverageRibbon>('/projects/memory/coverage', { dir, chapter })

export const fetchRecallPreview = (dir: string, chapter: number) =>
  getJSON<RecallPreview>('/projects/memory/recall/preview', { dir, chapter })

export const rebuildMemoryIndex = (dir: string) =>
  postJSON<{ ok: boolean; docs: number; entities: number; elapsedMs: number; builtAt: string; fts: boolean }>(
    '/projects/memory/index/rebuild',
    {},
    { dir },
  )

export const pinMemoryRecall = (dir: string, chapter: number, refChapter: number, pin: boolean | null) =>
  postJSON<{ ok: boolean; mode: string }>('/projects/memory/recall/pin', { chapter, refChapter, pin }, { dir })
