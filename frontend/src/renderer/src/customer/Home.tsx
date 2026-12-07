import { useState, type ReactNode } from 'react'
import type { Appointment, Draft, Project, Task } from '@shared/types'
import { lt, t } from '@shared/strings'
import { customerBuckets, customerNextKey, draftsFor, journeyFor, liveAppointments, openIssues, partnerById, todosFor, trackOfStep, trackSummaries, unread, type Viewer } from '@shared/engine/selectors'
import { useStore } from '../store'
import { Empty } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Art } from '@ui/art'
import { Avatar, NoAvatar } from '@ui/people'
import { dueLabel, slotLabel } from '@ui/format'
import type { Nav } from './App'
import { LONG_TITLE } from './Roadmap'
import { UpdatesSheet } from '@ui/Updates'
import { Segments, personOn, trackLine } from './Tracks'
import { BackendSummary, otherRoleText, stateText } from '@ui/Backend'

export function Home({ viewer, project, nav }: { viewer: Viewer; project: Project; nav: Nav }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [updates, setUpdates] = useState(false)
  if (!data) return null

  const nowIso = now.toISOString()
  const journey = journeyFor(data, project)
  const buckets = customerBuckets(data, project)
  const { mine, handedOver } = todosFor(data, project, viewer)
  const drafts = draftsFor(project, viewer)
  const tracks = trackSummaries(data, project)
  const appointments = liveAppointments(project, nowIso)
  const proposed = viewer.member ? [] : appointments.filter((a) => a.state === 'proposed')
  const others = appointments.filter((a) => a.state !== 'proposed')
  const problems = openIssues(project).filter((i) => i.type === 'failed_inspection' || i.type === 'missed_deadline' || i.type === 'blocked')
  const news = unread(data, 'customer', viewer.id).length
  const todoCount = mine.length + proposed.length + drafts.length
  const longTitle = project.title.length > LONG_TITLE
  const trackArt = (task: Task): string => (journey && tracks.length > 1 ? (trackOfStep(journey, task.step_id)?.art ?? '') : '')

  return (
    <div className="page">
      <header className="head">
        <Avatar id={viewer.id} name={viewer.name} role={viewer.member ? 'family' : 'customer'} size={52} />
        <div className="stack tight grow" style={{ gap: 2 }}>
          <span className="small">{/* integrated mode: a journey from another device has only the service's customer id, which is not a name */}
            {data.meta.backend && viewer.name === viewer.id ? t('customer.home.hello_plain') : t('customer.home.hello', { name: viewer.name.split(' ')[0] })}</span>
          {!longTitle && <h1 className="display">{project.title}</h1>}
          {viewer.member && <span className="small">{t('customer.home.helping', { name: viewer.customer.name })}</span>}
        </div>
        <button className="icon-btn" aria-label={t('updates.title')} onClick={() => setUpdates(true)}>
          <Icon name="bell" />
          {news > 0 && <span className="badge">{news}</span>}
        </button>
      </header>
      {/* a long journey name gets the full width under the greeting, in a smaller size */}
      {longTitle && <h1 className="display long">{project.title}</h1>}

      <section className="card tracks-card">
        <div className="section-head" style={{ marginBottom: 2 }}>
          <h2>{t(tracks.length > 1 ? 'customer.tracks.together' : 'customer.tracks.single', { n: tracks.length })}</h2>
          <button className="btn quiet sm" onClick={() => nav.go('roadmap')}>{t('customer.tabs.roadmap')}<Icon name="next" size={18} /></button>
        </div>
        {tracks.map((track) => {
          // a cancelled journey does not "start later": say what it is
          const line = project.backend?.status === 'CANCELLED' ? { text: t('backend.summary.cancelled'), tone: 'blocked' as const } : trackLine(track)
          const people = track.active.map((task) => personOn(data, project, task)).filter((p) => p !== null)
          return (
            <button key={track.id} className="track-row" onClick={() => nav.go('roadmap', track.id)}>
              <Art name={track.art} size={54} />
              <span className="grow stack tight" style={{ gap: 5 }}>
                <span className="row" style={{ gap: 8 }}>
                  <span className={`subtitle grow ${tracks.length === 1 && longTitle ? 'clamp-2' : ''}`} title={lt(track.title)}>{lt(track.title)}</span>
                  <span className="small" style={{ flex: 'none' }}>{t('customer.tracks.count', { done: track.done, total: track.total })}</span>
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

      {data.meta.backend ? (
        <BackendSummary project={project} />
      ) : (
        <div className="quick">
          <button onClick={() => nav.go('roadmap')}><Art name="roadmap" size={46} />{t('customer.home.quick.roadmap')}</button>
          <button onClick={() => nav.book()}><Art name="book" size={46} />{t('customer.home.quick.book')}</button>
          <button onClick={() => nav.go('vendors')}><Art name="vendors" size={46} />{t('customer.home.quick.vendors')}</button>
          <button onClick={() => nav.askChange()}><Art name="change" size={46} />{t('customer.home.quick.change')}</button>
        </div>
      )}

      {problems.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('customer.home.attention')}</h2></div>
          <div className="stack">
            {problems.map((issue) => (
              <button key={issue.id} className="banner" style={{ textAlign: 'left' }} onClick={() => issue.task_id && nav.openTask(issue.task_id)}>
                <Icon name="alert" />
                <span className="stack tight">
                  <span className="strong">{issue.message}</span>
                  <span>{t(customerNextKey(project, issue))}</span>
                </span>
              </button>
            ))}
          </div>
        </section>
      )}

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
              const line = task.actor_role === 'customer'
                ? t('customer.home.you')
                : who
                ? task.when.start && task.when.end
                  ? `${who.name}, ${slotLabel(task.when.start, task.when.end, now, true)}`
                  : who.name
                : task.backend
                  ? otherRoleText(task)
                  : t('customer.home.waiting_assign')
              const tone = task.state === 'blocked' || task.state === 'rework' ? 'blocked' : task.state === 'in_progress' ? 'current' : ''
              return (
                <button key={task.id} className="item" onClick={() => nav.openTask(task.id)}>
                  {who ? <Avatar id={who.id} name={who.name} role={who.role} size={46} /> : <NoAvatar size={46} />}
                  <span className="grow">
                    <span className="item-title" style={{ display: 'block' }}>{lt(task.title)}</span>
                    <span className="small">{line}</span>
                  </span>
                  <span className={`chip ${tone}`}>{stateText(task.state, !!task.backend)}</span>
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
                  <span className="small">{task.actor_role === 'customer' ? t('customer.home.you') : task.backend ? otherRoleText(task) : t(`role.${task.actor_role}`)}</span>
                </span>
              </button>
            ))}
          </div>
        )}
      </section>

      {updates && <UpdatesSheet kind="customer" id={viewer.id} onClose={() => setUpdates(false)} />}
    </div>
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
