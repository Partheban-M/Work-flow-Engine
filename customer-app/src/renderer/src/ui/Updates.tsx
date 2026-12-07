import { useEffect, type ReactNode } from 'react'
import { t } from '@shared/strings'
import { useStore } from '../store'
import { Empty, Sheet } from './kit'
import { Icon } from './icons'
import { ago } from './format'

/** The list behind the bell, for a customer or a partner. */
export function UpdatesSheet({ kind, id, onClose }: { kind: 'customer' | 'partner'; id: string; onClose: () => void }): ReactNode {
  const { data, dispatch, now } = useStore()
  const mine = (data?.notifications ?? [])
    .filter((n) => n.to.kind === kind && n.to.id === id)
    .sort((a, b) => b.at.localeCompare(a.at))
    .slice(0, 30)
  // A customer answers critical updates in the pop-up; a partner has no pop-ups, so the list clears them all.
  const unreadIds = mine.filter((n) => !n.read && (kind === 'partner' || n.severity === 'info')).map((n) => n.id).join(',')
  useEffect(() => {
    if (unreadIds) void dispatch({ type: 'notification.read', ids: unreadIds.split(',') })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <Sheet title={t('updates.title')} onClose={onClose}>
      {mine.length === 0 ? (
        <Empty icon="bell" title={t('updates.empty')} />
      ) : (
        <div className="list">
          {mine.map((n) => (
            <div key={n.id} className="item">
              <span className={`tile ${n.severity === 'critical' ? 'alert' : 'quiet'}`}><Icon name={n.severity === 'critical' ? 'alert' : 'bell'} /></span>
              <span className="grow">
                <span className={n.read ? '' : 'strong'} style={{ display: 'block' }}>{n.message}</span>
                <span className="tiny">{ago(n.at, now)}</span>
              </span>
            </div>
          ))}
        </div>
      )}
    </Sheet>
  )
}
