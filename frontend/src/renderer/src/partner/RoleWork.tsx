// Integrated mode: the partner's work comes from the workflow service.
// The service has roles but no people or calendars, so a partner sees the tasks
// of their role. Starting, finishing, approving and resolving are the service's
// own actions; nothing is decided on this screen.
import { useState, type ReactNode } from 'react'
import type { Partner } from '@shared/types'
import { lt, t } from '@shared/strings'
import { customerOf, type TaskRef } from '@shared/engine/selectors'
import { useStore } from '../store'
import { Empty, Field, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { dayInline } from '@ui/format'
import { BackendTaskFacts, ExpenseForm } from '@ui/Backend'

export function RoleWork({ partner }: { partner: Partner }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [finishing, setFinishing] = useState<TaskRef | null>(null)
  const [details, setDetails] = useState<TaskRef | null>(null)
  if (!data) return null

  const all: TaskRef[] = data.projects.flatMap((project) => project.tasks.map((task) => ({ project, task })))
  const mine = all.filter((x) => x.task.actor_role === partner.role)
  const coordinator = partner.role === 'coordinator'
  const can = (ref: TaskRef, action: string): boolean => !!ref.task.backend?.allowed_actions.includes(action)

  const ready = mine.filter((x) => x.task.state === 'ready' && can(x, 'START'))
  const active = mine.filter((x) => x.task.state === 'in_progress')
  // approval has no role in the service yet: for now the coordinator approves (see INTEGRATION.md)
  const approvals = (coordinator ? all : mine).filter((x) => x.task.state === 'awaiting_review')
  const held = (coordinator ? all : mine).filter((x) => x.task.state === 'blocked' || x.task.state === 'rework')
  const done = mine
    .filter((x) => x.task.state === 'done')
    .sort((a, b) => (b.task.history.at(-1)?.at ?? '').localeCompare(a.task.history.at(-1)?.at ?? ''))
    .slice(0, 3)

  const start = (ref: TaskRef): void =>
    void dispatch({ type: 'task.start', project_id: ref.project.id, task_id: ref.task.id, by: partner.id }, t('partner.today.started_toast', { title: lt(ref.task.title) }))
  const approve = (ref: TaskRef): void =>
    void dispatch({ type: 'task.approve', project_id: ref.project.id, task_id: ref.task.id, by: partner.id }, t('backend.task.approved_toast', { title: lt(ref.task.title) }))
  const resolve = (ref: TaskRef): void =>
    void dispatch({ type: 'task.unblock', project_id: ref.project.id, task_id: ref.task.id, by: partner.id }, t('backend.task.resolved_toast', { title: lt(ref.task.title) }))

  const card = (ref: TaskRef, tone: string, actions: ReactNode): ReactNode => {
    const { task, project } = ref
    const stage = data.journeys.find((j) => j.id === project.journey_id)?.stages.find((s) => s.id === task.stage_id)
    return (
      <article key={task.id} className={`job ${tone}`}>
        <div className="job-head">
          <span className={`tile ${tone === 'problem' ? 'alert' : ''}`}><Icon name={task.kind} /></span>
          <div className="grow stack tight" style={{ gap: 4 }}>
            <h3 className="subtitle">{lt(task.title)}</h3>
            <span className="row wrap" style={{ gap: 6 }}>
              <span className={`chip ${task.state === 'in_progress' ? 'current' : task.state === 'blocked' || task.state === 'rework' ? 'blocked' : ''}`}>{t(`state.${task.state}`)}</span>
              {task.backend?.is_overdue && <span className="chip late">{t('backend.summary.overdue')}</span>}
            </span>
          </div>
        </div>
        <dl className="facts">
          <dt>{t('partner.today.whom')}</dt>
          <dd>{customerOf(data, project)}</dd>
          <dt>{t('partner.today.where')}</dt>
          <dd>{lt(stage?.title)}</dd>
          <dt>{t('partner.today.when')}</dt>
          <dd>{task.when.due ? t('partner.today.finish_by', { day: dayInline(task.when.due, now) }) : t('partner.today.no_time')}</dd>
          <dt>{t('backend.task.role')}</dt>
          <dd>{task.backend?.role_id} <span className="tiny">({t('backend.task.role_queue')})</span></dd>
        </dl>
        {project.issues.filter((i) => i.task_id === task.id && i.type === 'blocked').map((i) => (
          <div key={i.id} className="banner">
            <Icon name="alert" />
            <div className="stack tight"><div className="strong">{i.message}</div><div>{i.next_step}</div></div>
          </div>
        ))}
        <div className="job-actions">
          <button className="btn outline" onClick={() => setDetails(ref)}>{t('common.open')}</button>
          {actions}
        </div>
      </article>
    )
  }

  const nothing = ready.length + active.length + approvals.length + held.length === 0

  return (
    <div className="page">
      <header className="head">
        <div className="stack tight grow">
          <span className="small">{partner.name}, {t(`role.${partner.role}`)}</span>
          <h1 className="display">{t('partner.today.title')}</h1>
        </div>
      </header>

      {nothing && <div className="card"><Empty icon="check" title={t('partner.today.empty')} hint={t('backend.task.empty_hint')} /></div>}

      {held.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('backend.task.on_hold')}</h2><span className="count">{held.length}</span></div>
          <div className="stack">
            {held.map((ref) => card(ref, 'problem', coordinator && can(ref, 'RESOLVE_EXCEPTION') ? <button className="btn primary" onClick={() => resolve(ref)}>{t('backend.task.resolve')}</button> : null))}
          </div>
        </section>
      )}

      {approvals.length > 0 && (
        <section>
          <div className="section-head"><h2>{t(coordinator ? 'backend.task.to_approve' : 'partner.today.waiting')}</h2><span className="count">{approvals.length}</span></div>
          <div className="stack">
            {approvals.map((ref) => card(ref, '', coordinator && can(ref, 'COMPLETE') ? <button className="btn primary" onClick={() => approve(ref)}><Icon name="check" size={20} />{t('backend.task.approve')}</button> : null))}
          </div>
        </section>
      )}

      {active.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('state.in_progress')}</h2><span className="count">{active.length}</span></div>
          <div className="stack">
            {active.map((ref) => card(ref, 'now', <button className="btn primary" onClick={() => setFinishing(ref)}><Icon name="check" size={20} />{t('partner.today.finish')}</button>))}
          </div>
        </section>
      )}

      {ready.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('state.ready')}</h2><span className="count">{ready.length}</span></div>
          <div className="stack">
            {ready.map((ref) => card(ref, '', <button className="btn primary" onClick={() => start(ref)}>{t('backend.task.start')}</button>))}
          </div>
        </section>
      )}

      {done.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('partner.today.done')}</h2></div>
          <div className="list">
            {done.map(({ task, project }) => (
              <div key={task.id} className="item">
                <span className="tile choice"><Icon name="check" /></span>
                <span className="grow">
                  <span className="item-title" style={{ display: 'block' }}>{lt(task.title)}</span>
                  <span className="small">{customerOf(data, project)}</span>
                </span>
              </div>
            ))}
          </div>
        </section>
      )}

      {finishing && <FinishSheet partner={partner} target={finishing} onClose={() => setFinishing(null)} />}
      {details && (
        <Sheet title={lt(details.task.title)} onClose={() => setDetails(null)}>
          <BackendTaskFacts task={details.task} />
          <ExpenseForm project={details.project} task={details.task} by={partner.id} />
        </Sheet>
      )}
    </div>
  )
}

/** A note is sent with the action. Photos are not: the service has no attachments yet. */
function FinishSheet({ partner, target, onClose }: { partner: Partner; target: TaskRef; onClose: () => void }): ReactNode {
  const { dispatch } = useStore()
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const title = lt(target.task.title)
  async function finish(): Promise<void> {
    setBusy(true)
    const result = await dispatch({ type: 'task.finish', project_id: target.project.id, task_id: target.task.id, by: partner.id, note }, t('partner.today.finished_toast', { title }))
    setBusy(false)
    if (result.ok) onClose()
  }
  return (
    <Sheet title={t('partner.finish.title')} onClose={onClose}>
      <p className="strong">{title}</p>
      {target.task.backend?.approval_required && <div className="banner info"><Icon name="check" /><div>{t('backend.task.approval_needed')}</div></div>}
      <Field label={t('partner.finish.note')}>
        <textarea className="input" value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <button className="btn primary block" disabled={busy} onClick={() => void finish()}>
        <Icon name="check" size={20} />
        {t('partner.today.finish')}
      </button>
    </Sheet>
  )
}
