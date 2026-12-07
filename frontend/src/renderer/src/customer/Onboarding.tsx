import { useRef, useState, type ReactNode } from 'react'
import type { Language, Medium, Preferences } from '@shared/types'
import { MEDIA } from '@shared/types'
import { lt, options, t } from '@shared/strings'
import { understand } from '@shared/voice'
import { useStore } from '../store'
import { Field, PickOne } from '@ui/kit'
import { Icon } from '@ui/icons'
import { OfflineBanner } from '@ui/Backend'
import { PictureTiles } from '@ui/art'
import { Missing, VoiceBar } from '@ui/voice'
import { PrefsFields } from './PrefsFields'

const STEPS = ['you', 'journey', 'place', 'budget', 'prefs'] as const

/** Five short screens. Each one can be answered by voice or by tapping. */
export function Onboarding({ onDone, onBack }: { onDone: (customerId: string) => void; onBack: () => void }): ReactNode {
  const { data, dispatch, toast } = useStore()
  // a journey that belongs to one running project is not a choice here
  const choices = (data?.journeys ?? []).filter((j) => !j.project_id)
  const [step, setStep] = useState(0)
  const [name, setName] = useState('')
  const [phone, setPhone] = useState('')
  const [journeyId, setJourneyId] = useState('')
  // integrated mode: what the workflow service needs to start the chosen journey (purchase: the property type)
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const [district, setDistrict] = useState('')
  const [town, setTown] = useState('')
  const [address, setAddress] = useState('')
  const [budget, setBudget] = useState('')
  const [prefs, setPrefs] = useState<Preferences>({ style: '', materials: [], priorities: [], contact_medium: 'whatsapp', language: 'en' })
  const [spoke, setSpoke] = useState<number[]>([])
  const [busy, setBusy] = useState(false)
  const sending = useRef(false)
  if (!data) return null

  const last = step === STEPS.length - 1
  const inputs = choices.find((j) => j.id === journeyId)?.required_inputs ?? []
  // required values this screen cannot ask for (not a choice): the journey is refused here, with the reason
  const unsupported = choices.find((j) => j.id === journeyId)?.unsupported_inputs ?? []
  const unanswered = inputs.filter((i) => !i.options.includes(answers[i.name] ?? ''))
  /** The service's own value is shown when the app has no wording for it, so no option is ever hidden. */
  const optionLabel = (name: string, value: string): string => {
    const key = `backend.input_option.${name}.${value}`
    const text = t(key)
    return text === key ? value.replace(/_/g, ' ').toLowerCase().replace(/^./, (c) => c.toUpperCase()) : text
  }
  const inputLabel = (name: string): string => {
    const key = `backend.input.${name}`
    const text = t(key)
    return text === key ? t('backend.input.other') : text
  }
  function chooseJourney(id: string): void {
    if (id !== journeyId) setAnswers({})
    setJourneyId(id)
  }
  const budgetNumber = budget.trim() === '' ? null : Number(budget.replace(/[, ]/g, ''))
  const language: Language = prefs.language

  /** Each screen checks its own input and says what to fix. */
  function problem(): string | null {
    if (step === 0 && name.trim() === '') return 'name_required'
    if (step === 1 && journeyId === '') return 'journey_required'
    if (step === 1 && unsupported.length > 0) return 'journey_input_unsupported'
    if (step === 1 && unanswered.length > 0) return 'journey_input_required'
    if (step === 2 && district === '') return 'location_required'
    if (step === 3 && budgetNumber !== null && (!Number.isFinite(budgetNumber) || budgetNumber <= 0)) return 'budget_invalid'
    return null
  }

  /** What this screen still needs, shown after someone has spoken. */
  const missing = step === 0 ? (name.trim() ? [] : ['name']) : step === 1 ? (journeyId ? [] : ['journey']) : step === 2 ? (district ? [] : ['district']) : []

  function onVoice(text: string): void {
    if (!data) return
    setSpoke((list) => [...list, step])
    if (step === 0) {
      const v = understand(text, [{ key: 'name', kind: 'name' }]).values
      if (typeof v.name === 'string') setName(v.name)
    } else if (step === 1) {
      const v = understand(text, [{ key: 'journey', kind: 'option', options: choices.map((j) => ({ value: j.id, words: [lt(j.title), ...(j.words ?? [])] })) }]).values
      if (typeof v.journey === 'string') chooseJourney(v.journey)
    } else if (step === 2) {
      const v = understand(text, [{ key: 'district', kind: 'option', options: options('districts').map((d) => ({ value: d })) }]).values
      if (typeof v.district === 'string') setDistrict(v.district)
    } else if (step === 3) {
      const v = understand(text, [{ key: 'budget', kind: 'amount' }]).values
      if (typeof v.budget === 'string') setBudget(Number(v.budget).toLocaleString('en-IN'))
    } else {
      const opt = (list: string[]): { value: string }[] => list.map((value) => ({ value }))
      const v = understand(text, [
        { key: 'style', kind: 'option', options: opt(options('styles')) },
        { key: 'materials', kind: 'options', options: opt(options('materials')) },
        { key: 'priorities', kind: 'options', options: opt(options('priorities')) },
        { key: 'medium', kind: 'option', options: MEDIA.map((m) => ({ value: m, words: [t(`medium.${m}`)] })) }
      ]).values
      setPrefs((p) => ({
        ...p,
        ...(typeof v.style === 'string' ? { style: v.style } : {}),
        ...(Array.isArray(v.materials) ? { materials: [...new Set([...p.materials, ...v.materials])] } : {}),
        ...(Array.isArray(v.priorities) ? { priorities: [...new Set([...p.priorities, ...v.priorities])] } : {}),
        ...(typeof v.medium === 'string' ? { contact_medium: v.medium as Medium } : {})
      }))
    }
  }

  async function next(): Promise<void> {
    const code = problem()
    if (code) {
      const vars = { input: unsupported.join(', ') }
      toast(t(`errors.${code}.message`, vars), 'error', t(`errors.${code}.next`, vars))
      return
    }
    if (!last) {
      setStep(step + 1)
      return
    }
    // a second tap must not create a second journey
    if (sending.current) return
    sending.current = true
    setBusy(true)
    const result = await dispatch({
      type: 'customer.onboard',
      input: { name, phone, journey_id: journeyId, district, town, site_address: address, budget_amount: budgetNumber, preferences: prefs, ...(inputs.length > 0 ? { answers } : {}) }
    })
    sending.current = false
    setBusy(false)
    if (result.ok && result.created_id) onDone(result.created_id)
  }

  return (
    <div className="screen" style={{ height: '100%' }}>
      <OfflineBanner />
      <form
        className="page"
        style={{ minHeight: '100%' }}
        onSubmit={(e) => {
          e.preventDefault()
          void next()
        }}
      >
        <div className="row">
          <button type="button" className="icon-btn" aria-label={t('common.back')} onClick={() => (step === 0 ? onBack() : setStep(step - 1))}>
            <Icon name="back" />
          </button>
          <div className="steps-dots" aria-hidden="true">
            {STEPS.map((s, i) => (
              <i key={s} className={i <= step ? 'on' : ''} />
            ))}
          </div>
        </div>
        <h1 className="display">{t(`customer.onboarding.${STEPS[step]}`)}</h1>

        <VoiceBar key={step} language={language} hint={t(`customer.onboarding.voice_hint.${STEPS[step]}`)} onResult={onVoice} />
        {spoke.includes(step) && <Missing keys={missing} />}

        <div className="grow stack" style={{ gap: 18 }}>
          {step === 0 && (
            <>
              <div className="field">
                <span>{t('customer.onboarding.speak_in')}</span>
                <PictureTiles<Language> options={['en', 'ta']} value={prefs.language} onChange={(v) => setPrefs({ ...prefs, language: v })} labelOf={(v) => t(`language.${v}`)} artOf={(v) => v} hintOf={(v) => t(`customer.onboarding.language_note.${v}`)} columns={2} />
              </div>
              <Field label={t('customer.onboarding.name')}>
                <input className="input" value={name} onChange={(e) => setName(e.target.value)} />
              </Field>
              <Field label={t('customer.onboarding.phone')} hint={t('customer.onboarding.phone_hint')}>
                <input className="input" value={phone} onChange={(e) => setPhone(e.target.value)} inputMode="tel" />
              </Field>
            </>
          )}

          {step === 1 && (
            <div className="stack">
              {choices.length === 0 && data.meta.backend && (
                <div className="banner warn" role="status">
                  <span style={{ flex: 'none' }}><Icon name="alert" /></span>
                  <div>{t('backend.no_journeys')}</div>
                </div>
              )}
              <PictureTiles
                options={choices.map((j) => j.id)}
                value={journeyId}
                onChange={chooseJourney}
                labelOf={(id) => lt(data.journeys.find((j) => j.id === id)?.title)}
                artOf={(id) => id}
                hintOf={(id) => {
                  const j = data.journeys.find((x) => x.id === id)
                  return j ? t('customer.onboarding.steps', { n: j.stages.reduce((n, s) => n + s.steps.length, 0) }) : ''
                }}
                columns={2}
              />
              {inputs.map((input) => (
                <Field key={input.name} label={inputLabel(input.name)} hint={t('backend.input.hint')}>
                  <PickOne options={input.options} value={answers[input.name] ?? ''} onChange={(v) => setAnswers({ ...answers, [input.name]: v })} labelOf={(v) => optionLabel(input.name, v)} />
                </Field>
              ))}
              {!data.meta.backend && <span className="chip demo" style={{ alignSelf: 'flex-start' }}>{t('common.demo_tag')}</span>}
            </div>
          )}

          {step === 2 && (
            <>
              <Field label={t('customer.onboarding.district')}>
                <PickOne options={options('districts')} value={district} onChange={setDistrict} labelOf={(v) => v} />
              </Field>
              <Field label={t('customer.onboarding.town')}>
                <input className="input" value={town} onChange={(e) => setTown(e.target.value)} />
              </Field>
              <Field label={t('customer.onboarding.address')} hint={t('customer.onboarding.address_hint')}>
                <input className="input" value={address} onChange={(e) => setAddress(e.target.value)} />
              </Field>
            </>
          )}

          {step === 3 && (
            <Field label={t('customer.onboarding.budget_field')} hint={t('customer.onboarding.budget_hint')}>
              <input className="input" value={budget} onChange={(e) => setBudget(e.target.value)} inputMode="numeric" />
            </Field>
          )}

          {step === 4 && <PrefsFields value={prefs} onChange={setPrefs} />}
        </div>

        <button className="btn primary block" disabled={busy} style={{ position: 'sticky', bottom: 12 }}>
          {last ? t('customer.onboarding.finish') : t('common.next')}
        </button>
      </form>
    </div>
  )
}
