// My Journey as a map: an illustrated town with one winding route from the plot
// (bottom) to the keys (top). Each stage is a stop on the route: green behind
// you, the blue pin where the house is now, amber where work is held up, grey
// ahead. A card on top says what comes next; a card at the bottom says when the
// house will be ready. Tap a stop to open that stage.
import { useEffect, useRef, type ReactNode } from 'react'
import type { Project } from '@shared/types'
import { lt, t } from '@shared/strings'
import { homeSummary, journeyFor } from '@shared/engine/selectors'
import { stageTimeline, type StageInfo } from '@shared/engine/journey'
import { useStore } from '../store'
import { Icon } from '@ui/icons'
import { monthFmt, stageEmoji } from './look'

const W = 360 // drawing width; everything scales to the real width
const ROW = 90 // height between two stops
const TOP = 220 // room above the last stop, under the "next" card
const BOTTOM = 210 // room below the first stop, above the summary card
const LEFT_X = 92
const RIGHT_X = 268

interface MapStop {
  stage: StageInfo
  x: number
  y: number
  /** a held-up or late step to show under the stop */
  warn: string | null
}

/** Smooth S-bend between two points, leaving and arriving vertically. */
function bend(a: { x: number; y: number }, b: { x: number; y: number }): string {
  const mid = (a.y + b.y) / 2
  return `M${a.x} ${a.y}C${a.x} ${mid} ${b.x} ${mid} ${b.x} ${b.y}`
}

/** The town behind the route: blocks, parks, a pond and two main roads. Same picture every time. */
function Town({ height }: { height: number }): ReactNode {
  const blocks: ReactNode[] = []
  const cols = [-14, 64, 142, 220, 298]
  const rows = Math.ceil(height / 76) + 1
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols.length; c++) {
      const kind = (r * 7 + c * 3) % 11
      const x = cols[c] + (r % 2 ? 8 : 0)
      const y = r * 76 - 10
      if (kind === 4) {
        blocks.push(
          <g key={`${r}-${c}`}>
            <rect x={x} y={y} width={66} height={62} rx={12} fill="#d7eedc" />
            <circle cx={x + 18} cy={y + 20} r={7} fill="#b5e0c0" />
            <circle cx={x + 42} cy={y + 36} r={9} fill="#b5e0c0" />
            <circle cx={x + 24} cy={y + 46} r={5} fill="#b5e0c0" />
          </g>
        )
      } else if (kind === 9) {
        blocks.push(<rect key={`${r}-${c}`} x={x} y={y} width={66} height={62} rx={22} fill="#d4e5fa" />)
      } else {
        const shade = kind % 3 === 0 ? '#e2e9f3' : kind % 3 === 1 ? '#e6ecf5' : '#dfe7f1'
        blocks.push(
          <g key={`${r}-${c}`}>
            <rect x={x} y={y} width={66} height={62} rx={10} fill={shade} />
            <rect x={x + 9} y={y + 10} width={20} height={16} rx={3} fill="#f3f6fb" />
            <rect x={x + 36} y={y + 34} width={20} height={16} rx={3} fill="#f3f6fb" />
          </g>
        )
      }
    }
  }
  return (
    <g aria-hidden="true">
      <rect width={W} height={height} fill="#edf2f8" />
      {blocks}
      <path d={`M0 ${height * 0.32}L${W} ${height * 0.26}`} stroke="#fff" strokeWidth="14" />
      <path d={`M${W * 0.08} 0L${W * 0.2} ${height}`} stroke="#fff" strokeWidth="10" opacity="0.8" />
      <path d={`M0 ${height * 0.7}L${W} ${height * 0.76}`} stroke="#fff" strokeWidth="12" />
    </g>
  )
}

/** A strip of the town with a bit of route, shown behind the top of a stage screen. */
export function MapPeek(): ReactNode {
  const route = 'M30 150C70 96 140 132 182 78S300 40 336 -4'
  return (
    <svg className="map-peek" viewBox="0 0 360 150" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <Town height={150} />
      <path d={route} fill="none" stroke="#fff" strokeWidth="16" strokeLinecap="round" />
      <path d={route} fill="none" stroke="#1d61e7" strokeWidth="7" strokeLinecap="round" />
    </svg>
  )
}

export function JourneyMap({ project, trackId, onOpen, onList }: { project: Project; trackId: string; onOpen: (stageId: string) => void; onList: () => void }): ReactNode {
  const { data, now } = useStore()
  const scroller = useRef<HTMLDivElement>(null)
  const stages = data ? stageTimeline(data, project).filter((s) => s.track_id === trackId) : []
  const n = stages.length
  const height = TOP + BOTTOM + Math.max(0, n - 1) * ROW
  const hereIndex = stages.findIndex((s) => s.status === 'current' || s.status === 'blocked')

  // open the map with the current stop in the middle
  useEffect(() => {
    const el = scroller.current
    if (!el || n === 0) return
    const i = hereIndex >= 0 ? hereIndex : stages.findIndex((s) => s.status !== 'done')
    const y = height - BOTTOM - Math.max(0, i) * ROW
    const scale = el.clientWidth / W
    el.scrollTop = y * scale - el.clientHeight / 2
    // only when the map opens or the track changes
  }, [trackId, n])

  if (!data || n === 0) return null
  const journey = journeyFor(data, project)
  const summary = homeSummary(project)

  const stops: MapStop[] = stages.map((stage, i) => {
    const tasks = project.tasks.filter((x) => x.stage_id === stage.id && x.state !== 'cancelled')
    const stuck = tasks.find((x) => x.state === 'rework') ?? tasks.find((x) => x.state === 'blocked')
    const late = tasks.find((x) => x.state !== 'done' && x.when.due && new Date(x.when.due) < now && !(x.kind === 'payment' && x.state === 'awaiting_review'))
    const warn = stage.status === 'blocked' ? t('customer.journey.map.waiting', { title: lt((stuck ?? tasks.find((x) => x.state !== 'done'))?.title) }) : late && stage.status !== 'done' ? t('customer.home.action.delay', { title: lt(late.title) }) : null
    return { stage, x: i % 2 === 0 ? LEFT_X : RIGHT_X, y: height - BOTTOM - i * ROW, warn }
  })
  const start = { x: W / 2, y: height - BOTTOM + 78 }
  const keys = { x: W / 2, y: TOP - 78 }
  const points = [start, ...stops, keys]
  const allDone = stages.every((s) => s.status === 'done')
  // the route is green up to where the house is, blue into it, grey after it
  // (a later stage can already be under way, like an early approval; it gets a small "under way" tag)
  const tone = (k: number): 'done' | 'now' | 'ahead' => {
    if (k >= n) return allDone ? 'done' : 'ahead'
    if (hereIndex >= 0 && k > hereIndex) return 'ahead'
    return stages[k].status === 'done' ? 'done' : 'now'
  }
  const lookOf = (stage: StageInfo, i: number): 'done' | 'current' | 'started' | 'upcoming' =>
    stage.status === 'done' ? 'done' : i === hereIndex ? 'current' : stage.status === 'upcoming' ? 'upcoming' : 'started'

  // what comes next: the stage after the one the house is at, and what has to finish first
  const here = hereIndex >= 0 ? stages[hereIndex] : undefined
  const next = hereIndex >= 0 ? stages[hereIndex + 1] : stages.find((s) => s.status !== 'done')
  const steps = journey?.stages.find((s) => s.id === here?.id)?.steps ?? []
  const lastOpen = [...steps].reverse().find((s) => (project.roadmap_progress[s.id] ?? 'upcoming') !== 'done')
  const left = stages.filter((s) => s.status !== 'done').length
  const percent = summary.percent
  const readyBy = summary.handover ? monthFmt.format(new Date(summary.handover)) : null

  return (
    <div className="jmap" data-journey-map>
      <div className="jmap-scroll" ref={scroller}>
        <div className="jmap-canvas" style={{ aspectRatio: `${W} / ${height}` }}>
          <svg viewBox={`0 0 ${W} ${height}`} role="img" aria-label={t('customer.journey.map.label')}>
            <Town height={height} />
            {points.slice(0, -1).map((a, k) => (
              <path key={`c${k}`} d={bend(a, points[k + 1])} fill="none" stroke="#fff" strokeWidth="17" strokeLinecap="round" />
            ))}
            {points.slice(0, -1).map((a, k) => {
              const look = tone(k)
              return (
                <path
                  key={`r${k}`}
                  className={`route ${look}`}
                  d={bend(a, points[k + 1])}
                  fill="none"
                  stroke={look === 'done' ? '#16a34a' : look === 'now' ? '#1d61e7' : '#b6c2d3'}
                  strokeWidth="8"
                  strokeLinecap="round"
                  strokeDasharray={look === 'ahead' ? '2 13' : undefined}
                />
              )
            })}
          </svg>

          <span className="jmap-end start" style={{ left: `${(start.x / W) * 100}%`, top: `${(start.y / height) * 100}%` }}>
            <span className="end-dot">🏁</span>
            <span className="end-label">{t('customer.journey.map.start')}</span>
          </span>
          <span className={`jmap-end keys ${allDone ? 'done' : ''}`} style={{ left: `${(keys.x / W) * 100}%`, top: `${(keys.y / height) * 100}%` }}>
            <span className="end-dot">🔑</span>
            <span className="end-label">{t('customer.journey.map.keys')}</span>
          </span>

          {stops.map(({ stage, x, y, warn }, i) => {
            const side = x < W / 2 ? 'right' : 'left'
            const look = lookOf(stage, i)
            const flagged = stage.status === 'blocked' || (warn !== null && look !== 'done')
            return (
              <button
                key={stage.id}
                className={`jstop ${look} ${flagged ? 'flagged' : ''} ${stage.status === 'blocked' ? 'held' : ''} label-${side}`}
                style={{ left: `${(x / W) * 100}%`, top: `${(y / height) * 100}%` }}
                data-map-stage={stage.id}
                aria-label={`${lt(stage.title)}: ${t(`customer.journey.stage_status.${stage.status}`)}`}
                onClick={() => onOpen(stage.id)}
              >
                <span className="pin" aria-hidden="true">
                  {look === 'done' ? <Icon name="check" size={16} /> : look === 'current' ? <Icon name="pin" size={18} /> : flagged ? '!' : stage.index}
                </span>
                <span className="tag">
                  {look === 'current' ? (
                    <>
                      <span className="tag-title">{stageEmoji(stage.id)} {lt(stage.title)}</span>
                      <span className="tag-sub">{t('customer.journey.map.here')}</span>
                    </>
                  ) : (
                    <span className="tag-title">{look === 'done' ? '✓ ' : ''}{lt(stage.title)}</span>
                  )}
                  {look === 'started' && <span className="tag-sub">{t('customer.journey.stage_status.current')}</span>}
                  {warn && look !== 'done' && <span className="tag-warn">⚠️ {warn}</span>}
                </span>
              </button>
            )
          })}
        </div>
      </div>

      <button className="jmap-card top" data-next-card disabled={!next} onClick={() => next && onOpen(next.id)}>
        <span className="icon-tile blue"><Icon name="road" size={22} /></span>
        <span className="grow stack tight" style={{ gap: 1 }}>
          {next ? (
            <>
              <span className="eyebrow">{t('customer.journey.map.next_eyebrow')}</span>
              <span className="strong">{stageEmoji(next.id)} {lt(next.title)}</span>
              <span className="small">{lastOpen ? t('customer.journey.map.after', { title: lt(lastOpen.title) }) : here ? t('customer.journey.map.after_stage', { stage: lt(here.title) }) : ''}</span>
            </>
          ) : (
            <>
              <span className="strong">{t(allDone ? 'customer.journey.map.at_keys' : 'customer.journey.map.after_stage', { stage: here ? lt(here.title) : '' })}</span>
              {allDone && <span className="small">{t('customer.journey.map.at_keys_hint')}</span>}
            </>
          )}
        </span>
        {next && <Icon name="next" size={20} />}
      </button>

      <button className="jmap-card bottom" data-ready-card onClick={onList}>
        <span className="icon-tile green"><Icon name="home" size={22} /></span>
        <span className="grow stack tight" style={{ gap: 1 }}>
          <span className="strong">{readyBy ? t('customer.journey.map.ready_by', { month: readyBy }) : t('customer.journey.map.ready_unknown')}</span>
          <span className="small">{t('customer.journey.map.keys_line', { percent, n: left })}</span>
        </span>
        <Icon name="next" size={20} />
      </button>
    </div>
  )
}
