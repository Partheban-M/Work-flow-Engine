import { useState, type ReactNode } from 'react'
import type { Partner, Project } from '@shared/types'
import { t } from '@shared/strings'
import { customerOf } from '@shared/engine/selectors'
import { projectsOfPartner, thread, unreadMessages } from '@shared/engine/team'
import { useStore } from '../store'
import { Empty } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Avatar } from '@ui/people'
import { ChatSheet } from '@ui/Chat'
import { ago } from '@ui/format'

/** Chats with the customers whose project this partner is on, and calls they started from the app. */
export function Messages({ partner }: { partner: Partner }): ReactNode {
  const { data, now } = useStore()
  const [openId, setOpenId] = useState<string | null>(null)
  if (!data) return null
  const projects = projectsOfPartner(data, partner.id)
  const open = projects.find((p) => p.id === openId)
  const calls = projects
    .flatMap((p) => p.calls.filter((c) => c.partner_id === partner.id).map((c) => ({ c, p })))
    .sort((a, b) => b.c.at.localeCompare(a.c.at))
    .slice(0, 5)

  const row = (project: Project): ReactNode => {
    const msgs = thread(project, partner.id)
    const last = msgs[msgs.length - 1]
    const unread = unreadMessages(project, partner.id, 'partner')
    const customer = customerOf(data, project)
    return (
      <button key={project.id} className="item" data-thread={project.id} onClick={() => setOpenId(project.id)}>
        <Avatar id={project.customer_id} name={customer} role="customer" size={48} />
        <span className="grow stack tight" style={{ gap: 2 }}>
          <span className="item-title">{customer}</span>
          <span className="small">{project.title}</span>
          <span className={unread ? 'strong' : 'small'}>{last ? `${last.from === 'partner' ? `${t('customer.team.you')}: ` : ''}${last.text}` : t('partner.messages.none_yet')}</span>
        </span>
        <span className="stack tight" style={{ alignItems: 'flex-end' }}>
          {last && <span className="tiny">{ago(last.at, now)}</span>}
          {unread > 0 && <span className="badge">{unread}</span>}
        </span>
      </button>
    )
  }

  return (
    <div className="page">
      <h1 className="display">{t('partner.messages.title')}</h1>
      {projects.length === 0 ? (
        <div className="card"><Empty icon="sms" title={t('partner.messages.empty')} hint={t('partner.messages.empty_hint')} /></div>
      ) : (
        <div className="list">{projects.map(row)}</div>
      )}
      {calls.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('partner.messages.calls')}</h2></div>
          <ul className="plain">
            {calls.map(({ c, p }) => (
              <li key={c.id} className="row small">
                <Icon name="phone" size={18} />
                <span className="grow">{t('partner.messages.called', { name: customerOf(data, p) })}</span>
                <span className="tiny">{ago(c.at, now)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {open && (
        <ChatSheet project={open} partnerId={partner.id} side="partner" by={partner.id} title={customerOf(data, open)} onClose={() => setOpenId(null)} />
      )}
    </div>
  )
}
