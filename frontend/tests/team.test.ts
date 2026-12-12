import { describe, expect, it } from 'vitest'
import { buildSeed } from '../src/shared/seed'
import { applyAction } from '../src/shared/engine/actions'
import { advance } from '../src/shared/engine/advance'
import { EngineError, primaryTask } from '../src/shared/engine/util'
import { freeSlots } from '../src/shared/engine/rules'
import {
  averageRating,
  categoryOf,
  freeDays,
  freeSlotsOn,
  notificationTarget,
  notificationsFor,
  projectsOfPartner,
  rateable,
  teamOf,
  teamRole,
  thread,
  unreadByCategory,
  unreadMessages
} from '../src/shared/engine/team'
import type { Action, Notification, Project, WorkflowData } from '../src/shared/types'

const NOW = new Date(2026, 11, 7, 8, 0, 0).toISOString()
const fresh = (): WorkflowData => buildSeed(NOW)
const project = (data: WorkflowData): Project => data.projects[0]
const run = (data: WorkflowData, action: Action, now = NOW) => applyAction(data, action, { now })
const partner = (data: WorkflowData, id: string) => data.partners.find((p) => p.id === id)!
const code = (fn: () => unknown): string => {
  try {
    fn()
  } catch (e) {
    return (e as EngineError).code
  }
  return 'no error'
}

describe('Team: assigned vendors only', () => {
  it('lists the people assigned to the project, with clear roles, and not vendors only browsed', () => {
    const data = fresh()
    const ids = teamOf(data, project(data)).map((p) => p.id)
    for (const id of ['par_meena', 'par_arun', 'par_murugan', 'par_selvam', 'par_ravi', 'par_lakshmi']) expect(ids).toContain(id)
    // Kaveri was only asked for a visit; Annam was never involved
    expect(ids).not.toContain('par_kaveri')
    expect(ids).not.toContain('par_annam')
    expect(teamRole(partner(data, 'par_selvam'))).toBe('contractor')
    expect(teamRole(partner(data, 'par_ravi'))).toBe('electrician_plumber')
    expect(teamRole(partner(data, 'par_lakshmi'))).toBe('quality_checker')
    expect(teamRole(partner(data, 'par_arun'))).toBe('architect')
    expect(ids[0]).toBe('par_meena')
  })

  it('the partner app finds the projects a partner is on', () => {
    const data = fresh()
    expect(projectsOfPartner(data, 'par_ravi').map((p) => p.id)).toEqual(['prj_karthik_home'])
    expect(projectsOfPartner(data, 'par_annam')).toEqual([])
  })
})

describe('Team: chat', () => {
  it('seeded chat: one unread message from Selvam for the customer', () => {
    const data = fresh()
    expect(unreadMessages(project(data), 'par_selvam', 'customer')).toBe(1)
    expect(unreadMessages(project(data), 'par_arun', 'customer')).toBe(0)
  })

  it('customer and partner write in the same thread; reading clears only the other side', () => {
    const data = fresh()
    const p = project(data)
    run(data, { type: 'chat.send', project_id: p.id, partner_id: 'par_ravi', from: 'customer', by: 'cus_karthik', text: '  When can you check the wiring?  ' })
    expect(unreadMessages(p, 'par_ravi', 'partner')).toBe(1)
    run(data, { type: 'chat.send', project_id: p.id, partner_id: 'par_ravi', from: 'partner', by: 'par_ravi', text: 'Thursday morning.' })
    run(data, { type: 'chat.read', project_id: p.id, partner_id: 'par_ravi', reader: 'partner' })
    expect(unreadMessages(p, 'par_ravi', 'partner')).toBe(0)
    expect(unreadMessages(p, 'par_ravi', 'customer')).toBe(1)
    const msgs = thread(p, 'par_ravi')
    expect(msgs.map((m) => [m.from, m.text])).toEqual([['customer', 'When can you check the wiring?'], ['partner', 'Thursday morning.']])
  })

  it('a family member can chat; someone off the team, an empty message, or a partner posing as the customer cannot', () => {
    const data = fresh()
    const p = project(data)
    run(data, { type: 'chat.send', project_id: p.id, partner_id: 'par_selvam', from: 'customer', by: 'fam_priya', text: 'Thank you!' })
    expect(p.messages.at(-1)?.by).toBe('fam_priya')
    expect(code(() => run(data, { type: 'chat.send', project_id: p.id, partner_id: 'par_annam', from: 'customer', by: 'cus_karthik', text: 'Hi' }))).toBe('not_on_team')
    expect(code(() => run(data, { type: 'chat.send', project_id: p.id, partner_id: 'par_selvam', from: 'customer', by: 'cus_karthik', text: '   ' }))).toBe('message_required')
    expect(code(() => run(data, { type: 'chat.send', project_id: p.id, partner_id: 'par_selvam', from: 'customer', by: 'par_meena', text: 'Hi' }))).toBe('not_your_task')
    expect(code(() => run(data, { type: 'chat.send', project_id: p.id, partner_id: 'par_selvam', from: 'partner', by: 'par_ravi', text: 'Hi' }))).toBe('not_your_task')
  })
})

describe('Team: call log', () => {
  it('logs the call and tells the partner', () => {
    const data = fresh()
    const p = project(data)
    run(data, { type: 'call.log', project_id: p.id, partner_id: 'par_ravi', by: 'cus_karthik' })
    expect(p.calls.filter((c) => c.partner_id === 'par_ravi').length).toBe(1)
    const n = notificationsFor(data, 'partner', 'par_ravi').find((x) => x.type === 'call')
    expect(n?.message).toContain('Karthik')
    expect(code(() => run(data, { type: 'call.log', project_id: p.id, partner_id: 'par_annam', by: 'cus_karthik' }))).toBe('not_on_team')
  })
})

describe('Team: book a meeting only in free slots', () => {
  it('free days and slots come only from slots marked free; booking one takes it out', () => {
    const data = fresh()
    const p = project(data)
    const days = freeDays(data, 'par_ravi', NOW)
    expect(days.length).toBeGreaterThan(0)
    const slots = freeSlotsOn(data, 'par_ravi', days[0], NOW)
    expect(slots.every((s) => s.status === 'free')).toBe(true)
    const slot = slots[0]
    const before = freeSlots(data, 'par_ravi', NOW).length
    run(data, { type: 'appointment.request', project_id: p.id, partner_id: 'par_ravi', slot_id: slot.id, purpose: 'Check the wiring plan', medium: 'in_person', by: 'cus_karthik' })
    expect(freeSlots(data, 'par_ravi', NOW).length).toBe(before - 1)
    expect(data.availability.find((s) => s.id === slot.id)?.status).toBe('booked')
    expect(p.appointments.at(-1)?.state).toBe('requested')
    // the same slot cannot be booked again, and a busy one never
    expect(code(() => run(data, { type: 'appointment.request', project_id: p.id, partner_id: 'par_ravi', slot_id: slot.id, purpose: 'Again', medium: 'in_person' }))).toBe('slot_taken')
    const busy = data.availability.find((s) => s.partner_id === 'par_ravi' && s.status !== 'free')
    if (busy) expect(code(() => run(data, { type: 'appointment.request', project_id: p.id, partner_id: 'par_ravi', slot_id: busy.id, purpose: 'Busy', medium: 'in_person' }))).not.toBe('no error')
  })
})

describe('Team: ratings', () => {
  it('seeded ratings give averages; only finished work of that partner can be rated', () => {
    const data = fresh()
    const p = project(data)
    expect(averageRating(data, 'par_arun')).toEqual({ average: 5, count: 1 })
    expect(averageRating(data, 'par_ravi')).toEqual({ average: null, count: 0 })
    const doneBySelvam = rateable(p, 'par_selvam', 'cus_karthik')
    expect(doneBySelvam.length).toBeGreaterThan(0)
    const open = primaryTask(p, 'fnd_work')!
    expect(code(() => run(data, { type: 'rating.save', project_id: p.id, partner_id: 'par_selvam', task_id: open.id, by: 'cus_karthik', stars: 4 }))).toBe('rating_not_allowed')
    const designTask = primaryTask(p, 'des_concept')!
    expect(code(() => run(data, { type: 'rating.save', project_id: p.id, partner_id: 'par_selvam', task_id: designTask.id, by: 'cus_karthik', stars: 4 }))).toBe('rating_not_allowed')
    expect(code(() => run(data, { type: 'rating.save', project_id: p.id, partner_id: 'par_selvam', task_id: doneBySelvam[0].task.id, by: 'cus_karthik', stars: 6 }))).toBe('stars_required')
    expect(code(() => run(data, { type: 'rating.save', project_id: p.id, partner_id: 'par_selvam', task_id: doneBySelvam[0].task.id, by: 'par_meena', stars: 4 }))).toBe('not_your_task')
  })

  it('saving twice updates the same rating and tells the partner', () => {
    const data = fresh()
    const p = project(data)
    const x = rateable(p, 'par_selvam', 'cus_karthik')[0].task
    run(data, { type: 'rating.save', project_id: p.id, partner_id: 'par_selvam', task_id: x.id, by: 'cus_karthik', stars: 3, comment: 'ok' })
    run(data, { type: 'rating.save', project_id: p.id, partner_id: 'par_selvam', task_id: x.id, by: 'cus_karthik', stars: 5, comment: 'Very neat work' })
    const mine = p.ratings.filter((r) => r.task_id === x.id)
    expect(mine.length).toBe(1)
    expect(mine[0].stars).toBe(5)
    expect(averageRating(data, 'par_selvam')).toEqual({ average: 5, count: 1 })
    expect(notificationsFor(data, 'partner', 'par_selvam').filter((n) => n.type === 'rating').length).toBe(2)
  })
})

describe('Smart notifications', () => {
  it('categories cover meetings, payments, tasks, approvals and delays', () => {
    const n = (type: string): Notification => ({ id: type, to: { kind: 'customer', id: 'c' }, severity: 'info', type, message: '', ref: { project_id: null }, read: false, at: NOW })
    expect(categoryOf(n('meeting_reminder'))).toBe('meeting')
    expect(categoryOf(n('appointment_proposed'))).toBe('meeting')
    expect(categoryOf(n('payment_due'))).toBe('payment')
    expect(categoryOf(n('payment_reminder'))).toBe('payment')
    expect(categoryOf(n('task_due'))).toBe('task')
    expect(categoryOf(n('todo_ready'))).toBe('task')
    expect(categoryOf(n('approval_due'))).toBe('approval')
    expect(categoryOf(n('document_approved'))).toBe('approval')
    expect(categoryOf(n('delay'))).toBe('delay')
    expect(categoryOf(n('inspection_failed'))).toBe('delay')
    expect(categoryOf(n('call'))).toBe('other')
  })

  it('the seed has customer notifications in every category, with unread counts', () => {
    const data = fresh()
    const list = notificationsFor(data, 'customer', 'cus_karthik')
    const counts = unreadByCategory(list)
    for (const c of ['meeting', 'payment', 'task', 'approval', 'delay'] as const) expect(list.some((x) => categoryOf(x) === c)).toBe(true)
    expect(counts.all).toBe(list.filter((x) => !x.read).length)
  })

  it('reminders are sent once: meeting within a day, payment within 3 days, to-do within 2 days', () => {
    const data = fresh()
    const p = project(data)
    const count = (type: string): number => data.notifications.filter((n) => n.type === type).length
    const meetings = count('meeting_reminder')
    advance(data, NOW)
    advance(data, NOW)
    expect(count('meeting_reminder')).toBe(meetings)
    // a payment due in two days gets one reminder
    const pay = p.payments.find((x) => x.status === 'pending' && primaryTask(p, 'str_payment')?.id === x.task_id)!
    const task = p.tasks.find((x) => x.id === pay.task_id)!
    task.state = 'ready'
    task.when.due = new Date(new Date(NOW).getTime() + 2 * 86400000).toISOString()
    advance(data, NOW)
    advance(data, NOW)
    const reminders = data.notifications.filter((n) => n.type === 'payment_reminder' && n.ref.payment_id === pay.id)
    expect(reminders.length).toBe(1)
    expect(notificationTarget(data, reminders[0])).toEqual({ kind: 'payment', id: pay.id })
  })

  it('a meeting accepted for tomorrow morning reminds both sides', () => {
    const data = fresh()
    const p = project(data)
    const soon = data.availability.find((s) => s.partner_id === 'par_ravi' && s.status === 'free' && new Date(s.start).getTime() - new Date(NOW).getTime() < 86400000 && new Date(s.start) > new Date(NOW))
    if (!soon) return
    const id = run(data, { type: 'appointment.request', project_id: p.id, partner_id: 'par_ravi', slot_id: soon.id, purpose: 'Wiring', medium: 'phone_call' }).created_id!
    run(data, { type: 'appointment.respond', project_id: p.id, appointment_id: id, response: 'accept' })
    const mine = data.notifications.filter((n) => n.type === 'meeting_reminder' && n.ref.appointment_id === id)
    expect(mine.map((n) => n.to.kind).sort()).toEqual(['customer', 'partner'])
    expect(notificationTarget(data, mine[0])).toEqual({ kind: 'meeting', id, partner_id: 'par_ravi' })
  })

  it('deep links: payment, paper, task and stage targets', () => {
    const data = fresh()
    const p = project(data)
    const base = { id: 'x', to: { kind: 'customer' as const, id: 'cus_karthik' }, severity: 'info' as const, message: '', read: false, at: NOW }
    const doc = p.documents.find((d) => d.status === 'under_review')!
    run(data, { type: 'document.review', project_id: p.id, document_id: doc.id, by: 'par_meena', status: 'approved' })
    const approved = notificationsFor(data, 'customer', 'cus_karthik').find((n) => n.type === 'document_approved')!
    expect(notificationTarget(data, approved)).toEqual({ kind: 'paper', id: doc.id })
    const payTask = primaryTask(p, 'fnd_payment')!
    expect(notificationTarget(data, { ...base, type: 'payment_due', ref: { project_id: p.id, task_id: payTask.id } }).kind).toBe('payment')
    expect(notificationTarget(data, { ...base, type: 'delay', ref: { project_id: p.id, task_id: payTask.id } })).toEqual({ kind: 'task', id: payTask.id })
    expect(notificationTarget(data, { ...base, type: 'x', ref: { project_id: p.id, stage_id: 'foundation' } })).toEqual({ kind: 'stage', id: 'foundation' })
    expect(notificationTarget(data, { ...base, type: 'x', ref: { project_id: p.id } })).toEqual({ kind: 'none' })
  })

  it('mark-as-read persists in the data', () => {
    const data = fresh()
    const ids = notificationsFor(data, 'customer', 'cus_karthik').filter((n) => !n.read).map((n) => n.id)
    expect(ids.length).toBeGreaterThan(0)
    run(data, { type: 'notification.read', ids })
    expect(unreadByCategory(notificationsFor(data, 'customer', 'cus_karthik')).all).toBe(0)
  })
})
