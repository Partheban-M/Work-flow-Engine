// Task states, who may do a step, free time, notifications and issues.
import type {
  Issue,
  IssueType,
  Notification,
  Partner,
  Project,
  Slot,
  SlotRef,
  Step,
  Task,
  TaskState,
  WorkflowData
} from '../types'
import { EngineError, newId, overlaps } from './util'
import { label } from '../strings'

export const TASK_STATES: TaskState[] = [
  'pending',
  'ready',
  'assigned',
  'accepted',
  'in_progress',
  'awaiting_review',
  'done',
  'blocked',
  'rework',
  'cancelled'
]

/** The only moves a task may make. Anything else is refused. */
export const TRANSITIONS: Record<TaskState, TaskState[]> = {
  pending: ['ready', 'cancelled'],
  // ready -> awaiting_review: a payment the customer logged, waiting for the receiver to confirm
  ready: ['assigned', 'done', 'blocked', 'cancelled', 'awaiting_review'],
  assigned: ['accepted', 'ready', 'rework', 'cancelled'],
  accepted: ['in_progress', 'ready', 'rework', 'cancelled'],
  in_progress: ['awaiting_review', 'done', 'blocked'],
  // awaiting_review -> ready: the receiver said the payment did not arrive
  awaiting_review: ['done', 'ready'],
  blocked: ['ready', 'cancelled'],
  rework: ['assigned', 'cancelled'],
  done: [],
  cancelled: []
}

/** States in which a task is waiting for someone to act. */
export const OPEN_STATES: TaskState[] = ['ready', 'assigned', 'accepted', 'in_progress', 'rework']
/** States in which a coordinator can assign the task. */
export const ASSIGNABLE_STATES: TaskState[] = ['ready', 'rework']

export function setState(
  task: Task,
  to: TaskState,
  by: string,
  now: string,
  extra: { note?: string; photo?: string } = {}
): void {
  if (!TRANSITIONS[task.state].includes(to)) {
    throw new EngineError('bad_state', { state: label('state', task.state) })
  }
  const entry = { at: now, by, from: task.state, to, ...extra }
  if (!entry.note) delete entry.note
  if (!entry.photo) delete entry.photo
  task.history.push(entry)
  task.state = to
}

export function isEligible(partner: Partner, step: Pick<Step, 'actor_role' | 'skill' | 'category'>): boolean {
  if (!partner.onboarded || partner.role !== step.actor_role) return false
  if (step.skill && !partner.skills.includes(step.skill)) return false
  if (step.category && partner.category !== step.category) return false
  return true
}

export function eligiblePartners(data: WorkflowData, step: Pick<Step, 'actor_role' | 'skill' | 'category'>): Partner[] {
  return data.partners.filter((p) => isEligible(p, step))
}

/** Free, future slots of one partner that do not clash with any of their bookings. */
export function freeSlots(data: WorkflowData, partnerId: string, now: string): Slot[] {
  const mine = data.availability.filter((s) => s.partner_id === partnerId)
  const booked = mine.filter((s) => s.status === 'booked')
  return mine
    .filter((s) => s.status === 'free' && new Date(s.end) > new Date(now))
    .filter((s) => !booked.some((b) => overlaps(s.start, s.end, b.start, b.end)))
    .sort((a, b) => a.start.localeCompare(b.start))
}

/**
 * The single place where time gets booked. A slot can hold one booking only,
 * and it is checked again here on fresh data, so double booking cannot happen.
 */
export function bookSlot(data: WorkflowData, slotId: string, partnerId: string, ref: SlotRef, now: string): Slot {
  const slot = data.availability.find((s) => s.id === slotId)
  if (!slot || slot.partner_id !== partnerId) throw new EngineError('slot_not_free')
  if (slot.status === 'booked') throw new EngineError('slot_taken')
  if (slot.status !== 'free') throw new EngineError('slot_not_free')
  if (new Date(slot.end) <= new Date(now)) throw new EngineError('slot_past')
  const clash = data.availability.some(
    (s) => s.partner_id === partnerId && s.status === 'booked' && overlaps(s.start, s.end, slot.start, slot.end)
  )
  if (clash) throw new EngineError('slot_taken')
  slot.status = 'booked'
  slot.booked_ref = ref
  return slot
}

export function releaseSlot(data: WorkflowData, slotId: string | null): void {
  if (!slotId) return
  const slot = data.availability.find((s) => s.id === slotId)
  if (!slot || slot.status !== 'booked') return
  slot.status = 'free'
  slot.booked_ref = null
}

export function notify(
  data: WorkflowData,
  to: Notification['to'],
  severity: Notification['severity'],
  type: string,
  message: string,
  ref: Notification['ref'],
  now: string
): void {
  data.notifications.push({ id: newId('ntf'), to, severity, type, message, ref, read: false, at: now })
}

export function notifyCoordinators(
  data: WorkflowData,
  severity: Notification['severity'],
  type: string,
  message: string,
  ref: Notification['ref'],
  now: string
): void {
  for (const p of data.partners.filter((x) => x.role === 'coordinator')) {
    notify(data, { kind: 'partner', id: p.id }, severity, type, message, ref, now)
  }
}

/** Opens an issue unless the same one is already open. Returns it only when new. */
export function openIssue(
  project: Project,
  type: IssueType,
  taskId: string | null,
  message: string,
  nextStep: string,
  now: string
): Issue | null {
  const existing = project.issues.find((i) => !i.resolved && i.type === type && i.task_id === taskId)
  if (existing) return null
  const issue: Issue = {
    id: newId('iss'),
    type,
    task_id: taskId,
    message,
    next_step: nextStep,
    resolved: false,
    at: now,
    resolved_at: null
  }
  project.issues.push(issue)
  return issue
}

export function resolveIssues(project: Project, type: IssueType, taskId: string | null, now: string): void {
  for (const issue of project.issues) {
    if (!issue.resolved && issue.type === type && issue.task_id === taskId) {
      issue.resolved = true
      issue.resolved_at = now
    }
  }
}
