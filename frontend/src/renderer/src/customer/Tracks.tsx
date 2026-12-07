// Small pieces shared by the home screen and the roadmap: who is on a task,
// the coloured progress strip of a track, and the one line that says where a track is.
import type { ReactNode } from 'react'
import type { Project, RoadmapStatus, Task, WorkflowData } from '@shared/types'
import { lt, t } from '@shared/strings'
import { memberById, partnerById, type TrackSummary } from '@shared/engine/selectors'

export interface Person {
  id: string
  name: string
  role: string
  /** shown under the name, for example "Father" or "Labour" */
  sub: string
}

/** The person a task is with right now, or null when no one is assigned yet. */
export function personOn(data: WorkflowData, project: Project, task: Task): Person | null {
  if (task.actor_role === 'customer') {
    const member = memberById(data, task.delegate?.to)
    if (member) return { id: member.id, name: member.name, role: 'family', sub: member.relation }
    const customer = data.customers.find((c) => c.id === project.customer_id)
    return customer ? { id: customer.id, name: customer.name, role: 'customer', sub: t('role.customer') } : null
  }
  const partner = partnerById(data, task.who.assignee_id)
  return partner ? { id: partner.id, name: partner.name, role: partner.role, sub: t(`role.${partner.role}`) } : null
}

/** One small bar per step, coloured by its state. Shows a whole track at a glance. */
export function Segments({ statuses }: { statuses: RoadmapStatus[] }): ReactNode {
  return (
    <span className="segments" aria-hidden="true">
      {statuses.map((s, i) => (
        <i key={i} className={s} />
      ))}
    </span>
  )
}

/** "Now: Foundation work", "Needs attention: …", "Next: …" or "All done". */
export function trackLine(track: TrackSummary): { text: string; tone: 'blocked' | 'current' | 'next' | 'done' } {
  if (track.finished) return { text: t('customer.tracks.all_done'), tone: 'done' }
  if (track.blocked) return { text: t('customer.tracks.attention', { title: lt(track.active[0].title) }), tone: 'blocked' }
  if (track.active.length > 0) {
    const more = track.active.length - 1
    return { text: t(more > 0 ? 'customer.tracks.now_more' : 'customer.tracks.now', { title: lt(track.active[0].title), n: more }), tone: 'current' }
  }
  if (track.next) return { text: t('customer.tracks.next', { title: lt(track.next.title) }), tone: 'next' }
  return { text: t('customer.tracks.later'), tone: 'next' }
}
