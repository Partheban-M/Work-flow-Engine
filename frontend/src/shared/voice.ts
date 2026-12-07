// Turns spoken words (already text) into filled details.
//
// understand(text, fields) is the one place this happens. Today it is plain
// word matching. A small language model can replace the body later; the
// screens only depend on what it returns: the values it found and the keys of
// the details that are still missing.
import type { Slot } from './types'

export interface FieldOption {
  value: string
  /** other ways people say it; the value itself always counts */
  words?: string[]
}

export interface FieldSpec {
  key: string
  kind: 'option' | 'options' | 'amount' | 'name' | 'text'
  options?: FieldOption[]
  required?: boolean
}

export interface Understood {
  values: Record<string, string | string[]>
  /** keys of required details that were not heard */
  missing: string[]
}

const clean = (s: string): string =>
  ` ${s.toLowerCase().replace(/[^a-z0-9.\s]/g, ' ').replace(/\.(?!\d)/g, ' ').replace(/\s+/g, ' ').trim()} `

function has(hay: string, phrase: string): boolean {
  const p = clean(phrase)
  return p.trim().length > 0 && hay.includes(p)
}

const SMALL: Record<string, number> = {
  zero: 0, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10,
  eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16, seventeen: 17, eighteen: 18, nineteen: 19,
  twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90
}
const UNITS: Record<string, number> = { crore: 1e7, crores: 1e7, lakh: 1e5, lakhs: 1e5, lac: 1e5, lacs: 1e5, thousand: 1e3 }

/** "fifty lakhs", "1.5 crore", "25,00,000" → rupees. Returns null when no amount was said. */
export function parseAmount(text: string): number | null {
  const tokens = clean(text.replace(/(\d),(?=\d)/g, '$1')).trim().split(' ')
  let total = 0
  let current: number | null = null
  let sawUnit = false
  let plain: number | null = null
  for (const token of tokens) {
    if (/^\d+(\.\d+)?$/.test(token)) {
      current = Number(token)
      if (current >= 1000) plain = current
    } else if (token in SMALL) {
      current = (current !== null && current % 10 === 0 && current >= 20 && SMALL[token] < 10 ? current : 0) + SMALL[token]
    } else if (token === 'hundred' && current !== null) {
      current *= 100
    } else if (token in UNITS) {
      total += (current ?? 1) * UNITS[token]
      current = null
      sawUnit = true
    } else if (token !== 'and' && token !== 'a') {
      current = null
    }
  }
  if (sawUnit) return Math.round(total)
  return plain
}

const NAME_LEAD = /(?:my name is|i am|i'm|this is|myself|name is)\s+([a-z][a-z.' ]{1,40})/i
const NAME_STOP = /\b(and|from|i|my|we|want|would|need|in|at|the|to)\b/i

function findName(text: string): string | null {
  const lead = NAME_LEAD.exec(text)
  const raw = lead ? lead[1] : text.trim().split(/\s+/).length <= 3 ? text : ''
  const cut = raw.split(NAME_STOP)[0].replace(/[^a-zA-Z.' ]/g, ' ').replace(/\s+/g, ' ').trim()
  if (!cut) return null
  return cut.split(' ').slice(0, 3).map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(' ')
}

export function understand(text: string, fields: FieldSpec[]): Understood {
  const hay = clean(text)
  const values: Understood['values'] = {}
  for (const field of fields) {
    if (field.kind === 'option' || field.kind === 'options') {
      const hits = (field.options ?? [])
        .map((o) => ({ value: o.value, length: Math.max(0, ...[o.value, ...(o.words ?? [])].filter((w) => has(hay, w)).map((w) => w.length)) }))
        .filter((h) => h.length > 0)
        .sort((a, b) => b.length - a.length)
      if (hits.length === 0) continue
      values[field.key] = field.kind === 'option' ? hits[0].value : hits.map((h) => h.value)
    } else if (field.kind === 'amount') {
      const amount = parseAmount(text)
      if (amount !== null && amount > 0) values[field.key] = String(amount)
    } else if (field.kind === 'name') {
      const name = findName(text)
      if (name) values[field.key] = name
    } else if (text.trim()) {
      values[field.key] = text.trim()
    }
  }
  return { values, missing: fields.filter((f) => f.required && !(f.key in values)).map((f) => f.key) }
}

const WEEKDAYS = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday']

/** "tomorrow morning", "friday at 2" → the first free slot that fits. Null when no day or time was said, or nothing fits. */
export function matchSlot(text: string, slots: Slot[], now: string): Slot | null {
  const hay = clean(text)
  const today = new Date(now)
  today.setHours(0, 0, 0, 0)
  const dayOffset = (iso: string): number => {
    const d = new Date(iso)
    d.setHours(0, 0, 0, 0)
    return Math.round((d.getTime() - today.getTime()) / 86_400_000)
  }
  let day: ((s: Slot) => boolean) | null = null
  if (has(hay, 'day after tomorrow')) day = (s) => dayOffset(s.start) === 2
  else if (has(hay, 'tomorrow')) day = (s) => dayOffset(s.start) === 1
  else if (has(hay, 'today')) day = (s) => dayOffset(s.start) === 0
  else {
    const index = WEEKDAYS.findIndex((w) => has(hay, w))
    if (index >= 0) day = (s) => new Date(s.start).getDay() === index
  }
  let part: ((s: Slot) => boolean) | null = null
  const hour = (s: Slot): number => new Date(s.start).getHours()
  const said = /\b(?:at|by|around)?\s*(\d{1,2})\s*(am|pm|o clock|oclock)\b/.exec(hay.replace(/\./g, ''))
  if (said) {
    let h = Number(said[1])
    if (said[2] === 'pm' && h < 12) h += 12
    else if (said[2] !== 'am' && h < 8) h += 12 // "at 2 o'clock" means the afternoon
    part = (s) => hour(s) <= h && new Date(s.end).getHours() > h
  } else if (has(hay, 'morning')) part = (s) => hour(s) < 12
  else if (has(hay, 'afternoon')) part = (s) => hour(s) >= 12 && hour(s) < 16
  else if (has(hay, 'evening')) part = (s) => hour(s) >= 16
  if (!day && !part) return null
  return slots.find((s) => (!day || day(s)) && (!part || part(s))) ?? null
}

const TIME_OR_MEDIUM = /\b(by phone|by call|on call|over the phone|phone call|by whatsapp|on whatsapp|whatsapp|by sms|by email|by mail|in person|at the site|today|tomorrow|day after tomorrow|this morning|morning|afternoon|evening|on (?:sun|mon|tues|wednes|thurs|fri|satur)day|(?:sun|mon|tues|wednes|thurs|fri|satur)day|at \d{1,2}(?: ?(?:am|pm|o'?clock))?)\b/gi

/** "tomorrow morning to see tile samples by phone" → "See tile samples". Null when no reason was said. */
export function purposeFrom(text: string): string | null {
  const lead = /\b(?:to|for|about|regarding)\s+(.+)$/i.exec(text.trim())
  const raw = (lead ? lead[1] : text).replace(TIME_OR_MEDIUM, ' ').replace(/[.,!?]+/g, ' ').replace(/\s+/g, ' ').trim()
  const words = raw.split(' ').filter((w) => !/^(and|a|an|the|please|i|want|need|would|like|to|book|visit|appointment|meet|meeting)$/i.test(w))
  if (words.length < 2) return null
  const trimmed = raw.replace(/^(and|please)\s+/i, '').replace(/\s+(and|please)$/i, '')
  return trimmed.charAt(0).toUpperCase() + trimmed.slice(1)
}
