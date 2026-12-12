// The voice assistant's brain: plain rules, no AI service. It reads what was said
// or typed, decides what the person wants, and answers from workflow_data.json.
// Changes go back as normal actions (so the engine checks them like any tap).
import type { Action, Medium, Partner, Project, WorkflowData } from './types'
import { lt } from './strings'
import { freeSlots } from './engine/rules'
import { journeyFor, todaySchedule, todosFor, partnerById, type Viewer } from './engine/selectors'
import { todayTodos } from './engine/journey'
import { paymentDue, paymentGroups } from './engine/money'
import { teamOf, teamRole } from './engine/team'
import { matchSlot, purposeFrom } from './voice'

export type Intent = 'reminder' | 'today' | 'book' | 'payment' | 'navigate' | 'help'

export type AssistantPlace =
  | { kind: 'tab'; tab: 'home' | 'roadmap' | 'vendors' | 'me' }
  | { kind: 'journey'; view: 'map' | 'stages' | 'progress' | 'gallery' }
  | { kind: 'stage'; id: string }
  | { kind: 'more'; page: 'payments' | 'papers' }
  | { kind: 'inbox' }
  | { kind: 'vendor'; id: string }

export interface AssistantReply {
  intent: Intent
  /** the answer, one short sentence */
  say: string
  /** extra lines under the answer (lists) */
  lines: string[]
  /** a change to make; the screen sends it through dispatch() */
  action?: Action
  /** what to say when the action worked */
  done?: string
  /** where to go now */
  go?: AssistantPlace
  /** buttons offered under the answer */
  offers: { label: string; go: AssistantPlace }[]
  /** the answer as short lines with a picture each, for the helper's answer card */
  items?: { icon: string; text: string }[]
  /** a yes/no question after the answer: "Shall I remind you at 10:30 AM?" */
  followUp?: { ask: string; time: string; action: Action; done: string }
}

export interface AssistantContext {
  data: WorkflowData
  project: Project
  viewer: Viewer
  now: string
}

const clean = (s: string): string => ` ${s.toLowerCase().replace(/[’']/g, '').replace(/[^a-z0-9: ]+/g, ' ').replace(/\s+/g, ' ').trim()} `
const has = (hay: string, ...words: string[]): boolean => words.some((w) => hay.includes(` ${w} `))
const rupees = (n: number | null): string => (n === null ? 'amount not set' : `Rs ${n.toLocaleString('en-IN')} (sample)`)

/** Quick commands shown as chips under the input. */
export const QUICK_COMMANDS = [
  'What do I need to do today?',
  'Remind me to call the bank tomorrow at 10 am',
  'Book a meeting with Ravi tomorrow to check the wiring',
  'How much do I need to pay?',
  'Open the progress gallery',
  'Go to the foundation stage'
]

const dayFmt = (iso: string, now: string): string => {
  const d = new Date(iso)
  const today = new Date(now)
  today.setHours(0, 0, 0, 0)
  const day = new Date(d)
  day.setHours(0, 0, 0, 0)
  const diff = Math.round((day.getTime() - today.getTime()) / 86_400_000)
  const time = d.toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' })
  const name = diff === 0 ? 'today' : diff === 1 ? 'tomorrow' : diff === -1 ? 'yesterday' : d.toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' })
  return `${name}, ${time}`
}

const clock = (iso: string): string => new Date(iso).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' }).toUpperCase()

/**
 * After "what do I have today?": offer one reminder. Half an hour before the next
 * meeting or work later today; with none, at the next half hour for the first to-do.
 */
export function remindOffer(project: Project, viewer: Viewer, now: string, todos: string[], schedule: { title: string; start: string }[]): AssistantReply['followUp'] {
  const at = new Date(now).getTime()
  const next = schedule.find((s) => new Date(s.start).getTime() - 30 * 60_000 > at)
  let when: Date
  let text: string
  if (next) {
    when = new Date(new Date(next.start).getTime() - 30 * 60_000)
    text = todos[0] ? `${todos[0]}, then ${next.title} at ${clock(next.start)}` : `${next.title} at ${clock(next.start)}`
  } else if (todos[0]) {
    when = new Date(at + 30 * 60_000)
    when.setMinutes(when.getMinutes() < 30 ? 30 : 60, 0, 0)
    text = todos[0]
  } else return undefined
  // only today; later than that is a new day's question
  if (when.toDateString() !== new Date(now).toDateString()) return undefined
  const time = clock(when.toISOString())
  return {
    ask: `Shall I remind you at ${time}?`,
    time,
    action: { type: 'reminder.add', project_id: project.id, text, due: when.toISOString(), by: viewer.id, source: 'assistant' },
    done: `Reminder set for ${time}`
  }
}

// ---- reminders ---------------------------------------------------------------

/** "tomorrow at 5 pm", "in 2 hours", "this evening", "on friday morning" → a time. Null when no time was said. */
export function parseWhen(text: string, now: string): string | null {
  const hay = clean(text)
  const base = new Date(now)
  const rel = /\bin (\d{1,3}|an|a|one|two|three|half an) (minute|minutes|min|mins|hour|hours)\b/.exec(hay)
  if (rel) {
    const n = rel[1] === 'an' || rel[1] === 'a' || rel[1] === 'one' ? 1 : rel[1] === 'two' ? 2 : rel[1] === 'three' ? 3 : rel[1] === 'half an' ? 0.5 : Number(rel[1])
    const ms = rel[2].startsWith('h') ? n * 3_600_000 : n * 60_000
    return new Date(base.getTime() + ms).toISOString()
  }
  let dayOffset: number | null = null
  if (has(hay, 'day after tomorrow')) dayOffset = 2
  else if (has(hay, 'tomorrow')) dayOffset = 1
  else if (has(hay, 'today', 'tonight', 'this morning', 'this afternoon', 'this evening')) dayOffset = 0
  else {
    const days = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday']
    const i = days.findIndex((d) => has(hay, d))
    if (i >= 0) dayOffset = ((i - base.getDay() + 7) % 7) || 7
  }
  let hour: number | null = null
  let minute = 0
  const at = /\b(?:at|by|around)?\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|oclock)\b/.exec(hay) ?? /\bat (\d{1,2})(?::(\d{2}))?\b/.exec(hay)
  if (at) {
    hour = Number(at[1])
    minute = at[2] ? Number(at[2]) : 0
    if (at[3] === 'pm' && hour < 12) hour += 12
    else if (at[3] === 'am' && hour === 12) hour = 0
    else if (at[3] !== 'am' && at[3] !== 'pm' && hour < 8) hour += 12
  } else if (has(hay, 'morning', 'this morning')) hour = 9
  else if (has(hay, 'afternoon', 'this afternoon')) hour = 14
  else if (has(hay, 'evening', 'this evening')) hour = 18
  else if (has(hay, 'tonight', 'night')) hour = 20
  if (dayOffset === null && hour === null) return null
  const d = new Date(base)
  d.setDate(d.getDate() + (dayOffset ?? 0))
  d.setHours(hour ?? 9, minute, 0, 0)
  // "at 9" said in the evening, with no day: the next 9 o'clock
  if (dayOffset === null && d.getTime() <= base.getTime()) d.setDate(d.getDate() + 1)
  return d.toISOString()
}

const WHEN_WORDS = /\b(day after tomorrow|tomorrow|today|tonight|this morning|this afternoon|this evening|morning|afternoon|evening|in (?:\d{1,3}|an|a|one|two|three|half an) (?:minutes?|mins?|hours?)|on (?:sun|mon|tues|wednes|thurs|fri|satur)day|(?:sun|mon|tues|wednes|thurs|fri|satur)day|(?:at|by|around) \d{1,2}(?::\d{2})? ?(?:am|pm|o'?clock)?|\d{1,2}(?::\d{2})? ?(?:am|pm))\b/gi

/** "remind me to call the bank tomorrow at 10 am" → "Call the bank". */
export function reminderText(text: string): string {
  const body = text
    .replace(/^\s*(hey|ok|okay|please)[, ]+/i, '')
    .replace(/^\s*(please\s+)?(remind me|set a reminder|add a reminder|create a reminder|make a reminder|reminder)\s*(to|that|about|for)?\s*/i, '')
    .replace(WHEN_WORDS, ' ')
    .replace(/[.!?]+$/, '')
    .replace(/\s+/g, ' ')
    .trim()
  return body ? body.charAt(0).toUpperCase() + body.slice(1) : ''
}

// ---- who ---------------------------------------------------------------------

const ROLE_WORDS: Record<string, string[]> = {
  contractor: ['contractor', 'mason', 'masons', 'builder'],
  architect: ['architect', 'designer'],
  electrician_plumber: ['electrician', 'plumber', 'wiring'],
  electrician: ['electrician'],
  plumber: ['plumber'],
  painter: ['painter'],
  quality_checker: ['quality checker', 'inspector', 'quality'],
  coordinator: ['coordinator', 'manager'],
  supplier: ['supplier', 'vendor', 'materials', 'shop']
}

/** The team member named or described ("Ravi", "the electrician"). */
export function findTeamMember(data: WorkflowData, project: Project, text: string): Partner | undefined {
  const hay = clean(text)
  const team = teamOf(data, project)
  const byName = team.find((p) => p.name.toLowerCase().split(/\s+/).some((w) => w.length > 2 && !['and', 'team', 'the', 'sri', 'building', 'materials'].includes(w) && has(hay, w)))
  if (byName) return byName
  return team.find((p) => (ROLE_WORDS[teamRole(p)] ?? []).some((w) => has(hay, w)))
}

const MEDIUM_WORDS: [Medium, string[]][] = [
  ['in_person', ['in person', 'at the site', 'at site', 'face to face']],
  ['phone_call', ['by phone', 'phone call', 'on call', 'by call', 'over the phone']],
  ['whatsapp', ['whatsapp', 'video call']],
  ['email', ['email', 'mail']],
  ['sms', ['sms', 'text message']]
]

// ---- intents -----------------------------------------------------------------

const NAV_VERBS = ['open', 'go to', 'goto', 'take me to', 'take me', 'navigate to', 'navigate', 'switch to', 'show me the', 'show the', 'bring up']

function placeOf(data: WorkflowData, project: Project, hay: string): AssistantPlace | null {
  const journey = journeyFor(data, project)
  // a stage by name: "foundation stage", "go to structure"
  if (journey) {
    const stage = journey.stages.find((s) => {
      const words = lt(s.title).toLowerCase().replace(/[^a-z ]/g, ' ').split(/\s+/).filter((w) => w.length > 3 && !['stage', 'and', 'with', 'your', 'the'].includes(w))
      return words.some((w) => has(hay, w))
    })
    if (stage && (has(hay, 'stage') || !has(hay, 'payment', 'payments', 'papers', 'documents', 'gallery', 'photos'))) {
      if (has(hay, 'stage') || NAV_VERBS.some((v) => has(hay, v))) return { kind: 'stage', id: stage.id }
    }
  }
  if (has(hay, 'gallery', 'photos', 'photo', 'pictures', 'site photos')) return { kind: 'journey', view: 'gallery' }
  if (has(hay, 'progress')) return { kind: 'journey', view: 'progress' }
  if (has(hay, 'stages', 'stage list')) return { kind: 'journey', view: 'stages' }
  if (has(hay, 'payments', 'payment page', 'payment')) return { kind: 'more', page: 'payments' }
  if (has(hay, 'documents', 'document', 'papers', 'paper', 'my papers', 'certificates')) return { kind: 'more', page: 'papers' }
  if (has(hay, 'notifications', 'notification', 'alerts', 'inbox')) return { kind: 'inbox' }
  if (has(hay, 'journey', 'roadmap', 'road map', 'my journey', 'map')) return { kind: 'tab', tab: 'roadmap' }
  if (has(hay, 'vendors', 'vendor', 'team', 'my team', 'workers')) return { kind: 'tab', tab: 'vendors' }
  if (has(hay, 'more', 'settings', 'preferences', 'family')) return { kind: 'tab', tab: 'me' }
  if (has(hay, 'home', 'home page', 'main page', 'start')) return { kind: 'tab', tab: 'home' }
  return null
}

export function placeName(data: WorkflowData, project: Project, place: AssistantPlace): string {
  switch (place.kind) {
    case 'tab':
      return { home: 'Home', roadmap: 'My Journey', vendors: 'Vendors', me: 'More' }[place.tab]
    case 'journey':
      return { map: 'My Journey', stages: 'Stages', progress: 'Progress', gallery: 'Progress gallery' }[place.view]
    case 'stage': {
      const stage = journeyFor(data, project)?.stages.find((s) => s.id === place.id)
      return stage ? `${lt(stage.title)} stage` : 'that stage'
    }
    case 'more':
      return place.page === 'payments' ? 'Payments' : 'My Papers (documents)'
    case 'inbox':
      return 'Notifications'
    case 'vendor':
      return partnerById(data, place.id)?.name ?? 'Vendors'
  }
}

export function detectIntent(text: string): Intent {
  const hay = clean(text)
  if (hay.trim() === '') return 'help'
  if (has(hay, 'remind me', 'reminder', 'remember to', 'dont let me forget', 'set a reminder')) return 'reminder'
  if (NAV_VERBS.some((v) => hay.trimStart().startsWith(`${v} `))) return 'navigate'
  if (has(hay, 'book', 'schedule a', 'schedule meeting', 'fix a meeting', 'set up a meeting', 'arrange a meeting', 'meeting with', 'meet', 'appointment', 'visit from')) return 'book'
  if (has(hay, 'pay', 'paid', 'payment', 'payments', 'owe', 'due amount', 'balance', 'money', 'rupees', 'how much')) return 'payment'
  if (has(hay, 'today', 'todays', 'tasks', 'task', 'to do', 'todo', 'todos', 'to dos', 'agenda', 'schedule', 'what do i have', 'whats on', 'meetings')) return 'today'
  if (has(hay, 'help', 'what can you do', 'commands')) return 'help'
  return 'navigate'
}

/** Understands one command and returns the answer, plus any change to make or place to go. */
export function interpret(text: string, ctx: AssistantContext): AssistantReply {
  const { data, project, viewer, now } = ctx
  const hay = clean(text)
  const intent = detectIntent(text)
  const reply = (r: Partial<AssistantReply> & { say: string }): AssistantReply => ({ intent, lines: [], offers: [], ...r })

  if (intent === 'help') {
    return reply({
      say: 'I can help with these. Say or type:',
      lines: ['"What do I have today?"', '"Remind me to … tomorrow at 10 am"', '"Book a meeting with Ravi tomorrow morning"', '"How much do I need to pay?"', '"Open the progress gallery" or "Go to the foundation stage"']
    })
  }

  if (intent === 'reminder') {
    const what = reminderText(text)
    const due = parseWhen(text, now)
    if (!what) return reply({ say: 'What should I remind you about? For example: "Remind me to call the bank tomorrow at 10 am".' })
    return reply({
      say: due ? `I will remind you to "${what}" ${dayFmt(due, now)}.` : `I added "${what}" to your reminders (no time set).`,
      action: { type: 'reminder.add', project_id: project.id, text: what, due, by: viewer.id, source: 'assistant' },
      done: 'Saved. You will see it on Home under Reminders.',
      offers: [{ label: 'See it on Home', go: { kind: 'tab', tab: 'home' } }]
    })
  }

  if (intent === 'today') {
    const lines: string[] = []
    const items: { icon: string; text: string }[] = []
    const mine = todosFor(data, project, viewer).mine
    const dueToday = todayTodos(project, now).filter((x) => mine.some((m) => m.id === x.id))
    const todos = dueToday.length > 0 ? dueToday : mine.slice(0, 5)
    for (const x of todos) {
      const late = x.when.due && new Date(x.when.due) < new Date(now) ? ' (late)' : ''
      lines.push(`To-do: ${lt(x.title)}${late}`)
      items.push({ icon: x.kind === 'payment' ? '💳' : /paper|document|upload|patta|certificate/i.test(lt(x.title)) ? '📄' : '✅', text: `${lt(x.title)}${late}` })
    }
    const schedule = todaySchedule(project, now)
    for (const item of schedule) {
      const who = partnerById(data, item.partner_id)?.name
      const time = clock(item.start)
      lines.push(item.kind === 'appointment' ? `Meeting at ${time}: ${item.title}${who ? ` with ${who}` : ''}` : `Work at ${time}: ${item.title}${who ? ` (${who})` : ''}`)
      items.push(item.kind === 'appointment' ? { icon: '🕒', text: `${item.title}${who ? ` with ${who}` : ''} at ${time}` } : { icon: '🏗️', text: `${item.title}${who ? ` (${who})` : ''} at ${time}` })
    }
    const today = new Date(now).toDateString()
    for (const r of project.reminders.filter((r) => !r.done && r.by === viewer.id && (!r.due || new Date(r.due).toDateString() === today || new Date(r.due) < new Date(now)))) {
      lines.push(`Reminder: ${r.text}${r.due ? ` (${dayFmt(r.due, now)})` : ''}`)
      items.push({ icon: '🔔', text: `${r.text}${r.due ? ` (${dayFmt(r.due, now)})` : ''}` })
    }
    const followUp = viewer.member ? undefined : remindOffer(project, viewer, now, todos.map((x) => lt(x.title)), schedule)
    return reply({
      say: lines.length === 0 ? 'Nothing is waiting for you today.' : `You have ${lines.length} thing${lines.length === 1 ? '' : 's'} today:`,
      lines,
      items,
      followUp,
      offers: [{ label: 'Open Home', go: { kind: 'tab', tab: 'home' } }]
    })
  }

  if (intent === 'book') {
    const who = findTeamMember(data, project, text)
    const team = teamOf(data, project)
    if (!who) {
      return reply({
        say: 'Who do you want to meet? Say a name or a role from your team:',
        lines: team.map((p) => `${p.name}`),
        offers: [{ label: 'Open Vendors', go: { kind: 'tab', tab: 'vendors' } }]
      })
    }
    const slots = freeSlots(data, who.id, now)
    if (slots.length === 0) {
      return reply({ say: `${who.name} has not marked any free time yet. Send them a chat message to ask for a time.`, offers: [{ label: `Open ${who.name}`, go: { kind: 'vendor', id: who.id } }] })
    }
    const asked = matchSlot(text, slots, now)
    const saidTime = parseWhen(text, now) !== null
    if (saidTime && !asked) {
      return reply({
        say: `${who.name} is not free then. Free times:`,
        lines: slots.slice(0, 4).map((s) => dayFmt(s.start, now)),
        offers: [{ label: `Book with ${who.name}`, go: { kind: 'vendor', id: who.id } }]
      })
    }
    const slot = asked ?? slots[0]
    const nameWords = who.name.toLowerCase().split(/\s+/)
    const rest = text.replace(new RegExp(`\\b(${nameWords.map((w) => w.replace(/[^a-z]/g, '')).filter(Boolean).join('|')})\\b`, 'gi'), ' ').replace(/\bwith\b/gi, ' ')
    const purpose = purposeFrom(rest) ?? `Meeting with ${who.name}`
    const medium = MEDIUM_WORDS.find(([, words]) => words.some((w) => has(hay, w)))?.[0] ?? who.contact_medium
    return reply({
      say: `Booking ${who.name}, ${dayFmt(slot.start, now)} (a time they marked free), for "${purpose}".`,
      action: { type: 'appointment.request', project_id: project.id, partner_id: who.id, slot_id: slot.id, purpose, medium, by: viewer.id },
      done: `Meeting requested. ${who.name} will confirm; you will get a notification.`,
      offers: [{ label: `Open ${who.name}`, go: { kind: 'vendor', id: who.id } }]
    })
  }

  if (intent === 'payment') {
    const g = paymentGroups(project)
    const lines: string[] = []
    for (const p of g.toPay) {
      const due = paymentDue(project, p)
      lines.push(`To pay: ${lt(p.title)}, ${rupees(p.amount)}${due ? `, due ${dayFmt(due, now)}${new Date(due) < new Date(now) ? ' (late)' : ''}` : ''}`)
    }
    for (const p of g.waiting) lines.push(`Waiting for confirmation: ${lt(p.title)}, ${rupees(p.amount)}`)
    const last = [...g.history].sort((a, b) => (b.confirmed_at ?? '').localeCompare(a.confirmed_at ?? ''))[0]
    if (last) lines.push(`Last confirmed: ${lt(last.title)}, ${rupees(last.amount)}${last.confirmed_at ? `, ${dayFmt(last.confirmed_at, now)}` : ''}`)
    const next = g.later[0]
    if (next) lines.push(`Coming later: ${lt(next.title)}, ${rupees(next.amount)}`)
    const total = g.toPay.reduce((n, p) => n + (p.amount ?? 0), 0)
    return reply({
      say: g.toPay.length === 0 ? 'Nothing is due to pay right now.' : `You have ${g.toPay.length} payment${g.toPay.length === 1 ? '' : 's'} to make, ${rupees(total)} in all.`,
      lines,
      offers: [{ label: 'Open Payments', go: { kind: 'more', page: 'payments' } }]
    })
  }

  // navigate
  const place = placeOf(data, project, hay)
  if (!place) {
    return reply({
      intent: 'help',
      say: 'Sorry, I did not understand. You can say:',
      lines: QUICK_COMMANDS.map((c) => `"${c}"`)
    })
  }
  return reply({ intent: 'navigate', say: `Opening ${placeName(data, project, place)}.`, go: place })
}
