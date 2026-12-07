import type { ReactNode } from 'react'
import { lt, t } from '@shared/strings'
import { projectOf } from '@shared/engine/selectors'
import { useStore } from '../store'
import { Icon } from '@ui/icons'
import { Avatar } from '@ui/people'
import { OfflineBanner } from '@ui/Backend'

/** No login in the demo: pick your face. Family members and friends are listed under the customer they help. */
export function Welcome({ onPick, onNew }: { onPick: (customerId: string, memberId: string | null) => void; onNew: () => void }): ReactNode {
  const { data } = useStore()
  if (!data) return null
  return (
    <div className="screen" style={{ height: '100%' }}>
      <OfflineBanner />
      <div className="page center-page">
        <div className="brand">INIHOME</div>
        <div className="stack tight">
          <h1 className="display">{t('customer.welcome.title')}</h1>
          <p className="small">{t(data.meta.backend ? 'backend.welcome_hint' : 'customer.welcome.hint')}</p>
        </div>
        {data.meta.backend && (
          <div className="banner info" role="note">
            <span style={{ flex: 'none' }}><Icon name="alert" /></span>
            <div>{t('backend.welcome_no_signin')}</div>
          </div>
        )}
        {data.customers.map((c) => {
          const project = projectOf(data, c.id)
          const journey = project && data.journeys.find((j) => j.id === project.journey_id)
          // integrated mode: a journey started on another device has no name here, only the service's customer id
          // integrated mode: a name kept on this computer whose journey the service does not return (service down, or another database)
          const noJourney = !!data.meta.backend && !project
          const unknown = !!data.meta.backend && c.name === c.id
          return (
            <div key={c.id} className="list">
              <button className="item" disabled={noJourney} onClick={() => onPick(c.id, null)}>
                <Avatar id={c.id} name={c.name} role="customer" size={52} />
                <span className="grow">
                  <span className="item-title" style={{ display: 'block' }}>{unknown ? t('backend.welcome_other_device') : c.name}</span>
                  <span className="small" style={{ display: 'block' }}>{noJourney ? t('backend.welcome_no_journey') : lt(journey?.title)}</span>
                  {unknown && <span className="tiny" style={{ display: 'block', overflowWrap: 'anywhere' }}>{t('backend.welcome_other_device_hint', { id: c.id })}</span>}
                </span>
                <Icon name="next" />
              </button>
              {c.family.map((m) => (
                <button key={m.id} className="item" disabled={noJourney} onClick={() => onPick(c.id, m.id)}>
                  <Avatar id={m.id} name={m.name} role="family" size={52} />
                  <span className="grow">
                    <span className="item-title" style={{ display: 'block' }}>{m.name}</span>
                    <span className="small">{t('customer.welcome.helps', { relation: m.relation, name: c.name.split(' ')[0] })}</span>
                  </span>
                  <Icon name="next" />
                </button>
              ))}
            </div>
          )
        })}
        <button className="btn primary block" onClick={onNew}>
          <Icon name="plus" />
          {t('customer.welcome.new')}
        </button>
      </div>
    </div>
  )
}
