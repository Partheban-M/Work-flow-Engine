import { describe, expect, it } from 'vitest'
import { buildSeed, checkShape } from '../src/shared/seed'
import { applyAction } from '../src/shared/engine/actions'
import { decide } from '../src/shared/engine/decide'
import { validateDecision } from '../src/shared/engine/validate'
import { EngineError } from '../src/shared/engine/util'
import type { Action, Project, Task, WorkflowData } from '../src/shared/types'

const NOW = new Date(2026, 11, 7, 8, 0, 0).toISOString() // Monday 8 am, local time
const fresh = (): WorkflowData => buildSeed(NOW)
const run = (data: WorkflowData, action: Action) => applyAction(data, action, { now: NOW })
const project = (data: WorkflowData): Project => data.projects[0]
const task = (data: WorkflowData, step: string): Task => project(data).tasks.find((t) => t.step_id === step && !t.rework_of)!
const code = (fn: () => unknown): string => {
  try {
    fn()
  } catch (e) {
    if (e instanceof EngineError) {
      expect(e.message.length).toBeGreaterThan(0)
      expect(e.next_step.length).toBeGreaterThan(0)
      return e.code
    }
    throw e
  }
  return 'no error'
}
const PID = 'prj_karthik_home'

/** Assign with decide(), accept and start. Returns the assignee. */
function assignAndStart(data: WorkflowData, step: string): string {
  const t = project(data).tasks.find((x) => x.step_id === step && ['ready', 'rework'].includes(x.state))!
  const decision = decide({ data, project_id: PID, task_id: t.id, now: NOW })
  expect(decision.action).toBe('assign')
  run(data, { type: 'decision.apply', project_id: PID, decision, by: 'par_meena' })
  const who = t.who.assignee_id!
  run(data, { type: 'task.respond', project_id: PID, task_id: t.id, by: who, accept: true })
  run(data, { type: 'task.start', project_id: PID, task_id: t.id, by: who })
  return who
}

describe('seed data', () => {
  const data = fresh()
  it('has every top-level section, file_version first', () => {
    expect(Object.keys(data)[0]).toBe('file_version')
    expect(checkShape(data)).toBeNull()
    expect(data.partners).toHaveLength(11)
    expect(new Set(data.partners.map((p) => p.role)).size).toBe(5)
    expect(data.journeys).toHaveLength(4)
  })
  it('invents no prices and marks journeys as demo', () => {
    expect(data.catalogue.every((c) => c.price === null && c.price_label === 'sample')).toBe(true)
    expect(data.journeys.every((j) => j.validation_status === 'demo, to be validated')).toBe(true)
    expect(data.customers[0].budget.amount).toBeNull()
  })
  it('is midway: foundation in progress, customer has to-dos', () => {
    expect(task(data, 'fnd_work').state).toBe('in_progress')
    expect(task(data, 'agr_advance').state).toBe('done')
    expect(task(data, 'str_approve_list').state).toBe('ready')
    expect(task(data, 'str_walkthrough').state).toBe('ready')
    expect(task(data, 'hnd_confirm').state).toBe('pending')
    expect(project(data).roadmap_progress.fnd_work).toBe('current')
    expect(project(data).roadmap_progress.req_share).toBe('done')
  })
  it('raises a missed deadline and an approval reminder', () => {
    const late = project(data).issues.filter((i) => i.type === 'missed_deadline' && !i.resolved)
    expect(late).toHaveLength(1)
    expect(late[0].next_step.length).toBeGreaterThan(0)
    const critical = data.notifications.filter((n) => n.to.kind === 'customer' && n.severity === 'critical').map((n) => n.type)
    expect(critical).toContain('delay')
    expect(critical).toContain('approval_due')
  })
  it('gives a week of availability to every partner', () => {
    for (const p of data.partners) expect(data.availability.filter((s) => s.partner_id === p.id)).toHaveLength(28)
  })
})

describe('customer to-dos drive the workflow', () => {
  it('approving unlocks the next step for the coordinator', () => {
    const data = fresh()
    expect(task(data, 'str_materials').state).toBe('pending')
    run(data, { type: 'todo.complete', project_id: PID, task_id: task(data, 'str_approve_list').id })
    expect(task(data, 'str_approve_list').state).toBe('done')
    expect(task(data, 'str_materials').state).toBe('ready')
    expect(data.notifications.some((n) => n.type === 'task_ready' && n.ref.task_id === task(data, 'str_materials').id)).toBe(true)
  })
  it('paying a late payment clears the delay', () => {
    const data = fresh()
    run(data, { type: 'todo.complete', project_id: PID, task_id: task(data, 'fnd_payment').id })
    expect(project(data).issues.filter((i) => i.type === 'missed_deadline' && !i.resolved)).toHaveLength(0)
  })
  it('a choice needs one of the listed options', () => {
    const data = fresh()
    const id = task(data, 'fin_flooring_choice').id
    expect(code(() => run(data, { type: 'todo.complete', project_id: PID, task_id: id }))).toBe('choice_required')
    expect(code(() => run(data, { type: 'todo.complete', project_id: PID, task_id: id, choice: 'Gold' }))).toBe('choice_required')
    run(data, { type: 'todo.complete', project_id: PID, task_id: id, choice: 'Athangudi tiles' })
    expect(task(data, 'fin_flooring_choice').result?.choice).toBe('Athangudi tiles')
  })
  it('refuses to tick a step twice or a partner step', () => {
    const data = fresh()
    const id = task(data, 'str_approve_list').id
    run(data, { type: 'todo.complete', project_id: PID, task_id: id })
    expect(code(() => run(data, { type: 'todo.complete', project_id: PID, task_id: id }))).toBe('bad_state')
    expect(code(() => run(data, { type: 'todo.complete', project_id: PID, task_id: task(data, 'fnd_work').id }))).toBe('not_your_task')
  })
})

describe('decide and assignment', () => {
  it('suggests the earliest free eligible partner and records who, when, where, medium', () => {
    const data = fresh()
    const t = task(data, 'str_walkthrough')
    const decision = decide({ data, project_id: PID, task_id: t.id, now: NOW })
    expect(decision).toMatchObject({ action: 'assign', step: 'str_walkthrough', assignee: 'par_arun', medium: 'email' })
    expect(decision.reason.length).toBeGreaterThan(0)
    run(data, { type: 'decision.apply', project_id: PID, decision, by: 'par_meena' })
    expect(t.state).toBe('assigned')
    expect(t.who).toEqual({ assignee_id: 'par_arun', assigned_by: 'par_meena' })
    expect(t.when.start).toBe(decision.when!.start)
    expect(t.where).toContain('Pollachi')
    expect(t.medium).toBe('email')
    expect(data.availability.find((s) => s.id === decision.when!.slot_id)!.status).toBe('booked')
  })
  it('makes double booking impossible', () => {
    const data = fresh()
    run(data, { type: 'todo.complete', project_id: PID, task_id: task(data, 'str_approve_list').id })
    const a = task(data, 'str_materials')
    const d1 = decide({ data, project_id: PID, task_id: a.id, now: NOW })
    run(data, { type: 'decision.apply', project_id: PID, decision: d1, by: 'par_meena' })
    // the same slot again, for an appointment and for another task
    expect(code(() => run(data, { type: 'appointment.request', project_id: PID, partner_id: 'par_murugan', slot_id: d1.when!.slot_id!, purpose: 'x', medium: 'phone_call' }))).toBe('slot_taken')
    const again = { ...d1, task_id: task(data, 'str_walkthrough').id, step: 'str_walkthrough' }
    expect(code(() => run(data, { type: 'decision.apply', project_id: PID, decision: again, by: 'par_meena' }))).toBe('decision_invalid')
    expect(task(data, 'str_walkthrough').state).toBe('ready')
  })
  it('rejects invalid decisions without changing anything', () => {
    const data = fresh()
    const t = task(data, 'str_walkthrough')
    const good = decide({ data, project_id: PID, task_id: t.id, now: NOW })
    const before = JSON.stringify(project(data).tasks)
    const bad = [
      { ...good, action: 'fly' },
      { ...good, reason: '' },
      { ...good, assignee: 'par_selvam' }, // wrong role
      { ...good, assignee: 'nobody' },
      { ...good, when: { ...good.when!, slot_id: 'slt_selvam_1_9' } }, // someone else's slot
      { ...good, when: { ...good.when!, start: NOW } },
      { ...good, medium: 'pigeon' },
      { ...good, step: 'no_such_step', task_id: null }
    ]
    for (const d of bad) {
      expect(validateDecision(data, project(data), d as never, NOW).ok).toBe(false)
      expect(code(() => run(data, { type: 'decision.apply', project_id: PID, decision: d as never, by: 'par_meena' }))).toBe('decision_invalid')
    }
    expect(JSON.stringify(project(data).tasks)).toBe(before)
  })
  it('will not assign someone who is busy', () => {
    const data = fresh()
    const t = task(data, 'str_walkthrough')
    const good = decide({ data, project_id: PID, task_id: t.id, now: NOW })
    const busy = data.availability.find((s) => s.partner_id === 'par_arun' && s.status === 'busy')!
    const d = { ...good, when: { start: busy.start, end: busy.end, slot_id: busy.id } }
    expect(validateDecision(data, project(data), d, NOW).ok).toBe(false)
  })
  it('says so when no one is free, and recovers when someone opens time', () => {
    const data = fresh()
    for (const s of data.availability) if (s.partner_id === 'par_arun' && s.status === 'free') s.status = 'busy'
    run(data, { type: 'engine.tick' })
    const t = task(data, 'str_walkthrough')
    expect(decide({ data, project_id: PID, task_id: t.id, now: NOW }).action).toBe('escalate')
    const issue = project(data).issues.find((i) => i.type === 'no_one_free' && i.task_id === t.id && !i.resolved)
    expect(issue?.next_step.length).toBeGreaterThan(0)
    expect(project(data).roadmap_progress.str_walkthrough).toBe('blocked')
    const slot = data.availability.find((s) => s.partner_id === 'par_arun' && s.status === 'busy')!
    run(data, { type: 'availability.set', partner_id: 'par_arun', start: slot.start, end: slot.end, status: 'free' })
    expect(project(data).issues.some((i) => i.type === 'no_one_free' && !i.resolved)).toBe(false)
  })
})

describe('task flow', () => {
  it('decline frees the slot, reopens the task and raises an issue', () => {
    const data = fresh()
    const t = task(data, 'str_walkthrough')
    const d = decide({ data, project_id: PID, task_id: t.id, now: NOW })
    run(data, { type: 'decision.apply', project_id: PID, decision: d, by: 'par_meena' })
    run(data, { type: 'task.respond', project_id: PID, task_id: t.id, by: 'par_arun', accept: false, note: 'Out of town' })
    expect(t.state).toBe('ready')
    expect(t.who.assignee_id).toBeNull()
    expect(data.availability.find((s) => s.id === d.when!.slot_id)!.status).toBe('free')
    expect(project(data).issues.some((i) => i.type === 'declined' && !i.resolved)).toBe(true)
    // assigning again clears the issue
    run(data, { type: 'decision.apply', project_id: PID, decision: decide({ data, project_id: PID, task_id: t.id, now: NOW }), by: 'par_meena' })
    expect(project(data).issues.some((i) => i.type === 'declined' && !i.resolved)).toBe(false)
  })
  it('only the assignee can act, and only in order', () => {
    const data = fresh()
    const t = task(data, 'fnd_work')
    expect(code(() => run(data, { type: 'task.finish', project_id: PID, task_id: t.id, by: 'par_mani', note: 'done' }))).toBe('not_your_task')
    expect(code(() => run(data, { type: 'task.start', project_id: PID, task_id: t.id, by: 'par_selvam' }))).toBe('bad_state')
    expect(code(() => run(data, { type: 'task.finish', project_id: PID, task_id: t.id, by: 'par_selvam' }))).toBe('proof_required')
  })
  it('finished work waits for inspection, and a pass completes both', () => {
    const data = fresh()
    const work = task(data, 'fnd_work')
    run(data, { type: 'task.finish', project_id: PID, task_id: work.id, by: 'par_selvam', note: 'Foundation concrete poured.' })
    expect(work.state).toBe('awaiting_review')
    const insp = task(data, 'fnd_inspection')
    expect(insp.state).toBe('ready')
    const who = assignAndStart(data, 'fnd_inspection')
    expect(who).toBe('par_lakshmi')
    const items = data.journeys[0].stages.flatMap((s) => s.steps).find((s) => s.id === 'fnd_inspection')!.checklist!.map((c) => c.en)
    expect(code(() => run(data, { type: 'inspection.record', project_id: PID, task_id: insp.id, by: who, checklist: [{ item: items[0], pass: true }] }))).toBe('checklist_incomplete')
    run(data, { type: 'inspection.record', project_id: PID, task_id: insp.id, by: who, checklist: items.map((item) => ({ item, pass: true })) })
    expect(insp.state).toBe('done')
    expect(work.state).toBe('done')
  })
  it('a failed inspection creates a rework task, then re-inspection', () => {
    const data = fresh()
    const work = task(data, 'fnd_work')
    run(data, { type: 'task.finish', project_id: PID, task_id: work.id, by: 'par_selvam', note: 'Done.' })
    const insp = task(data, 'fnd_inspection')
    const who = assignAndStart(data, 'fnd_inspection')
    const items = data.journeys[0].stages.flatMap((s) => s.steps).find((s) => s.id === 'fnd_inspection')!.checklist!.map((c) => c.en)
    const answers = items.map((item, i) => ({ item, pass: i !== 1 }))
    expect(code(() => run(data, { type: 'inspection.record', project_id: PID, task_id: insp.id, by: who, checklist: answers }))).toBe('fail_note_required')
    run(data, { type: 'inspection.record', project_id: PID, task_id: insp.id, by: who, checklist: answers, note: 'Footing depth is short on the east side.' })
    expect(insp.state).toBe('blocked')
    const rework = project(data).tasks.find((t) => t.rework_of === work.id)!
    expect(rework.state).toBe('rework')
    expect(project(data).issues.some((i) => i.type === 'failed_inspection' && !i.resolved)).toBe(true)
    expect(project(data).roadmap_progress.fnd_inspection).toBe('blocked')
    expect(data.notifications.some((n) => n.to.kind === 'customer' && n.type === 'inspection_failed' && n.severity === 'critical')).toBe(true)
    // decide() puts rework first
    expect(decide({ data, project_id: PID, now: NOW }).task_id).toBe(rework.id)
    const mason = assignAndStart(data, 'fnd_work')
    run(data, { type: 'task.finish', project_id: PID, task_id: rework.id, by: mason, note: 'Footing redone.' })
    expect(rework.state).toBe('done')
    expect(insp.state).toBe('ready')
    const who2 = assignAndStart(data, 'fnd_inspection')
    run(data, { type: 'inspection.record', project_id: PID, task_id: insp.id, by: who2, checklist: items.map((item) => ({ item, pass: true })) })
    expect(insp.state).toBe('done')
    expect(work.state).toBe('done')
    expect(project(data).issues.some((i) => i.type === 'failed_inspection' && !i.resolved)).toBe(false)
    expect(project(data).roadmap_progress.fnd_inspection).toBe('done')
  })
})

describe('appointments', () => {
  const freeSlot = (data: WorkflowData, partner: string, n = 0) => data.availability.filter((s) => s.partner_id === partner && s.status === 'free')[n]
  it('books only a free slot', () => {
    const data = fresh()
    const busy = data.availability.find((s) => s.partner_id === 'par_arun' && s.status === 'busy')!
    expect(code(() => run(data, { type: 'appointment.request', project_id: PID, partner_id: 'par_arun', slot_id: busy.id, purpose: 'Talk', medium: 'phone_call' }))).toBe('slot_not_free')
    const slot = freeSlot(data, 'par_arun')
    expect(code(() => run(data, { type: 'appointment.request', project_id: PID, partner_id: 'par_arun', slot_id: slot.id, purpose: ' ', medium: 'phone_call' }))).toBe('purpose_required')
    run(data, { type: 'appointment.request', project_id: PID, partner_id: 'par_arun', slot_id: slot.id, purpose: 'Talk', medium: 'phone_call' })
    expect(slot.status).toBe('booked')
    expect(code(() => run(data, { type: 'appointment.request', project_id: PID, partner_id: 'par_arun', slot_id: slot.id, purpose: 'Talk', medium: 'phone_call' }))).toBe('slot_taken')
  })
  it('partner can accept, decline or propose a new time', () => {
    const data = fresh()
    const appt = project(data).appointments.find((a) => a.id === 'apt_kaveri_tiles')!
    const old = appt.slot_id
    const next = freeSlot(data, 'par_kaveri', 3)
    run(data, { type: 'appointment.respond', project_id: PID, appointment_id: appt.id, response: 'propose', slot_id: next.id })
    expect(appt.state).toBe('proposed')
    expect(data.availability.find((s) => s.id === old)!.status).toBe('free')
    expect(next.status).toBe('booked')
    run(data, { type: 'appointment.answer_proposal', project_id: PID, appointment_id: appt.id, accept: true })
    expect(appt).toMatchObject({ state: 'accepted', slot_id: next.id, start: next.start })
    expect(code(() => run(data, { type: 'appointment.respond', project_id: PID, appointment_id: appt.id, response: 'accept' }))).toBe('appointment_closed')
    run(data, { type: 'appointment.cancel', project_id: PID, appointment_id: appt.id })
    expect(next.status).toBe('free')
  })
  it('a partner cannot edit time that is booked', () => {
    const data = fresh()
    const booked = data.availability.find((s) => s.status === 'booked')!
    expect(code(() => run(data, { type: 'availability.set', partner_id: booked.partner_id, start: booked.start, end: booked.end, status: 'busy' }))).toBe('slot_booked_edit')
  })
})

describe('onboarding', () => {
  const prefs = { style: '', materials: [], priorities: [], contact_medium: 'whatsapp' as const, language: 'en' as const }
  it('a new customer gets a project with first to-dos for any journey', () => {
    for (const journey of fresh().journeys) {
      const data = fresh()
      const out = run(data, { type: 'customer.onboard', input: { name: 'Priya', phone: '', journey_id: journey.id, district: 'Madurai', town: '', site_address: '', budget_amount: null, preferences: prefs } })
      const p = data.projects.find((x) => x.customer_id === out.created_id)!
      expect(p.tasks.length).toBeGreaterThan(5)
      expect(p.tasks.filter((t) => t.state === 'ready' && t.actor_role === 'customer').length).toBeGreaterThan(0)
    }
  })
  it('rejects bad input with a clear message', () => {
    const data = fresh()
    const input = { name: '', phone: '', journey_id: 'buy_land', district: 'Madurai', town: '', site_address: '', budget_amount: null, preferences: prefs }
    expect(code(() => run(data, { type: 'customer.onboard', input }))).toBe('name_required')
    expect(code(() => run(data, { type: 'customer.onboard', input: { ...input, name: 'A', journey_id: 'x' } }))).toBe('journey_required')
    expect(code(() => run(data, { type: 'customer.onboard', input: { ...input, name: 'A', budget_amount: -5 } }))).toBe('budget_invalid')
    expect(code(() => run(data, { type: 'partner.onboard', input: { name: 'V', role: 'vendor', skills: [], category: '', service_area: ['Madurai'], contact_medium: 'sms', phone: '', about: '' } }))).toBe('category_required')
    expect(code(() => run(data, { type: 'partner.onboard', input: { name: 'L', role: 'labour', skills: [], category: '', service_area: ['Madurai'], contact_medium: 'sms', phone: '', about: '' } }))).toBe('skills_required')
    expect(code(() => run(data, { type: 'catalogue.save', vendor_id: 'par_murugan', item: { category: '', name: '', unit: '', lead_time_days: null } }))).toBe('item_required')
  })
  it('a whole light journey can be walked to the end', () => {
    const data = fresh()
    const out = run(data, { type: 'customer.onboard', input: { name: 'Priya', phone: '', journey_id: 'buy_land', district: 'Coimbatore', town: '', site_address: '', budget_amount: null, preferences: prefs } })
    const p = data.projects.find((x) => x.customer_id === out.created_id)!
    for (let guard = 0; guard < 100 && p.tasks.some((t) => t.state !== 'done'); guard++) {
      const d = decide({ data, project_id: p.id, now: NOW })
      if (d.action === 'request_customer_action') {
        run(data, { type: 'todo.complete', project_id: p.id, task_id: d.task_id! })
      } else if (d.action === 'assign') {
        run(data, { type: 'decision.apply', project_id: p.id, decision: d, by: 'par_meena' })
        const t = p.tasks.find((x) => x.id === d.task_id)!
        run(data, { type: 'task.respond', project_id: p.id, task_id: t.id, by: d.assignee!, accept: true })
        run(data, { type: 'task.start', project_id: p.id, task_id: t.id, by: d.assignee! })
        run(data, { type: 'task.finish', project_id: p.id, task_id: t.id, by: d.assignee!, note: 'ok' })
      } else {
        // coordinator steps are auto-accepted
        const t = p.tasks.find((x) => x.state === 'accepted' || x.state === 'in_progress')
        if (!t) break
        if (t.state === 'accepted') run(data, { type: 'task.start', project_id: p.id, task_id: t.id, by: t.who.assignee_id! })
        run(data, { type: 'task.finish', project_id: p.id, task_id: t.id, by: t.who.assignee_id!, note: 'ok' })
      }
    }
    expect(p.tasks.every((t) => t.state === 'done')).toBe(true)
    expect(Object.values(p.roadmap_progress).every((s) => s === 'done')).toBe(true)
  })
})

describe('partner tools', () => {
  it('a coordinator can move a late due date, which clears the delay', () => {
    const data = fresh()
    const t = task(data, 'fnd_payment')
    expect(code(() => run(data, { type: 'task.reschedule', project_id: PID, task_id: t.id, by: 'par_meena', due: new Date(2020, 0, 1).toISOString() }))).toBe('due_invalid')
    run(data, { type: 'task.reschedule', project_id: PID, task_id: t.id, by: 'par_meena', due: new Date(2026, 11, 9, 18).toISOString() })
    expect(project(data).issues.some((i) => i.type === 'missed_deadline' && !i.resolved)).toBe(false)
  })
  it('a vendor manages items without prices', () => {
    const data = fresh()
    const out = run(data, { type: 'catalogue.save', vendor_id: 'par_murugan', item: { category: '', name: 'River sand', unit: 'load', lead_time_days: 2 } })
    const item = data.catalogue.find((c) => c.id === out.created_id)!
    expect(item).toMatchObject({ name: 'River sand', category: 'building_materials', price: null, price_label: 'sample' })
    expect(code(() => run(data, { type: 'catalogue.save', vendor_id: 'par_murugan', item: { category: '', name: 'X', unit: 'bag', lead_time_days: -1 } }))).toBe('lead_time_invalid')
    expect(code(() => run(data, { type: 'catalogue.remove', vendor_id: 'par_kaveri', item_id: item.id }))).toBe('not_found')
    run(data, { type: 'catalogue.remove', vendor_id: 'par_murugan', item_id: item.id })
    expect(data.catalogue.some((c) => c.id === item.id)).toBe(false)
  })
  it('an architect answers a change request and the customer is told', () => {
    const data = fresh()
    run(data, { type: 'change_request.answer', project_id: PID, request_id: 'chg_window', status: 'accepted', reply: 'Will widen to 5 ft.' })
    expect(project(data).change_requests[0]).toMatchObject({ status: 'accepted', reply: 'Will widen to 5 ft.' })
    expect(data.notifications.some((n) => n.to.kind === 'customer' && n.type === 'change_request')).toBe(true)
  })
  it('a profile edit keeps the role and checks the input', () => {
    const data = fresh()
    const input = { name: 'Mani', role: 'vendor' as const, skills: ['painting'], category: '', service_area: ['Erode'], contact_medium: 'sms' as const, phone: '', about: '' }
    run(data, { type: 'partner.update', partner_id: 'par_mani', input })
    expect(data.partners.find((p) => p.id === 'par_mani')).toMatchObject({ role: 'labour', skills: ['painting'], service_area: ['Erode'], contact_medium: 'sms' })
    expect(code(() => run(data, { type: 'partner.update', partner_id: 'par_mani', input: { ...input, skills: [] } }))).toBe('skills_required')
  })
  it('availability cycles free, busy, cleared, and overlapping time is refused', () => {
    const data = fresh()
    const slot = data.availability.find((s) => s.partner_id === 'par_ravi' && s.status === 'free')!
    const set = (status: 'free' | 'busy' | 'clear') => run(data, { type: 'availability.set', partner_id: 'par_ravi', start: slot.start, end: slot.end, status })
    set('busy')
    expect(slot.status).toBe('busy')
    set('clear')
    expect(data.availability.some((s) => s.id === slot.id)).toBe(false)
    set('free')
    const half = new Date(new Date(slot.start).getTime() + 30 * 60 * 1000).toISOString()
    expect(code(() => run(data, { type: 'availability.set', partner_id: 'par_ravi', start: half, end: slot.end, status: 'free' }))).toBe('overlap')
  })
})

// ---- second round: tracks, family, the big catalogue, reminders, voice ----
import { trackSummaries, todosFor, viewerOf, addonPartners, waitingFor } from '../src/shared/engine/selectors'
import { buildSampleLibrary, facets, filterLibrary, pickOf } from '../src/shared/library'
import { matchSlot, parseAmount, purposeFrom, understand } from '../src/shared/voice'
import { freeSlots } from '../src/shared/engine/rules'

describe('tracks that run at the same time', () => {
  it('splits the build journey into construction, loan and functions', () => {
    const data = fresh()
    const tracks = trackSummaries(data, project(data))
    expect(tracks.map((x) => x.id)).toEqual(['construction', 'loan', 'function'])
    expect(tracks.reduce((n, x) => n + x.total, 0)).toBe(project(data).tasks.length)
    // all three are under way in the demo, and each has something for the customer
    for (const track of tracks) {
      expect(track.done).toBeGreaterThan(0)
      expect(track.active.length).toBeGreaterThan(0)
      expect(track.finished).toBe(false)
    }
  })

  it('a journey without tracks is shown as one track', () => {
    const data = fresh()
    const created = run(data, { type: 'customer.onboard', input: { name: 'Anitha', phone: '', journey_id: 'buy_land', district: 'Salem', town: '', site_address: '', budget_amount: null, preferences: { style: '', materials: [], priorities: [], contact_medium: 'whatsapp', language: 'en' } } })
    const p = data.projects.find((x) => x.customer_id === created.created_id)!
    const tracks = trackSummaries(data, p)
    expect(tracks).toHaveLength(1)
    expect(tracks[0].total).toBe(p.tasks.length)
  })

  it('a loan step waits for a construction step, across tracks', () => {
    const data = fresh()
    const waits = waitingFor(data, project(data), task(data, 'loan_inst_1'))
    expect(waits.map((w) => w.step.id)).toContain('fnd_inspection')
    expect(waits.find((w) => w.step.id === 'fnd_inspection')!.track!.id).toBe('construction')
  })
})

describe('family and friends', () => {
  it('the demo has one to-do handed to the father, and only he sees it as his', () => {
    const data = fresh()
    const owner = viewerOf(data, 'cus_karthik', null)!
    const father = viewerOf(data, 'cus_karthik', 'fam_subramanian')!
    expect(todosFor(data, project(data), owner).handedOver.map((x) => x.step_id)).toEqual(['fun_hw_plan'])
    expect(todosFor(data, project(data), father).mine.map((x) => x.step_id)).toEqual(['fun_hw_plan'])
    expect(todosFor(data, project(data), viewerOf(data, 'cus_karthik', 'fam_priya')!).mine).toHaveLength(0)
  })

  it('a family member can finish only what was handed to them, and the customer is told', () => {
    const data = fresh()
    const flooring = task(data, 'fin_flooring_choice')
    expect(code(() => run(data, { type: 'todo.complete', project_id: PID, task_id: flooring.id, choice: 'Granite', by: 'fam_priya' }))).toBe('not_delegated')
    run(data, { type: 'todo.delegate', project_id: PID, task_id: flooring.id, member_id: 'fam_priya', note: 'Please choose' })
    expect(flooring.delegate?.to).toBe('fam_priya')
    expect(data.notifications.some((n) => n.to.id === 'fam_priya' && n.type === 'delegated')).toBe(true)
    run(data, { type: 'todo.complete', project_id: PID, task_id: flooring.id, choice: 'Granite', by: 'fam_priya' })
    expect(flooring.state).toBe('done')
    expect(flooring.history.at(-1)!.by).toBe('fam_priya')
    expect(data.notifications.some((n) => n.to.id === 'cus_karthik' && n.type === 'delegate_done')).toBe(true)
  })

  it('payments and approvals cannot be handed over; a to-do can be taken back', () => {
    const data = fresh()
    expect(code(() => run(data, { type: 'todo.delegate', project_id: PID, task_id: task(data, 'fnd_payment').id, member_id: 'fam_priya' }))).toBe('cannot_delegate')
    expect(code(() => run(data, { type: 'todo.delegate', project_id: PID, task_id: task(data, 'str_approve_list').id, member_id: 'fam_priya' }))).toBe('cannot_delegate')
    const plan = task(data, 'fun_hw_plan')
    run(data, { type: 'todo.delegate', project_id: PID, task_id: plan.id, member_id: null })
    expect(plan.delegate).toBeNull()
  })

  it('adds and removes people, and removing gives their to-dos back', () => {
    const data = fresh()
    expect(code(() => run(data, { type: 'family.add', customer_id: 'cus_karthik', name: 'Ramesh', relation: '' }))).toBe('relation_required')
    expect(code(() => run(data, { type: 'family.add', customer_id: 'cus_karthik', name: 'priya karthik', relation: 'Wife' }))).toBe('member_exists')
    const added = run(data, { type: 'family.add', customer_id: 'cus_karthik', name: 'Ramesh', relation: 'Friend' })
    expect(data.customers[0].family.find((m) => m.id === added.created_id)!.relation).toBe('Friend')
    run(data, { type: 'family.remove', customer_id: 'cus_karthik', member_id: 'fam_subramanian' })
    expect(task(data, 'fun_hw_plan').delegate).toBeNull()
  })
})

describe('the big sample catalogue', () => {
  const library = buildSampleLibrary()

  it('has thousands of sample items, the same every time, with no prices', () => {
    expect(library.length).toBeGreaterThan(3000)
    expect(new Set(library.map((i) => i.id)).size).toBe(library.length)
    expect(library.every((i) => i.price === null && i.price_label === 'sample' && i.name.startsWith('Sample '))).toBe(true)
    expect(buildSampleLibrary()[1234]).toEqual(library[1234])
  })

  it('filters by type, colour, finish and words', () => {
    const marble = filterLibrary(library, { category: 'flooring', type: 'Marble', colour: 'White', finish: 'Polished' })
    expect(marble.length).toBeGreaterThan(10)
    expect(marble.every((i) => i.type === 'Marble' && i.colour === 'White' && i.finish === 'Polished')).toBe(true)
    expect(filterLibrary(library, { category: 'flooring', text: 'granite black' }).every((i) => i.type === 'Granite' && i.colour === 'Black')).toBe(true)
    expect(facets(library, 'flooring').types).toContain('Athangudi tiles')
    expect(facets(library, 'paint').sizes).toHaveLength(0)
  })

  it('a catalogue item completes the choice and is kept with the step', () => {
    const data = fresh()
    const flooring = task(data, 'fin_flooring_choice')
    const item = pickOf(library.find((i) => i.type === 'Marble')!)
    run(data, { type: 'shortlist.toggle', project_id: PID, step_id: 'fin_flooring_choice', item, by: 'cus_karthik' })
    expect(project(data).shortlists.fin_flooring_choice).toHaveLength(1)
    run(data, { type: 'shortlist.toggle', project_id: PID, step_id: 'fin_flooring_choice', item, by: 'cus_karthik' })
    expect(project(data).shortlists.fin_flooring_choice).toHaveLength(0)
    run(data, { type: 'todo.complete', project_id: PID, task_id: flooring.id, item })
    expect(flooring.state).toBe('done')
    expect(flooring.result?.item?.id).toBe(item.id)
    expect(flooring.result?.choice).toContain('Sample marble')
  })
})

describe('add-on vendors inside a step', () => {
  it('recommends vendors by category and links the visit to the step', () => {
    const data = fresh()
    const journey = data.journeys.find((j) => j.id === 'build_new_house_tn')!
    const step = journey.stages.flatMap((s) => s.steps).find((s) => s.id === 'fin_flooring_choice')!
    const partners = addonPartners(data, step)
    expect(partners.map((p) => p.id)).toEqual(['par_kaveri'])
    const slot = freeSlots(data, 'par_kaveri', NOW)[0]
    const made = run(data, { type: 'appointment.request', project_id: PID, partner_id: 'par_kaveri', slot_id: slot.id, purpose: 'About: Choose your flooring', medium: 'in_person', step_id: step.id })
    expect(project(data).appointments.find((a) => a.id === made.created_id)!.step_id).toBe('fin_flooring_choice')
  })
})

describe('reminders for what was missed', () => {
  it('an unfinished booking leaves a reminder that names what is missing, once', () => {
    const data = fresh()
    const draft = { kind: 'booking' as const, by: 'cus_karthik', ref: { partner_id: 'par_kovai' }, values: { purpose: 'See paint shades', medium: 'phone_call' }, missing: ['time'], transcript: 'to see paint shades by phone' }
    run(data, { type: 'draft.save', project_id: PID, draft })
    run(data, { type: 'draft.save', project_id: PID, draft })
    expect(project(data).drafts).toHaveLength(1)
    const notes = data.notifications.filter((n) => n.type === 'missing_details')
    expect(notes).toHaveLength(1)
    expect(notes[0].message).toContain('Kovai Paints')
    expect(notes[0].message).toContain('a time')
    // booking it clears the reminder
    const slot = freeSlots(data, 'par_kovai', NOW)[0]
    run(data, { type: 'appointment.request', project_id: PID, partner_id: 'par_kovai', slot_id: slot.id, purpose: 'See paint shades', medium: 'phone_call' })
    expect(project(data).drafts).toHaveLength(0)
  })

  it('finishing a to-do clears its reminder', () => {
    const data = fresh()
    const flooring = task(data, 'fin_flooring_choice')
    run(data, { type: 'draft.save', project_id: PID, draft: { kind: 'todo', by: 'cus_karthik', ref: { task_id: flooring.id }, values: { note: 'maybe marble' }, missing: ['choice'], transcript: 'maybe marble' } })
    expect(project(data).drafts).toHaveLength(1)
    run(data, { type: 'todo.complete', project_id: PID, task_id: flooring.id, choice: 'Marble' })
    expect(project(data).drafts).toHaveLength(0)
  })
})

describe('understanding voice', () => {
  it('reads amounts the way people say them', () => {
    expect(parseAmount('fifty lakhs')).toBe(5_000_000)
    expect(parseAmount('one crore twenty five lakhs')).toBe(12_500_000)
    expect(parseAmount('1.5 crore')).toBe(15_000_000)
    expect(parseAmount('25,00,000 rupees')).toBe(2_500_000)
    expect(parseAmount('I am not sure')).toBeNull()
  })

  it('fills what it heard and lists what is still missing', () => {
    const heard = understand('I want white marble', [
      { key: 'type', kind: 'option', options: [{ value: 'Marble' }, { value: 'Granite' }], required: true },
      { key: 'colour', kind: 'option', options: [{ value: 'White' }, { value: 'Black' }], required: true },
      { key: 'finish', kind: 'option', options: [{ value: 'Polished' }], required: true }
    ])
    expect(heard.values).toEqual({ type: 'Marble', colour: 'White' })
    expect(heard.missing).toEqual(['finish'])
    expect(understand('My name is Karthik Subramanian and I am from Pollachi', [{ key: 'name', kind: 'name' }]).values.name).toBe('Karthik Subramanian')
  })

  it('finds the reason and the time of a visit', () => {
    const data = fresh()
    expect(purposeFrom('Tomorrow morning to see tile samples by phone')).toBe('See tile samples')
    expect(purposeFrom('tomorrow morning')).toBeNull()
    const slots = freeSlots(data, 'par_kovai', NOW)
    const slot = matchSlot('tomorrow afternoon please', slots, NOW)!
    expect(new Date(slot.start).getDate()).toBe(new Date(NOW).getDate() + 1)
    expect(new Date(slot.start).getHours()).toBe(14)
    expect(matchSlot('to see samples', slots, NOW)).toBeNull()
  })
})
