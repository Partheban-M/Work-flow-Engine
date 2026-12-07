// The one place where the "next step" is chosen.
//
// This is a simple dummy. A small language model will replace the body of
// decide() later. Keep the signature: context in, one JSON decision out.
// Nothing here changes data. Every decision goes through validateDecision()
// before it is applied.
import type { DecideContext, Decision, Task } from '../types'
import { lt, t } from '../strings'
import { ASSIGNABLE_STATES, OPEN_STATES, eligiblePartners, freeSlots } from './rules'
import { allSteps, journeyOf, stepOf } from './util'

export function decide(context: DecideContext): Decision {
  const { data, now } = context
  const project = data.projects.find((p) => p.id === context.project_id)
  if (!project) return wait(t('decide.no_project'))
  const journey = journeyOf(data, project)
  const order = allSteps(journey).map((s) => s.id)
  const byJourneyOrder = (a: Task, b: Task): number => order.indexOf(a.step_id) - order.indexOf(b.step_id)

  let task: Task | undefined
  if (context.task_id) {
    task = project.tasks.find((x) => x.id === context.task_id)
  } else {
    const open = project.tasks.filter((x) => OPEN_STATES.includes(x.state)).sort(byJourneyOrder)
    // rework first, then anything the coordinator can assign, then customer to-dos
    task =
      open.find((x) => x.state === 'rework') ??
      open.find((x) => x.state === 'ready' && x.actor_role !== 'customer') ??
      open.find((x) => x.state === 'ready' && x.actor_role === 'customer')
  }
  if (!task) return wait(t('decide.nothing_open'))
  const title = lt(task.title)

  if (task.actor_role === 'customer') {
    if (task.state !== 'ready') return wait(t('decide.nothing_open'))
    return {
      action: 'request_customer_action',
      step: task.step_id,
      task_id: task.id,
      assignee: project.customer_id,
      when: { start: null, end: task.when.due, slot_id: null },
      where: null,
      medium: data.preferences[project.customer_id]?.contact_medium ?? null,
      reason: t('decide.customer_turn', { title })
    }
  }

  if (!ASSIGNABLE_STATES.includes(task.state)) {
    return wait(t('decide.in_hand', { title }))
  }

  const step = stepOf(journey, task.step_id) ?? { actor_role: task.actor_role }
  const candidates = eligiblePartners(data, step)
    .map((partner) => ({ partner, slot: freeSlots(data, partner.id, now)[0] }))
    .filter((c) => c.slot !== undefined)
    .sort((a, b) => a.slot.start.localeCompare(b.slot.start))

  if (candidates.length === 0) {
    return {
      action: 'escalate',
      step: task.step_id,
      task_id: task.id,
      assignee: null,
      when: null,
      where: project.site.address,
      medium: null,
      reason: t('decide.no_one_free', { title })
    }
  }

  const best = candidates[0]
  return {
    action: 'assign',
    step: task.step_id,
    task_id: task.id,
    assignee: best.partner.id,
    when: { start: best.slot.start, end: best.slot.end, slot_id: best.slot.id },
    where: project.site.address,
    medium: best.partner.contact_medium,
    reason: t('decide.earliest_free', { name: best.partner.name, title })
  }
}

function wait(reason: string): Decision {
  return { action: 'wait', step: null, task_id: null, assignee: null, when: null, where: null, medium: null, reason }
}
