import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { Project } from '@shared/types'
import { t } from '@shared/strings'
import { thread, unreadMessages } from '@shared/engine/team'
import { partnerName } from '@shared/engine/util'
import { useStore } from '../store'
import { Sheet } from './kit'
import { Icon } from './icons'
import { ago } from './format'

/**
 * The chat between the customer side and one partner on a project. Kept in the
 * workflow file, so the other app sees each message as soon as it is saved.
 * Opening the thread marks the other side's messages as read.
 */
export function ChatSheet({
  project,
  partnerId,
  side,
  by,
  title,
  onClose
}: {
  project: Project
  partnerId: string
  side: 'customer' | 'partner'
  by: string
  title: string
  onClose: () => void
}): ReactNode {
  const { data, dispatch, now } = useStore()
  const [text, setText] = useState('')
  const end = useRef<HTMLDivElement>(null)
  const messages = thread(project, partnerId)
  const unread = unreadMessages(project, partnerId, side)

  useEffect(() => {
    if (unread > 0) void dispatch({ type: 'chat.read', project_id: project.id, partner_id: partnerId, reader: side })
    end.current?.scrollIntoView({ block: 'end' })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messages.length, unread])

  async function send(): Promise<void> {
    const body = text.trim()
    if (!body) return
    const result = await dispatch({ type: 'chat.send', project_id: project.id, partner_id: partnerId, from: side, by, text: body })
    if (result.ok) setText('')
  }

  return (
    <Sheet title={title} onClose={onClose}>
      <div className="chat" aria-live="polite">
        {messages.length === 0 && <p className="small">{t('customer.team.no_messages')}</p>}
        {messages.map((m) => {
          const mine = m.from === side
          return (
            <div key={m.id} className={`bubble ${mine ? 'mine' : ''}`} data-message={m.id}>
              {!mine && data && <span className="tiny strong">{partnerName(data, m.by)}</span>}
              <span>{m.text}</span>
              <span className="tiny">{ago(m.at, now)}{mine && m.read ? ' · ✓✓' : ''}</span>
            </div>
          )
        })}
        <div ref={end} />
      </div>
      <form
        className="row"
        style={{ position: 'sticky', bottom: 0, background: 'var(--surface)', paddingTop: 8 }}
        onSubmit={(e) => {
          e.preventDefault()
          void send()
        }}
      >
        <input className="input grow" value={text} maxLength={1000} placeholder={t('customer.team.chat_ph')} aria-label={t('customer.team.chat_ph')} onChange={(e) => setText(e.target.value)} />
        <button className="btn primary" type="submit" disabled={!text.trim()}>
          <Icon name="send" size={20} />
          {t('customer.team.send')}
        </button>
      </form>
    </Sheet>
  )
}
