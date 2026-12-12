import { useEffect, useState, type ReactNode } from 'react'
import type { Preferences, Project } from '@shared/types'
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

const EMPTY: Preferences = { style: '', materials: [], priorities: [], contact_medium: 'whatsapp', language: 'en' }

export function Me({ viewer, project, nav, onSwitch, textSize, onTextSize }: { viewer: Viewer; project: Project; nav: Nav; onSwitch: () => void; textSize: string; onTextSize: (size: string) => void }): ReactNode {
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

  return (
    <div className="page">
      <header className="row">
        <Avatar id={viewer.id} name={viewer.name} role={viewer.member ? 'family' : 'customer'} size={60} />
        <div className="grow stack tight" style={{ gap: 2 }}>
          <h1 className="title">{viewer.name}</h1>
          <span className="small">{viewer.member ? t('customer.welcome.helps', { relation: viewer.member.relation, name: customer.name.split(' ')[0] }) : t('customer.me.title')}</span>
        </div>
        <button className="btn quiet sm" onClick={onSwitch}>{t('common.switch_person')}</button>
      </header>

      <div className="list">
        <button className="item" onClick={() => nav.more('payments')}>
          <span className="art turmeric" style={{ width: 40, height: 40 }}><Icon name="payment" size={22} /></span>
          <span className="grow stack tight" style={{ gap: 2 }}>
            <span className="item-title">{t('customer.money.title')}</span>
            <span className="small">{t('customer.money.open_hint', { n: groups.toPay.length, waiting: groups.waiting.length })}</span>
          </span>
          <Icon name="next" size={18} />
        </button>
        <button className="item" onClick={() => nav.more('papers')}>
          <span className="art violet" style={{ width: 40, height: 40 }}><Icon name="document" size={22} /></span>
          <span className="grow stack tight" style={{ gap: 2 }}>
            <span className="item-title">{t('customer.papers.title')}</span>
            <span className="small">{t('customer.papers.open_hint', { n: project.documents.length, pending: project.documents.filter((d) => d.status === 'pending_upload').length })}</span>
          </span>
          <Icon name="next" size={18} />
        </button>
      </div>

      <div className="card stack">
        <div className="row">
          <span className="art blue" style={{ width: 40, height: 40 }}><Icon name="text_size" size={22} /></span>
          <h2 className="subtitle grow">{t('customer.me.text_size')}</h2>
        </div>
        <div className="size-picks">
          {TEXT_SIZES.map((size, i) => (
            <button key={size} aria-pressed={textSize === size} onClick={() => onTextSize(size)} style={{ fontSize: 15 + i * 4 }}>
              {t(`customer.me.size.${i}`)}
            </button>
          ))}
        </div>
      </div>

      {!viewer.member && (
        <div className="card stack">
          <div className="row">
            <span className="art red" style={{ width: 40, height: 40 }}><Icon name="family" size={22} /></span>
            <div className="grow stack tight" style={{ gap: 2 }}>
              <h2 className="subtitle">{t('customer.family.title')}</h2>
              <span className="small">{t('customer.family.hint')}</span>
            </div>
          </div>
          {customer.family.map((m) => (
            <div key={m.id} className="row">
              <Avatar id={m.id} name={m.name} role="family" size={46} />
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
      )}

      {!viewer.member && (
        <>
          <div className="card stack">
            <dl className="facts">
              <dt>{t('customer.me.location')}</dt>
              <dd>{[customer.location.town, customer.location.district].filter(Boolean).join(', ')}</dd>
              <dt>{t('customer.me.budget')}</dt>
              <dd>{customer.budget.amount === null ? t('common.not_set') : `₹ ${customer.budget.amount.toLocaleString('en-IN')} (${customer.budget.label})`}</dd>
            </dl>
          </div>

          <div className="card stack">
            <PrefsFields value={prefs} onChange={setPrefs} />
            <button
              className="btn primary block"
              disabled={!dirty}
              onClick={() => void dispatch({ type: 'preferences.update', customer_id: customer.id, preferences: prefs }, t('customer.me.saved'))}
            >
              {t('customer.me.save')}
            </button>
          </div>
        </>
      )}

      <ResetDemo />
    </div>
  )
}
