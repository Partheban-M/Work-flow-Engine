// Read-only helpers the screens use. No changes to data here.
import type { Appointment, Customer, Draft, FamilyMember, Issue, Journey, LText, Partner, Project, RoadmapStatus, Slot, Stage, Step, Task, WorkflowData } from '../types'
import { freeSlots } from './rules'
import { allSteps, primaryTask, tracksOf } from './util'

export function projectOf(data: WorkflowData, customerId: string): Project | undefined {
  return data.projects.find((p) => p.customer_id === customerId)
}

export function journeyFor(data: WorkflowData, project: Project): Journey | undefined {
  return data.journeys.find((j) => j.id === project.journey_id)
}

export function progress(project: Project): { done: number; total: number } {
  const primary = project.tasks.filter((x) => x.rework_of === null && x.state !== 'cancelled')
  return { done: primary.filter((x) => x.state === 'done').length, total: primary.length }
}

const byDue = (a: Task, b: Task): number => (a.when.due ?? '9').localeCompare(b.when.due ?? '9')

export interface CustomerBuckets {
  todos: Task[]
  inProgress: Task[]
  coming: Task[]
}

/** The customer's home: their to-dos first, then work in progress, then what comes next. */
export function customerBuckets(data: WorkflowData, project: Project): CustomerBuckets {
  const journey = journeyFor(data, project)
  const order = journey ? allSteps(journey).map((s) => s.id) : []
  const inOrder = (a: Task, b: Task): number => order.indexOf(a.step_id) - order.indexOf(b.step_id)
  const active = ['ready', 'assigned', 'accepted', 'in_progress', 'awaiting_review', 'rework', 'blocked']
  return {
    // integrated mode: a to-do the customer started but did not finish is still theirs to finish
    todos: project.tasks.filter((x) => x.actor_role === 'customer' && (x.state === 'ready' || (!!x.backend && x.state === 'in_progress'))).sort(byDue),
    // integrated mode: a to-do the customer sent for approval stays visible while it waits
    inProgress: project.tasks.filter((x) => (x.actor_role !== 'customer' ? active.includes(x.state) : !!x.backend && x.state === 'awaiting_review')).sort(inOrder),
    coming: project.tasks.filter((x) => x.state === 'pending' && project.roadmap_progress[x.step_id] === 'next').sort(inOrder).slice(0, 5)
  }
}

/** Who is looking at the customer app: the customer, or a family member acting for them. */
export interface Viewer {
  customer: Customer
  member: FamilyMember | null
  /** id used for "by" and for notifications */
  id: string
  name: string
}

export function viewerOf(data: WorkflowData, customerId: string | null, memberId: string | null): Viewer | undefined {
  const customer = data.customers.find((c) => c.id === customerId)
  if (!customer) return undefined
  const member = customer.family.find((m) => m.id === memberId) ?? null
  return { customer, member, id: member?.id ?? customer.id, name: member?.name ?? customer.name }
}

export function memberById(data: WorkflowData, id: string | null | undefined): FamilyMember | undefined {
  if (!id) return undefined
  for (const c of data.customers) {
    const m = c.family.find((x) => x.id === id)
    if (m) return m
  }
  return undefined
}

/** To-dos this viewer should act on: everything for the customer, only handed-over ones for a family member. */
export function todosFor(data: WorkflowData, project: Project, viewer: Viewer): { mine: Task[]; handedOver: Task[] } {
  const all = customerBuckets(data, project).todos
  if (viewer.member) return { mine: all.filter((x) => x.delegate?.to === viewer.member!.id), handedOver: [] }
  return { mine: all.filter((x) => !x.delegate), handedOver: all.filter((x) => x.delegate) }
}

export function draftsFor(project: Project, viewer: Viewer): Draft[] {
  return project.drafts.filter((d) => d.by === viewer.id).sort((a, b) => b.at.localeCompare(a.at))
}

export interface TrackSummary {
  id: string
  title: LText
  art: string
  stages: Stage[]
  steps: Step[]
  statuses: RoadmapStatus[]
  done: number
  total: number
  /** steps that are going on now, blocked first */
  active: Task[]
  /** the next step when nothing is going on */
  next: Step | null
  blocked: boolean
  finished: boolean
}

const ACTIVE_ORDER = ['in_progress', 'awaiting_review', 'accepted', 'assigned', 'ready']
const rank = (task: Task): number => {
  const i = ACTIVE_ORDER.indexOf(task.state)
  return i < 0 ? ACTIVE_ORDER.length : i
}

/** One summary per track, so the roadmap can show the tracks side by side. */
export function trackSummaries(data: WorkflowData, project: Project): TrackSummary[] {
  const journey = journeyFor(data, project)
  if (!journey) return []
  return tracksOf(journey).map((track) => {
    const steps = track.stages.flatMap((s) => s.steps)
    const statuses = steps.map((s) => project.roadmap_progress[s.id] ?? 'upcoming')
    const tasks = steps.map((s) => primaryTask(project, s.id))
    const blockedTasks = tasks.filter((x, i): x is Task => !!x && statuses[i] === 'blocked')
    const currentTasks = tasks.filter((x, i): x is Task => !!x && statuses[i] === 'current')
    const nextIndex = statuses.findIndex((s) => s === 'next')
    const done = statuses.filter((s) => s === 'done').length
    return {
      id: track.id,
      title: track.title,
      art: track.art,
      stages: track.stages,
      steps,
      statuses,
      done,
      total: steps.length,
      // work that is really going on comes first, then what is assigned, then what is waiting to start
      active: [...blockedTasks, ...[...currentTasks].sort((a, b) => rank(a) - rank(b))],
      next: nextIndex >= 0 ? steps[nextIndex] : null,
      blocked: blockedTasks.length > 0,
      finished: steps.length > 0 && done === steps.length
    }
  })
}

export function trackOfStep(journey: Journey, stepId: string): { id: string; title: LText; art: string } | undefined {
  return tracksOf(journey).find((track) => track.stages.some((s) => s.steps.some((x) => x.id === stepId)))
}

/** Steps this step is still waiting for, with the track each one belongs to. */
export function waitingFor(data: WorkflowData, project: Project, task: Task): { step: Step; track: { id: string; title: LText; art: string } | undefined }[] {
  const journey = journeyFor(data, project)
  if (!journey) return []
  const step = allSteps(journey).find((s) => s.id === task.step_id)
  if (!step || task.state !== 'pending') return []
  return step.depends_on
    .map((id) => allSteps(journey).find((s) => s.id === id))
    .filter((s): s is Step => !!s && primaryTask(project, s.id)?.state !== 'done')
    .map((s) => ({ step: s, track: trackOfStep(journey, s.id) }))
}

/** Partners the app recommends booking inside a step, as an add-on. */
export function addonPartners(data: WorkflowData, step: Step | undefined): Partner[] {
  const wanted = step?.addons ?? []
  if (wanted.length === 0) return []
  return data.partners.filter((p) => p.onboarded && ((p.role === 'architect' && wanted.includes('architect')) || (p.role === 'vendor' && wanted.includes(p.category))))
}

export function openIssues(project: Project, taskId?: string): Issue[] {
  return project.issues.filter((i) => !i.resolved && (taskId === undefined || i.task_id === taskId))
}

/** What a customer should read under a problem (the stored next step is written for the coordinator). */
export function customerNextKey(project: Project, issue: Issue): string {
  const task = project.tasks.find((x) => x.id === issue.task_id)
  if (issue.type === 'missed_deadline' && task?.actor_role === 'customer') return 'customer.home.issue_next.own_late'
  return `customer.home.issue_next.${issue.type}`
}

export function nextFree(data: WorkflowData, partnerId: string, now: string): Slot | undefined {
  return freeSlots(data, partnerId, now)[0]
}

export function partnerById(data: WorkflowData, id: string | null): Partner | undefined {
  return data.partners.find((p) => p.id === id)
}

export function liveAppointments(project: Project, now: string): Appointment[] {
  return project.appointments
    .filter((a) => (a.state === 'requested' || a.state === 'accepted' || a.state === 'proposed') && new Date(a.end) > new Date(now))
    .sort((a, b) => a.start.localeCompare(b.start))
}

export function unread(data: WorkflowData, kind: 'customer' | 'partner', id: string, severity?: 'critical' | 'info') {
  return data.notifications
    .filter((n) => n.to.kind === kind && n.to.id === id && !n.read && (!severity || n.severity === severity))
    .sort((a, b) => b.at.localeCompare(a.at))
}

export interface TaskRef {
  project: Project
  task: Task
}

export interface AppointmentRef {
  project: Project
  appointment: Appointment
}

/** Every task given to one partner, across all projects. */
export function tasksFor(data: WorkflowData, partnerId: string): TaskRef[] {
  return data.projects.flatMap((project) => project.tasks.filter((task) => task.who.assignee_id === partnerId).map((task) => ({ project, task })))
}

export function appointmentsFor(data: WorkflowData, partnerId: string): AppointmentRef[] {
  return data.projects
    .flatMap((project) => project.appointments.filter((a) => a.partner_id === partnerId).map((appointment) => ({ project, appointment })))
    .sort((a, b) => a.appointment.start.localeCompare(b.appointment.start))
}

/** Tasks a coordinator can assign right now: ready or needing rework, for a partner role. */
export function assignable(data: WorkflowData): TaskRef[] {
  return data.projects.flatMap((project) =>
    project.tasks
      .filter((task) => (task.state === 'ready' || task.state === 'rework') && task.actor_role !== 'customer' && task.actor_role !== 'coordinator')
      .map((task) => ({ project, task }))
  )
}

/** Tasks that are with a partner: assigned, accepted, in progress or waiting for inspection. */
export function inHand(data: WorkflowData): TaskRef[] {
  const states = ['assigned', 'accepted', 'in_progress', 'awaiting_review']
  return data.projects.flatMap((project) =>
    project.tasks.filter((task) => states.includes(task.state) && task.actor_role !== 'customer').map((task) => ({ project, task }))
  )
}

export function customerOf(data: WorkflowData, project: Project): string {
  return data.customers.find((c) => c.id === project.customer_id)?.name ?? ''
}

export function stepFor(data: WorkflowData, project: Project, task: Task) {
  const journey = journeyFor(data, project)
  return journey ? allSteps(journey).find((s) => s.id === task.step_id) : undefined
}

export { freeSlots }
