import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { Language, Medium, Project } from '@shared/types'
import { MEDIA } from '@shared/types'
import { label, lt, t } from '@shared/strings'
import { matchSlot, purposeFrom, understand } from '@shared/voice'
import { freeSlots, journeyFor, type Viewer } from '@shared/engine/selectors'
import { allSteps } from '@shared/engine/util'
import { useStore } from '../store'
import { Field, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { PictureTiles } from '@ui/art'
import { Avatar } from '@ui/people'
import { Missing, VoiceBar } from '@ui/voice'
import { dayName, timeRange } from '@ui/format'
import type { BookingStart } from './App'

const MEDIUM_WORDS: Record<Medium, string[]> = {
  whatsapp: ['whatsapp', 'whats app'],
  phone_call: ['phone', 'call'],
  sms: ['sms', 'text message', 'message'],
  email: ['email', 'mail'],
  in_person: ['in person', 'at the site', 'come home', 'visit the site', 'face to face']
}

/**
 * Book a visit. Only times the partner has marked free can be picked.
 * People can say it ("tomorrow morning, to see tile samples, by phone") or tap.
 * Closing before it is complete leaves a reminder that names what is missing.
 */
export function BookingSheet({ project, viewer, language, start, onClose }: { project: Project; viewer: Viewer; language: Language; start: BookingStart; onClose: () => void }): ReactNode {
  const { data, dispatch, now } = useStore()
  const draft = project.drafts.find((d) => d.kind === 'booking' && d.by === viewer.id && d.ref.partner_id === start.partnerId && (d.ref.step_id ?? undefined) === start.stepId)
  const [chosen, setChosen] = useState<string | null>(start.partnerId ?? null)
  const [slotId, setSlotId] = useState(draft?.values.slot_id ?? '')
  const [purpose, setPurpose] = useState(draft?.values.purpose ?? start.purpose ?? '')
  const [medium, setMedium] = useState<Medium>((draft?.values.medium as Medium) || (data && data.preferences[project.customer_id]?.contact_medium) || 'in_person')
  const [heard, setHeard] = useState(draft?.transcript ?? '')
  // booking from inside a work step already says who and why, so leaving it unfinished is worth a reminder
  const [touched, setTouched] = useState(!!draft || !!start.stepId)
  const [busy, setBusy] = useState(false)
  const sent = useRef(false)
  const latest = useRef({ chosen, slotId, purpose, medium, heard, touched })
  latest.current = { chosen, slotId, purpose, medium, heard, touched }

  useEffect(() => {
    return () => {
      const v = latest.current
      if (sent.current || !v.touched) return
      const missing = [!v.chosen && 'partner', !v.purpose.trim() && 'purpose', !v.slotId && 'time'].filter((x): x is string => !!x)
      void dispatch({
        type: 'draft.save',
        project_id: project.id,
        draft: {
          kind: 'booking',
          by: viewer.id,
          ref: { ...(v.chosen ? { partner_id: v.chosen } : {}), ...(start.stepId ? { step_id: start.stepId } : {}) },
          values: { purpose: v.purpose, medium: v.medium, slot_id: v.slotId },
          missing: missing.length > 0 ? missing : ['confirm'],
          transcript: v.heard
        }
      })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (!data) return null

  const nowIso = now.toISOString()
  const bookable = data.partners.filter((p) => p.onboarded && (p.role === 'vendor' || p.role === 'architect'))
  const partner = bookable.find((p) => p.id === chosen)
  const slots = partner ? freeSlots(data, partner.id, nowIso) : []
  const days = [...new Set(slots.map((s) => dayName(s.start, now)))]
  const slotOk = slots.some((s) => s.id === slotId)
  const journey = journeyFor(data, project)
  const step = start.stepId && journey ? allSteps(journey).find((s) => s.id === start.stepId) : undefined
  const missing = [!partner && 'partner', !purpose.trim() && 'purpose', !slotOk && 'time'].filter((x): x is string => !!x)

  function onVoice(text: string): void {
    if (!data) return
    setHeard(text)
    setTouched(true)
    let who = partner
    if (!who) {
      const id = understand(text, [
        { key: 'partner', kind: 'option', options: bookable.map((p) => ({ value: p.id, words: [p.name, p.name.split(' ')[0], p.role === 'architect' ? 'architect' : label('category', p.category)] })) }
      ]).values.partner
      who = bookable.find((p) => p.id === id)
      if (who) setChosen(who.id)
    }
    const how = understand(text, [{ key: 'medium', kind: 'option', options: MEDIA.map((m) => ({ value: m, words: MEDIUM_WORDS[m] })) }]).values.medium
    if (typeof how === 'string') setMedium(how as Medium)
    const why = purposeFrom(text)
    if (why) setPurpose(why)
    if (who) {
      const slot = matchSlot(text, freeSlots(data, who.id, nowIso), nowIso)
      if (slot) setSlotId(slot.id)
    }
  }

  async function request(): Promise<void> {
    if (!partner) return
    setBusy(true)
    const result = await dispatch(
      { type: 'appointment.request', project_id: project.id, partner_id: partner.id, slot_id: slotId, purpose, medium, step_id: start.stepId, by: viewer.id },
      t('customer.vendors.requested_toast', { name: partner.name })
    )
    setBusy(false)
    if (result.ok) {
      sent.current = true
      onClose()
    } else if (result.error.code.startsWith('slot')) setSlotId('') // the time was just taken: pick again from fresh data
  }

  return (
    <Sheet title={partner ? t('customer.vendors.book_with', { name: partner.name }) : t('customer.vendors.book')} onClose={onClose}>
      {step && (
        <div className="row" style={{ gap: 8 }}>
          <span className="chip next">{t('customer.addon.tag')}</span>
          <span className="small">{t('customer.addon.for', { title: lt(step.title) })}</span>
        </div>
      )}

      <VoiceBar language={language} hint={t(partner ? 'customer.vendors.voice_hint' : 'customer.vendors.voice_hint_pick')} onResult={onVoice} />
      {touched && <Missing keys={missing} />}

      {!partner && (
        <div className="stack tight">
          <p className="strong">{t('customer.vendors.pick_partner')}</p>
          <div className="list">
            {bookable.map((p) => (
              <button key={p.id} className="item" onClick={() => { setChosen(p.id); setTouched(true) }}>
                <Avatar id={p.id} name={p.name} role={p.role} size={48} />
                <span className="grow">
                  <span className="item-title" style={{ display: 'block' }}>{p.name}</span>
                  <span className="small">{p.role === 'architect' ? t('role.architect') : label('category', p.category)}</span>
                </span>
                <Icon name="next" />
              </button>
            ))}
          </div>
        </div>
      )}

      {partner && slots.length === 0 && (
        <div className="banner warn">
          <Icon name="clock" />
          <div className="stack tight">
            <div className="strong">{t('customer.vendors.no_free')}</div>
            <div>{t('customer.vendors.no_free_hint')}</div>
          </div>
        </div>
      )}

      {partner && slots.length > 0 && (
        <>
          <Field label={t('customer.vendors.purpose')}>
            <input className="input" value={purpose} placeholder={t('customer.vendors.purpose_ph')} onChange={(e) => { setPurpose(e.target.value); setTouched(true) }} />
          </Field>
          <div className="field">
            <span>{t('customer.vendors.how')}</span>
            <PictureTiles<Medium> options={MEDIA} value={medium} onChange={(m) => { setMedium(m); setTouched(true) }} labelOf={(m) => t(`medium.${m}`)} artOf={(m) => m} columns={3} />
          </div>
          <div className="stack">
            <p className="strong">{t('customer.vendors.free_times')}</p>
            {days.map((day) => (
              <div key={day} className="stack tight">
                <span className="small">{day}</span>
                <div className="slots">
                  {slots.filter((s) => dayName(s.start, now) === day).map((s) => (
                    <button key={s.id} className="pick" aria-pressed={slotId === s.id} onClick={() => { setSlotId(s.id); setTouched(true) }}>
                      {timeRange(s.start, s.end)}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>
          <button className="btn primary block" style={{ position: 'sticky', bottom: 0 }} disabled={busy || missing.length > 0} onClick={() => void request()}>
            {t('customer.vendors.request')}
          </button>
        </>
      )}
    </Sheet>
  )
}

export function ChangeSheet({ project, viewer, language, onClose }: { project: Project; viewer: Viewer; language: Language; onClose: () => void }): ReactNode {
  const { dispatch } = useStore()
  const draft = project.drafts.find((d) => d.kind === 'change' && d.by === viewer.id)
  const [text, setText] = useState(draft?.values.text ?? '')
  const [busy, setBusy] = useState(false)
  const latest = useRef(text)
  latest.current = text

  useEffect(() => {
    return () => {
      if (latest.current.trim() === '') return
      void dispatch({ type: 'draft.save', project_id: project.id, draft: { kind: 'change', by: viewer.id, ref: {}, values: { text: latest.current }, missing: ['confirm'], transcript: latest.current } })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function send(): Promise<void> {
    setBusy(true)
    const result = await dispatch({ type: 'change_request.add', project_id: project.id, text, by: viewer.id }, t('customer.change.sent'))
    setBusy(false)
    if (result.ok) setText('')
  }

  return (
    <Sheet title={t('customer.change.title')} onClose={onClose}>
      <VoiceBar language={language} hint={t('customer.change.voice_hint')} onResult={(heard) => setText(heard)} />
      <Field label={t('customer.change.label')}>
        <textarea className="input" value={text} placeholder={t('customer.change.placeholder')} onChange={(e) => setText(e.target.value)} />
      </Field>
      <button className="btn primary block" disabled={busy || text.trim() === ''} onClick={() => void send()}>
        <Icon name="send" size={20} />
        {t('customer.change.send')}
      </button>
      {project.change_requests.length > 0 && (
        <div className="stack tight">
          <h3 className="subtitle">{t('customer.change.list')}</h3>
          <div className="list">
            {[...project.change_requests].reverse().map((r) => (
              <div key={r.id} className="item">
                <span className="grow">
                  <span className="item-title" style={{ display: 'block' }}>{r.text}</span>
                  {r.reply && <span className="small">{r.reply}</span>}
                </span>
                <span className={`chip ${r.status === 'accepted' ? 'done' : r.status === 'rejected' ? 'blocked' : 'soon'}`}>{t(`customer.change.${r.status}`)}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </Sheet>
  )
}
