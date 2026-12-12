import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { Project, RoadmapStatus, Stage, StepKind } from '@shared/types'
import { lt, t } from '@shared/strings'
import { journeyFor, trackSummaries, type TrackSummary, type Viewer } from '@shared/engine/selectors'
import { primaryTask } from '@shared/engine/util'
import { useStore } from '../store'
import { Icon } from '@ui/icons'
import { Art } from '@ui/art'
import { Avatar } from '@ui/people'
import type { Nav } from './App'
import { Segments, personOn, trackLine } from './Tracks'
import { StageRoad, SummaryStrip, TodayTodos, WeeklyCard, type JourneyView } from './Journey'
import { GalleryView } from './Photos'
import { JourneyMap } from './JourneyMap'

const PAD = 58 // space left and right of the road
const ROW = 164 // distance between two rows of the road
const TOP = 78 // room above the first row for the stage flag
const BEND = 46 // how far a U-turn swings out

interface Stop {
  id: string
  title: string
  kind: StepKind
  status: RoadmapStatus
  mine: boolean
  x: number
  y: number
  row: number
  stageStart: { index: number; title: string; tone: string } | null
  align: 'left' | 'center' | 'right'
  /** side of the U-turn that touches this stop, so its label can lean away from the road */
  turn: 'left' | 'right' | null
}

/** Road piece from one stop to the next: straight inside a row, a U-turn between rows. */
function piece(a: Stop, b: Stop, width: number): string {
  if (a.row === b.row) return `M${a.x} ${a.y}L${b.x} ${b.y}`
  const side = a.x > width / 2 ? 1 : -1
  return `M${a.x} ${a.y}C${a.x + side * BEND} ${a.y} ${b.x + side * BEND} ${b.y} ${b.x} ${b.y}`
}

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null)
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    setWidth(el.clientWidth)
    const observer = new ResizeObserver(() => setWidth(el.clientWidth))
    observer.observe(el)
    return () => observer.disconnect()
  }, [])
  return [ref, width]
}

/**
 * The centrepiece. A journey has several tracks that run at the same time
 * (construction, loan, functions). Each track is its own road. On a phone the
 * tracks sit on top as cards and one road is open below; on a wide window all
 * roads run side by side.
 */
export function Roadmap({
  project,
  viewer,
  nav,
  trackId,
  onTrack,
  view: shownView,
  onView
}: {
  project: Project
  viewer: Viewer
  nav: Nav
  trackId: string | null
  onTrack: (id: string) => void
  /** set from outside, for example by the voice assistant ("open the progress gallery") */
  view?: JourneyView
  onView?: (view: JourneyView) => void
}): ReactNode {
  const { data } = useStore()
  const [ownView, setOwnView] = useState<JourneyView>('map')
  const view = shownView ?? ownView
  const setView = onView ?? setOwnView
  const [everyStep, setEveryStep] = useState(false)
  // "stages" and "progress" (from the assistant) open the roadmap at that part
  useEffect(() => {
    const target = view === 'progress' ? '[data-weekly]' : view === 'stages' ? '[data-stage-road]' : null
    if (target) document.querySelector(target)?.scrollIntoView({ block: 'start' })
  }, [view])
  const journey = data ? journeyFor(data, project) : undefined
  if (!data || !journey) return null

  const tracks = trackSummaries(data, project)
  // open the track that needs attention first, otherwise the first one that is under way
  const fallback = tracks.find((x) => x.blocked) ?? tracks.find((x) => x.active.length > 0) ?? tracks[0]
  const selected = tracks.find((x) => x.id === trackId) ?? fallback
  const legend: RoadmapStatus[] = ['done', 'current', 'next', 'blocked', 'upcoming']
  const tab = view === 'gallery' ? 'gallery' : 'map'

  return (
    <div className="page journey">
      <header className="stack tight" style={{ gap: 2 }}>
        <div className="journey-head">
          <h1 className="display grow">{t('customer.tabs.roadmap')}</h1>
          <div className="seg pill" role="tablist" aria-label={t('customer.tabs.roadmap')}>
            {(['map', 'gallery'] as const).map((v) => (
              <button key={v} role="tab" aria-selected={tab === v} data-journey-view={v} onClick={() => setView(v)}>{t(`customer.journey.switch.${v}`)}</button>
            ))}
          </div>
        </div>
        <span className="small">{lt(journey.title)}</span>
      </header>

      {tab === 'gallery' && (
        <>
          <SummaryStrip project={project} />
          <GalleryView project={project} viewer={viewer} />

        </>
      )}

      {tab === 'map' && (
        <>
          {tracks.length > 1 && (
            <div className="track-chips" role="tablist" aria-label={t('customer.tracks.together', { n: tracks.length })}>
              {tracks.map((track) => (
                <button key={track.id} role="tab" aria-selected={track.id === selected.id} data-track={track.id} onClick={() => onTrack(track.id)}>
                  <Art name={track.art} size={24} />
                  {lt(track.title)}
                  <small>{t('customer.tracks.count', { done: track.done, total: track.total })}</small>
                </button>
              ))}
            </div>
          )}
          <JourneyMap key={`map-${selected.id}`} project={project} trackId={selected.id} onOpen={nav.stage} onList={() => document.querySelector('[data-stage-road]')?.scrollIntoView({ block: 'start', behavior: 'smooth' })} />
          {tracks.length > 1 && (
            <div className="lanes">
              {tracks.map((track) => (
                <Lane key={track.id} track={track} project={project} selected={track.id === selected.id} onPick={() => onTrack(track.id)} />
              ))}
            </div>
          )}
          <section className="stack tight">
            <div className="section-title" style={{ marginBottom: 0 }}><h2>{t('customer.journey.map.list')}</h2></div>
            <p className="small">{t('customer.journey.road.tap')}</p>
            <StageRoad key={selected.id} project={project} trackId={selected.id} onOpen={nav.stage} />
          </section>
          <TodayTodos project={project} viewer={viewer} nav={nav} />
          <WeeklyCard project={project} />

          <section className="stack">
            <button className="btn outline block" aria-expanded={everyStep} data-every-step onClick={() => setEveryStep(!everyStep)}>
              <Icon name="road" size={20} />
              {t(everyStep ? 'customer.journey.road.hide_steps' : 'customer.journey.road.every_step')}
            </button>
            {everyStep && (
              <>
                <div className="row wrap" style={{ gap: 8 }}>
                  <span className="chip demo">{t('common.demo_tag')}</span>
                </div>
                <div className="legend">
                  {legend.map((s) => (
                    <span key={s} className={s}><i />{t(`customer.roadmap.legend.${s}`)}</span>
                  ))}
                </div>
                <p className="small">{t('customer.roadmap.hint')}</p>
                <TrackRoad key={selected.id} project={project} stages={selected.stages} nav={nav} focus={false} />
              </>
            )}
          </section>
        </>
      )}
    </div>
  )
}

/** One track as a card: picture, name, coloured progress strip, what is going on now and who is on it. */
function Lane({ track, project, selected, onPick }: { track: TrackSummary; project: Project; selected: boolean; onPick?: () => void }): ReactNode {
  const { data } = useStore()
  if (!data) return null
  const line = trackLine(track)
  const people = track.active.map((task) => personOn(data, project, task)).filter((p) => p !== null)
  const body = (
    <>
      <Art name={track.art} size={50} />
      <span className="grow stack tight" style={{ gap: 5 }}>
        <span className="row" style={{ gap: 8 }}>
          <span className="subtitle grow">{lt(track.title)}</span>
          <span className="small">{t('customer.tracks.count', { done: track.done, total: track.total })}</span>
        </span>
        <Segments statuses={track.statuses} />
        <span className="row" style={{ gap: 8 }}>
          <span className={`track-line ${line.tone} grow`}>{line.text}</span>
          {people[0] && <Avatar id={people[0].id} name={people[0].name} size={26} />}
        </span>
      </span>
    </>
  )
  if (!onPick) return <div className="lane">{body}</div>
  return (
    <button className="lane" aria-pressed={selected} onClick={onPick}>
      {body}
    </button>
  )
}

/** One track drawn as a road. It runs left to right, turns, and comes back, so it fits any width. */
function TrackRoad({ project, stages, nav, focus }: { project: Project; stages: Stage[]; nav: Nav; focus: boolean }): ReactNode {
  const { data } = useStore()
  const [wrap, width] = useWidth<HTMLDivElement>()

  const { stops, height, perRow } = useMemo(() => {
    if (width === 0) return { stops: [] as Stop[], height: 0, perRow: 1 }
    const cols = Math.max(2, Math.min(6, Math.floor((width - 2 * PAD) / 104) + 1))
    const gap = (width - 2 * PAD) / (cols - 1)
    const list: Stop[] = []
    stages.forEach((stage, stageIndex) => {
      const statuses = stage.steps.map((s) => project.roadmap_progress[s.id] ?? 'upcoming')
      const tone = statuses.every((s) => s === 'done') ? 'done' : statuses.every((s) => s === 'upcoming' || s === 'next') ? 'later' : ''
      stage.steps.forEach((step, stepIndex) => {
        const i = list.length
        const row = Math.floor(i / cols)
        const pos = i % cols
        const col = row % 2 === 0 ? pos : cols - 1 - pos
        list.push({
          id: step.id,
          title: lt(step.title),
          kind: step.kind,
          status: project.roadmap_progress[step.id] ?? 'upcoming',
          mine: step.actor_role === 'customer',
          x: PAD + col * gap,
          y: TOP + row * ROW,
          row,
          stageStart: stepIndex === 0 ? { index: stageIndex + 1, title: lt(stage.title), tone } : null,
          align: col === 0 ? 'left' : col === cols - 1 ? 'right' : 'center',
          turn: null
        })
      })
    })
    list.forEach((stop, i) => {
      const turnsHere = (list[i + 1] && list[i + 1].row !== stop.row) || (i > 0 && list[i - 1].row !== stop.row)
      if (turnsHere) stop.turn = stop.x > width / 2 ? 'right' : 'left'
    })
    const rows = Math.ceil(list.length / cols)
    return { stops: list, height: TOP + (rows - 1) * ROW + 110, perRow: gap }
  }, [stages, project.roadmap_progress, width])

  // bring the current step into view when the road opens
  const scrolled = useRef(false)
  useEffect(() => {
    if (!focus || scrolled.current || stops.length === 0) return
    scrolled.current = true
    const target = wrap.current?.querySelector('.stop.blocked, .stop.current')
    target?.scrollIntoView({ block: 'center' })
  }, [stops, focus, wrap])

  if (!data) return null
  const travelled = (a: Stop, b: Stop): boolean => a.status === 'done' && b.status !== 'upcoming' && b.status !== 'next'
  // two stage flags in one row share the room between them, so they never cover each other
  const flagRoom = (stop: Stop): number | undefined => {
    const inRow = stops.filter((s) => s.stageStart && s.row === stop.row).sort((a, b) => a.x - b.x)
    const i = inRow.indexOf(stop)
    const other = stop.align === 'right' ? inRow[i - 1] : inRow[i + 1]
    if (!other) return undefined
    const bothInward = stop.align === 'right' || other.align === 'right'
    const room = Math.abs(other.x - stop.x) + (bothInward ? 32 : 0) - 8
    return Math.max(60, bothInward ? room / 2 : room)
  }

  return (
    <div className="road-wrap" ref={wrap} style={{ height }}>
      <svg viewBox={`0 0 ${width || 1} ${height || 1}`} aria-hidden="true">
        {stops.slice(0, -1).map((a, i) => (
          <path key={a.id} d={piece(a, stops[i + 1], width)} fill="none" stroke={travelled(a, stops[i + 1]) ? 'var(--blue)' : 'var(--road)'} strokeWidth="22" strokeLinecap="round" />
        ))}
        {stops.slice(0, -1).map((a, i) => (
          <path key={a.id} d={piece(a, stops[i + 1], width)} fill="none" stroke="#fff" strokeWidth="2" strokeDasharray="7 9" strokeLinecap="round" opacity="0.9" />
        ))}
      </svg>

      {stops.map((stop) =>
        stop.stageStart ? (
          <span
            key={`flag-${stop.id}`}
            className={`flag ${stop.stageStart.tone}`}
            style={{ top: stop.y, maxWidth: flagRoom(stop), ...(stop.align === 'right' ? { right: width - stop.x - 16 } : { left: stop.x - 16 }) }}
            title={stop.stageStart.title}
          >
            <b>{stop.stageStart.index}</b>
            {stop.stageStart.title}
          </span>
        ) : null
      )}

      {stops.map((stop) => {
        const task = primaryTask(project, stop.id)
        const person = task && (stop.status === 'current' || stop.status === 'blocked') ? personOn(data, project, task) : null
        return (
          <button
            key={stop.id}
            className={`stop ${stop.status} ${stop.mine && stop.status !== 'done' ? 'mine' : ''} ${stop.turn ? `turn-${stop.turn}` : ''}`}
            style={{ left: stop.x, top: stop.y, width: stop.turn ? Math.max(80, perRow - 46) : Math.max(88, perRow - 8) }}
            onClick={() => task && nav.openTask(task.id)}
            aria-label={`${stop.title}: ${t(`customer.roadmap.legend.${stop.status}`)}`}
          >
            <span className="node">
              <span className="dot">
                {stop.status === 'done' ? <Icon name="check" size={20} /> : stop.status === 'blocked' ? '!' : <Icon name={stop.kind} size={19} />}
              </span>
              {person && (
                <span className="stop-who">
                  <Avatar id={person.id} name={person.name} size={24} />
                </span>
              )}
            </span>
            <span className="label">{stop.title}</span>
          </button>
        )
      })}
    </div>
  )
}
