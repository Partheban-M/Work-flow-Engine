import { useState, type ReactNode } from 'react'
import type { Medium, OnboardPartnerInput, Partner, Role } from '@shared/types'
import { MEDIA, ROLES } from '@shared/types'
import { keysOf, label, options, t } from '@shared/strings'
import { useStore } from '../store'
import { Field, PickOne, Picks } from '@ui/kit'
import { Icon } from '@ui/icons'

// What each role is asked. Vendors pick a category; the others pick skills.
const SKILLS: Record<Role, string[]> = {
  labour: ['masonry', 'site_work', 'electrical_plumbing', 'painting', 'tiling', 'carpentry'],
  architect: ['residential_design', 'site_measurement'],
  quality_checker: ['building_inspection'],
  vendor: [],
  coordinator: []
}

/** Onboarding for a new partner, and the same form to edit a profile later. */
export function ProfileForm({ partner, onSaved, onBack }: { partner?: Partner; onSaved: (id: string) => void; onBack?: () => void }): ReactNode {
  const { dispatch } = useStore()
  const [form, setForm] = useState<OnboardPartnerInput>(() => ({
    name: partner?.name ?? '',
    role: partner?.role ?? 'labour',
    skills: partner?.skills ?? [],
    category: partner?.category ?? '',
    service_area: partner?.service_area ?? [],
    contact_medium: partner?.contact_medium ?? 'whatsapp',
    phone: partner?.phone ?? '',
    about: partner?.about ?? ''
  }))
  const [busy, setBusy] = useState(false)
  const set = <K extends keyof OnboardPartnerInput>(key: K, value: OnboardPartnerInput[K]): void => setForm((f) => ({ ...f, [key]: value }))
  const skillOptions = [...SKILLS[form.role], ...form.skills.filter((s) => !SKILLS[form.role].includes(s))]
  const areaOptions = [...options('districts'), ...form.service_area.filter((a) => !options('districts').includes(a))]

  async function save(): Promise<void> {
    setBusy(true)
    const result = partner
      ? await dispatch({ type: 'partner.update', partner_id: partner.id, input: form }, t('partner.profile.saved'))
      : await dispatch({ type: 'partner.onboard', input: form }, t('partner.profile.joined', { name: form.name.trim() }))
    setBusy(false)
    if (result.ok) onSaved(partner?.id ?? result.created_id ?? '')
  }

  return (
    <form
      className="page"
      onSubmit={(e) => {
        e.preventDefault()
        void save()
      }}
    >
      {!partner && (
        <div className="row">
          {onBack && (
            <button type="button" className="icon-btn" aria-label={t('common.back')} onClick={onBack}>
              <Icon name="back" />
            </button>
          )}
          <h1 className="display">{t('partner.profile.join_title')}</h1>
        </div>
      )}

      {!partner && (
        <Field label={t('partner.profile.role')}>
          <PickOne<Role> options={ROLES} value={form.role} onChange={(role) => setForm((f) => ({ ...f, role, skills: [], category: '' }))} labelOf={(r) => t(`role.${r}`)} />
        </Field>
      )}
      <Field label={t('partner.profile.name')}>
        <input className="input" value={form.name} onChange={(e) => set('name', e.target.value)} />
      </Field>
      {form.role === 'vendor' && (
        <Field label={t('partner.profile.category')}>
          <PickOne options={keysOf('category')} value={form.category} onChange={(v) => set('category', v)} labelOf={(v) => label('category', v)} />
        </Field>
      )}
      {skillOptions.length > 0 && (
        <Field label={t('partner.profile.skills')}>
          <Picks options={skillOptions} value={form.skills} onChange={(v) => set('skills', v)} labelOf={(v) => label('skill', v)} />
        </Field>
      )}
      {form.role !== 'coordinator' && (
        <Field label={t('partner.profile.area')}>
          <Picks options={areaOptions} value={form.service_area} onChange={(v) => set('service_area', v)} labelOf={(v) => v} />
        </Field>
      )}
      <Field label={t('partner.profile.medium')}>
        <PickOne<Medium> options={MEDIA} value={form.contact_medium} onChange={(v) => set('contact_medium', v)} labelOf={(m) => t(`medium.${m}`)} />
      </Field>
      <Field label={t('partner.profile.phone')} hint={t('partner.profile.optional')}>
        <input className="input" value={form.phone} onChange={(e) => set('phone', e.target.value)} inputMode="tel" />
      </Field>
      <Field label={t('partner.profile.about')} hint={t('partner.profile.about_hint')}>
        <textarea className="input" value={form.about} onChange={(e) => set('about', e.target.value)} />
      </Field>
      <button className="btn primary block" disabled={busy}>
        {partner ? t('partner.profile.save') : t('partner.profile.join')}
      </button>
    </form>
  )
}
