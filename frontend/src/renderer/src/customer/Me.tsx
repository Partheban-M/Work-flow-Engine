import { useEffect, useState, type ReactNode } from 'react'
import type { Language, Preferences, Project } from '@shared/types'
import { paymentGroups } from '@shared/engine/money'
import type { Nav } from './App'
import { t } from '@shared/strings'
import type { Viewer } from '@shared/engine/selectors'
import { useStore } from '../store'
import { ResetDemo } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Avatar } from '@ui/people'
import { TEXT_SIZES } from './App'
import { PrefsFields } from './PrefsFields'
import { AddPerson } from './Family'

type Panel = 'profile' | 'language' | 'settings' | 'reset'
const LANGS: Language[] = ['en', 'ta']

const EMPTY: Preferences = { style: '', materials: [], priorities: [], contact_medium: 'whatsapp', language: 'en' }

export function Me({ viewer, project, nav, onSwitch, textSize, onTextSize, onSplash }: { viewer: Viewer; project: Project; nav: Nav; onSwitch: () => void; textSize: string; onTextSize: (size: string) => void; onSplash?: () => void }): ReactNode {
  const { data, dispatch } = useStore()
  const customer = viewer.customer
  const saved = data?.preferences[customer.id] ?? EMPTY
  const [prefs, setPrefs] = useState<Preferences>(saved)
  const [adding, setAdding] = useState(false)
  const savedJson = JSON.stringify(saved)
  // if the file changes elsewhere, show the newest saved values
  useEffect(() => setPrefs(JSON.parse(savedJson)), [savedJson])
  const dirty = JSON.stringify(prefs) !== savedJson
  const groups = paymentGroups(project)

  const [open, setOpen] = useState<Panel | null>(null)
  const toggle = (panel: Panel): void => setOpen(open === panel ? null : panel)
  const language = saved.language
  const row = (panel: Panel, tone: string, icon: string, title: string, hint: string): ReactNode => (
    <button className="item" data-more={panel} aria-expanded={open === panel} onClick={() => toggle(panel)}>
      <span className={`icon-tile ${tone}`}><Icon name={icon} size={20} /></span>
      <span className="grow stack tight" style={{ gap: 1 }}>
        <span className="item-title">{title}</span>
        <span className="small">{hint}</span>
      </span>
      <Icon name="next" size={18} />
    </button>
  )

  return (
    <div className="page">
      <header className="row">
        <Avatar id={viewer.id} name={viewer.name} role={viewer.member ? 'family' : 'customer'} size={56} />
        <div className="grow stack tight" style={{ gap: 2 }}>
          <h1 className="title">{viewer.name}</h1>
          <span className="small">{viewer.member ? t('customer.welcome.helps', { relation: viewer.member.relation, name: customer.name.split(' ')[0] }) : project.title}</span>
        </div>
        <button className="btn quiet sm" onClick={onSwitch}>{t('common.switch_person')}</button>
      </header>

      <section>
        <h2 className="group-title">{t('customer.more.house')}</h2>
        <div className="menu">
          <button className="item" data-more="payments" onClick={() => nav.more('payments')}>
            <span className="icon-tile amber"><Icon name="payment" size={20} /></span>
            <span className="grow stack tight" style={{ gap: 1 }}>
              <span className="item-title">{t('customer.money.title')}</span>
              <span className="small" style={groups.toPay.length > 0 ? { color: 'var(--red)', fontWeight: 600 } : undefined}>{t('customer.money.open_hint', { n: groups.toPay.length, waiting: groups.waiting.length })}</span>
            </span>
            <Icon name="next" size={18} />
          </button>
          <button className="item" data-more="papers" onClick={() => nav.more('papers')}>
            <span className="icon-tile violet"><Icon name="document" size={20} /></span>
            <span className="grow stack tight" style={{ gap: 1 }}>
              <span className="item-title">{t('customer.papers.title')}</span>
              <span className="small">{t('customer.papers.open_hint', { n: project.documents.length, pending: project.documents.filter((d) => d.status === 'pending_upload').length })}</span>
            </span>
            <Icon name="next" size={18} />
          </button>
          <button className="item" data-more="photos" onClick={() => nav.journey('gallery')}>
            <span className="icon-tile blue"><Icon name="camera" size={20} /></span>
            <span className="grow stack tight" style={{ gap: 1 }}>
              <span className="item-title">{t('customer.more.photos')}</span>
              <span className="small">{t('customer.more.photos_hint', { n: project.site_photos.length })}</span>
            </span>
            <Icon name="next" size={18} />
          </button>
        </div>
      </section>

      <section>
        <h2 className="group-title">{t('customer.more.you')}</h2>
        <div className="menu">
          {!viewer.member && row('profile', 'green', 'user', t('customer.more.profile'), [customer.location.town, customer.location.district].filter(Boolean).join(', '))}
          {open === 'profile' && !viewer.member && (
            <div className="menu-panel">
              <dl className="facts">
                <dt>{t('customer.me.location')}</dt>
                <dd>{[customer.location.town, customer.location.district].filter(Boolean).join(', ')}</dd>
                <dt>{t('customer.me.budget')}</dt>
                <dd>{customer.budget.amount === null ? t('common.not_set') : `₹ ${customer.budget.amount.toLocaleString('en-IN')} (${customer.budget.label})`}</dd>
              </dl>
              <div className="stack">
                <div className="row">
                  <span className="icon-tile red"><Icon name="people" size={20} /></span>
                  <div className="grow stack tight" style={{ gap: 2 }}>
                    <h3 className="subtitle">{t('customer.family.title')}</h3>
                    <span className="small">{t('customer.family.hint')}</span>
                  </div>
                </div>
                {customer.family.map((m) => (
                  <div key={m.id} className="row">
                    <Avatar id={m.id} name={m.name} role="family" size={42} />
                    <span className="grow">
                      <span className="strong" style={{ display: 'block' }}>{m.name}</span>
                      <span className="small">{m.relation}</span>
                    </span>
                    <button className="icon-btn" aria-label={t('customer.family.remove', { name: m.name })} onClick={() => void dispatch({ type: 'family.remove', customer_id: customer.id, member_id: m.id }, t('customer.family.removed', { name: m.name }))}>
                      <Icon name="trash" size={20} />
                    </button>
                  </div>
                ))}
                {adding ? (
                  <AddPerson customerId={customer.id} onAdded={() => setAdding(false)} />
                ) : (
                  <button className="btn outline block" onClick={() => setAdding(true)}>
                    <Icon name="user_plus" size={20} />
                    {t('customer.family.add_someone')}
                  </button>
                )}
              </div>
              <PrefsFields value={prefs} onChange={setPrefs} />
              <button
                className="btn primary block"
                disabled={!dirty}
                onClick={() => void dispatch({ type: 'preferences.update', customer_id: customer.id, preferences: prefs }, t('customer.me.saved'))}
              >
                {t('customer.me.save')}
              </button>
            </div>
          )}
          {!viewer.member && row('language', 'blue', 'sms', t('customer.more.language'), t(`language.${language}`))}
          {open === 'language' && !viewer.member && (
            <div className="menu-panel">
              <div className="seg pill" role="tablist" aria-label={t('customer.more.language')}>
                {LANGS.map((l) => (
                  <button key={l} role="tab" aria-selected={language === l} onClick={() => void dispatch({ type: 'preferences.update', customer_id: customer.id, preferences: { ...saved, language: l } }, t('customer.me.saved'))}>
                    {t(`language.${l}`)}
                  </button>
                ))}
              </div>
            </div>
          )}
          {row('settings', 'grey', 'edit', t('customer.more.settings'), t('customer.more.settings_hint'))}
          {open === 'settings' && (
            <div className="menu-panel">
              <span className="strong">{t('customer.me.text_size')}</span>
              <div className="size-picks">
                {TEXT_SIZES.map((size, i) => (
                  <button key={size} aria-pressed={textSize === size} onClick={() => onTextSize(size)} style={{ fontSize: 15 + i * 4 }}>
                    {t(`customer.me.size.${i}`)}
                  </button>
                ))}
              </div>
              {onSplash && <button className="btn outline block" data-replay-splash onClick={onSplash}>{t('customer.splash.replay')}</button>}
              <button className="btn outline block" onClick={onSwitch}>{t('common.switch_person')}</button>
            </div>
          )}
          {row('reset', 'red', 'refresh', t('customer.more.reset'), t('customer.more.reset_hint'))}
          {open === 'reset' && (
            <div className="menu-panel">
              <ResetDemo />
            </div>
          )}
        </div>
      </section>
    </div>
  )
}
