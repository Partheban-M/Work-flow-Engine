// The customer's team (partners assigned to the project), chat, calls, ratings,
// and the smart-notification categories. Read-only helpers: no changes to data here.
import type { Appointment, ChatMessage, Notification, Partner, Project, Rating, Task, WorkflowData } from '../types'
import { freeSlots } from './rules'

/** How a partner is named on the customer's team. */
export type TeamRole = 'contractor' | 'architect' | 'electrician_plumber' | 'electrician' | 'plumber' | 'painter' | 'quality_checker' | 'coordinator' | 'supplier'

export function teamRole(partner: Partner): TeamRole {
  if (partner.role === 'architect') return 'architect'
  if (partner.role === 'quality_checker') return 'quality_checker'
  if (partner.role === 'coordinator') return 'coordinator'
  if (partner.role === 'vendor') return 'supplier'
  const skills = partner.skills
  if (skills.includes('electrical_plumbing')) return 'electrician_plumber'
  if (skills.includes('electrical')) return 'electrician'
  if (skills.includes('plumbing')) return 'plumber'
  if (skills.includes('painting')) return 'painter'
  return 'contractor'
}

const TEAM_ORDER: TeamRole[] = ['coordinator', 'contractor', 'architect', 'electrician_plumber', 'electrician', 'plumber', 'painter', 'quality_checker', 'supplier']

/**
 * Partners actively assigned to this project: put on the team by the coordinator,
 * given a step of the work, or receiving one of its payments. Vendors the customer
 * only browsed or asked for a visit are not on the team.
 */
export function teamOf(data: WorkflowData, project: Project): Partner[] {
  const ids = new Set<string>()
  for (const m of project.team) ids.add(m.partner_id)
  for (const x of project.tasks) if (x.state !== 'cancelled' && x.who.assignee_id) ids.add(x.who.assignee_id)
  for (const p of project.payments) if (p.payee_id) ids.add(p.payee_id)
  const rank = (p: Partner): number => TEAM_ORDER.indexOf(teamRole(p))
  return data.partners.filter((p) => ids.has(p.id)).sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name))
}

export function onTeam(data: WorkflowData, project: Project, partnerId: string): boolean {
  return teamOf(data, project).some((p) => p.id === partnerId)
}

/** Projects where this partner is on the team, for the partner app's messages. */
export function projectsOfPartner(data: WorkflowData, partnerId: string): Project[] {
  return data.projects.filter((p) => onTeam(data, p, partnerId))
}

/** Steps of this project the partner worked on. */
export function workOn(project: Project, partnerId: string): { done: Task[]; open: Task[] } {
  const mine = project.tasks.filter((x) => x.who.assignee_id === partnerId && x.state !== 'cancelled')
  return { done: mine.filter((x) => x.state === 'done'), open: mine.filter((x) => x.state !== 'done') }
}

export function thread(project: Project, partnerId: string): ChatMessage[] {
  return project.messages.filter((m) => m.partner_id === partnerId).sort((a, b) => a.at.localeCompare(b.at))
}

/** Messages the reader has not seen yet: written by the other side and not read. */
export function unreadMessages(project: Project, partnerId: string, reader: 'customer' | 'partner'): number {
  return project.messages.filter((m) => m.partner_id === partnerId && m.from !== reader && !m.read).length
}

/** All ratings a partner has, across projects. */
export function ratingsOf(data: WorkflowData, partnerId: string): Rating[] {
  return data.projects.flatMap((p) => p.ratings.filter((r) => r.partner_id === partnerId)).sort((a, b) => b.updated_at.localeCompare(a.updated_at))
}

export function averageRating(data: WorkflowData, partnerId: string): { average: number | null; count: number } {
  const all = ratingsOf(data, partnerId)
  if (all.length === 0) return { average: null, count: 0 }
  const sum = all.reduce((n, r) => n + r.stars, 0)
  return { average: Math.round((sum / all.length) * 10) / 10, count: all.length }
}

/** Finished work of this partner the viewer can rate, each with the rating already given (if any). */
export function rateable(project: Project, partnerId: string, by: string): { task: Task; rating: Rating | undefined }[] {
  return workOn(project, partnerId).done.map((task) => ({ task, rating: project.ratings.find((r) => r.task_id === task.id && r.by === by) }))
}

export function meetingsWith(project: Project, partnerId: string): Appointment[] {
  return project.appointments.filter((a) => a.partner_id === partnerId).sort((a, b) => a.start.localeCompare(b.start))
}

/** Days (local midnight ISO) on which the partner has free slots, soonest first. */
export function freeDays(data: WorkflowData, partnerId: string, now: string): string[] {
  const days: string[] = []
  for (const s of freeSlots(data, partnerId, now)) {
    const d = new Date(s.start)
    d.setHours(0, 0, 0, 0)
    const iso = d.toISOString()
    if (!days.includes(iso)) days.push(iso)
  }
  return days
}

export function freeSlotsOn(data: WorkflowData, partnerId: string, day: string, now: string) {
  const want = new Date(day).toDateString()
  return freeSlots(data, partnerId, now).filter((s) => new Date(s.start).toDateString() === want)
}

// ---- smart notifications ----------------------------------------------------

export type NotificationCategory = 'meeting' | 'payment' | 'task' | 'approval' | 'delay' | 'other'
export const NOTIFICATION_CATEGORIES: NotificationCategory[] = ['meeting', 'payment', 'task', 'approval', 'delay', 'other']

const BY_TYPE: Record<string, NotificationCategory> = {
  meeting_reminder: 'meeting',
  appointment_request: 'meeting',
  appointment_accepted: 'meeting',
  appointment_declined: 'meeting',
  appointment_proposed: 'meeting',
  appointment_cancelled: 'meeting',
  payment_due: 'payment',
  payment_reminder: 'payment',
  payment_to_confirm: 'payment',
  payment_logged: 'payment',
  payment_confirmed: 'payment',
  payment_not_received: 'payment',
  todo_ready: 'task',
  reminder_due: 'task',
  task_due: 'task',
  task_ready: 'task',
  task_assigned: 'task',
  task_accepted: 'task',
  task_done: 'task',
  delegated: 'task',
  delegate_done: 'task',
  delegate_back: 'task',
  missing_details: 'task',
  approval_due: 'approval',
  document_added: 'approval',
  document_approved: 'approval',
  document_rejected: 'approval',
  inspection_passed: 'approval',
  change_request: 'approval',
  change_answered: 'approval',
  delay: 'delay',
  inspection_failed: 'delay',
  no_one_free: 'delay',
  declined: 'delay'
}

export function categoryOf(n: Notification): NotificationCategory {
  return BY_TYPE[n.type] ?? 'other'
}

export function notificationsFor(data: WorkflowData, kind: 'customer' | 'partner', id: string): Notification[] {
  return data.notifications.filter((n) => n.to.kind === kind && n.to.id === id).sort((a, b) => b.at.localeCompare(a.at))
}

export function unreadByCategory(list: Notification[]): Record<NotificationCategory | 'all', number> {
  const out = { all: 0, meeting: 0, payment: 0, task: 0, approval: 0, delay: 0, other: 0 }
  for (const n of list) {
    if (n.read) continue
    out.all += 1
    out[categoryOf(n)] += 1
  }
  return out
}

/** Where tapping a notification takes the customer. The most specific thing it is about wins. */
export type NotificationTarget =
  | { kind: 'payment'; id: string }
  | { kind: 'paper'; id: string }
  | { kind: 'meeting'; id: string; partner_id: string }
  | { kind: 'task'; id: string }
  | { kind: 'stage'; id: string }
  | { kind: 'vendor'; id: string }
  | { kind: 'none' }

export function notificationTarget(data: WorkflowData, n: Notification): NotificationTarget {
  const project = data.projects.find((p) => p.id === n.ref.project_id)
  const r = n.ref
  if (r.payment_id && project?.payments.some((x) => x.id === r.payment_id)) return { kind: 'payment', id: r.payment_id }
  if (r.document_id && project?.documents.some((x) => x.id === r.document_id)) return { kind: 'paper', id: r.document_id }
  if (r.appointment_id) {
    const a = project?.appointments.find((x) => x.id === r.appointment_id)
    if (a) return { kind: 'meeting', id: a.id, partner_id: a.partner_id }
  }
  if (r.task_id && project?.tasks.some((x) => x.id === r.task_id)) {
    // a payment step opens its payment
    const pay = project.payments.find((x) => x.task_id === r.task_id)
    if (pay && categoryOf(n) === 'payment') return { kind: 'payment', id: pay.id }
    return { kind: 'task', id: r.task_id }
  }
  if (r.stage_id) return { kind: 'stage', id: r.stage_id }
  if (r.partner_id) return { kind: 'vendor', id: r.partner_id }
  return { kind: 'none' }
}
