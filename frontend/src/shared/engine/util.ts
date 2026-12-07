import type { Journey, Project, Step, Task, WorkflowData } from '../types'
import { t } from '../strings'

let counter = 0
export function newId(prefix: string): string {
  counter += 1
  return `${prefix}_${Date.now().toString(36)}${counter.toString(36)}${Math.random().toString(36).slice(2, 5)}`
}

export function addDays(iso: string, days: number): string {
  const d = new Date(iso)
  d.setDate(d.getDate() + days)
  return d.toISOString()
}

/** Same calendar day, local time, at hh:mm. */
export function atTime(iso: string, hours: number, minutes = 0): string {
  const d = new Date(iso)
  d.setHours(hours, minutes, 0, 0)
  return d.toISOString()
}

export function sameDay(a: string, b: string): boolean {
  const x = new Date(a)
  const y = new Date(b)
  return x.getFullYear() === y.getFullYear() && x.getMonth() === y.getMonth() && x.getDate() === y.getDate()
}

export function overlaps(aStart: string, aEnd: string, bStart: string, bEnd: string): boolean {
  return new Date(aStart) < new Date(bEnd) && new Date(bStart) < new Date(aEnd)
}

/** An engine error always tells the user what happened and what to do next. */
export class EngineError extends Error {
  code: string
  next_step: string
  constructor(code: string, vars: Record<string, string | number> = {}) {
    super(t(`errors.${code}.message`, vars))
    this.code = code
    this.next_step = t(`errors.${code}.next`, vars)
  }
}

export function findProject(data: WorkflowData, id: string): Project {
  const p = data.projects.find((x) => x.id === id)
  if (!p) throw new EngineError('not_found')
  return p
}

export function findTask(project: Project, id: string): Task {
  const task = project.tasks.find((x) => x.id === id)
  if (!task) throw new EngineError('not_found')
  return task
}

export function journeyOf(data: WorkflowData, project: Project): Journey {
  const j = data.journeys.find((x) => x.id === project.journey_id)
  if (!j) throw new EngineError('not_found')
  return j
}

export function allSteps(journey: Journey): Step[] {
  return journey.stages.flatMap((s) => s.steps)
}

export function stepOf(journey: Journey, stepId: string): Step | undefined {
  return allSteps(journey).find((s) => s.id === stepId)
}

/** The original task for a step (rework tasks share the step id). */
export function primaryTask(project: Project, stepId: string): Task | undefined {
  return project.tasks.find((x) => x.step_id === stepId && x.rework_of === null)
}

export function partnerName(data: WorkflowData, id: string | null): string {
  if (!id) return ''
  const direct = data.partners.find((p) => p.id === id)?.name ?? data.customers.find((c) => c.id === id)?.name
  if (direct) return direct
  for (const c of data.customers) {
    const member = c.family.find((m) => m.id === id)
    if (member) return member.name
  }
  return id
}

/** Stages of one track, in journey order. A journey without tracks has one track holding everything. */
export function tracksOf(journey: Journey): { id: string; title: Journey['title']; art: string; stages: Journey['stages'] }[] {
  const tracks = journey.tracks && journey.tracks.length > 0 ? journey.tracks : [{ id: 'main', title: journey.title, art: 'home' }]
  const first = tracks[0].id
  return tracks.map((track) => ({ ...track, stages: journey.stages.filter((s) => (s.track ?? first) === track.id) }))
}
