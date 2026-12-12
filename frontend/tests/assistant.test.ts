import { describe, expect, it } from 'vitest'
import { buildSeed } from '../src/shared/seed'
import { applyAction } from '../src/shared/engine/actions'
import { advance } from '../src/shared/engine/advance'
import { viewerOf } from '../src/shared/engine/selectors'
import { detectIntent, findTeamMember, interpret, parseWhen, reminderText, remindOffer, QUICK_COMMANDS } from '../src/shared/assistant'

import type { Action, WorkflowData } from '../src/shared/types'

const NOW = new Date(2026, 11, 7, 8, 0, 0).toISOString()
const setup = () => {
  const data: WorkflowData = buildSeed(NOW)
  const project = data.projects[0]
  const viewer = viewerOf(data, 'cus_karthik', null)!
  return { data, project, viewer, ask: (text: string) => interpret(text, { data, project, viewer, now: NOW }) }
}
const run = (data: WorkflowData, action: Action) => applyAction(data, action, { now: NOW })
const local = (iso: string) => {
  const d = new Date(iso)
  return [d.getDate(), d.getHours(), d.getMinutes()]
}

describe('Assistant: understanding', () => {
  it('routes each kind of command', () => {
    expect(detectIntent('Remind me to call the bank tomorrow at 10 am')).toBe('reminder')
    expect(detectIntent("What's on today?")).toBe('today')
    expect(detectIntent('show my tasks for today')).toBe('today')
    expect(detectIntent('Book a meeting with Ravi tomorrow')).toBe('book')
    expect(detectIntent('How much do I need to pay?')).toBe('payment')
    expect(detectIntent('when is my next payment due')).toBe('payment')
    expect(detectIntent('Open the progress gallery')).toBe('navigate')
    expect(detectIntent('go to payments')).toBe('navigate')
    expect(detectIntent('')).toBe('help')
  })

  it('every quick command gets a real answer', () => {
    const { ask } = setup()
    for (const c of QUICK_COMMANDS) expect(ask(c).say).not.toMatch(/did not understand/)
  })

  it('times: tomorrow at 10 am, in 2 hours, this evening, friday morning', () => {
    expect(local(parseWhen('tomorrow at 10 am', NOW)!)).toEqual([8, 10, 0])
    expect(local(parseWhen('at 5:30 pm', NOW)!)).toEqual([7, 17, 30])
    expect(new Date(parseWhen('in 2 hours', NOW)!).getTime() - new Date(NOW).getTime()).toBe(2 * 3_600_000)
    expect(local(parseWhen('this evening', NOW)!)).toEqual([7, 18, 0])
    expect(new Date(parseWhen('on friday morning', NOW)!).getDay()).toBe(5)
    expect(parseWhen('call the bank', NOW)).toBeNull()
    expect(reminderText('Remind me to call the bank tomorrow at 10 am')).toBe('Call the bank')
    expect(reminderText('please set a reminder to pay the electricity bill in 2 hours')).toBe('Pay the electricity bill')
  })

  it('finds team members by name or role, and not people off the team', () => {
    const { data, project } = setup()
    expect(findTeamMember(data, project, 'meet ravi')?.id).toBe('par_ravi')
    expect(findTeamMember(data, project, 'book the electrician')?.id).toBe('par_ravi')
    expect(findTeamMember(data, project, 'the architect')?.id).toBe('par_arun')
    expect(findTeamMember(data, project, 'Selvam')?.id).toBe('par_selvam')
    expect(findTeamMember(data, project, 'kaveri tiles')).toBeUndefined()
  })
})

describe('Assistant: the 6 capabilities', () => {
  it('creates a reminder in the data; it shows for the viewer and notifies when due', () => {
    const { data, project, ask } = setup()
    const r = ask('Remind me to call the bank in 1 hour')
    expect(r.intent).toBe('reminder')
    expect(r.action?.type).toBe('reminder.add')
    run(data, r.action!)
    const saved = project.reminders.at(-1)!
    expect(saved).toMatchObject({ text: 'Call the bank', by: 'cus_karthik', done: false, source: 'assistant' })
    // one hour later the engine sends one notification
    const later = new Date(new Date(NOW).getTime() + 2 * 3_600_000).toISOString()
    advance(data, later)
    advance(data, later)
    expect(data.notifications.filter((n) => n.type === 'reminder_due' && n.ref.reminder_id === saved.id).length).toBe(1)
    applyAction(data, { type: 'reminder.done', project_id: project.id, reminder_id: saved.id, by: 'cus_karthik', done: true }, { now: later })
    expect(saved.done).toBe(true)
  })

  it('shows today: to-dos, work and meetings booked today, and reminders', () => {
    const { data, project, ask } = setup()
    run(data, { type: 'reminder.add', project_id: project.id, text: 'Buy sweets', due: null, by: 'cus_karthik' })
    const r = ask('What do I have today?')
    expect(r.intent).toBe('today')
    expect(r.lines.some((l) => l.startsWith('To-do: '))).toBe(true)
    expect(r.lines.some((l) => l.startsWith('Work at ') && l.includes('Selvam'))).toBe(true)
    expect(r.lines).toContain('Reminder: Buy sweets')
  })

  it('the today answer has a line with a picture for each thing, and offers one reminder that saves', () => {
    const { data, project, ask } = setup()
    const r = ask('What do I need to do today?')
    expect(r.intent).toBe('today')
    expect(r.items?.length).toBe(r.lines.length)
    expect(r.items?.every((i) => i.icon.length > 0 && i.text.length > 0)).toBe(true)
    const offer = r.followUp!
    expect(offer.ask).toBe(`Shall I remind you at ${offer.time}?`)
    expect(offer.done).toBe(`Reminder set for ${offer.time}`)
    const action = offer.action as Extract<Action, { type: 'reminder.add' }>
    // later today, never in the past
    expect(new Date(action.due!).getTime()).toBeGreaterThan(new Date(NOW).getTime())
    expect(new Date(action.due!).toDateString()).toBe(new Date(NOW).toDateString())
    run(data, action)
    expect(project.reminders.at(-1)).toMatchObject({ text: action.text, due: action.due, by: 'cus_karthik', source: 'assistant' })
  })

  it('a reminder is offered half an hour before the next meeting today', () => {
    const { project, viewer } = setup()
    const start = new Date(2026, 11, 7, 11, 0, 0).toISOString()
    const offer = remindOffer(project, viewer, NOW, ['Upload your Patta paper'], [{ title: 'Architect meeting', start }])!
    expect(local((offer.action as Extract<Action, { type: 'reminder.add' }>).due!)).toEqual([7, 10, 30])
    expect(offer.time).toBe('10:30 AM')
    expect((offer.action as Extract<Action, { type: 'reminder.add' }>).text).toBe('Upload your Patta paper, then Architect meeting at 11:00 AM')
    // nothing to do and nothing booked: no offer
    expect(remindOffer(project, viewer, NOW, [], [])).toBeUndefined()
  })

  it('books a meeting only in a free slot of a team member', () => {

    const { data, project, ask } = setup()
    const r = ask('Book a meeting with Ravi tomorrow to check the wiring plan')
    expect(r.intent).toBe('book')
    const a = r.action as Extract<Action, { type: 'appointment.request' }>
    expect(a.partner_id).toBe('par_ravi')
    expect(a.purpose.toLowerCase()).toContain('wiring')
    const slot = data.availability.find((s) => s.id === a.slot_id)!
    expect(slot.status).toBe('free')
    expect(new Date(slot.start).getDate()).toBe(8)
    run(data, a)
    expect(slot.status).toBe('booked')
    expect(project.appointments.at(-1)).toMatchObject({ partner_id: 'par_ravi', state: 'requested' })
    // nobody named: asks who, lists the team
    const who = ask('book a meeting')
    expect(who.action).toBeUndefined()
    expect(who.lines).toContain('Ravi Kumar')
  })

  it('answers payment questions from the data', () => {
    const { ask } = setup()
    const r = ask('How much do I need to pay?')
    expect(r.intent).toBe('payment')
    expect(r.say).toContain('Rs 3,00,000')
    expect(r.lines.some((l) => l.startsWith('To pay: Pay the foundation start payment') && l.includes('(late)'))).toBe(true)
    expect(r.lines.some((l) => l.startsWith('Waiting for confirmation: Advance for foundation materials'))).toBe(true)
    expect(r.lines.some((l) => l.startsWith('Last confirmed: '))).toBe(true)
    expect(r.offers[0].go).toEqual({ kind: 'more', page: 'payments' })
  })

  it('navigates to tabs, stages, payments, documents and the gallery', () => {
    const { ask } = setup()
    expect(ask('Go home').go).toEqual({ kind: 'tab', tab: 'home' })
    expect(ask('Open my journey').go).toEqual({ kind: 'tab', tab: 'roadmap' })
    expect(ask('Go to the foundation stage').go).toEqual({ kind: 'stage', id: 'foundation' })
    expect(ask('take me to vendors').go).toEqual({ kind: 'tab', tab: 'vendors' })
    expect(ask('open payments').go).toEqual({ kind: 'more', page: 'payments' })
    expect(ask('open my documents').go).toEqual({ kind: 'more', page: 'papers' })
    expect(ask('Open the progress gallery').go).toEqual({ kind: 'journey', view: 'gallery' })
    expect(ask('show me the site photos').go).toEqual({ kind: 'journey', view: 'gallery' })
    expect(ask('blah blah').intent).toBe('help')
  })
})
