import type { ReactNode } from 'react'
import type { Language, Medium, Preferences } from '@shared/types'
import { MEDIA } from '@shared/types'
import { options, t } from '@shared/strings'
import { PictureTiles, artFor } from '@ui/art'

/** The preference list, as pictures. Used in onboarding and on the Me screen. */
export function PrefsFields({ value, onChange }: { value: Preferences; onChange: (next: Preferences) => void }): ReactNode {
  const set = <K extends keyof Preferences>(key: K, v: Preferences[K]): void => onChange({ ...value, [key]: v })
  // keep anything saved earlier that is not in today's option list
  const withSaved = (list: string[], saved: string[]): string[] => [...list, ...saved.filter((s) => !list.includes(s))]
  const toggle = (list: string[], v: string): string[] => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v])
  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="field">
        <span>{t('customer.onboarding.style')}</span>
        <PictureTiles options={withSaved(options('styles'), value.style ? [value.style] : [])} value={value.style} onChange={(v) => set('style', v)} labelOf={(v) => v} artOf={artFor} columns={3} />
      </div>
      <div className="field">
        <span>{t('customer.onboarding.materials')}</span>
        <PictureTiles options={withSaved(options('materials'), value.materials)} value={value.materials} onChange={(v) => set('materials', toggle(value.materials, v))} labelOf={(v) => v} artOf={artFor} columns={3} />
      </div>
      <div className="field">
        <span>{t('customer.onboarding.priorities')}</span>
        <PictureTiles options={withSaved(options('priorities'), value.priorities)} value={value.priorities} onChange={(v) => set('priorities', toggle(value.priorities, v))} labelOf={(v) => v} artOf={artFor} columns={3} />
      </div>
      <div className="field">
        <span>{t('customer.onboarding.medium')}</span>
        <PictureTiles<Medium> options={MEDIA} value={value.contact_medium} onChange={(v) => set('contact_medium', v)} labelOf={(v) => t(`medium.${v}`)} artOf={(v) => v} columns={3} />
      </div>
      <div className="field">
        <span>{t('customer.onboarding.language')}</span>
        <PictureTiles<Language> options={['en', 'ta']} value={value.language} onChange={(v) => set('language', v)} labelOf={(v) => t(`language.${v}`)} artOf={(v) => v} hintOf={(v) => t(`customer.onboarding.language_note.${v}`)} columns={2} />
      </div>
    </div>
  )
}
