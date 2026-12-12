import { useEffect, useState, type ReactNode } from 'react'
import type { Partner, Project, Task } from '@shared/types'
import { label, lt, t } from '@shared/strings'
import type { Viewer } from '@shared/engine/selectors'
import { averageRating, freeDays, freeSlotsOn, meetingsWith, rateable, teamOf, teamRole, unreadMessages, workOn } from '@shared/engine/team'
import { useStore } from '../store'
import { Empty, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'

import { ChatSheet } from '@ui/Chat'
import { ago, dayName, slotLabel } from '@ui/format'

import type { Nav } from './App'

export function roleLabel(partner: Partner): string {
  const role = teamRole(partner)
  return role === 'supplier' ? `${t('team.role.supplier')}: ${label('category', partner.category)}` : t(`team.role.${role}`)
}

export function RatingLine({ partnerId }: { partnerId: string }): ReactNode {
  const { data } = useStore()
  if (!data) return null
  const { average, count } = averageRating(data, partnerId)
  return <span className="small">{average === null ? t('team.no_ratings') : t('team.rating_count', { average, count })}</span>
}

/** Only the partners assigned to this project, each with role, rating, unread chat and next meeting. */
export function TeamList({ project, nav }: { project: Project; nav: Nav }): ReactNode {
  const { data, now } = useStore()
  if (!data) return null
  const team = teamOf(data, project)
  if (team.length === 0) {
    return <div className="card"><Empty icon="people" title={t('customer.team.empty')} hint={t('customer.team.empty_hint')} /></div>
  }
  return (
    <div className="stack" style={{ gap: 12 }}>
      {team.map((p) => {
        const unread = unreadMessages(project, p.id, 'customer')
        const next = meetingsWith(project, p.id).find((a) => (a.state === 'accepted' || a.state === 'requested') && new Date(a.end) > now)
        const { average } = averageRating(data, p.id)
        const jobs = workOn(project, p.id).done.length
        const meetingToday = next && new Date(next.start).toDateString() === now.toDateString()
        const extra = next
          ? meetingToday
            ? t('customer.team.meeting_today', { time: clockOf(next.start) })
            : t('customer.team.next_meeting', { when: slotLabel(next.start, next.end, now, true) })
          : t(jobs === 0 ? 'customer.team.jobs_none' : jobs === 1 ? 'customer.team.jobs_one' : 'customer.team.jobs_done', { n: jobs })

        return (
          <div key={p.id} className="vendor-card">
            <button className="who-line" data-partner={p.id} onClick={() => nav.vendor(p.id)}>
              <Initials id={p.id} name={p.name} />
              <span className="grow stack tight" style={{ gap: 2 }}>
                <span className="item-title">{p.name}</span>
                <span className="role-tag">{teamRole(p) === 'supplier' ? roleLabel(p) : t('customer.team.your_role', { role: roleLabel(p) })}</span>

                <span className="star-line">
                  {average === null ? t('team.no_ratings') : <><b>★</b> {average.toFixed(1)}</>}
                  {` · ${extra}`}
                </span>
              </span>
              {unread > 0 && <span className="badge">{t('customer.team.unread', { n: unread })}</span>}
              <Icon name="next" size={18} />
            </button>
            <div className="vendor-actions">
              <button className="act-call" data-act="call" onClick={() => nav.vendor(p.id, 'call')}><Icon name="phone" size={16} />{t('customer.team.call')}</button>
              <button className="act-chat" data-act="chat" onClick={() => nav.vendor(p.id, 'chat')}><Icon name="sms" size={16} />{t('customer.team.chat')}</button>
              <button className="act-book" data-act="book" onClick={() => nav.vendor(p.id, 'meet')}><Icon name="calendar" size={16} />{t('customer.team.book_visit')}</button>
            </div>
          </div>
        )
      })}
    </div>
  )
}

const AVATAR_TONES = ['#1d61e7', '#7c3aed', '#16a34a', '#ea580c', '#0891b2', '#db2777', '#ca8a04', '#475569']

/** "Ravi Kumar" → "RK" on a coloured circle; the colour stays the same for a person. */
export function Initials({ id, name, size = 50 }: { id: string; name: string; size?: number }): ReactNode {
  const words = name.split(/\s+/).filter((w) => w && !['and', 'team', 'the', 'sri', '&'].includes(w.toLowerCase()))
  const letters = (words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? '?').slice(0, 2)).toUpperCase()
  let hash = 0
  for (const ch of id) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0
  return (
    <span className="initials" aria-hidden="true" style={{ width: size, height: size, fontSize: size * 0.36, background: AVATAR_TONES[hash % AVATAR_TONES.length] }}>
      {letters}
    </span>
  )
}

const clockOf = (iso: string): string => new Date(iso).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' }).toUpperCase()

export type ProfileFocus = 'chat' | 'call' | 'meet' | { meeting: string } | null

/** A team member's profile: who they are, their work here, meetings, ratings, and Call / Chat / Book meeting. */
export function TeamProfile({ partner, project, viewer, focus, onClose }: { partner: Partner; project: Project; viewer: Viewer; focus: ProfileFocus; onClose: () => void }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [open, setOpen] = useState<'chat' | 'call' | 'meet' | null>(focus === 'chat' || focus === 'call' || focus === 'meet' ? focus : null)
  const focusMeeting = focus && typeof focus === 'object' ? focus.meeting : null
  useEffect(() => {
    if (focusMeeting) document.querySelector(`[data-meeting="${focusMeeting}"]`)?.scrollIntoView({ block: 'center' })
  }, [focusMeeting])
  if (!data) return null

  if (open === 'chat') return <ChatSheet project={project} partnerId={partner.id} side="customer" by={viewer.id} title={t('customer.team.chat_title', { name: partner.name })} onClose={() => setOpen(null)} />
  if (open === 'call') return <CallSheet partner={partner} project={project} viewer={viewer} onClose={() => setOpen(null)} />
  // started from the card's Book button: done or closed goes straight back to the list
  if (open === 'meet') return <BookVisitSheet partner={partner} project={project} viewer={viewer} onClose={focus === 'meet' ? onClose : () => setOpen(null)} />

  const work = workOn(project, partner.id)
  const meetings = meetingsWith(project, partner.id)
  const unread = unreadMessages(project, partner.id, 'customer')
  const toRate = viewer.member ? [] : rateable(project, partner.id, viewer.id)
  const live = (state: string): boolean => state === 'requested' || state === 'accepted' || state === 'proposed'

  return (
    <Sheet title={partner.name} onClose={onClose}>
      <div className="who-card">
        <Initials id={partner.id} name={partner.name} size={56} />
        <div className="grow stack tight" style={{ gap: 4 }}>
          <span className="chip role" style={{ alignSelf: 'flex-start' }}>{roleLabel(partner)}</span>
          <RatingLine partnerId={partner.id} />
        </div>
      </div>

      <div className="actions-row">
        <button className="btn outline" onClick={() => setOpen('call')}><Icon name="phone" size={20} />{t('customer.team.call')}</button>
        <button className="btn outline" onClick={() => setOpen('chat')}>
          <Icon name="sms" size={20} />
          {t('customer.team.chat')}
          {unread > 0 && <span className="badge">{unread}</span>}
        </button>
        <button className="btn primary" onClick={() => setOpen('meet')}><Icon name="calendar" size={20} />{t('customer.team.book_visit')}</button>
      </div>

      <dl className="facts">
        {partner.about && (<><dt>{t('customer.team.about')}</dt><dd>{partner.about}</dd></>)}
        {partner.skills.length > 0 && (<><dt>{t('customer.team.skills')}</dt><dd>{partner.skills.map((s) => label('skill', s)).join(', ')}</dd></>)}
        {partner.role === 'vendor' && (<><dt>{t('customer.team.skills')}</dt><dd>{label('category', partner.category)}</dd></>)}
        <dt>{t('customer.team.area')}</dt>
        <dd>{partner.service_area.join(', ')}</dd>
        <dt>{t('customer.team.phone')}</dt>
        <dd>{partner.phone || t('common.not_set')}</dd>
        <dt>{t('customer.team.contact')}</dt>
        <dd>{t(`medium.${partner.contact_medium}`)}</dd>
      </dl>

      <section className="stack tight">
        <div className="section-head">
          <h3 className="subtitle">{t('customer.team.work')}</h3>
          <span className="small">{t('customer.team.work_count', { done: work.done.length, open: work.open.length })}</span>
        </div>
        {work.done.length + work.open.length === 0 ? (
          <p className="small">{t('customer.team.no_work')}</p>
        ) : (
          <ul className="plain">
            {[...work.open, ...work.done].map((x) => (
              <li key={x.id} className="row">
                <span className="grow">{lt(x.title)}</span>
                <span className={`chip ${x.state === 'done' ? 'done' : x.state === 'in_progress' ? 'current' : ''}`}>{t(`state.${x.state}`)}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="stack tight">
        <h3 className="subtitle">{t('customer.team.meetings')}</h3>
        {meetings.length === 0 ? (
          <p className="small">{t('customer.team.no_meetings')}</p>
        ) : (
          <div className="list">
            {meetings.map((a) => (
              <div key={a.id} className="item" data-meeting={a.id} style={a.id === focusMeeting ? { outline: '3px solid var(--blue)' } : undefined}>
                <span className="grow">
                  <span className="item-title" style={{ display: 'block' }}>{a.purpose}</span>
                  <span className="small">{slotLabel(a.start, a.end, now, true)} · {t(`medium.${a.medium}`)}</span>
                </span>
                <span className="stack tight" style={{ alignItems: 'flex-end' }}>
                  <span className={`chip ${a.state === 'accepted' ? 'done' : live(a.state) ? 'soon' : ''}`}>{t(`customer.appointment.${a.state}`)}</span>
                  {live(a.state) && new Date(a.end) > now && (
                    <button className="btn quiet sm" onClick={() => void dispatch({ type: 'appointment.cancel', project_id: project.id, appointment_id: a.id }, t('customer.team.cancel_toast'))}>
                      {t('common.cancel')}
                    </button>
                  )}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="stack tight">
        <h3 className="subtitle">{t('customer.team.ratings')}</h3>
        {!viewer.member && (
          toRate.length === 0 ? (
            <p className="small">{t('customer.team.nothing_to_rate')}</p>
          ) : (
            <div className="stack">
              <span className="small">{t('customer.team.your_ratings')}</span>
              {toRate.map(({ task, rating }) => (
                <RateRow key={task.id} project={project} partner={partner} task={task} by={viewer.id} stars={rating?.stars ?? 0} comment={rating?.comment ?? ''} />
              ))}
            </div>
          )
        )}
      </section>
    </Sheet>
  )
}

export function Stars({ value, onChange }: { value: number; onChange?: (n: number) => void }): ReactNode {
  return (
    <span className="stars" role={onChange ? 'radiogroup' : 'img'} aria-label={t('team.stars', { stars: value })}>
      {[1, 2, 3, 4, 5].map((n) =>
        onChange ? (
          <button key={n} type="button" className={n <= value ? '' : 'off'} role="radio" aria-checked={n === value} aria-label={t('customer.team.stars_label', { n })} onClick={() => onChange(n)}>★</button>
        ) : (
          <span key={n} className={n <= value ? '' : 'off'} style={{ fontSize: 18, color: n <= value ? 'var(--turmeric, #c79a00)' : 'var(--line)' }}>★</span>
        )
      )}
    </span>
  )
}

function RateRow({ project, partner, task, by, stars, comment }: { project: Project; partner: Partner; task: Task; by: string; stars: number; comment: string }): ReactNode {
  const { dispatch } = useStore()
  const [value, setValue] = useState(stars)
  const [note, setNote] = useState(comment)
  const changed = value !== stars || note.trim() !== comment
  return (
    <div className="card stack tight" data-rate={task.id}>
      <span className="strong">{lt(task.title)}</span>
      <Stars value={value} onChange={setValue} />
      <input className="input" value={note} placeholder={t('customer.team.comment_ph')} aria-label={t('customer.team.comment_ph')} onChange={(e) => setNote(e.target.value)} />
      <button
        className="btn primary sm"
        style={{ alignSelf: 'flex-start' }}
        disabled={value === 0 || !changed}
        onClick={() => void dispatch({ type: 'rating.save', project_id: project.id, partner_id: partner.id, task_id: task.id, by, stars: value, comment: note }, t('customer.team.rated_toast'))}
      >
        {stars ? t('customer.team.update_rating') : t('customer.team.save_rating')}
      </button>
    </div>
  )
}

/** The demo cannot place a phone call. It shows the number and notes the call for the team. */
function CallSheet({ partner, project, viewer, onClose }: { partner: Partner; project: Project; viewer: Viewer; onClose: () => void }): ReactNode {
  const { data, dispatch, now } = useStore()
  const calls = project.calls.filter((c) => c.partner_id === partner.id).sort((a, b) => b.at.localeCompare(a.at))
  return (
    <Sheet title={t('customer.team.call_title', { name: partner.name })} onClose={onClose}>
      <p className="display" style={{ fontSize: 28 }}>{partner.phone || t('common.not_set')}</p>
      {partner.phone.startsWith('+91 90000') && <span className="chip demo" style={{ alignSelf: 'flex-start' }}>{t('customer.team.demo_number')}</span>}
      <p className="small">{t('customer.team.call_body')}</p>
      <button
        className="btn primary block"
        onClick={() => void dispatch({ type: 'call.log', project_id: project.id, partner_id: partner.id, by: viewer.id }, t('customer.team.called_toast', { name: partner.name }))}
      >
        <Icon name="phone" size={20} />
        {t('customer.team.call_now')}
      </button>
      <h3 className="subtitle">{t('customer.team.call_log')}</h3>
      {calls.length === 0 ? (
        <p className="small">{t('customer.team.no_calls')}</p>
      ) : (
        <ul className="plain">
          {calls.map((c) => (
            <li key={c.id} className="small">{ago(c.at, now)} · {data?.customers.find((x) => x.id === c.by)?.name ?? data?.customers.flatMap((x) => x.family).find((m) => m.id === c.by)?.name ?? c.by}</li>
          ))}
        </ul>
      )}
    </Sheet>
  )
}

/**
 * Book a visit: pick a day, then one of the times the partner marked free; nothing
 * else can be picked. Today shows as Full when nothing is free. The first free time
 * is picked to start with, so Confirm is one tap.
 */
const weekDay = new Intl.DateTimeFormat('en-IN', { weekday: 'short' })
const dayNum = new Intl.DateTimeFormat('en-IN', { day: 'numeric' })
const dayMonth = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short' })

export function BookVisitSheet({ partner, project, viewer, onClose }: { partner: Partner; project: Project; viewer: Viewer; onClose: () => void }): ReactNode {
  const { data, dispatch, now } = useStore()
  const nowIso = now.toISOString()
  const free = data ? freeDays(data, partner.id, nowIso) : []
  const today = new Date(now)
  today.setHours(0, 0, 0, 0)
  const todayIso = today.toISOString()
  const todayFree = free.includes(todayIso)
  const days = [todayIso, ...free.filter((d) => d !== todayIso)].slice(0, 7)
  const first = free[0] ?? ''
  const [day, setDay] = useState(first)
  const [slotId, setSlotId] = useState(() => (data && first ? (freeSlotsOn(data, partner.id, first, nowIso)[0]?.id ?? '') : ''))
  const [noting, setNoting] = useState(false)
  const [purpose, setPurpose] = useState('')
  const [busy, setBusy] = useState(false)
  if (!data) return null
  const slots = day ? freeSlotsOn(data, partner.id, day, nowIso) : []
  // a slot taken meanwhile (for example in the partner app) drops out of the list
  const chosen = slots.find((s) => s.id === slotId)
  const first_name = partner.name.split(/\s+/)[0]

  async function confirm(): Promise<void> {
    if (!chosen) return
    setBusy(true)
    const when = `${dayName(chosen.start, now)}, ${clockOf(chosen.start)}`
    const result = await dispatch(
      { type: 'appointment.request', project_id: project.id, partner_id: partner.id, slot_id: chosen.id, purpose: purpose.trim() || t('customer.team.visit_purpose'), medium: 'in_person', by: viewer.id },
      t('customer.team.booked_toast', { when })
    )
    setBusy(false)
    if (result.ok) onClose()
  }

  return (
    <Sheet title={t('customer.team.meet_title', { name: first_name })} onClose={onClose} className="book-sheet">
      {free.length === 0 ? (
        <div className="banner warn">
          <Icon name="clock" />
          <div className="stack tight">
            <div className="strong">{t('customer.team.no_free', { name: partner.name })}</div>
            <div>{t('customer.team.no_free_hint')}</div>
          </div>
        </div>
      ) : (
        <>
          <h3 className="pick-label">{t('customer.team.pick_day')}</h3>
          <div className="day-pills" data-days>
            {days.map((d) => {
              const full = d === todayIso && !todayFree
              const diff = Math.round((new Date(d).getTime() - today.getTime()) / 86_400_000)
              const top = diff === 0 ? t('time.today') : diff === 1 ? t('time.tomorrow') : weekDay.format(new Date(d))
              const sub = full ? t('customer.team.full') : diff === 1 ? `${weekDay.format(new Date(d))} ${dayNum.format(new Date(d))}` : dayMonth.format(new Date(d))
              return (
                <button
                  key={d}
                  type="button"
                  data-day={d}
                  disabled={full}
                  aria-pressed={d === day}
                  onClick={() => {
                    setDay(d)
                    setSlotId(freeSlotsOn(data, partner.id, d, nowIso)[0]?.id ?? '')
                  }}
                >
                  {top}
                  <small>{sub}</small>
                </button>
              )
            })}
          </div>
          <h3 className="pick-label">{t('customer.team.pick_slot')}</h3>
          <div className="time-pills" data-times>
            {slots.map((s) => (
              <button key={s.id} type="button" data-slot={s.id} aria-pressed={s.id === slotId} onClick={() => setSlotId(s.id)}>
                {clockOf(s.start)}
              </button>
            ))}
          </div>
          {noting ? (
            <input className="input" autoFocus value={purpose} maxLength={200} placeholder={t('customer.team.purpose_ph')} aria-label={t('customer.team.purpose')} onChange={(e) => setPurpose(e.target.value)} />
          ) : (
            <button type="button" className="link-btn" data-add-note onClick={() => setNoting(true)}>{t('customer.team.add_note')}</button>
          )}
          <button className="btn primary block big" data-confirm-visit disabled={!chosen || busy} onClick={() => void confirm()}>
            {t('customer.team.request')}
          </button>
        </>
      )}
    </Sheet>
  )
}
