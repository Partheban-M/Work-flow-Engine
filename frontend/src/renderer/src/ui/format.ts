import { t } from '@shared/strings'

const dayFmt = new Intl.DateTimeFormat('en-IN', { weekday: 'short', day: 'numeric', month: 'short' })
const timeFmt = new Intl.DateTimeFormat('en-IN', { hour: 'numeric', minute: '2-digit', hour12: true })

function startOfDay(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
}

export function dayDiff(iso: string, now: Date): number {
  return Math.round((startOfDay(new Date(iso)) - startOfDay(now)) / 86_400_000)
}

/** "Today", "Tomorrow", "Yesterday" or "Wed, 9 Dec". */
export function dayName(iso: string, now: Date): string {
  const diff = dayDiff(iso, now)
  if (diff === 0) return t('time.today')
  if (diff === 1) return t('time.tomorrow')
  if (diff === -1) return t('time.yesterday')
  return dayFmt.format(new Date(iso))
}

/** Same as dayName, but lower case for use inside a sentence: "Due tomorrow". */
export function dayInline(iso: string, now: Date): string {
  const diff = dayDiff(iso, now)
  if (diff === 0) return t('time.lower.today')
  if (diff === 1) return t('time.lower.tomorrow')
  if (diff === -1) return t('time.lower.yesterday')
  return dayFmt.format(new Date(iso))
}

/** "11:00", "AM": a time split for the small time badges on Home */
export function clockParts(iso: string): [string, string] {
  const d = new Date(iso)
  const h = d.getHours()
  return [`${h % 12 || 12}:${String(d.getMinutes()).padStart(2, '0')}`, h < 12 ? 'AM' : 'PM']
}

export function clock(iso: string): string {
  return timeFmt.format(new Date(iso)).replace(':00', '').toLowerCase()
}

/** "Today, 9 am to 11 am" */
export function slotLabel(start: string, end: string, now: Date, inline = false): string {
  return t('time.slot', { day: (inline ? dayInline : dayName)(start, now), from: clock(start), to: clock(end) })
}

export function timeRange(start: string, end: string): string {
  return t('time.range', { from: clock(start), to: clock(end) })
}

export function dueLabel(iso: string | null, now: Date): { text: string; tone: 'late' | 'soon' | '' } {
  if (!iso) return { text: t('time.no_date'), tone: '' }
  const late = new Date(iso).getTime() < now.getTime()
  const diff = dayDiff(iso, now)
  if (late) return { text: diff === 0 ? t('time.late_today') : t('time.late_since', { day: dayInline(iso, now) }), tone: 'late' }
  if (diff === 0) return { text: t('time.due_today', { time: clock(iso) }), tone: 'soon' }
  return { text: t('time.due', { day: dayInline(iso, now) }), tone: diff === 1 ? 'soon' : '' }
}

export function ago(iso: string, now: Date): string {
  const mins = Math.max(0, Math.round((now.getTime() - new Date(iso).getTime()) / 60_000))
  if (mins < 1) return t('time.just_now')
  if (mins < 60) return t('time.mins_ago', { n: mins })
  if (mins < 60 * 24) return t('time.hours_ago', { n: Math.round(mins / 60) })
  return dayName(iso, now)
}
