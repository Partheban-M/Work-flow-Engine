// Checks a decision before it is applied. decide() is not trusted: today it is
// a dummy, later it will be a language model.
import type { Decision, Project, Task, WorkflowData } from '../types'
import { MEDIA } from '../types'
import { t } from '../strings'
import { ASSIGNABLE_STATES, isEligible } from './rules'
import { journeyOf, stepOf } from './util'

export type Validation = { ok: true; task: Task | null } | { ok: false; detail: string }

const ACTIONS = ['assign', 'request_customer_action', 'escalate', 'wait']

export function validateDecision(data: WorkflowData, project: Project, decision: Decision, now: string): Validation {
  const bad = (key: string, vars: Record<string, string> = {}): Validation => ({ ok: false, detail: t(`validate.${key}`, vars) })

  if (!decision || typeof decision !== 'object') return bad('shape')
  if (!ACTIONS.includes(decision.action)) return bad('action')
  if (typeof decision.reason !== 'string' || decision.reason.trim() === '') return bad('reason')
  if (decision.medium !== null && !MEDIA.includes(decision.medium)) return bad('medium')
  if (decision.action === 'wait') return { ok: true, task: null }

  const task = decision.task_id
    ? project.tasks.find((x) => x.id === decision.task_id)
    : project.tasks.find((x) => x.step_id === decision.step && ASSIGNABLE_STATES.includes(x.state)) ??
      project.tasks.find((x) => x.step_id === decision.step)
  if (!task) return bad('step')
  if (decision.step !== null && decision.step !== task.step_id) return bad('step')

  if (decision.action === 'request_customer_action') {
    if (task.actor_role !== 'customer') return bad('not_customer_step')
    if (task.state !== 'ready') return bad('task_not_open')
    return { ok: true, task }
  }

  if (task.actor_role === 'customer' || task.actor_role === 'coordinator') return bad('not_assignable')
  if (!ASSIGNABLE_STATES.includes(task.state)) return bad('task_not_open')
  if (decision.action === 'escalate') return { ok: true, task }

  // assign
  const partner = data.partners.find((p) => p.id === decision.assignee)
  if (!partner) return bad('assignee')
  const step = stepOf(journeyOf(data, project), task.step_id) ?? { actor_role: task.actor_role }
  if (!isEligible(partner, step)) return bad('not_eligible', { name: partner.name })
  const slotId = decision.when?.slot_id
  const slot = data.availability.find((s) => s.id === slotId)
  if (!slot || slot.partner_id !== partner.id) return bad('slot')
  if (slot.status !== 'free') return bad('slot_not_free', { name: partner.name })
  if (new Date(slot.end) <= new Date(now)) return bad('slot_past')
  if (decision.when?.start !== slot.start || decision.when?.end !== slot.end) return bad('slot_mismatch')
  return { ok: true, task }
}
