// Runs after every change: unlocks steps, raises and clears issues, refreshes the roadmap.
import type { Project, RoadmapStatus, Task, WorkflowData } from '../types'
import { lt, t } from '../strings'
import {
  ASSIGNABLE_STATES,
  OPEN_STATES,
  eligiblePartners,
  freeSlots,
  notify,
  notifyCoordinators,
  openIssue,
  resolveIssues,
  setState
} from './rules'
import { addDays, allSteps, atTime, journeyOf, partnerName, primaryTask, stepOf } from './util'

const ENGINE = 'engine'
const DAY = 24 * 60 * 60 * 1000

export function advance(data: WorkflowData, now: string): void {
  for (const project of data.projects) {
    unlockSteps(data, project, now)
    checkDeadlines(data, project, now)
    checkNoOneFree(data, project, now)
    remind(data, project, now)
    project.roadmap_progress = computeRoadmap(data, project)
    project.approvals = computeApprovals(project)
  }
}

function depsMet(project: Project, task: Task, dependsOn: string[]): boolean {
  return dependsOn.every((stepId) => {
    const dep = primaryTask(project, stepId)
    if (!dep) return true
    if (dep.state === 'done') return true
    // an inspection can start once the work is finished and waiting for review
    return task.kind === 'inspection' && dep.state === 'awaiting_review'
  })
}

function unlockSteps(data: WorkflowData, project: Project, now: string): void {
  const journey = journeyOf(data, project)
  const customer = data.customers.find((c) => c.id === project.customer_id)
  let changed = true
  while (changed) {
    changed = false
    for (const task of project.tasks) {
      if (task.state !== 'pending') continue
      const step = stepOf(journey, task.step_id)
      if (!step || !depsMet(project, task, step.depends_on)) continue

      setState(task, 'ready', ENGINE, now)
      task.when.due = atTime(addDays(now, step.due_in_days ?? 3), 18)
      task.where = task.where || project.site.address
      changed = true
      const ref = { project_id: project.id, task_id: task.id }
      const title = lt(task.title)

      if (task.actor_role === 'customer') {
        task.who.assignee_id = project.customer_id
        task.medium = data.preferences[project.customer_id]?.contact_medium ?? null
        notify(data, { kind: 'customer', id: project.customer_id }, 'info', 'todo_ready', t('engine.todo_ready', { title }), ref, now)
      } else if (task.actor_role === 'coordinator') {
        // coordinator steps need no assignment: they go straight to the coordinator
        const coordinator = data.partners.find((p) => p.role === 'coordinator' && p.onboarded)
        if (coordinator) {
          task.who = { assignee_id: coordinator.id, assigned_by: ENGINE }
          task.medium = coordinator.contact_medium
          setState(task, 'assigned', ENGINE, now)
          setState(task, 'accepted', ENGINE, now)
          notify(data, { kind: 'partner', id: coordinator.id }, 'info', 'task_assigned', t('engine.task_for_you', { title, customer: customer?.name ?? '' }), ref, now)
        }
      } else {
        notifyCoordinators(data, 'info', 'task_ready', t('engine.task_ready', { title, customer: customer?.name ?? '' }), ref, now)
      }
    }
  }
}

function checkDeadlines(data: WorkflowData, project: Project, now: string): void {
  const nowMs = new Date(now).getTime()
  for (const task of project.tasks) {
    const open = OPEN_STATES.includes(task.state)
    const dueMs = task.when.due ? new Date(task.when.due).getTime() : null
    const late = open && dueMs !== null && dueMs < nowMs
    const ref = { project_id: project.id, task_id: task.id }
    const title = lt(task.title)

    if (!late) {
      resolveIssues(project, 'missed_deadline', task.id, now)
    } else {
      const forCustomer = task.actor_role === 'customer'
      const issue = openIssue(
        project,
        'missed_deadline',
        task.id,
        t('engine.missed_deadline', { title }),
        forCustomer ? t('engine.missed_deadline_next_customer') : t('engine.missed_deadline_next_partner'),
        now
      )
      if (issue) {
        notify(data, { kind: 'customer', id: project.customer_id }, 'critical', 'delay', forCustomer ? t('engine.delay_customer_own', { title }) : t('engine.delay_customer', { title }), ref, now)
        notifyCoordinators(data, 'critical', 'delay', t('engine.missed_deadline', { title }), ref, now)
      }
    }

    // approvals and payments get one reminder when they are due within a day
    const dueSoon =
      task.actor_role === 'customer' &&
      task.state === 'ready' &&
      (task.kind === 'approval' || task.kind === 'payment') &&
      dueMs !== null &&
      dueMs >= nowMs &&
      dueMs - nowMs <= DAY
    if (dueSoon) {
      const type = task.kind === 'approval' ? 'approval_due' : 'payment_due'
      const already = data.notifications.some((n) => n.type === type && n.ref.task_id === task.id)
      if (!already) {
        notify(data, { kind: 'customer', id: project.customer_id }, 'critical', type, t(`engine.${type}`, { title }), ref, now)
      }
    }
  }
}

function checkNoOneFree(data: WorkflowData, project: Project, now: string): void {
  const journey = journeyOf(data, project)
  for (const task of project.tasks) {
    const needsPartner = task.actor_role !== 'customer' && task.actor_role !== 'coordinator'
    if (!needsPartner || !ASSIGNABLE_STATES.includes(task.state)) {
      resolveIssues(project, 'no_one_free', task.id, now)
      continue
    }
    const step = stepOf(journey, task.step_id) ?? { actor_role: task.actor_role }
    const someoneFree = eligiblePartners(data, step).some((p) => freeSlots(data, p.id, now).length > 0)
    if (someoneFree) {
      resolveIssues(project, 'no_one_free', task.id, now)
    } else {
      const title = lt(task.title)
      const issue = openIssue(project, 'no_one_free', task.id, t('engine.no_one_free', { title }), t('engine.no_one_free_next'), now)
      if (issue) {
        notifyCoordinators(data, 'critical', 'no_one_free', t('engine.no_one_free', { title }), { project_id: project.id, task_id: task.id }, now)
      }
    }
  }
}

/** Sends each reminder once: meetings today or tomorrow, payments due within 3 days (or late), the customer's to-dos due within 3 days. */
function remind(data: WorkflowData, project: Project, now: string): void {
  const nowMs = new Date(now).getTime()
  const within = (iso: string | null, ms: number): boolean => {
    if (!iso) return false
    const at = new Date(iso).getTime()
    return at >= nowMs && at - nowMs <= ms
  }
  const sent = (type: string, toId: string, key: (n: WorkflowData['notifications'][number]) => boolean): boolean =>
    data.notifications.some((n) => n.type === type && n.to.id === toId && key(n))

  const endOfTomorrow = new Date(now)
  endOfTomorrow.setDate(endOfTomorrow.getDate() + 1)
  endOfTomorrow.setHours(23, 59, 59, 999)
  for (const a of project.appointments) {
    if (a.state !== 'accepted' || !within(a.start, endOfTomorrow.getTime() - nowMs)) continue
    const ref = { project_id: project.id, appointment_id: a.id, partner_id: a.partner_id }
    const when = new Date(a.start).toLocaleString('en-IN', { weekday: 'short', hour: 'numeric', minute: '2-digit' })
    if (!sent('meeting_reminder', a.customer_id, (n) => n.ref.appointment_id === a.id)) {
      notify(data, { kind: 'customer', id: a.customer_id }, 'info', 'meeting_reminder', t('engine.meeting_reminder', { name: partnerName(data, a.partner_id), purpose: a.purpose, when }), ref, now)
    }
    if (!sent('meeting_reminder', a.partner_id, (n) => n.ref.appointment_id === a.id)) {
      notify(data, { kind: 'partner', id: a.partner_id }, 'info', 'meeting_reminder', t('engine.meeting_reminder', { name: partnerName(data, a.customer_id), purpose: a.purpose, when }), ref, now)
    }
  }

  for (const pay of project.payments) {
    if (pay.status !== 'pending') continue
    const task = pay.task_id ? project.tasks.find((x) => x.id === pay.task_id) : undefined
    if (!task || task.state !== 'ready' || !task.when.due) continue
    const late = new Date(task.when.due).getTime() < nowMs
    if (!late && !within(task.when.due, 3 * DAY)) continue
    if (sent('payment_reminder', project.customer_id, (n) => n.ref.payment_id === pay.id)) continue
    notify(data, { kind: 'customer', id: project.customer_id }, 'info', 'payment_reminder', t(late ? 'engine.payment_overdue' : 'engine.payment_reminder', { title: lt(pay.title) }), { project_id: project.id, payment_id: pay.id, task_id: task.id }, now)
  }

  // the customer's own reminders: one notification when the time comes
  for (const r of project.reminders) {
    if (r.done || !r.due || new Date(r.due).getTime() > nowMs) continue
    if (sent('reminder_due', r.by, (n) => n.ref.reminder_id === r.id)) continue
    notify(data, { kind: 'customer', id: r.by }, 'info', 'reminder_due', t('engine.reminder_due', { text: r.text }), { project_id: project.id, reminder_id: r.id }, now)
  }

  for (const task of project.tasks) {
    if (task.actor_role !== 'customer' || task.state !== 'ready' || task.kind === 'payment' || task.kind === 'approval') continue
    if (!within(task.when.due, 3 * DAY)) continue
    const to = task.delegate?.to ?? project.customer_id
    if (sent('task_due', to, (n) => n.ref.task_id === task.id)) continue
    notify(data, { kind: 'customer', id: to }, 'info', 'task_due', t('engine.task_due', { title: lt(task.title) }), { project_id: project.id, task_id: task.id, stage_id: task.stage_id }, now)
  }
}

const BLOCKING_ISSUES = ['failed_inspection', 'no_one_free', 'declined']

export function computeRoadmap(data: WorkflowData, project: Project): Record<string, RoadmapStatus> {
  const journey = journeyOf(data, project)
  const out: Record<string, RoadmapStatus> = {}
  for (const step of allSteps(journey)) {
    const task = primaryTask(project, step.id)
    if (!task) {
      out[step.id] = 'upcoming'
      continue
    }
    const related = project.tasks.filter((x) => x.step_id === step.id)
    const relatedIds = related.map((x) => x.id)
    const hasIssue = project.issues.some((i) => !i.resolved && i.task_id && relatedIds.includes(i.task_id) && BLOCKING_ISSUES.includes(i.type))
    const reworkOpen = related.some((x) => x.rework_of && x.state !== 'done' && x.state !== 'cancelled')
    if (task.state === 'done') out[step.id] = 'done'
    else if (task.state === 'cancelled') out[step.id] = 'upcoming'
    else if (task.state === 'blocked' || hasIssue || reworkOpen) out[step.id] = 'blocked'
    else if (task.state !== 'pending') out[step.id] = 'current'
    else {
      const depsStarted = step.depends_on.every((d) => {
        const dep = primaryTask(project, d)
        return !dep || dep.state !== 'pending'
      })
      out[step.id] = depsStarted ? 'next' : 'upcoming'
    }
  }
  return out
}

function computeApprovals(project: Project): Project['approvals'] {
  return project.tasks
    .filter((x) => x.kind === 'approval' && x.rework_of === null)
    .map((x) => ({
      step_id: x.step_id,
      title: lt(x.title),
      status: x.state === 'done' ? 'done' : x.state === 'ready' ? 'needed' : 'waiting'
    }))
}

export { partnerName }
