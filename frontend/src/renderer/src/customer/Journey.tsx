// My Journey: current stage, today's to-dos with subtasks, stage timeline and
// stage sheet (papers and photos), progress tracking and the progress gallery.
import { useState, type ReactNode } from 'react'
import type { Project, ProjectDocument, SitePhoto, Task } from '@shared/types'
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
import { Field, PickOne, Photo, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Art } from '@ui/art'
import { dayName, dueLabel, timeRange } from '@ui/format'
import type { Nav } from './App'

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
  if (!data) return null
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
  const papers = project.documents.filter((d) => d.stage_id === stage.id).sort((a, b) => b.at.localeCompare(a.at))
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

  return (
    <Sheet title={lt(stage.title)} onClose={onClose}>
      <div className="row">
        <span className="small grow">{t('customer.roadmap.stage', { n: stage.index, total: stage.of, title: lt(stage.title) })}</span>
        <StageChip stage={stage} />
      </div>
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
      <dl className="facts">
        <dt>{t('customer.roadmap.when')}</dt>
        <dd>{stageDates(stage, now)}</dd>
        <dt>{t('customer.journey.steps')}</dt>
        <dd>{t('customer.journey.stage_steps', { done: stage.done, total: stage.total })}</dd>
        {count.total > 0 && (
          <>
            <dt>{t('customer.journey.ticked')}</dt>
            <dd>{t('customer.journey.subtasks', count)}</dd>
          </>
        )}
      </dl>

      <section>
        <div className="section-head"><h2>{t('customer.journey.steps')}</h2></div>
        <div className="list">
          {steps.map((step) => {
            const status = project.roadmap_progress[step.id] ?? 'upcoming'
            const task = tasks.find((x) => x.step_id === step.id && x.rework_of === null)
            const sub = task ? subtaskCount([task]) : { done: 0, total: 0 }
            return (
              <button
                key={step.id}
                className="item"
                disabled={!task}
                onClick={() => {
                  if (!task) return
                  onClose()
                  nav.openTask(task.id)
                }}
              >
                <Icon name={step.kind} />
                <span className="grow stack tight" style={{ gap: 2 }}>
                  <span className="item-title">{lt(step.title)}</span>
                  {sub.total > 0 && <span className="tiny">{t('customer.journey.subtasks', sub)}</span>}
                </span>
                <span className={`chip ${status === 'upcoming' ? '' : status}`}>{t(`customer.roadmap.legend.${status}`)}</span>
              </button>
            )
          })}
        </div>
      </section>

      <section className="stack tight">
        <div className="section-head">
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

      <section className="stack tight">
        <div className="section-head">
          <h2>{t('customer.journey.papers')}</h2>
          <span className="count">{papers.length}</span>
        </div>
        {papers.length === 0 ? <p className="small">{t('customer.journey.papers_empty')}</p> : <PaperList papers={papers} />}
        <Field label={t('customer.journey.paper_name')} hint={t('customer.journey.paper_name_hint')}>
          <input value={paperName} onChange={(e) => setPaperName(e.target.value)} />
        </Field>
        <button className="btn outline" disabled={busy} onClick={() => void addPaper()}>
          <Icon name="document" />
          {t('customer.journey.add_paper')}
        </button>
      </section>
    </Sheet>
  )
}

export function PaperList({ papers }: { papers: ProjectDocument[] }): ReactNode {
  const { data, now, toast } = useStore()
  const open = async (paper: ProjectDocument): Promise<void> => {
    if (paper.path.startsWith('sample:')) return toast(t('customer.journey.sample_file'))
    const ok = await port.openFile(paper.path)
    if (!ok) toast(t('customer.journey.open_failed'), 'error', t('customer.journey.open_failed_next'))
  }
  return (
    <div className="list">
      {papers.map((paper) => (
        <button key={paper.id} className="item" onClick={() => void open(paper)}>
          <Icon name="document" />
          <span className="grow stack tight" style={{ gap: 2 }}>
            <span className="item-title">{paper.title}</span>
            <span className="small">
              {[t(`customer.journey.doc_category.${paper.category}`), paper.file_name, dayName(paper.at, now), data ? partnerName(data, paper.by) : ''].filter(Boolean).join(' · ')}
            </span>
          </span>
          <span className={`chip ${paper.status === 'approved' ? 'done' : paper.status === 'rejected' ? 'blocked' : ''}`}>
            {t(`customer.journey.doc_status.${paper.status}`)}
          </span>
        </button>
      ))}
    </div>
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
      <PickOne<GalleryMode> options={['daily', 'weekly', 'monthly']} value={mode} onChange={setMode} labelOf={(m) => t(`customer.journey.gallery_views.${m}`)} />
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
          <section key={month.key} className="card stack">
            <div className="row">
              <h2 className="grow">{monthFmt.format(new Date(month.start))}</h2>
              <span className="chip">{month.steps_done.length}</span>
            </div>
            <span className="small">{t(i === 0 ? 'customer.journey.month_percent_now' : 'customer.journey.month_percent', { percent: month.percent })}</span>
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
            <span className="small">{t('customer.journey.month_papers', { n: month.documents.length })}</span>
            {month.photos.length > 0 && (
              <div className="stack tight">
                <span className="strong">{t('customer.journey.month_photos', { n: month.photos.length })}</span>
                <PhotoGrid photos={month.photos.slice(0, 4)} />
              </div>
            )}
          </section>
        ))}
    </div>
  )
}
