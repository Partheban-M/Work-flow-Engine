import { useState, type ReactNode } from 'react'
import type { Partner } from '@shared/types'
import { lt, t } from '@shared/strings'
import { appointmentsFor, customerOf, openIssues, stepFor, tasksFor, unread, type TaskRef } from '@shared/engine/selectors'
import { useStore } from '../store'
import { port } from '../port'
import { Empty, Field, Photo, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { UpdatesSheet } from '@ui/Updates'
import { Checks } from './Checks'
import { dayDiff, dayInline, dayName, slotLabel, timeRange } from '@ui/format'

type Open = { kind: 'decline' | 'finish' | 'inspect'; ref: TaskRef } | null

/** "Work today": what, where, when and for whom, with the next action as one button. */
export function Today({ partner }: { partner: Partner }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [open, setOpen] = useState<Open>(null)
  const [updates, setUpdates] = useState(false)
  if (!data) return null

  const mine = tasksFor(data, partner.id)
  // work already started always counts as today's work
  const isToday = (ref: TaskRef): boolean => ref.task.state === 'in_progress' || !ref.task.when.start || dayDiff(ref.task.when.start, now) <= 0
  const byStart = (a: TaskRef, b: TaskRef): number => (a.task.when.start ?? '').localeCompare(b.task.when.start ?? '')
  const asked = mine.filter((x) => x.task.state === 'assigned').sort(byStart)
  const active = mine.filter((x) => x.task.state === 'accepted' || x.task.state === 'in_progress').sort(byStart)
  const today = active.filter(isToday)
  const later = active.filter((x) => !isToday(x))
  const waiting = mine.filter((x) => x.task.state === 'awaiting_review' || x.task.state === 'blocked')
  const done = mine.filter((x) => x.task.state === 'done').sort((a, b) => (b.task.history.at(-1)?.at ?? '').localeCompare(a.task.history.at(-1)?.at ?? '')).slice(0, 3)
  const meetings = appointmentsFor(data, partner.id).filter((x) => x.appointment.state === 'accepted' && dayDiff(x.appointment.start, now) === 0)
  const news = unread(data, 'partner', partner.id).length

  const act = (ref: TaskRef, type: 'accept' | 'start'): void => {
    const title = lt(ref.task.title)
    if (type === 'accept') {
      void dispatch({ type: 'task.respond', project_id: ref.project.id, task_id: ref.task.id, by: partner.id, accept: true }, t('partner.today.accepted_toast', { title }))
    } else {
      void dispatch({ type: 'task.start', project_id: ref.project.id, task_id: ref.task.id, by: partner.id }, t('partner.today.started_toast', { title }))
    }
  }

  const card = (ref: TaskRef, tone: string): ReactNode => {
    const { task, project } = ref
    const rework = task.rework_of ? task.history[0]?.note : undefined
    return (
      <article key={task.id} className={`job ${tone}`}>
        <div className="job-head">
          <span className={`tile ${task.rework_of ? 'alert' : ''}`}><Icon name={task.kind} /></span>
          <div className="grow stack tight" style={{ gap: 4 }}>
            <h3 className="subtitle">{lt(task.title)}</h3>
            <span className={`chip ${task.state === 'in_progress' ? 'current' : task.state === 'done' ? 'done' : ''}`} style={{ alignSelf: 'flex-start' }}>{t(`state.${task.state}`)}</span>
          </div>
        </div>
        <dl className="facts">
          <dt>{t('partner.today.when')}</dt>
          <dd>{task.when.start && task.when.end ? slotLabel(task.when.start, task.when.end, now) : task.when.due ? t('partner.today.finish_by', { day: dayInline(task.when.due, now) }) : t('partner.today.no_time')}</dd>
          <dt>{t('partner.today.where')}</dt>
          <dd>{task.where || project.site.address}</dd>
          <dt>{t('partner.today.whom')}</dt>
          <dd>{customerOf(data, project)}</dd>
          <dt>{t('partner.today.through')}</dt>
          <dd>{task.medium ? t(`medium.${task.medium}`) : t('common.not_set')}</dd>
        </dl>
        {rework && (
          <div className="banner">
            <Icon name="alert" />
            <div className="stack tight">
              <div className="strong">{t('partner.today.rework_note')}</div>
              <div>{rework}</div>
            </div>
          </div>
        )}
        {openIssues(project, task.id).filter((i) => i.type === 'failed_inspection').map((i) => (
          <div key={i.id} className="banner"><Icon name="alert" /><div>{i.message}</div></div>
        ))}
        {task.state === 'assigned' && (
          <div className="job-actions">
            <button className="btn outline" onClick={() => setOpen({ kind: 'decline', ref })}>{t('partner.today.decline')}</button>
            <button className="btn primary" onClick={() => act(ref, 'accept')}><Icon name="check" size={20} />{t('partner.today.accept')}</button>
          </div>
        )}
        {task.state === 'accepted' && (
          <div className="job-actions">
            <button className="btn primary" onClick={() => act(ref, 'start')}>{t('partner.today.start')}</button>
          </div>
        )}
        {task.state === 'in_progress' && (
          <div className="job-actions">
            {task.kind === 'inspection' ? (
              <button className="btn primary" onClick={() => setOpen({ kind: 'inspect', ref })}><Icon name="inspection" size={20} />{t('partner.today.checklist')}</button>
            ) : (
              <button className="btn primary" onClick={() => setOpen({ kind: 'finish', ref })}><Icon name="check" size={20} />{t('partner.today.finish')}</button>
            )}
          </div>
        )}
      </article>
    )
  }

  const nothing = asked.length + today.length + meetings.length === 0

  return (
    <div className="page">
      <header className="head">
        <div className="stack tight grow">
          <span className="small">{partner.name}, {t(`role.${partner.role}`)}</span>
          <h1 className="display">{t('partner.today.title')}</h1>
          <span className="small">{dayName(now.toISOString(), now)}, {new Intl.DateTimeFormat('en-IN', { weekday: 'long', day: 'numeric', month: 'long' }).format(now)}</span>
        </div>
        <button className="icon-btn" aria-label={t('updates.title')} onClick={() => setUpdates(true)}>
          <Icon name="bell" />
          {news > 0 && <span className="badge">{news}</span>}
        </button>
      </header>

      <Checks partner={partner} />

      {asked.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('partner.today.answer')}</h2><span className="count">{asked.length}</span></div>
          <div className="stack">{asked.map((ref) => card(ref, 'ask'))}</div>
        </section>
      )}

      <section>
        <div className="section-head"><h2>{t('partner.today.today')}</h2><span className="count">{today.length + meetings.length}</span></div>
        {nothing ? (
          <div className="card"><Empty icon="check" title={t('partner.today.empty')} hint={t('partner.today.empty_hint')} /></div>
        ) : (
          <div className="stack">
            {today.map((ref) => card(ref, ref.task.state === 'in_progress' ? 'now' : ''))}
            {meetings.map(({ appointment, project }) => (
              <article key={appointment.id} className="job">
                <div className="job-head">
                  <span className="tile quiet"><Icon name="calendar" /></span>
                  <h3 className="subtitle grow">{t('partner.today.appointment', { purpose: appointment.purpose })}</h3>
                </div>
                <dl className="facts">
                  <dt>{t('partner.today.when')}</dt>
                  <dd>{timeRange(appointment.start, appointment.end)}</dd>
                  <dt>{t('partner.today.whom')}</dt>
                  <dd>{customerOf(data, project)}</dd>
                  <dt>{t('partner.today.through')}</dt>
                  <dd>{t(`medium.${appointment.medium}`)}</dd>
                </dl>
              </article>
            ))}
          </div>
        )}
      </section>

      {later.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('partner.today.later')}</h2><span className="count">{later.length}</span></div>
          <div className="stack">{later.map((ref) => card(ref, ''))}</div>
        </section>
      )}

      {waiting.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('partner.today.waiting')}</h2></div>
          <div className="list">
            {waiting.map(({ task, project }) => (
              <div key={task.id} className="item">
                <span className="tile quiet"><Icon name={task.kind} /></span>
                <span className="grow">
                  <span className="item-title" style={{ display: 'block' }}>{lt(task.title)}</span>
                  <span className="small">{customerOf(data, project)}</span>
                </span>
                <span className={`chip ${task.state === 'blocked' ? 'blocked' : 'soon'}`}>{t(`state.${task.state}`)}</span>
              </div>
            ))}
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

      {open?.kind === 'decline' && <DeclineSheet partner={partner} target={open.ref} onClose={() => setOpen(null)} />}
      {open?.kind === 'finish' && <FinishSheet partner={partner} target={open.ref} onClose={() => setOpen(null)} />}
      {open?.kind === 'inspect' && <InspectionSheet partner={partner} target={open.ref} onClose={() => setOpen(null)} />}
      {updates && <UpdatesSheet kind="partner" id={partner.id} onClose={() => setUpdates(false)} />}
    </div>
  )
}

interface SheetProps {
  partner: Partner
  target: TaskRef
  onClose: () => void
}

function DeclineSheet({ partner, target, onClose }: SheetProps): ReactNode {
  const { dispatch } = useStore()
  const [note, setNote] = useState('')
  const title = lt(target.task.title)
  async function decline(): Promise<void> {
    const result = await dispatch(
      { type: 'task.respond', project_id: target.project.id, task_id: target.task.id, by: partner.id, accept: false, note },
      t('partner.today.declined_toast', { title })
    )
    if (result.ok) onClose()
  }
  return (
    <Sheet title={t('partner.decline.title')} onClose={onClose}>
      <p className="strong">{title}</p>
      <p>{t('partner.decline.body')}</p>
      <Field label={t('partner.decline.reason')}>
        <input className="input" value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <div className="sheet-actions">
        <button className="btn outline" onClick={onClose}>{t('common.cancel')}</button>
        <button className="btn danger" onClick={() => void decline()}>{t('partner.decline.confirm')}</button>
      </div>
    </Sheet>
  )
}

function PhotoPicker({ value, onChange }: { value: string; onChange: (path: string) => void }): ReactNode {
  return (
    <div className="stack tight">
      {value && <Photo path={value} />}
      <button type="button" className="btn outline" onClick={() => void port.pickPhoto().then((path) => path && onChange(path))}>
        <Icon name="camera" size={20} />
        {value ? t('partner.finish.photo_change') : t('partner.finish.photo')}
      </button>
    </div>
  )
}

function FinishSheet({ partner, target, onClose }: SheetProps): ReactNode {
  const { data, dispatch } = useStore()
  const [note, setNote] = useState('')
  const [photo, setPhoto] = useState('')
  const [busy, setBusy] = useState(false)
  const title = lt(target.task.title)
  const journey = data?.journeys.find((j) => j.id === target.project.journey_id)
  const inspected = !target.task.rework_of && !!journey?.stages.some((s) => s.steps.some((st) => st.kind === 'inspection' && st.depends_on.includes(target.task.step_id)))

  async function finish(): Promise<void> {
    setBusy(true)
    const result = await dispatch(
      { type: 'task.finish', project_id: target.project.id, task_id: target.task.id, by: partner.id, note, photo: photo || undefined },
      t('partner.today.finished_toast', { title })
    )
    setBusy(false)
    if (result.ok) onClose()
  }

  return (
    <Sheet title={t('partner.finish.title')} onClose={onClose}>
      <p className="strong">{title}</p>
      <Field label={t('partner.finish.note')} hint={t('partner.finish.hint')}>
        <textarea className="input" value={note} placeholder={t('partner.finish.note_ph')} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <PhotoPicker value={photo} onChange={setPhoto} />
      {inspected && (
        <div className="banner info"><Icon name="inspection" /><div>{t('partner.finish.inspection_next')}</div></div>
      )}
      <button className="btn primary block" disabled={busy} onClick={() => void finish()}>
        <Icon name="check" size={20} />
        {t('partner.today.finish')}
      </button>
    </Sheet>
  )
}

/** Quality checker: every check gets a pass or fail. A fail creates a rework task. */
function InspectionSheet({ partner, target, onClose }: SheetProps): ReactNode {
  const { data, dispatch } = useStore()
  const [answers, setAnswers] = useState<Record<string, boolean>>({})
  const [note, setNote] = useState('')
  const [photo, setPhoto] = useState('')
  const [busy, setBusy] = useState(false)
  if (!data) return null
  const items = (stepFor(data, target.project, target.task)?.checklist ?? []).map((c) => lt(c))
  const answered = items.filter((i) => i in answers).length
  const failed = items.filter((i) => answers[i] === false).length
  const complete = answered === items.length

  async function record(): Promise<void> {
    setBusy(true)
    const result = await dispatch(
      {
        type: 'inspection.record',
        project_id: target.project.id,
        task_id: target.task.id,
        by: partner.id,
        checklist: items.filter((i) => i in answers).map((item) => ({ item, pass: answers[item] })),
        note,
        photo: photo || undefined
      },
      failed > 0 ? t('partner.inspection.failed_toast') : t('partner.inspection.passed_toast')
    )
    setBusy(false)
    if (result.ok) onClose()
  }

  return (
    <Sheet title={t('partner.inspection.title')} onClose={onClose}>
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <p className="strong">{lt(target.task.title)}</p>
        <span className="chip">{t('partner.inspection.progress', { n: answered, total: items.length })}</span>
      </div>
      <div>
        {items.map((item) => (
          <div key={item} className="check-row">
            <span className="grow">{item}</span>
            <span className="pf">
              <button className="pass" aria-pressed={answers[item] === true} onClick={() => setAnswers((prev) => ({ ...prev, [item]: true }))}>{t('partner.inspection.pass')}</button>
              <button className="fail" aria-pressed={answers[item] === false} onClick={() => setAnswers((prev) => ({ ...prev, [item]: false }))}>{t('partner.inspection.fail')}</button>
            </span>
          </div>
        ))}
      </div>
      <Field label={failed > 0 ? t('partner.inspection.note_fail') : t('partner.inspection.note')}>
        <textarea className="input" value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <PhotoPicker value={photo} onChange={setPhoto} />
      {complete && (
        <div className={`banner ${failed > 0 ? '' : 'info'}`}>
          <Icon name={failed > 0 ? 'alert' : 'check'} />
          <div>{failed > 0 ? t('partner.inspection.will_fail', { n: failed }) : t('partner.inspection.will_pass')}</div>
        </div>
      )}
      <button className={`btn block ${failed > 0 ? 'danger' : 'primary'}`} disabled={busy} onClick={() => void record()}>
        {t('partner.inspection.record')}
      </button>
    </Sheet>
  )
}
