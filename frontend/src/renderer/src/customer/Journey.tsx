// My Journey: current stage, today's to-dos with subtasks, stage timeline and
// stage sheet (papers and photos), progress tracking and the progress gallery.
import { useState, type ReactNode } from 'react'
import type { Partner, Project, SitePhoto, Task } from '@shared/types'
import { lt, t } from '@shared/strings'
import { homeSummary, journeyFor, partnerById, type Viewer } from '@shared/engine/selectors'
import {
  currentStage,
  monthlySummaries,
  photosByDay,
  photosByWeek,
  stageTimeline,
  subtaskCount,
  todayTodos,
  weeklyProgress,
  type StageInfo
} from '@shared/engine/journey'
import { partnerName } from '@shared/engine/util'
import { useStore } from '../store'
import { port } from '../port'
import { Field, Photo, Sheet } from '@ui/kit'
import { PaperRows, PaperSheet } from './Money'
import { Icon } from '@ui/icons'
import { Art } from '@ui/art'
import { dayName, dueLabel, timeRange } from '@ui/format'
import type { Nav } from './App'
import { Avatar } from '@ui/people'
import { roleLabel } from './Team'

export type JourneyView = 'map' | 'stages' | 'progress' | 'gallery'
export const JOURNEY_VIEWS: JourneyView[] = ['map', 'stages', 'progress', 'gallery']

const monthFmt = new Intl.DateTimeFormat('en-IN', { month: 'long', year: 'numeric' })
const shortFmt = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short' })

function StageChip({ stage }: { stage: StageInfo }): ReactNode {
  return <span className={`chip ${stage.status === 'upcoming' ? '' : stage.status}`}>{t(`customer.journey.stage_status.${stage.status}`)}</span>
}

function stageDates(stage: StageInfo, now: Date): string {
  if (stage.finished) return t('customer.journey.finished', { day: dayName(stage.finished, now) })
  const parts: string[] = []
  if (stage.started) parts.push(t('customer.journey.started', { day: dayName(stage.started, now) }))
  if (stage.due) parts.push(t('customer.journey.due_by', { day: dayName(stage.due, now) }))
  return parts.join(' · ') || t('customer.journey.not_started')
}

/** Big card on top of the tab: where the house is now. */
export function CurrentStageCard({ project, onOpen }: { project: Project; onOpen: (stageId: string) => void }): ReactNode {
  const { data, now } = useStore()
  if (!data) return null
  const stage = currentStage(data, project)
  const summary = homeSummary(project)
  if (!stage) return null
  const pct = stage.total === 0 ? 0 : Math.round((stage.done / stage.total) * 100)
  return (
    <section className="card stack" aria-label={t('customer.journey.current_stage')}>
      <div className="row">
        <span className="stack tight grow" style={{ gap: 2 }}>
          <span className="small">{t('customer.journey.now_at', { n: stage.index, of: stage.of })}</span>
          <h2 className="title">{lt(stage.title)}</h2>
        </span>
        <StageChip stage={stage} />
      </div>
      <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
        <i style={{ width: `${pct}%` }} />
      </div>
      <div className="row wrap" style={{ gap: 8 }}>
        <span className="small grow">{t('customer.journey.stage_steps', { done: stage.done, total: stage.total })}</span>
        <span className="small">{t('customer.journey.overall', { percent: summary.percent })}</span>
      </div>
      <span className="tiny">{stageDates(stage, now)}</span>
      <button className="btn outline sm" onClick={() => onOpen(stage.id)}>
        {t('customer.journey.open_stage')}
        <Icon name="next" size={18} />
      </button>
    </section>
  )
}

/** One line on top of My Journey: how much is done, how many stages are left, and the ready date. */
export function SummaryStrip({ project }: { project: Project }): ReactNode {
  const { data, now } = useStore()
  if (!data) return null
  const summary = homeSummary(project)
  const stages = stageTimeline(data, project)
  const main = stages.filter((s) => s.track_id === stages[0]?.track_id)
  const left = main.filter((s) => s.status !== 'done').length
  return (
    <div className="summary-strip" data-summary>
      <b>{t('customer.journey.road.pct_done', { percent: summary.percent })}</b>
      <span className="dot" />
      <span>{t('customer.journey.road.left', { n: left })}</span>
      <span className="dot" />
      <span>{summary.handover ? t('customer.journey.road.ready_by', { day: dayName(summary.handover, now) }) : t('customer.home.hero.ready_unknown')}</span>
    </div>
  )
}

/**
 * The road, top to bottom, one stop per stage: green ticks behind you, the blue pin where
 * the house is now, an amber or red pin with a note where work is held up, grey stops ahead.
 */
export function StageRoad({ project, trackId, onOpen }: { project: Project; trackId: string; onOpen: (stageId: string) => void }): ReactNode {
  const { data, now } = useStore()
  if (!data) return null
  const stages = stageTimeline(data, project).filter((s) => s.track_id === trackId)
  const firstAhead = stages.find((s) => s.status === 'upcoming')
  return (
    <ol className="road-v" data-stage-road aria-label={t('customer.journey.stage_nav')}>
      {stages.map((stage) => {
        const tasks = project.tasks.filter((x) => x.stage_id === stage.id && x.state !== 'cancelled')
        const stuck = tasks.find((x) => x.state === 'rework') ?? tasks.find((x) => x.state === 'blocked')
        const stopped = stage.status === 'blocked' && stuck?.state === 'rework'
        const word = stage.status === 'done' ? 'done' : stage.status === 'current' ? 'now' : stage.status === 'blocked' ? 'blocked' : stage === firstAhead ? 'next' : 'later'
        return (
          <li key={stage.id} className={`${stage.status} ${stopped ? 'stopped' : ''}`} data-stage={stage.id}>
            <span className="node" aria-hidden="true">
              {stage.status === 'done' ? <Icon name="check" size={20} /> : stage.status === 'current' ? <Icon name="pin" size={20} /> : stage.status === 'blocked' ? '!' : stage.index}
            </span>
            <button className="stage-card" onClick={() => onOpen(stage.id)}>
              <span className="stage-name">
                <span className="grow">{lt(stage.title)}</span>
                {stage.status === 'current' ? <span className="now-pill">{t('customer.journey.road.now')}</span> : <span className={`chip ${word === 'next' || word === 'later' ? 'upcoming' : word}`}>{t(`customer.journey.road.${word}`)}</span>}
              </span>
              {stage.status === 'blocked' && (
                <span className="warn-banner">
                  <Icon name="alert" size={16} />
                  <span>{stuck ? t(stopped ? 'customer.journey.road.stopped' : 'customer.journey.road.held', { title: lt(stuck.title) }) : t('customer.journey.road.held_hint')}</span>
                </span>
              )}
              <span className="small">{stageDates(stage, now)}</span>
              {stage.status !== 'upcoming' && stage.status !== 'done' && (
                <span className="progress" style={{ height: 6 }}><i style={{ width: `${stage.total ? Math.round((stage.done / stage.total) * 100) : 0}%`, background: 'var(--blue)' }} /></span>
              )}
              <span className="tiny">{t('customer.journey.stage_steps', { done: stage.done, total: stage.total })}</span>
            </button>
          </li>
        )
      })}
    </ol>
  )
}

/** Steps finished week by week, as small bars. */
export function WeeklyCard({ project }: { project: Project }): ReactNode {
  const { now } = useStore()
  const weeks = weeklyProgress(project, now.toISOString())
  const most = Math.max(1, ...weeks.map((w) => w.steps_done))
  return (
    <section className="card stack" data-weekly>
      <div className="section-title" style={{ marginBottom: 0 }}><h2>{t('customer.journey.weekly')}</h2></div>
      <p className="tiny">{t('customer.journey.weekly_hint')}</p>
      <div className="weeks" role="list">
        {weeks.map((week) => (
          <div key={week.start} className="week" role="listitem" aria-label={`${t('customer.journey.week_of', { day: shortFmt.format(new Date(week.start)) })}: ${t('customer.journey.week_steps', { n: week.steps_done })}, ${t('customer.journey.week_photos', { n: week.photos })}`}>
            <span className="strong">{week.steps_done}</span>
            <span className="bar"><i style={{ height: `${(week.steps_done / most) * 100}%` }} /></span>
            <span className="tiny">{shortFmt.format(new Date(week.start))}</span>
            <span className="tiny">{t('customer.journey.week_photos', { n: week.photos })}</span>
          </div>
        ))}
      </div>
    </section>
  )
}

/** Today's to-dos for the whole project, with their subtasks to tick. */
export function TodayTodos({ project, viewer, nav }: { project: Project; viewer: Viewer; nav: Nav }): ReactNode {
  const { data, dispatch, now } = useStore()
  if (!data) return null
  const tasks = todayTodos(project, now.toISOString())
  return (
    <section>
      <div className="section-head">
        <h2>{t('customer.journey.today_title')}</h2>
        <span className="count">{tasks.length}</span>
      </div>
      {tasks.length === 0 ? (
        <p className="small">{t('customer.journey.today_empty')}</p>
      ) : (
        <div className="list">
          {tasks.map((task) => (
            <TodoWithSubtasks
              key={task.id}
              task={task}
              who={task.actor_role === 'customer' ? t('customer.journey.you') : partnerName(data, task.who.assignee_id)}
              onOpen={() => nav.openTask(task.id)}
              onTick={(subId) => void dispatch({ type: 'subtask.toggle', project_id: project.id, task_id: task.id, subtask_id: subId, by: viewer.id })}
            />
          ))}
        </div>
      )}
    </section>
  )
}

function TodoWithSubtasks({ task, who, onOpen, onTick }: { task: Task; who: string; onOpen: () => void; onTick: (subtaskId: string) => void }): ReactNode {
  const { now } = useStore()
  const due = dueLabel(task.when.due, now)
  const when = task.when.start && task.when.end ? timeRange(task.when.start, task.when.end) : due.text
  const count = subtaskCount([task])
  return (
    <div className="todo-block">
      <button className="item" onClick={onOpen}>
        <Icon name={task.kind} />
        <span className="grow stack tight" style={{ gap: 2 }}>
          <span className="item-title">{lt(task.title)}</span>
          <span className="small">{[when, who && t('customer.journey.who', { name: who })].filter(Boolean).join(' · ')}</span>
          {count.total > 0 && <span className="tiny">{t('customer.journey.subtasks', count)}</span>}
        </span>
        <span className={`chip ${due.tone}`}>{t(`state.${task.state}`)}</span>
      </button>
      {task.subtasks.length > 0 && (
        <div className="subtasks">
          {task.subtasks.map((sub) => (
            <label key={sub.id} className="check-row">
              <input type="checkbox" checked={sub.done} onChange={() => onTick(sub.id)} />
              <span className={`grow ${sub.done ? 'ticked' : ''}`}>{lt(sub.title)}</span>
            </label>
          ))}
        </div>
      )}
    </div>
  )
}

/** Row of stage buttons for moving stage by stage. */
export function StageStrip({ project, onOpen }: { project: Project; onOpen: (stageId: string) => void }): ReactNode {
  const { data } = useStore()
  if (!data) return null
  const stages = stageTimeline(data, project)
  const main = stages.filter((s) => s.track_id === stages[0]?.track_id)
  return (
    <nav aria-label={t('customer.journey.stage_nav')} className="picks scroll">
      {main.map((stage) => (
        <button key={stage.id} className={`pick stage-pick ${stage.status}`} onClick={() => onOpen(stage.id)}>
          {stage.status === 'done' ? <Icon name="check" size={16} /> : <b>{stage.index}</b>} {lt(stage.title)}
        </button>
      ))}
    </nav>
  )
}

/** Every stage as a vertical timeline, grouped by track. */
export function StageList({ project, onOpen }: { project: Project; onOpen: (stageId: string) => void }): ReactNode {
  const { data, now } = useStore()
  if (!data) return null
  const journey = journeyFor(data, project)
  const stages = stageTimeline(data, project)
  const trackIds = [...new Set(stages.map((s) => s.track_id))]
  const trackTitle = (id: string): string => lt(journey?.tracks?.find((x) => x.id === id)?.title ?? journey?.title)
  return (
    <div className="stack">
      {trackIds.map((trackId) => (
        <section key={trackId}>
          <div className="section-head">
            <h2>{trackTitle(trackId)}</h2>
          </div>
          <ol className="timeline">
            {stages
              .filter((s) => s.track_id === trackId)
              .map((stage) => (
                <li key={stage.id} className={stage.status}>
                  <button className="item" onClick={() => onOpen(stage.id)}>
                    <span className="tl-dot">{stage.status === 'done' ? <Icon name="check" size={16} /> : stage.index}</span>
                    <span className="grow stack tight" style={{ gap: 2 }}>
                      <span className="item-title">{lt(stage.title)}</span>
                      <span className="small">{stageDates(stage, now)}</span>
                      <span className="tiny">{t('customer.journey.stage_steps', { done: stage.done, total: stage.total })}</span>
                    </span>
                    <StageChip stage={stage} />
                  </button>
                </li>
              ))}
          </ol>
        </section>
      ))}
    </div>
  )
}

/** One stage: dates, steps, subtasks, papers and photos, with buttons to add more. Previous / next move along the track. */
export function StageSheet({
  project,
  viewer,
  stageId,
  onStage,
  onClose,
  nav
}: {
  project: Project
  viewer: Viewer
  stageId: string
  onStage: (id: string) => void
  onClose: () => void
  nav: Nav
}): ReactNode {
  const { data, dispatch, now, toast } = useStore()
  const [paperName, setPaperName] = useState('')
  const [caption, setCaption] = useState('')
  const [busy, setBusy] = useState(false)
  const [paperId, setPaperId] = useState<string | null>(null)
  if (!data) return null
  const openPaper = paperId ? project.documents.find((d) => d.id === paperId) : undefined
  if (openPaper) return <PaperSheet project={project} paper={openPaper} viewer={viewer} onClose={() => setPaperId(null)} />
  const stages = stageTimeline(data, project)
  const stage = stages.find((s) => s.id === stageId)
  if (!stage) return null
  const siblings = stages.filter((s) => s.track_id === stage.track_id)
  const at = siblings.indexOf(stage)
  const prev = siblings[at - 1]
  const next = siblings[at + 1]
  const journey = journeyFor(data, project)
  const steps = journey?.stages.find((s) => s.id === stage.id)?.steps ?? []
  const tasks = project.tasks.filter((x) => x.stage_id === stage.id && x.state !== 'cancelled')
  const count = subtaskCount(tasks.filter((x) => x.rework_of === null))
  const papers = project.documents.filter((d) => d.stage_id === stage.id).sort((a, b) => (a.at ? 1 : 0) - (b.at ? 1 : 0) || b.at.localeCompare(a.at))
  const photos = project.site_photos.filter((p) => p.stage_id === stage.id).sort((a, b) => b.at.localeCompare(a.at))

  const addPhoto = async (): Promise<void> => {
    setBusy(true)
    try {
      const path = await port.pickPhoto()
      if (!path) return toast(t('customer.journey.no_file_picked'))
      const result = await dispatch({ type: 'photo.add', project_id: project.id, stage_id: stage.id, path, caption, by: viewer.id }, t('customer.journey.photo_added'))
      if (result.ok) setCaption('')
    } finally {
      setBusy(false)
    }
  }
  const addPaper = async (): Promise<void> => {
    setBusy(true)
    try {
      const file = await port.pickDocument()
      if (!file) return toast(t('customer.journey.no_file_picked'))
      const result = await dispatch(
        { type: 'document.add', project_id: project.id, stage_id: stage.id, title: paperName, path: file.path, file_name: file.name, by: viewer.id },
        t('customer.journey.paper_added')
      )
      if (result.ok) setPaperName('')
    } finally {
      setBusy(false)
    }
  }

  const pct = stage.total === 0 ? 0 : Math.round((stage.done / stage.total) * 100)
  // who is doing this stage: everyone assigned to its work, contractor first
  const people = [...new Set(tasks.map((x) => x.who.assignee_id).filter((id): id is string => !!id))]
    .map((id) => partnerById(data, id))
    .filter((p): p is Partner => !!p)
  const OPEN = new Set(['ready', 'assigned', 'accepted', 'in_progress', 'awaiting_review', 'rework', 'blocked'])
  const mine = tasks.filter((x) => x.actor_role === 'customer' && OPEN.has(x.state))
  const go = (fn: () => void): void => {
    onClose()
    fn()
  }

  return (
    <Sheet title={lt(stage.title)} onClose={onClose}>
      <div className="stage-top" data-stage-top>
        <div className="row wrap" style={{ gap: 8 }}>
          {stage.status === 'current' && <span className="now-pill">{t('customer.journey.road.here')}</span>}
          <span className="small grow">{t('customer.roadmap.stage', { n: stage.index, total: stage.of, title: lt(stage.title) })}</span>
          <StageChip stage={stage} />
        </div>
        <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
          <i style={{ width: `${pct}%` }} />
        </div>
        <div className="row wrap" style={{ gap: 8 }}>
          <span className="strong grow">{t('customer.journey.road.pct_done', { percent: pct })}</span>
          <span className="small">{t('customer.journey.stage_steps', { done: stage.done, total: stage.total })}</span>
        </div>
        <span className="tiny">{stageDates(stage, now)}{count.total > 0 ? ` · ${t('customer.journey.subtasks', count)}` : ''}</span>
        <div className="sheet-actions">
          <button className="btn outline sm" disabled={!prev} onClick={() => prev && onStage(prev.id)}>
            <Icon name="back" size={18} />
            {t('customer.journey.prev')}
          </button>
          <button className="btn outline sm" disabled={!next} onClick={() => next && onStage(next.id)}>
            {t('customer.journey.next')}
            <Icon name="next" size={18} />
          </button>
        </div>
      </div>

      {people.length > 0 && (
        <section data-responsible>
          <div className="section-title"><h2>{t('customer.journey.road.responsible')}</h2></div>
          <div className="who-cards">
            {people.map((p) => (
              <div key={p.id} className="who">
                <button className="row grow" style={{ background: 'none', border: 0, padding: 0, textAlign: 'left' }} onClick={() => go(() => nav.vendor(p.id))}>
                  <Avatar id={p.id} name={p.name} role={p.role} size={42} />
                  <span className="grow stack tight" style={{ gap: 1 }}>
                    <span className="item-title">{p.name}</span>
                    <span className="small" style={{ color: 'var(--blue)', fontWeight: 650 }}>{roleLabel(p)}</span>
                  </span>
                </button>
                <button className="call-btn" data-call={p.id} onClick={() => go(() => nav.vendor(p.id, 'call'))}>
                  <Icon name="phone" size={16} />
                  {t('customer.team.call')}
                </button>
              </div>
            ))}
          </div>
        </section>
      )}

      <section>
        <div className="section-title"><h2>{t('customer.journey.road.happening')}</h2></div>
        <div className="happening">
          {steps.map((step) => {
            const status = project.roadmap_progress[step.id] ?? 'upcoming'
            const task = tasks.find((x) => x.step_id === step.id && x.rework_of === null)
            const sub = task ? subtaskCount([task]) : { done: 0, total: 0 }
            const word = status === 'done' ? 'done' : status === 'current' ? 'now' : status === 'blocked' ? 'blocked' : 'next'
            return (
              <button
                key={step.id}
                className="item"
                disabled={!task}
                onClick={() => task && go(() => nav.openTask(task.id))}
              >
                <span className={`mark ${status}`}>{status === 'done' ? <Icon name="check" size={14} /> : status === 'blocked' ? '!' : null}</span>
                <span className="grow stack tight" style={{ gap: 2 }}>
                  <span className={status === 'current' ? 'item-title' : ''} style={{ fontWeight: status === 'current' ? 700 : 550 }}>{lt(step.title)}</span>
                  {sub.total > 0 && <span className="tiny">{t('customer.journey.subtasks', sub)}</span>}
                </span>
                <span className={`chip ${word === 'now' ? 'current' : word === 'next' ? 'upcoming' : word}`}>{t(`customer.journey.road.${word}`)}</span>
              </button>
            )
          })}
        </div>
      </section>

      {mine.length > 0 && (
        <section className="action-today" data-stage-action>
          <div className="section-title" style={{ marginBottom: 0 }}>
            <Icon name="alert" size={18} />
            <h2>{t('customer.journey.road.action_today')}</h2>
          </div>
          {mine.map((task) => {
            const due = dueLabel(task.when.due, now)
            return (
              <button key={task.id} className={`action-card ${due.tone === 'late' ? 'urgent' : ''}`} onClick={() => go(() => nav.openTask(task.id))}>
                <span className="icon-tile"><Icon name={task.kind} size={20} /></span>
                <span className="grow stack tight" style={{ gap: 2 }}>
                  <span className="action-title">{lt(task.title)}</span>
                  <span className="small">{due.text}</span>
                </span>
                <span className={`pill-btn ${due.tone === 'late' ? 'red' : 'amber'}`}>{t('customer.home.action.open')}</span>
              </button>
            )
          })}
        </section>
      )}

      <section className="stack tight">
        <div className="section-title">
          <h2>{t('customer.journey.road.papers')}</h2>
          <span className="count">{papers.length}</span>
        </div>
        {papers.length === 0 ? <p className="small">{t('customer.journey.papers_empty')}</p> : <PaperRows project={project} papers={papers} onOpen={setPaperId} />}
        <Field label={t('customer.journey.paper_name')} hint={t('customer.journey.paper_name_hint')}>
          <input value={paperName} onChange={(e) => setPaperName(e.target.value)} />
        </Field>
        <button className="btn outline" disabled={busy} onClick={() => void addPaper()}>
          <Icon name="document" />
          {t('customer.journey.add_paper')}
        </button>
      </section>

      <section className="stack tight">
        <div className="section-title">
          <h2>{t('customer.journey.photos')}</h2>
          <span className="count">{photos.length}</span>
        </div>
        {photos.length === 0 ? <p className="small">{t('customer.journey.photos_empty')}</p> : <PhotoGrid photos={photos} />}
        <Field label={t('customer.journey.photo_caption')}>
          <input value={caption} onChange={(e) => setCaption(e.target.value)} />
        </Field>
        <button className="btn outline" disabled={busy} onClick={() => void addPhoto()}>
          <Icon name="camera" />
          {t('customer.journey.add_photo')}
        </button>
      </section>
    </Sheet>
  )
}

/** A site photo. Demo rows without a file ("sample:<picture>") show a picture and a Sample tag. */
function PhotoTile({ photo }: { photo: SitePhoto }): ReactNode {
  const { data, now } = useStore()
  const sample = photo.path.startsWith('sample:')
  const by = data ? (partnerById(data, photo.by)?.name ?? partnerName(data, photo.by)) : ''
  return (
    <figure className="tile">
      {sample ? (
        <div className="tile-img sample">
          <Art name={photo.path.slice('sample:'.length)} size={56} />
          <span className="chip demo">{t('customer.journey.sample')}</span>
        </div>
      ) : (
        <div className="tile-img">
          <Photo path={photo.path} />
        </div>
      )}
      <figcaption>
        <span className="strong">{photo.caption || t('common.photo')}</span>
        <span className="tiny">{[dayName(photo.at, now), by].filter(Boolean).join(' · ')}</span>
      </figcaption>
    </figure>
  )
}

function PhotoGrid({ photos }: { photos: SitePhoto[] }): ReactNode {
  return (
    <div className="tiles">
      {photos.map((photo) => (
        <PhotoTile key={photo.id} photo={photo} />
      ))}
    </div>
  )
}

/** Progress tracking: completion, stage timeline and weekly progress. The current stage card sits above every view. */
export function ProgressView({ project, onOpen }: { project: Project; onOpen: (stageId: string) => void }): ReactNode {
  const { data, now } = useStore()
  if (!data) return null
  const summary = homeSummary(project)
  const stages = stageTimeline(data, project)
  const main = stages.filter((s) => s.track_id === stages[0]?.track_id)
  const weeks = weeklyProgress(project, now.toISOString())
  const most = Math.max(1, ...weeks.map((w) => w.steps_done))
  return (
    <div className="stack">
      <section className="card stack">
        <div className="row">
          <h2 className="grow">{t('customer.home.summary.complete', { percent: summary.percent })}</h2>
          <span className="small">{t('customer.home.summary.steps', { done: summary.done, total: summary.total })}</span>
        </div>
        <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={summary.percent}>
          <i style={{ width: `${summary.percent}%` }} />
        </div>
      </section>

      <section>
        <div className="section-head"><h2>{t('customer.journey.timeline')}</h2></div>
        <ol className="timeline">
          {main.map((stage) => (
            <li key={stage.id} className={stage.status}>
              <button className="item" onClick={() => onOpen(stage.id)}>
                <span className="tl-dot">{stage.status === 'done' ? <Icon name="check" size={16} /> : stage.index}</span>
                <span className="grow stack tight" style={{ gap: 2 }}>
                  <span className="item-title">{lt(stage.title)}</span>
                  <span className="small">{stageDates(stage, now)}</span>
                </span>
                <span className="small">{stage.done}/{stage.total}</span>
              </button>
            </li>
          ))}
        </ol>
      </section>

      <section className="card stack">
        <div className="section-head" style={{ marginBottom: 0 }}><h2>{t('customer.journey.weekly')}</h2></div>
        <p className="tiny">{t('customer.journey.weekly_hint')}</p>
        <div className="weeks" role="list">
          {weeks.map((week) => (
            <div key={week.start} className="week" role="listitem" aria-label={`${t('customer.journey.week_of', { day: shortFmt.format(new Date(week.start)) })}: ${t('customer.journey.week_steps', { n: week.steps_done })}, ${t('customer.journey.week_photos', { n: week.photos })}`}>
              <span className="strong">{week.steps_done}</span>
              <span className="bar"><i style={{ height: `${(week.steps_done / most) * 100}%` }} /></span>
              <span className="tiny">{shortFmt.format(new Date(week.start))}</span>
              <span className="tiny">{t('customer.journey.week_photos', { n: week.photos })}</span>
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}

type GalleryMode = 'daily' | 'weekly' | 'monthly'

/** Progress gallery: photos by day or by week, and a summary for each month. */
export function GalleryView({ project }: { project: Project }): ReactNode {
  const { data, now } = useStore()
  const [mode, setMode] = useState<GalleryMode>('daily')
  if (!data) return null
  return (
    <div className="stack">
      <div className="seg pill" role="tablist" aria-label={t('customer.journey.views.gallery')}>
        {(['daily', 'weekly', 'monthly'] as GalleryMode[]).map((m) => (
          <button key={m} role="tab" aria-selected={mode === m} data-gallery-mode={m} onClick={() => setMode(m)}>{t(`customer.journey.gallery_tabs.${m}`)}</button>
        ))}
      </div>
      {project.site_photos.length === 0 && mode !== 'monthly' && <p className="small">{t('customer.journey.gallery_empty')}</p>}
      {mode === 'daily' &&
        photosByDay(project).map((group) => (
          <section key={group.key}>
            <div className="section-head">
              <h2>{dayName(group.start, now)}</h2>
              <span className="count">{group.photos.length}</span>
            </div>
            <PhotoGrid photos={group.photos} />
          </section>
        ))}
      {mode === 'weekly' &&
        photosByWeek(project).map((group) => (
          <section key={group.key}>
            <div className="section-head">
              <h2>{t('customer.journey.week_of', { day: shortFmt.format(new Date(group.start)) })}</h2>
              <span className="count">{group.photos.length}</span>
            </div>
            <PhotoGrid photos={group.photos} />
          </section>
        ))}
      {mode === 'monthly' &&
        monthlySummaries(data, project).map((month, i) => (
          <section key={month.key} className="card stack month-card" data-month={month.key}>
            <span className="eyebrow">{t('customer.journey.month_summary', { month: monthFmt.format(new Date(month.start)) })}</span>
            <div className="row">
              <h2 className="title grow">{t(month.steps_done.length > 0 ? 'customer.journey.month_good' : 'customer.journey.month_quiet')}</h2>
              <span className="chip done">{month.steps_done.length}</span>
            </div>
            <div className="stack tight">
              <div className="row"><span className="small grow">{t(i === 0 ? 'customer.journey.month_percent_now' : 'customer.journey.month_percent', { percent: month.percent })}</span><span className="strong">{month.percent}%</span></div>
              <div className="progress"><i style={{ width: `${month.percent}%` }} /></div>
            </div>
            <div className="stack tight">
              <span className="stat-row"><span className="icon-tile green" style={{ width: 28, height: 28, borderRadius: 8 }}><Icon name="check" size={16} /></span>{t('customer.journey.month_steps', { n: month.steps_done.length })}</span>
              <span className="stat-row"><span className="icon-tile violet" style={{ width: 28, height: 28, borderRadius: 8 }}><Icon name="document" size={16} /></span>{t('customer.journey.month_papers', { n: month.documents.length })}</span>
              <span className="stat-row"><span className="icon-tile blue" style={{ width: 28, height: 28, borderRadius: 8 }}><Icon name="camera" size={16} /></span>{t('customer.journey.month_photos', { n: month.photos.length })}</span>
            </div>
            {month.stages_done.length > 0 && (
              <div className="stack tight">
                <span className="strong">{t('customer.journey.month_stages')}</span>
                <div className="row wrap" style={{ gap: 6 }}>
                  {month.stages_done.map((s) => <span key={s.id} className="chip done">{lt(s.title)}</span>)}
                </div>
              </div>
            )}
            <div className="stack tight">
              <span className="strong">{t('customer.journey.month_steps', { n: month.steps_done.length })}</span>
              {month.steps_done.length === 0 ? (
                <span className="small">{t('customer.journey.month_nothing')}</span>
              ) : (
                <ul className="plain small">
                  {month.steps_done.slice(0, 6).map((s) => <li key={s.task_id}>{lt(s.title)}</li>)}
                  {month.steps_done.length > 6 && <li>{t('customer.journey.more', { n: month.steps_done.length - 6 })}</li>}
                </ul>
              )}
            </div>
            {month.photos.length > 0 && <PhotoGrid photos={month.photos.slice(0, 4)} />}
          </section>
        ))}
    </div>
  )
}
