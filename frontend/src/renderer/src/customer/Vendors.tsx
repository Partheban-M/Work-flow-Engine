import { useState, type ReactNode } from 'react'
import type { Partner, Project } from '@shared/types'
import { label, t } from '@shared/strings'
import { freeSlots, nextFree } from '@shared/engine/selectors'
import { useStore } from '../store'
import { Empty, PickOne, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Art } from '@ui/art'
import { Avatar } from '@ui/people'
import { slotLabel } from '@ui/format'
import type { Nav } from './App'
import { TeamList } from './Team'

type VendorView = 'team' | 'find'

/** The Vendors tab: the people assigned to this project first; the wider catalogue under "Find more". */
export function Vendors({ project, nav }: { project: Project; nav: Nav }): ReactNode {
  const [view, setView] = useState<VendorView>('team')
  return (
    <div className="page">
      <header className="vendors-head">
        {view === 'find' && (
          <button className="back-link" data-vendors-back onClick={() => setView('team')}>
            <Icon name="back" size={18} />
            {t('customer.team.title')}
          </button>
        )}
        <h1 className="display">{t(view === 'team' ? 'customer.team.title' : 'customer.team.find_title')}</h1>
        <span className="small">{t(view === 'team' ? 'customer.team.hint' : 'customer.team.find_hint')}</span>
      </header>
      {view === 'team' ? (
        <>
          <TeamList project={project} nav={nav} />
          <button className="find-more" data-find-more onClick={() => setView('find')}>
            <span className="icon-tile blue"><Icon name="search" size={20} /></span>
            <span className="grow stack tight" style={{ gap: 1 }}>
              <span className="item-title">{t('customer.team.find_title')}</span>
              <span className="small">{t('customer.team.find_hint')}</span>
            </span>
            <Icon name="next" size={18} />
          </button>
        </>
      ) : (
        <Browse project={project} nav={nav} />
      )}

    </div>
  )
}

/** Catalogue: browse by category, open a profile, see items and free times, connect or book. */
function Browse({ project, nav }: { project: Project; nav: Nav }): ReactNode {
  const { data, now } = useStore()
  const [group, setGroup] = useState('all')
  const [openId, setOpenId] = useState<string | null>(null)
  if (!data) return null

  const nowIso = now.toISOString()
  const listed = data.partners.filter((p) => p.onboarded && (p.role === 'vendor' || p.role === 'architect'))
  const categories = [...new Set(listed.filter((p) => p.role === 'vendor').map((p) => p.category))]
  const groups = ['all', 'architect', ...categories]
  const groupLabel = (g: string): string => (g === 'all' ? t('customer.vendors.all') : g === 'architect' ? t('customer.vendors.architects') : label('category', g))
  const shown = listed.filter((p) => group === 'all' || (group === 'architect' ? p.role === 'architect' : p.category === group))
  const open = listed.find((p) => p.id === openId)

  return (
    <div className="stack">
      <PickOne options={groups} value={group} onChange={setGroup} labelOf={groupLabel} scroll />

      {shown.length === 0 ? (
        <div className="card"><Empty icon="store" title={t('customer.vendors.empty')} /></div>
      ) : (
        <div className="list">
          {shown.map((p) => {
            const slot = nextFree(data, p.id, nowIso)
            const connected = project.connections.some((c) => c.partner_id === p.id)
            return (
              <button key={p.id} className="item" onClick={() => setOpenId(p.id)}>
                <Avatar id={p.id} name={p.name} role={p.role} size={50} />
                <span className="grow stack tight" style={{ gap: 3 }}>
                  <span className="item-title">{p.name}</span>
                  <span className="row small" style={{ gap: 6 }}>
                    <Art name={p.role === 'architect' ? 'architect' : p.category} size={24} />
                    {p.role === 'architect' ? t('role.architect') : label('category', p.category)}
                  </span>
                  <span className="row wrap" style={{ gap: 6 }}>
                    <span className={`chip ${slot ? 'done' : ''}`}>
                      {slot ? t('customer.vendors.next_free', { slot: slotLabel(slot.start, slot.end, now) }) : t('customer.vendors.no_free')}
                    </span>
                    {connected && <span className="chip next">{t('customer.vendors.connected')}</span>}
                  </span>
                </span>
                <Icon name="next" />
              </button>
            )
          })}
        </div>
      )}

      {open && <Profile partner={open} project={project} nav={nav} onClose={() => setOpenId(null)} />}
    </div>
  )
}

function Profile({ partner, project, nav, onClose }: { partner: Partner; project: Project; nav: Nav; onClose: () => void }): ReactNode {
  const { data, dispatch, now } = useStore()
  if (!data) return null
  const items = data.catalogue.filter((c) => c.vendor_id === partner.id)
  const slots = freeSlots(data, partner.id, now.toISOString())
  const connected = project.connections.some((c) => c.partner_id === partner.id)

  return (
    <Sheet title={partner.name} onClose={onClose}>
      <div className="who-card">
        <Avatar id={partner.id} name={partner.name} role={partner.role} size={56} />
        <div className="grow">
          <div className="strong">{partner.role === 'architect' ? t('role.architect') : label('category', partner.category)}</div>
          {partner.about && <div className="small">{partner.about}</div>}
        </div>
      </div>
      <dl className="facts">
        <dt>{t('customer.vendors.area')}</dt>
        <dd>{partner.service_area.join(', ')}</dd>
        <dt>{t('customer.vendors.contact')}</dt>
        <dd>{t(`medium.${partner.contact_medium}`)}</dd>
      </dl>

      {partner.role === 'vendor' && (
        <div className="stack tight">
          <h3 className="subtitle">{t('customer.vendors.items')}</h3>
          {items.length === 0 ? (
            <p className="small">{t('customer.vendors.no_items')}</p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>{t('customer.vendors.item')}</th>
                  <th>{t('customer.vendors.unit')}</th>
                  <th>{t('customer.vendors.lead')}</th>
                  <th>{t('customer.vendors.price')}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id}>
                    <td className="strong">{item.name}</td>
                    <td>{item.unit}</td>
                    <td>{item.lead_time_days === null ? t('common.not_set') : t('customer.vendors.days', { n: item.lead_time_days })}</td>
                    <td className="small">{item.price === null ? `${t('common.not_set')} (${item.price_label})` : item.price}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}

      <div className="stack tight">
        <h3 className="subtitle">{t('customer.vendors.free_times')}</h3>
        {slots.length === 0 ? (
          <div className="banner warn">
            <Icon name="clock" />
            <div className="stack tight">
              <div className="strong">{t('customer.vendors.no_free')}</div>
              <div>{t('customer.vendors.no_free_hint')}</div>
            </div>
          </div>
        ) : (
          <div className="row wrap" style={{ gap: 6 }}>
            {slots.slice(0, 6).map((s) => (
              <span key={s.id} className="chip done">{slotLabel(s.start, s.end, now)}</span>
            ))}
            {slots.length > 6 && <span className="chip">+{slots.length - 6}</span>}
          </div>
        )}
      </div>

      <div className="sheet-actions">
        <button
          className="btn outline"
          disabled={connected}
          onClick={() => void dispatch({ type: 'connection.add', project_id: project.id, partner_id: partner.id }, t('customer.vendors.connected_toast', { name: partner.name }))}
        >
          {connected ? t('customer.vendors.connected') : t('customer.vendors.connect')}
        </button>
        <button
          className="btn primary"
          disabled={slots.length === 0}
          onClick={() => {
            onClose()
            nav.book({ partnerId: partner.id })
          }}
        >
          <Icon name="calendar" size={20} />
          {t('customer.vendors.book')}
        </button>
      </div>
    </Sheet>
  )
}
