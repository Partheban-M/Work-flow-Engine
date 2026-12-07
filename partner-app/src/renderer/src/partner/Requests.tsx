import { useState, type ReactNode } from 'react'
import type { Partner } from '@shared/types'
import { t } from '@shared/strings'
import { appointmentsFor, customerOf, freeSlots, type AppointmentRef } from '@shared/engine/selectors'
import { useStore } from '../store'
import { Empty, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { dayName, slotLabel, timeRange } from '@ui/format'

/** Appointment requests from customers: accept, decline, or suggest a new time. */
export function Requests({ partner }: { partner: Partner }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [proposing, setProposing] = useState<AppointmentRef | null>(null)
  if (!data) return null

  const all = appointmentsFor(data, partner.id)
  const fresh = all.filter((x) => x.appointment.state === 'requested')
  const waiting = all.filter((x) => x.appointment.state === 'proposed')
  const upcoming = all.filter((x) => x.appointment.state === 'accepted' && new Date(x.appointment.end) > now)
  const earlier = all.filter((x) => !fresh.includes(x) && !waiting.includes(x) && !upcoming.includes(x)).slice(-5)

  const respond = (ref: AppointmentRef, response: 'accept' | 'decline'): void =>
    void dispatch(
      { type: 'appointment.respond', project_id: ref.project.id, appointment_id: ref.appointment.id, response },
      t(response === 'accept' ? 'partner.requests.accepted_toast' : 'partner.requests.declined_toast')
    )

  const row = (ref: AppointmentRef, tone: string): ReactNode => {
    const { appointment, project } = ref
    const proposed = data.availability.find((s) => s.id === appointment.proposed_slot_id)
    return (
      <article key={appointment.id} className={`job ${tone}`}>
        <div className="job-head">
          <span className="tile quiet"><Icon name="calendar" /></span>
          <div className="grow stack tight" style={{ gap: 4 }}>
            <h3 className="subtitle">{appointment.purpose}</h3>
            <span className="small">{customerOf(data, project)}</span>
          </div>
          <span className={`chip ${appointment.state === 'accepted' ? 'done' : appointment.state === 'requested' || appointment.state === 'proposed' ? 'soon' : ''}`}>
            {t(`partner.requests.state.${appointment.state}`)}
          </span>
        </div>
        <dl className="facts">
          <dt>{t('partner.today.when')}</dt>
          <dd>{proposed ? slotLabel(proposed.start, proposed.end, now) : slotLabel(appointment.start, appointment.end, now)}</dd>
          <dt>{t('partner.today.through')}</dt>
          <dd>{t(`medium.${appointment.medium}`)}</dd>
          {appointment.where && (
            <>
              <dt>{t('partner.today.where')}</dt>
              <dd>{appointment.where}</dd>
            </>
          )}
        </dl>
        {appointment.state === 'requested' && (
          <div className="job-actions">
            <button className="btn outline" onClick={() => respond(ref, 'decline')}>{t('partner.requests.decline')}</button>
            <button className="btn outline" onClick={() => setProposing(ref)}>{t('partner.requests.propose')}</button>
            <button className="btn primary" onClick={() => respond(ref, 'accept')}><Icon name="check" size={20} />{t('partner.requests.accept')}</button>
          </div>
        )}
      </article>
    )
  }

  const section = (title: string, list: AppointmentRef[], tone = ''): ReactNode =>
    list.length > 0 && (
      <section>
        <div className="section-head"><h2>{title}</h2><span className="count">{list.length}</span></div>
        <div className="stack">{list.map((ref) => row(ref, tone))}</div>
      </section>
    )

  return (
    <div className="page">
      <h1 className="display">{t('partner.requests.title')}</h1>
      {all.length === 0 && (
        <div className="card"><Empty icon="calendar" title={t('partner.requests.empty')} hint={t('partner.requests.empty_hint')} /></div>
      )}
      {section(t('partner.requests.new'), fresh, 'ask')}
      {section(t('partner.requests.waiting'), waiting)}
      {section(t('partner.requests.upcoming'), upcoming)}
      {section(t('partner.requests.earlier'), earlier)}
      {proposing && <ProposeSheet partner={partner} target={proposing} onClose={() => setProposing(null)} />}
    </div>
  )
}

function ProposeSheet({ partner, target, onClose }: { partner: Partner; target: AppointmentRef; onClose: () => void }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [slotId, setSlotId] = useState('')
  if (!data) return null
  const slots = freeSlots(data, partner.id, now.toISOString())
  const days = [...new Set(slots.map((s) => dayName(s.start, now)))]
  const customer = customerOf(data, target.project)

  async function send(): Promise<void> {
    const result = await dispatch(
      { type: 'appointment.respond', project_id: target.project.id, appointment_id: target.appointment.id, response: 'propose', slot_id: slotId },
      t('partner.requests.proposed_toast', { name: customer })
    )
    if (result.ok) onClose()
    else setSlotId('')
  }

  return (
    <Sheet title={t('partner.requests.propose_title')} onClose={onClose}>
      <p className="strong">{target.appointment.purpose}</p>
      {slots.length === 0 ? (
        <div className="banner warn">
          <Icon name="clock" />
          <div className="stack tight">
            <div className="strong">{t('partner.requests.propose_none')}</div>
            <div>{t('partner.requests.propose_none_next')}</div>
          </div>
        </div>
      ) : (
        <>
          {days.map((day) => (
            <div key={day} className="stack tight">
              <span className="small">{day}</span>
              <div className="slots">
                {slots.filter((s) => dayName(s.start, now) === day).map((s) => (
                  <button key={s.id} className="pick" aria-pressed={slotId === s.id} onClick={() => setSlotId(s.id)}>
                    {timeRange(s.start, s.end)}
                  </button>
                ))}
              </div>
            </div>
          ))}
          <button className="btn primary block" style={{ position: 'sticky', bottom: 0 }} disabled={!slotId} onClick={() => void send()}>
            {t('partner.requests.propose_send')}
          </button>
        </>
      )}
    </Sheet>
  )
}
