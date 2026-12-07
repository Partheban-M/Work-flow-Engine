import type { ReactNode } from 'react'
import type { Notification } from '@shared/types'
import { t } from '@shared/strings'
import { useStore } from '../store'
import { Icon } from '@ui/icons'
import type { Nav } from './App'

const WARN = ['approval_due', 'payment_due', 'appointment_proposed', 'delegated']
const KNOWN = ['approval_due', 'payment_due', 'delay', 'inspection_failed', 'appointment_declined', 'appointment_proposed', 'delegated']

/** Critical pop-ups: approvals due, payments due, delays, failed inspections. One at a time. */
export function CriticalPopups({ notifications, nav }: { notifications: Notification[]; nav: Nav }): ReactNode {
  const { dispatch } = useStore()
  const current = notifications[notifications.length - 1] // oldest first
  if (!current) return null
  const read = (): Promise<unknown> => dispatch({ type: 'notification.read', ids: [current.id] })
  const title = t(`customer.popup.${KNOWN.includes(current.type) ? current.type : 'other'}`)

  return (
    <div className="backdrop">
      <div className={`sheet popup ${WARN.includes(current.type) ? 'warn' : ''}`} role="alertdialog" aria-modal="true" aria-label={title}>
        <div className="row">
          <span className={`tile ${WARN.includes(current.type) ? 'payment' : 'alert'}`}><Icon name={current.type.startsWith('appointment') ? 'calendar' : current.type === 'payment_due' ? 'payment' : current.type === 'delegated' ? 'hand' : 'alert'} /></span>
          <div className="grow">
            <h2 className="title">{title}</h2>
            {notifications.length > 1 && <span className="tiny">{t('customer.popup.counter', { n: 1, total: notifications.length })}</span>}
          </div>
        </div>
        <p style={{ fontSize: 17 }}>{current.message}</p>
        <div className="sheet-actions">
          <button className="btn outline" onClick={() => void read()}>{t('common.later')}</button>
          <button
            className="btn primary"
            onClick={() => {
              void read()
              if (current.ref.task_id) nav.openTask(current.ref.task_id)
              else nav.go('home')
            }}
          >
            {t('common.open')}
          </button>
        </div>
      </div>
    </div>
  )
}
