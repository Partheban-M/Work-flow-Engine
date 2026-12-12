import { useState, type ReactNode } from 'react'
import type { Notification } from '@shared/types'
import { t } from '@shared/strings'
import { NOTIFICATION_CATEGORIES, categoryOf, notificationsFor, unreadByCategory, type NotificationCategory } from '@shared/engine/team'
import { useStore } from '../store'
import { Empty, Sheet } from './kit'
import { Icon } from './icons'
import { ago } from './format'

const ICON: Record<NotificationCategory, string> = { meeting: 'calendar', payment: 'payment', task: 'list', approval: 'approval', delay: 'alert', other: 'bell' }

/**
 * The notification center behind the bell, for a customer or a partner.
 * Grouped by kind, with unread counts. Tapping one marks it read and, when
 * `onOpen` is given, jumps to what it is about.
 */
export function UpdatesSheet({
  kind,
  id,
  onClose,
  onOpen,
  start = 'all'
}: {
  kind: 'customer' | 'partner'
  id: string
  onClose: () => void
  onOpen?: (n: Notification) => void
  start?: NotificationCategory | 'all'
}): ReactNode {
  const { data, dispatch, now } = useStore()
  const [group, setGroup] = useState<NotificationCategory | 'all'>(start)
  if (!data) return null
  const all = notificationsFor(data, kind, id)
  const counts = unreadByCategory(all)
  // show only the groups that have something, plus "All"
  const groups = (['all', ...NOTIFICATION_CATEGORIES] as const).filter((g) => g === 'all' || all.some((n) => categoryOf(n) === g))
  const shown = all.filter((n) => group === 'all' || categoryOf(n) === group).slice(0, 60)
  const unreadIds = shown.filter((n) => !n.read).map((n) => n.id)

  const open = (n: Notification): void => {
    if (!n.read) void dispatch({ type: 'notification.read', ids: [n.id] })
    onOpen?.(n)
  }

  return (
    <Sheet title={t('inbox.title')} onClose={onClose}>
      <div className="picks scroll" role="tablist">
        {groups.map((g) => (
          <button key={g} type="button" className="pick" aria-pressed={group === g} onClick={() => setGroup(g)}>
            {g === 'all' ? t('inbox.all') : t(`inbox.category.${g}`)}
            {counts[g] > 0 && <span className="badge" style={{ marginLeft: 6 }}>{counts[g]}</span>}
          </button>
        ))}
      </div>
      <div className="row">
        <span className="small grow">{t('inbox.unread', { n: unreadIds.length })}</span>
        <button
          className="btn quiet sm"
          disabled={unreadIds.length === 0}
          onClick={() => void dispatch({ type: 'notification.read', ids: unreadIds }, t('inbox.marked_toast'))}
        >
          {t('inbox.mark_all')}
        </button>
      </div>
      {shown.length === 0 ? (
        <Empty icon="bell" title={t('inbox.empty')} />
      ) : (
        <div className="list">
          {shown.map((n) => {
            const cat = categoryOf(n)
            return (
              <button key={n.id} className="item" data-notification={n.id} onClick={() => open(n)} style={{ textAlign: 'left' }}>
                <span className={`tile ${n.severity === 'critical' ? 'alert' : 'quiet'}`}><Icon name={ICON[cat]} /></span>
                <span className="grow">
                  <span className={n.read ? '' : 'strong'} style={{ display: 'block' }}>{n.message}</span>
                  <span className="tiny">{t(`inbox.category.${cat}`)} · {ago(n.at, now)}</span>
                </span>
                {!n.read && <span className="dot-unread" aria-label={t('inbox.unread', { n: 1 })} />}
              </button>
            )
          })}
        </div>
      )}
    </Sheet>
  )
}
