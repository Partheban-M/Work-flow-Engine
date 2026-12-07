import type { ReactNode } from 'react'
import { ROLES } from '@shared/types'
import { t } from '@shared/strings'
import { useStore } from '../store'
import { Icon } from '@ui/icons'

export const ROLE_ICON: Record<string, string> = { vendor: 'store', architect: 'blueprint', labour: 'work', quality_checker: 'inspection', coordinator: 'spark' }

export function Welcome({ onPick, onNew }: { onPick: (id: string) => void; onNew: () => void }): ReactNode {
  const { data } = useStore()
  if (!data) return null
  const order = ['coordinator', ...ROLES.filter((r) => r !== 'coordinator')]
  const people = [...data.partners].sort((a, b) => order.indexOf(a.role) - order.indexOf(b.role))
  return (
    <div className="screen" style={{ height: '100%' }}>
      <div className="page center-page">
        <div className="brand">INIHOME Partner</div>
        <div className="stack tight">
          <h1 className="display">{t('partner.welcome.title')}</h1>
          <p className="small">{t('partner.welcome.hint')}</p>
        </div>
        <div className="list">
          {people.map((p) => (
            <button key={p.id} className="item" onClick={() => onPick(p.id)}>
              <span className="tile"><Icon name={ROLE_ICON[p.role]} /></span>
              <span className="grow">
                <span className="item-title" style={{ display: 'block' }}>{p.name}</span>
                <span className="small">{t(`role.${p.role}`)}</span>
              </span>
              <Icon name="next" />
            </button>
          ))}
        </div>
        <button className="btn primary block" onClick={onNew}>
          <Icon name="plus" />
          {t('partner.welcome.new')}
        </button>
      </div>
    </div>
  )
}
