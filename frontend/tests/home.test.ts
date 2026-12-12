import { describe, expect, it } from 'vitest'
import { buildSeed } from '../src/shared/seed'
import { applyAction } from '../src/shared/engine/actions'
import { actionAlerts, homeSummary, progress, todaySchedule, updatesFeed } from '../src/shared/engine/selectors'
import type { Action, Project, WorkflowData } from '../src/shared/types'

const NOW = new Date(2026, 11, 7, 8, 0, 0).toISOString() // Monday 8 am, local time
const fresh = (): WorkflowData => buildSeed(NOW)
const project = (data: WorkflowData): Project => data.projects[0]
const run = (data: WorkflowData, action: Action) => applyAction(data, action, { now: NOW })
const later = (days: number): string => new Date(new Date(NOW).getTime() + days * 86_400_000).toISOString()

describe('customer Home: project summary', () => {
  it('percent and counts follow the steps that are done', () => {
    const p = project(fresh())
    const s = homeSummary(p)
    const { done, total } = progress(p)
    expect([s.done, s.total]).toEqual([done, total])
    expect(s.percent).toBe(Math.round((done / total) * 100))
    expect(s.percent).toBeGreaterThanOrEqual(0)
    expect(s.percent).toBeLessThanOrEqual(100)
  })

  it('estimated handover is the latest due date of the open steps', () => {
    const p = project(fresh())
    const open = p.tasks.filter((x) => x.rework_of === null && !['done', 'cancelled'].includes(x.state))
    open[0].when.due = later(400)
    expect(homeSummary(p).handover).toBe(later(400))
  })

  it('no handover date when no open step has one', () => {
    const p = project(fresh())
    for (const x of p.tasks) x.when.due = null
    expect(homeSummary(p).handover).toBeNull()
  })
})

describe('customer Home: action needed', () => {
  it('lists customer payments and approvals that are ready', () => {
    const p = project(fresh())
    const pay = p.tasks.find((x) => x.actor_role === 'customer' && x.kind === 'payment')!
    const approve = p.tasks.find((x) => x.actor_role === 'customer' && x.kind === 'approval')!
    for (const x of [pay, approve]) {
      x.state = 'ready'
      x.when.due = later(2)
    }
    const kinds = actionAlerts(p, NOW).map((a) => [a.kind, a.task_id])
    expect(kinds).toContainEqual(['payment', pay.id])
    expect(kinds).toContainEqual(['approval', approve.id])
  })

  it('an overdue task becomes a delay, shown before payments', () => {
    const p = project(fresh())
    const pay = p.tasks.find((x) => x.actor_role === 'customer' && x.kind === 'payment')!
    pay.state = 'ready'
    pay.when.due = later(-1)
    const alerts = actionAlerts(p, NOW)
    const mine = alerts.filter((a) => a.task_id === pay.id)
    expect(mine.map((a) => a.kind)).toEqual(['delay']) // one alert per task
    expect(alerts.findIndex((a) => a.kind === 'delay')).toBeLessThan(Math.max(0, alerts.findIndex((a) => a.kind === 'payment')) || Infinity)
  })

  it('open failed inspections come first and resolved ones disappear', () => {
    const p = project(fresh())
    const x = p.tasks.find((t) => t.kind === 'work')!
    p.issues.push({ id: 'iss_test', type: 'failed_inspection', task_id: x.id, message: 'Failed', next_step: 'Redo', resolved: false, at: NOW, resolved_at: null })
    expect(actionAlerts(p, NOW)[0]).toMatchObject({ kind: 'failed_inspection', task_id: x.id, critical: true })
    p.issues.at(-1)!.resolved = true
    expect(actionAlerts(p, NOW).some((a) => a.id === 'iss_test')).toBe(false)
  })

  it('done and cancelled tasks never raise an alert', () => {
    const p = project(fresh())
    for (const x of p.tasks) {
      x.state = 'done'
      x.when.due = later(-3)
    }
    p.issues = []
    expect(actionAlerts(p, NOW)).toEqual([])
  })
})

describe("customer Home: today's schedule", () => {
  it('shows a visit booked for today, in time order, and not other days', () => {
    const data = fresh()
    const p = project(data)
    const today = new Date(NOW).toDateString()
    const free = data.availability.filter((s) => s.status === 'free' && s.partner_id === 'par_kaveri')
    const todaySlot = free.find((s) => new Date(s.start).toDateString() === today && new Date(s.start) > new Date(NOW))!
    const otherSlot = free.find((s) => new Date(s.start).toDateString() !== today)!
    for (const slot of [otherSlot, todaySlot]) {
      run(data, { type: 'appointment.request', project_id: p.id, partner_id: 'par_kaveri', slot_id: slot.id, purpose: `Visit ${slot.id}`, medium: 'phone_call' })
    }
    const items = todaySchedule(p, NOW)
    const visits = items.filter((i) => i.kind === 'appointment')
    expect(visits.map((i) => i.title)).toEqual([`Visit ${todaySlot.id}`])
    expect(items.map((i) => i.start)).toEqual([...items.map((i) => i.start)].sort())
  })
})

describe('customer Home: updates feed', () => {
  it('newest first, only for this person, read ones included', () => {
    const data = fresh()
    const id = data.customers[0].id
    const feed = updatesFeed(data, 'customer', id, 50)
    expect(feed.every((n) => n.to.kind === 'customer' && n.to.id === id)).toBe(true)
    expect(feed.map((n) => n.at)).toEqual([...feed.map((n) => n.at)].sort().reverse())
    expect(updatesFeed(data, 'customer', id, 2).length).toBeLessThanOrEqual(2)
  })
})
