import { useState, type ReactNode } from 'react'
import type { Partner, Slot } from '@shared/types'
import { lt, t } from '@shared/strings'
import { DAY_BLOCKS } from '@shared/seed'
import { addDays, atTime } from '@shared/engine/util'
import { customerOf } from '@shared/engine/selectors'
import { useStore } from '../store'
import { Sheet } from '@ui/kit'
import { clock, dayName, slotLabel } from '@ui/format'

const dateFmt = new Intl.DateTimeFormat('en-IN', { weekday: 'short', day: 'numeric', month: 'short' })

/** A week of time blocks. Free time is the only time a partner can be assigned or booked. */
export function Calendar({ partner }: { partner: Partner }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [booked, setBooked] = useState<Slot | null>(null)
  if (!data) return null

  const nowIso = now.toISOString()
  const mine = data.availability.filter((s) => s.partner_id === partner.id)
  const freeCount = mine.filter((s) => s.status === 'free' && new Date(s.end) > now).length

  function tap(start: string, end: string, slot: Slot | undefined): void {
    if (slot?.status === 'booked') {
      setBooked(slot)
      return
    }
    // not set -> free -> busy -> not set
    const next = !slot ? 'free' : slot.status === 'free' ? 'busy' : 'clear'
    void dispatch({ type: 'availability.set', partner_id: partner.id, start, end, status: next })
  }

  function bookedFor(slot: Slot): string {
    const ref = slot.booked_ref
    const project = data?.projects.find((p) => p.id === ref?.project_id)
    if (!ref || !project || !data) return ''
    const who = customerOf(data, project)
    if (ref.kind === 'task') {
      const task = project.tasks.find((x) => x.id === ref.id)
      return `${t('partner.calendar.booked_task', { title: lt(task?.title) })} (${who})`
    }
    const appointment = project.appointments.find((a) => a.id === ref.id)
    return `${t('partner.calendar.booked_appointment', { title: appointment?.purpose ?? '' })} (${who})`
  }

  return (
    <div className="page">
      <header className="stack tight">
        <h1 className="display">{t('partner.calendar.title')}</h1>
        <p className="small">{t('partner.calendar.hint')}</p>
        <span className="chip done" style={{ alignSelf: 'flex-start' }}>{t('partner.calendar.free_count', { n: freeCount })}</span>
      </header>

      <div className="card">
        {Array.from({ length: 7 }, (_, day) => {
          const date = addDays(nowIso, day)
          return (
            <div key={day} className="cal-day">
              <span className="strong">{day < 2 ? `${dayName(date, now)}, ${dateFmt.format(new Date(date))}` : dateFmt.format(new Date(date))}</span>
              <div className="cal-blocks">
                {DAY_BLOCKS.map(([from, to]) => {
                  const start = atTime(date, from)
                  const end = atTime(date, to)
                  const slot = mine.find((s) => s.start === start && s.end === end)
                  const over = new Date(end) <= now
                  const status = slot?.status ?? 'unset'
                  return (
                    <button
                      key={from}
                      className={`cal-block ${status}`}
                      disabled={over && status !== 'booked'}
                      onClick={() => tap(start, end, slot)}
                      aria-label={`${slotLabel(start, end, now)}: ${t(`partner.calendar.${status}`)}`}
                    >
                      <b>{clock(start).replace(' ', '')}</b>
                      {over && status !== 'booked' ? t('partner.calendar.over') : t(`partner.calendar.${status}`)}
                    </button>
                  )
                })}
              </div>
            </div>
          )
        })}
      </div>

      {booked && (
        <Sheet title={t('partner.calendar.booked_title')} onClose={() => setBooked(null)}>
          <p className="strong">{slotLabel(booked.start, booked.end, now)}</p>
          <p>{bookedFor(booked)}</p>
          <p className="small">{t('errors.slot_booked_edit.next')}</p>
        </Sheet>
      )}
    </div>
  )
}
