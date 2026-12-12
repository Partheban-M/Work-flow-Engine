import type { ReactNode } from 'react'
import type { Appointment, Draft, Project, Task } from '@shared/types'
import { lt, t } from '@shared/strings'
import { actionAlerts, customerBuckets, customerNextKey, draftsFor, homeSummary, journeyFor, liveAppointments, openIssues, partnerById, todaySchedule, todosFor, trackOfStep, trackSummaries, unread, updatesFeed, type ActionAlert, type Viewer } from '@shared/engine/selectors'
import { FEATURES } from '@shared/features'
import { useState } from 'react'
import { useStore } from '../store'
import { Empty } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Art } from '@ui/art'
import { Avatar, NoAvatar } from '@ui/people'
import { ago, clock, clockParts, dayInline, dayName, dueLabel, slotLabel, timeRange } from '@ui/format'
import type { Nav } from './App'
import { Segments, personOn, trackLine } from './Tracks'
import { currentStage } from '@shared/engine/journey'

export function Home({ viewer, project, nav }: { viewer: Viewer; project: Project; nav: Nav }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [showAll, setShowAll] = useState(false)
  if (!data) return null

  const nowIso = now.toISOString()
  const journey = journeyFor(data, project)
  const buckets = customerBuckets(data, project)
  const { mine, handedOver } = todosFor(data, project, viewer)
  // drafts are started by voice; voice is off in this version
  const drafts = FEATURES.voice ? draftsFor(project, viewer) : []
  const summary = homeSummary(project)
  const alerts = actionAlerts(project, nowIso)
  const today = todaySchedule(project, nowIso)
  const feed = updatesFeed(data, 'customer', viewer.id)
  const tracks = trackSummaries(data, project)
  const appointments = liveAppointments(project, nowIso)
  const proposed = viewer.member ? [] : appointments.filter((a) => a.state === 'proposed')
  const others = appointments.filter((a) => a.state !== 'proposed')
  const issueOf = (alert: ActionAlert) => openIssues(project).find((i) => i.id === alert.id)
  const news = unread(data, 'customer', viewer.id).length
  const todoCount = mine.length + proposed.length + drafts.length
  const trackArt = (task: Task): string => (journey && tracks.length > 1 ? (trackOfStep(journey, task.step_id)?.art ?? '') : '')

  const stage = currentStage(data, project)
  const held = stage?.status === 'blocked'
  const shownAlerts = showAll ? alerts : alerts.slice(0, 3)
  const dateLine = new Intl.DateTimeFormat('en-IN', { weekday: 'long', day: 'numeric', month: 'long' }).format(now)

  return (
    <div className="page">
      <header className="greet">
        <div className="stack tight grow" style={{ gap: 2 }}>
          <span className="date">{dateLine}</span>
          <h1>{t('customer.home.hello', { name: viewer.name.split(' ')[0] })} 🙏</h1>
          <span className="small">{viewer.member ? t('customer.home.helping', { name: viewer.customer.name }) : project.title}</span>
        </div>
        <button className="icon-btn" data-bell aria-label={t('inbox.title')} onClick={() => nav.inbox()}>
          <Icon name="bell" />
          {news > 0 && <span className="badge">{news}</span>}
        </button>
      </header>

      <button className="hero" data-hero aria-label={t('customer.home.summary.title')} onClick={() => stage && nav.stage(stage.id)}>
        <span className="eyebrow">{t('customer.home.hero.eyebrow')}</span>
        <span className="big"><b>{summary.percent}%</b>{t('customer.home.hero.ready')}</span>
        <span className="bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={summary.percent}>
          <i style={{ width: `${summary.percent}%` }} />
        </span>
        <span className="pills">
          {stage && <span className={held ? 'warn' : ''}>{t(held ? 'customer.home.hero.held' : 'customer.home.hero.now', { stage: lt(stage.title) })}</span>}
          <span>{summary.handover ? t('customer.home.hero.ready_by', { day: dayName(summary.handover, now) }) : t('customer.home.hero.ready_unknown')}</span>
        </span>
        <span className="sub">{t('customer.home.summary.steps', { done: summary.done, total: summary.total })}</span>
      </button>

      <section>
        <div className="section-title">
          <Icon name="alert" size={18} />
          <h2>{t('customer.home.action.title')}</h2>
          <span className="count">{alerts.length}</span>
        </div>
        {alerts.length === 0 ? (
          <p className="small">{t('customer.home.action.empty')}</p>
        ) : (
          <div className="stack" style={{ gap: 10 }}>
            {shownAlerts.map((alert) => {
              const issue = issueOf(alert)
              const due = alert.due ? dueLabel(alert.due, now) : null
              const urgent = alert.critical || alert.kind === 'delay' || alert.kind === 'failed_inspection' || due?.tone === 'late'
              return (
                <button key={alert.id} className={`action-card ${urgent ? 'urgent' : ''}`} data-alert={alert.kind} onClick={() => alert.task_id && nav.openTask(alert.task_id)}>
                  <span className="icon-tile"><Icon name={alert.critical ? 'alert' : alert.kind === 'delay' || alert.kind === 'failed_inspection' ? 'alert' : alert.kind} size={22} /></span>
                  <span className="stack tight grow" style={{ gap: 2 }}>
                    <span className="action-title">{t(`customer.home.action.${alert.kind}`, { title: alert.title })}</span>
                    <span className="small">{issue ? t(customerNextKey(project, issue)) : (due?.text ?? '')}</span>
                  </span>
                  <span className={`pill-btn ${urgent ? 'red' : 'amber'}`}>{t('customer.home.action.open')}</span>
                </button>
              )
            })}
            {alerts.length > 3 && (
              <button className="link-btn" style={{ alignSelf: 'center' }} onClick={() => setShowAll(!showAll)}>
                {showAll ? t('customer.home.action.fewer') : t('customer.home.action.more', { n: alerts.length - 3 })}
              </button>
            )}
          </div>
        )}
      </section>

      <section>
        <div className="section-head">
          <h2>{t('customer.home.todos')}</h2>
          <span className="count">{todoCount}</span>
        </div>
        {todoCount === 0 ? (
          <div className="card"><Empty icon="check" title={t('customer.home.todos_empty')} hint={t('customer.home.todos_empty_hint')} /></div>
        ) : (
          <div className="list">
            {drafts.map((draft) => (
              <DraftRow key={draft.id} draft={draft} project={project} nav={nav} />
            ))}
            {proposed.map((a) => (
              <ProposedRow key={a.id} appointment={a} project={project} />
            ))}
            {mine.map((task) => (
              <TodoRow key={task.id} task={task} trackArt={trackArt(task)} onOpen={() => nav.openTask(task.id)} />
            ))}
          </div>
        )}
      </section>

      <section data-today>
        <div className="section-title">
          <Icon name="calendar" size={18} />
          <h2>{t('customer.home.today.title')}</h2>
          <span className="count">{today.length}</span>
        </div>
        {today.length === 0 ? (
          <p className="small">{t('customer.home.today.empty')}</p>
        ) : (
          <div className="stack" style={{ gap: 8 }}>
            {today.map((item) => {
              const partner = partnerById(data, item.partner_id)
              const [time, part] = clockParts(item.start)
              return (
                <button
                  key={item.id}
                  className="today-card"
                  disabled={item.kind === 'task' && !item.task_id}
                  onClick={() => (item.kind === 'appointment' && item.partner_id ? nav.vendor(item.partner_id, { meeting: item.id }) : item.task_id && nav.openTask(item.task_id))}
                >
                  <span className={`time-badge ${item.kind === 'task' ? 'task' : ''}`}>{time}<small>{part}</small></span>
                  <span className="grow stack tight" style={{ gap: 2 }}>
                    <span className="item-title">{item.kind === 'appointment' ? t('customer.home.today.visit', { purpose: item.title }) : item.title}</span>
                    <span className="small">{[timeRange(item.start, item.end), partner?.name].filter(Boolean).join(' · ')}</span>
                  </span>
                  {partner ? <Avatar id={partner.id} name={partner.name} role={partner.role} size={36} /> : <NoAvatar size={36} />}
                </button>
              )
            })}
          </div>
        )}
      </section>

      <Reminders project={project} viewer={viewer} />

      {handedOver.length > 0 && (
        <section>
          <div className="section-head">
            <h2>{t('customer.home.handed_over')}</h2>
            <span className="count">{handedOver.length}</span>
          </div>
          <div className="list">
            {handedOver.map((task) => {
              const who = personOn(data, project, task)
              return (
                <button key={task.id} className="item" onClick={() => nav.openTask(task.id)}>
                  {who ? <Avatar id={who.id} name={who.name} role="family" size={46} /> : <NoAvatar size={46} />}
                  <span className="grow">
                    <span className="item-title" style={{ display: 'block' }}>{lt(task.title)}</span>
                    <span className="small">{t('customer.home.asked', { name: who?.name ?? '', relation: who?.sub ?? '' })}</span>
                  </span>
                  <Icon name="next" />
                </button>
              )
            })}
          </div>
        </section>
      )}

      <section>
        <div className="section-head">
          <h2>{t('customer.home.in_progress')}</h2>
          <span className="count">{buckets.inProgress.length + others.length}</span>
        </div>
        {buckets.inProgress.length + others.length === 0 ? (
          <p className="small">{t('customer.home.in_progress_empty')}</p>
        ) : (
          <div className="list">
            {buckets.inProgress.map((task) => {
              const who = personOn(data, project, task)
              const line = who
                ? task.when.start && task.when.end
                  ? `${who.name}, ${slotLabel(task.when.start, task.when.end, now, true)}`
                  : who.name
                : t('customer.home.waiting_assign')
              const tone = task.state === 'blocked' || task.state === 'rework' ? 'blocked' : task.state === 'in_progress' ? 'current' : ''
              return (
                <button key={task.id} className="item" onClick={() => nav.openTask(task.id)}>
                  {who ? <Avatar id={who.id} name={who.name} role={who.role} size={46} /> : <NoAvatar size={46} />}
                  <span className="grow">
                    <span className="item-title" style={{ display: 'block' }}>{lt(task.title)}</span>
                    <span className="small">{line}</span>
                  </span>
                  <span className={`chip ${tone}`}>{t(`state.${task.state}`)}</span>
                </button>
              )
            })}
            {others.map((a) => {
              const partner = partnerById(data, a.partner_id)
              return (
                <div key={a.id} className="item">
                  {partner ? <Avatar id={partner.id} name={partner.name} role={partner.role} size={46} /> : <NoAvatar size={46} />}
                  <span className="grow">
                    <span className="item-title" style={{ display: 'block' }}>{a.purpose}</span>
                    <span className="small">{t('customer.home.with', { name: partner?.name ?? '' })}, {slotLabel(a.start, a.end, now, true)}</span>
                  </span>
                  <span className="stack tight" style={{ alignItems: 'flex-end' }}>
                    <span className={`chip ${a.state === 'accepted' ? 'done' : 'soon'}`}>{t(`customer.appointment.${a.state}`)}</span>
                    <button className="btn quiet sm" onClick={() => void dispatch({ type: 'appointment.cancel', project_id: project.id, appointment_id: a.id }, t('customer.appointment.cancelled_toast'))}>
                      {t('common.cancel')}
                    </button>
                  </span>
                </div>
              )
            })}
          </div>
        )}
      </section>

      <section className="card tracks-card">
        <div className="section-head" style={{ marginBottom: 2 }}>
          <h2>{t(tracks.length > 1 ? 'customer.tracks.together' : 'customer.tracks.single', { n: tracks.length })}</h2>
          <button className="btn quiet sm" onClick={() => nav.go('roadmap')}>{t('customer.tabs.roadmap')}<Icon name="next" size={18} /></button>
        </div>
        {tracks.map((track) => {
          const line = trackLine(track)
          const people = track.active.map((task) => personOn(data, project, task)).filter((p) => p !== null)
          return (
            <button key={track.id} className="track-row" onClick={() => nav.go('roadmap', track.id)}>
              <Art name={track.art} size={48} />
              <span className="grow stack tight" style={{ gap: 5 }}>
                <span className="row" style={{ gap: 8 }}>
                  <span className="subtitle grow">{lt(track.title)}</span>
                  <span className="small">{t('customer.tracks.count', { done: track.done, total: track.total })}</span>
                </span>
                <Segments statuses={track.statuses} />
                <span className="row" style={{ gap: 8 }}>
                  <span className={`track-line ${line.tone} grow`}>{line.text}</span>
                  {people[0] && <Avatar id={people[0].id} name={people[0].name} size={28} />}
                </span>
              </span>
            </button>
          )
        })}
      </section>

      <section>
        <div className="section-head"><h2>{t('customer.home.coming')}</h2></div>
        {buckets.coming.length === 0 ? (
          <p className="small">{t('customer.home.coming_empty')}</p>
        ) : (
          <div className="list">
            {buckets.coming.map((task) => (
              <button key={task.id} className="item" onClick={() => nav.openTask(task.id)}>
                <Art name={task.kind} size={46} />
                <span className="grow">
                  <span className="item-title" style={{ display: 'block' }}>{lt(task.title)}</span>
                  <span className="small">{task.actor_role === 'customer' ? t('customer.home.you') : t(`role.${task.actor_role}`)}</span>
                </span>
              </button>
            ))}
          </div>
        )}
      </section>

      <section>
        <div className="section-title">
          <Icon name="bell" size={18} />
          <h2>{t('customer.home.feed.title')}</h2>
          {feed.length > 0 && <button className="link-btn" onClick={() => nav.inbox()}>{t('customer.home.feed.all')}</button>}
        </div>
        {feed.length === 0 ? (
          <p className="small">{t('customer.home.feed.empty')}</p>
        ) : (
          <div className="list">
            {feed.map((n) => (
              <button
                key={n.id}
                className="item"
                style={{ textAlign: 'left' }}
                onClick={() => {
                  if (!n.read) void dispatch({ type: 'notification.read', ids: [n.id] })
                  nav.follow(n)
                }}
              >
                <span className={`icon-tile ${n.severity === 'critical' ? 'red' : 'green'}`} style={{ width: 34, height: 34, borderRadius: 10 }}><Icon name={n.severity === 'critical' ? 'alert' : 'check'} size={18} /></span>
                <span className="grow">
                  <span className={n.read ? '' : 'strong'} style={{ display: 'block' }}>{n.message}</span>
                  <span className="tiny">{ago(n.at, now)}</span>
                </span>
              </button>
            ))}
          </div>
        )}
      </section>

      <section>
        <div className="section-title"><h2>{t('customer.home.quick_title')}</h2></div>
        <div className="quick-help" data-quick-help>
          <button onClick={() => nav.book()}><span className="icon-tile blue"><Icon name="calendar" size={22} /></span>{t('customer.home.quick.book')}</button>
          <button onClick={() => nav.more('payments')}><span className="icon-tile amber"><Icon name="payment" size={22} /></span>{t('customer.home.quick.pay')}</button>
          <button onClick={() => nav.more('papers')}><span className="icon-tile violet"><Icon name="document" size={22} /></span>{t('customer.home.quick.papers')}</button>
          <button onClick={() => nav.askChange()}><span className="icon-tile green"><Icon name="edit" size={22} /></span>{t('customer.home.quick.change')}</button>
        </div>
      </section>
    </div>
  )
}

/** The customer's own reminders (made with the assistant), soonest first; ticked ones drop off. */
function Reminders({ project, viewer }: { project: Project; viewer: Viewer }): ReactNode {
  const { dispatch, now } = useStore()
  const mine = project.reminders
    .filter((r) => r.by === viewer.id && (!r.done || (r.done_at && now.getTime() - new Date(r.done_at).getTime() < 60_000)))
    .sort((a, b) => (a.due ?? '9').localeCompare(b.due ?? '9'))
  return (
    <section data-reminders>
      <div className="section-title">
        <Icon name="clock" size={18} />
        <h2>{t('customer.home.reminders.title')}</h2>
        <span className="count">{mine.filter((r) => !r.done).length}</span>
      </div>
      {mine.length === 0 ? (
        <p className="small">{t('customer.home.reminders.empty')}</p>
      ) : (
        <div className="check-card">
          {mine.map((r) => {
            const late = r.due && !r.done && new Date(r.due) < now
            return (
              <div key={r.id} className="item" data-reminder={r.id}>
                <span className="grow stack tight" style={{ gap: 4 }}>
                  <span className="item-title" style={r.done ? { textDecoration: 'line-through' } : undefined}>{r.text}</span>
                  <span className="row wrap" style={{ gap: 6 }}>
                    <span className={`chip ${late ? 'late' : r.due ? 'soon' : ''}`}><Icon name="clock" size={14} />{r.due ? t('customer.home.reminders.due', { when: `${dayInline(r.due, now)}, ${clock(r.due)}` }) : t('customer.home.reminders.no_time')}</span>
                    {r.source === 'assistant' && <span className="tiny">{t('customer.home.reminders.from_assistant')}</span>}
                  </span>
                </span>
                <button
                  className="tick"
                  aria-pressed={r.done}
                  aria-label={r.text}
                  onClick={() => void dispatch({ type: 'reminder.done', project_id: project.id, reminder_id: r.id, by: viewer.id, done: !r.done }, t(r.done ? 'customer.home.reminders.undo_toast' : 'customer.home.reminders.done_toast'))}
                >
                  <Icon name="check" size={18} />
                </button>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}

function TodoRow({ task, trackArt, onOpen }: { task: Task; trackArt: string; onOpen: () => void }): ReactNode {
  const { now } = useStore()
  const due = dueLabel(task.when.due, now)
  const label = lt(task.title)
  return (
    <div className="item">
      <button className="row grow" style={{ background: 'none', border: 0, padding: 0, textAlign: 'left' }} onClick={onOpen}>
        <Art name={task.kind} size={50} />
        <span className="grow stack tight" style={{ gap: 4 }}>
          <span className="item-title">{label}</span>
          <span className="row wrap" style={{ gap: 6 }}>
            <span className={`chip ${due.tone}`}><Icon name="clock" size={14} />{due.text}</span>
            {trackArt && <Art name={trackArt} size={26} />}
          </span>
        </span>
      </button>
      <button className="tick" onClick={onOpen} aria-label={`${t(`kind.${task.kind}`)}: ${label}`}>
        <Icon name="check" size={24} />
      </button>
    </div>
  )
}

/** Something started but not finished. Tapping it opens the same form with what was already said. */
function DraftRow({ draft, project, nav }: { draft: Draft; project: Project; nav: Nav }): ReactNode {
  const { data, dispatch } = useStore()
  if (!data) return null
  const partner = partnerById(data, draft.ref.partner_id ?? null)
  const task = project.tasks.find((x) => x.id === draft.ref.task_id)
  const title =
    draft.kind === 'booking'
      ? t('customer.draft.booking', { name: partner?.name ?? t('customer.draft.someone') })
      : draft.kind === 'change'
        ? t('customer.draft.change')
        : t('customer.draft.todo', { title: lt(task?.title) })
  const open = (): void => {
    if (draft.kind === 'booking') nav.book({ partnerId: draft.ref.partner_id, stepId: draft.ref.step_id })
    else if (draft.kind === 'change') nav.askChange()
    else if (task) nav.openTask(task.id)
  }
  return (
    <div className="item draft">
      <button className="row grow" style={{ background: 'none', border: 0, padding: 0, textAlign: 'left' }} onClick={open}>
        <span className="art turmeric" style={{ width: 50, height: 50 }}><Icon name="ear" size={28} /></span>
        <span className="grow stack tight" style={{ gap: 4 }}>
          <span className="item-title">{title}</span>
          <span className="small">
            {t('voice.still_needed')} <b>{draft.missing.map((k) => t(`details.${k}`)).join(', ')}</b>
          </span>
        </span>
      </button>
      <button className="icon-btn" aria-label={t('customer.draft.forget')} onClick={() => void dispatch({ type: 'draft.clear', project_id: project.id, draft_id: draft.id })}>
        <Icon name="close" size={20} />
      </button>
    </div>
  )
}

function ProposedRow({ appointment, project }: { appointment: Appointment; project: Project }): ReactNode {
  const { data, dispatch, now } = useStore()
  if (!data) return null
  const partner = partnerById(data, appointment.partner_id)
  const slot = data.availability.find((s) => s.id === appointment.proposed_slot_id)
  const answer = (accept: boolean): void =>
    void dispatch({ type: 'appointment.answer_proposal', project_id: project.id, appointment_id: appointment.id, accept })
  return (
    <div className="item" style={{ flexWrap: 'wrap' }}>
      {partner ? <Avatar id={partner.id} name={partner.name} role={partner.role} size={50} /> : <NoAvatar size={50} />}
      <span className="grow">
        <span className="item-title" style={{ display: 'block' }}>{appointment.purpose}</span>
        <span className="small">
          {t('customer.appointment.proposed_body', { name: partner?.name ?? '', slot: slot ? slotLabel(slot.start, slot.end, now) : '' })}
        </span>
      </span>
      <span className="sheet-actions" style={{ width: '100%' }}>
        <button className="btn outline sm" onClick={() => answer(false)}>{t('customer.appointment.decline_time')}</button>
        <button className="btn primary sm" onClick={() => answer(true)}>{t('customer.appointment.accept_time')}</button>
      </span>
    </div>
  )
}
