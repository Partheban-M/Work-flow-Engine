// Read-only helpers for the My Journey tab: stages, today's to-dos, weekly
// progress and the photo gallery. Nothing here changes data.
import type { LText, Project, ProjectDocument, SitePhoto, Task, WorkflowData } from '../types'
import { primaryTask, tracksOf } from './util'

export type StageStatus = 'done' | 'current' | 'blocked' | 'upcoming'

export interface StageInfo {
  id: string
  title: LText
  track_id: string
  /** 1-based position inside its track */
  index: number
  /** stages in its track */
  of: number
  status: StageStatus
  done: number
  total: number
  /** first time work on the stage moved */
  started: string | null
  /** when its last step was finished; null until every step is done */
  finished: string | null
  /** latest due date of its steps */
  due: string | null
  step_ids: string[]
}

const MOVED = new Set(['assigned', 'accepted', 'in_progress', 'awaiting_review', 'done', 'rework'])

/** When the task was last finished, if it is done. */
export function doneAt(task: Task): string | null {
  if (task.state !== 'done') return null
  for (let i = task.history.length - 1; i >= 0; i--) if (task.history[i].to === 'done') return task.history[i].at
  return task.when.end ?? task.when.due
}

function earliest(list: (string | null | undefined)[]): string | null {
  const xs = list.filter((x): x is string => !!x).sort()
  return xs[0] ?? null
}

function latest(list: (string | null | undefined)[]): string | null {
  const xs = list.filter((x): x is string => !!x).sort()
  return xs[xs.length - 1] ?? null
}

/** Every stage of the journey, track by track, with its status and dates. */
export function stageTimeline(data: WorkflowData, project: Project): StageInfo[] {
  const journey = data.journeys.find((j) => j.id === project.journey_id)
  if (!journey) return []
  return tracksOf(journey).flatMap((track) =>
    track.stages.map((stage, i) => {
      const tasks = stage.steps.map((s) => primaryTask(project, s.id)).filter((x): x is Task => !!x && x.state !== 'cancelled')
      const statuses = stage.steps.map((s) => project.roadmap_progress[s.id] ?? 'upcoming')
      const done = tasks.filter((x) => x.state === 'done').length
      const all = tasks.length > 0 && done === tasks.length
      const status: StageStatus = all
        ? 'done'
        : statuses.includes('blocked')
          ? 'blocked'
          : done > 0 || statuses.includes('current')
            ? 'current'
            : 'upcoming'
      const started = earliest(tasks.flatMap((x) => x.history.filter((h) => MOVED.has(h.to)).map((h) => h.at)))
      return {
        id: stage.id,
        title: stage.title,
        track_id: track.id,
        index: i + 1,
        of: track.stages.length,
        status,
        done,
        total: tasks.length,
        started,
        finished: all ? latest(tasks.map(doneAt)) : null,
        due: latest(tasks.map((x) => x.when.due)),
        step_ids: stage.steps.map((s) => s.id)
      }
    })
  )
}

/** The stage the house is at now: first stage of the first track that is blocked or under way. */
export function currentStage(data: WorkflowData, project: Project): StageInfo | undefined {
  const stages = stageTimeline(data, project)
  const main = stages.filter((s) => s.track_id === stages[0]?.track_id)
  return main.find((s) => s.status === 'blocked' || s.status === 'current') ?? main.find((s) => s.status !== 'done') ?? main[main.length - 1]
}

const OPEN = new Set(['ready', 'assigned', 'accepted', 'in_progress', 'awaiting_review', 'rework', 'blocked'])

function endOfDay(now: string): Date {
  const d = new Date(now)
  d.setHours(23, 59, 59, 999)
  return d
}

function startOfDay(iso: string): Date {
  const d = new Date(iso)
  d.setHours(0, 0, 0, 0)
  return d
}

/**
 * What has to move today, for everyone on the project: work going on now,
 * work booked for today, and anything due today or already late.
 */
export function todayTodos(project: Project, now: string): Task[] {
  const end = endOfDay(now)
  const start = startOfDay(now)
  const today = (iso: string | null): boolean => !!iso && new Date(iso) >= start && new Date(iso) <= end
  const dueBy = (iso: string | null): boolean => !!iso && new Date(iso) <= end
  const rank = (x: Task): number => (x.when.due && new Date(x.when.due) < new Date(now) ? 0 : x.state === 'in_progress' ? 1 : 2)
  return project.tasks
    .filter((x) => OPEN.has(x.state) && !(x.kind === 'payment' && x.state === 'awaiting_review'))
    .filter((x) => x.state === 'in_progress' || today(x.when.start) || dueBy(x.when.due))
    .sort((a, b) => rank(a) - rank(b) || (a.when.start ?? a.when.due ?? '9').localeCompare(b.when.start ?? b.when.due ?? '9'))
}

/** Monday 00:00 of the week holding `iso`, local time. */
export function weekStart(iso: string): Date {
  const d = startOfDay(iso)
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7))
  return d
}

function dayKey(iso: string): string {
  const d = new Date(iso)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function monthKey(iso: string): string {
  return dayKey(iso).slice(0, 7)
}

export interface WeekProgress {
  start: string
  end: string
  steps_done: number
  photos: number
}

/** Steps finished and photos taken in each of the last `weeks` weeks, oldest first. The last one is this week. */
export function weeklyProgress(project: Project, now: string, weeks = 6): WeekProgress[] {
  const first = weekStart(now)
  first.setDate(first.getDate() - 7 * (weeks - 1))
  const finished = project.tasks.filter((x) => x.rework_of === null).map(doneAt).filter((x): x is string => !!x)
  return Array.from({ length: weeks }, (_, i) => {
    const start = new Date(first)
    start.setDate(first.getDate() + 7 * i)
    const end = new Date(start)
    end.setDate(start.getDate() + 7)
    const inside = (iso: string): boolean => new Date(iso) >= start && new Date(iso) < end
    return {
      start: start.toISOString(),
      end: end.toISOString(),
      steps_done: finished.filter(inside).length,
      photos: project.site_photos.filter((p) => inside(p.at)).length
    }
  })
}

export interface PhotoGroup {
  /** "2026-12-12" for a day, the Monday's date for a week */
  key: string
  start: string
  photos: SitePhoto[]
}

const newestFirst = (a: SitePhoto, b: SitePhoto): number => b.at.localeCompare(a.at)

function groupPhotos(photos: SitePhoto[], keyOf: (iso: string) => string, startOf: (iso: string) => string): PhotoGroup[] {
  const groups = new Map<string, PhotoGroup>()
  for (const photo of [...photos].sort(newestFirst)) {
    const key = keyOf(photo.at)
    if (!groups.has(key)) groups.set(key, { key, start: startOf(photo.at), photos: [] })
    groups.get(key)!.photos.push(photo)
  }
  return [...groups.values()]
}

/** Site photos day by day, newest day first. */
export function photosByDay(project: Project, stageId?: string): PhotoGroup[] {
  const list = stageId ? project.site_photos.filter((p) => p.stage_id === stageId) : project.site_photos
  return groupPhotos(list, dayKey, (iso) => startOfDay(iso).toISOString())
}

/** Site photos week by week (Monday to Sunday), newest week first. */
export function photosByWeek(project: Project): PhotoGroup[] {
  return groupPhotos(project.site_photos, (iso) => dayKey(weekStart(iso).toISOString()), (iso) => weekStart(iso).toISOString())
}

export interface MonthSummary {
  /** "2026-12" */
  key: string
  start: string
  steps_done: { task_id: string; title: LText }[]
  stages_done: { id: string; title: LText }[]
  photos: SitePhoto[]
  documents: ProjectDocument[]
  /** share of the project finished by the end of the month (or by now for this month) */
  percent: number
  /** stages whose work first moved this month */
  stages_started: { id: string; title: LText }[]
  /** payments confirmed this month */
  payments_made: number
  /** steps due this month that were finished after their day, or are still open past it */
  late: number
}

/** One summary per month that had any activity, newest month first. Worked out from the data, never stored. */
export function monthlySummaries(data: WorkflowData, project: Project, now: string = new Date().toISOString()): MonthSummary[] {
  const primary = project.tasks.filter((x) => x.rework_of === null && x.state !== 'cancelled')
  const stages = stageTimeline(data, project)
  const months = new Set<string>()
  const finished = primary.map((x) => ({ task: x, at: doneAt(x) })).filter((x): x is { task: Task; at: string } => !!x.at)
  for (const x of finished) months.add(monthKey(x.at))
  for (const p of project.site_photos) months.add(monthKey(p.at))
  const papers = project.documents.filter((d) => d.at)
  for (const d of papers) months.add(monthKey(d.at))
  const paid = project.payments.filter((p): p is typeof p & { confirmed_at: string } => p.status === 'confirmed' && !!p.confirmed_at)
  for (const p of paid) months.add(monthKey(p.confirmed_at))
  return [...months]
    .sort()
    .reverse()
    .map((key) => {
      const [y, m] = key.split('-').map(Number)
      const start = new Date(y, m - 1, 1)
      const next = new Date(y, m, 1)
      const inMonth = (iso: string): boolean => monthKey(iso) === key
      const doneByEnd = finished.filter((x) => new Date(x.at) < next).length
      return {
        key,
        start: start.toISOString(),
        steps_done: finished.filter((x) => inMonth(x.at)).map((x) => ({ task_id: x.task.id, title: x.task.title })),
        stages_done: stages.filter((s) => s.finished && inMonth(s.finished)).map((s) => ({ id: s.id, title: s.title })),
        photos: project.site_photos.filter((p) => inMonth(p.at)).sort(newestFirst),
        documents: papers.filter((d) => inMonth(d.at)),
        percent: primary.length === 0 ? 0 : Math.round((doneByEnd / primary.length) * 100),
        stages_started: stages.filter((s) => s.started && inMonth(s.started)).map((s) => ({ id: s.id, title: s.title })),
        payments_made: paid.filter((p) => inMonth(p.confirmed_at)).length,
        late: primary.filter((x) => {
          const due = x.when.due
          if (!due || !inMonth(due) || due >= now) return false
          const at = doneAt(x)
          return at === null || at > due
        }).length
      }
    })
}

/** Subtasks ticked and total, for a list of tasks. */
export function subtaskCount(tasks: Task[]): { done: number; total: number } {
  const all = tasks.flatMap((x) => x.subtasks ?? [])
  return { done: all.filter((s) => s.done).length, total: all.length }
}
