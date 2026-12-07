import { useState, type ReactNode } from 'react'
import type { Decision, Issue, Partner, Project } from '@shared/types'
import { label, lt, t } from '@shared/strings'
import { decide } from '@shared/engine/decide'
import { eligiblePartners } from '@shared/engine/rules'
import { addDays, atTime, sameDay } from '@shared/engine/util'
import { assignable, customerOf, freeSlots, inHand, partnerById, stepFor, unread, type TaskRef } from '@shared/engine/selectors'
import { useStore } from '../store'
import { Empty, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { UpdatesSheet } from '@ui/Updates'
import { dayName, dueLabel, slotLabel, timeRange } from '@ui/format'
import { ROLE_ICON } from './Welcome'

/**
 * Coordinator: sees what is ready, sees who is free, and assigns.
 * Every assignment is a decision that the engine validates, so nobody can be
 * assigned outside their free time and no time can be booked twice.
 */
export function Assign({ partner }: { partner: Partner }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [choosing, setChoosing] = useState<TaskRef | null>(null)
  const [updates, setUpdates] = useState(false)
  if (!data) return null

  const nowIso = now.toISOString()
  const ready = assignable(data)
  const withPartners = inHand(data)
  const problems = data.projects.flatMap((project) => project.issues.filter((i) => !i.resolved).map((issue) => ({ project, issue })))
  const news = unread(data, 'partner', partner.id).length
  const others = data.partners.filter((p) => p.role !== 'coordinator' && p.onboarded)

  const apply = (project: Project, decision: Decision, name: string): void =>
    void dispatch({ type: 'decision.apply', project_id: project.id, decision, by: partner.id }, t('partner.assign.assigned_toast', { name }))

  const moveDue = (project: Project, taskId: string, due: string | null): void => {
    const from = due && new Date(due) > now ? due : nowIso
    void dispatch({ type: 'task.reschedule', project_id: project.id, task_id: taskId, by: partner.id, due: atTime(addDays(from, 2), 18) }, t('partner.assign.moved_toast'))
  }

  function problemActions(project: Project, issue: Issue): ReactNode {
    const task = project.tasks.find((x) => x.id === issue.task_id)
    if (!task) return null
    if (issue.type === 'missed_deadline' || issue.type === 'no_one_free') {
      return <button className="btn outline sm" onClick={() => moveDue(project, task.id, task.when.due)}>{t('partner.assign.move_due')}</button>
    }
    const reworkOpen = project.tasks.some((x) => x.rework_of && x.state !== 'done' && x.state !== 'cancelled')
    if (issue.type === 'failed_inspection' && task.state === 'blocked' && !reworkOpen) {
      return (
        <button className="btn outline sm" onClick={() => void dispatch({ type: 'task.unblock', project_id: project.id, task_id: task.id, by: partner.id }, t('partner.assign.unblocked_toast'))}>
          {t('partner.assign.unblock')}
        </button>
      )
    }
    return null
  }

  return (
    <div className="page wide">
      <header className="head">
        <div className="stack tight grow">
          <span className="small">{partner.name}, {t(`role.${partner.role}`)}</span>
          <h1 className="display">{t('partner.assign.title')}</h1>
        </div>
        <button className="icon-btn" aria-label={t('updates.title')} onClick={() => setUpdates(true)}>
          <Icon name="bell" />
          {news > 0 && <span className="badge">{news}</span>}
        </button>
      </header>

      <div className="two-col">
        <div className="stack" style={{ gap: 20 }}>
          {problems.length > 0 && (
            <section>
              <div className="section-head"><h2>{t('partner.assign.problems')}</h2><span className="count">{problems.length}</span></div>
              <div className="stack">
                {problems.map(({ project, issue }) => (
                  <div key={issue.id} className="banner">
                    <Icon name="alert" />
                    <div className="stack tight grow">
                      <div className="strong">{issue.message}</div>
                      <div className="small" style={{ color: 'inherit' }}>{customerOf(data, project)}</div>
                      <div>{t('customer.home.next_label', { text: issue.next_step })}</div>
                      <div>{problemActions(project, issue)}</div>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section>
            <div className="section-head"><h2>{t('partner.assign.ready')}</h2><span className="count">{ready.length}</span></div>
            {ready.length === 0 ? (
              <div className="card"><Empty icon="check" title={t('partner.assign.ready_empty')} hint={t('partner.assign.ready_empty_hint')} /></div>
            ) : (
              <div className="stack">
                {ready.map((ref) => {
                  const { project, task } = ref
                  const step = stepFor(data, project, task)
                  const decision = decide({ data, project_id: project.id, task_id: task.id, now: nowIso })
                  const suggested = decision.action === 'assign' ? partnerById(data, decision.assignee) : undefined
                  const due = dueLabel(task.when.due, now)
                  const skill = step?.skill ? label('skill', step.skill) : step?.category ? label('category', step.category) : ''
                  return (
                    <article key={task.id} className={`job ${task.state === 'rework' ? 'problem' : ''}`}>
                      <div className="job-head">
                        <span className={`tile ${task.state === 'rework' ? 'alert' : ''}`}><Icon name={task.kind} /></span>
                        <div className="grow stack tight" style={{ gap: 4 }}>
                          <h3 className="subtitle">{lt(task.title)}</h3>
                          <span className="small">{customerOf(data, project)}</span>
                          <span className="row wrap" style={{ gap: 6 }}>
                            <span className="chip next">
                              {skill ? t('partner.assign.needs_skill', { role: t(`role.${task.actor_role}`), skill }) : t('partner.assign.needs', { role: t(`role.${task.actor_role}`) })}
                            </span>
                            <span className={`chip ${due.tone}`}>{due.text}</span>
                          </span>
                        </div>
                      </div>

                      {suggested && decision.when?.start && decision.when.end ? (
                        <>
                          <div className="banner info">
                            <Icon name="spark" />
                            <div className="stack tight">
                              <div className="strong">{t('partner.assign.suggested', { name: suggested.name, slot: slotLabel(decision.when.start, decision.when.end, now, true) })}</div>
                              <div>{decision.reason}</div>
                            </div>
                          </div>
                          <div className="job-actions">
                            <button className="btn outline" onClick={() => setChoosing(ref)}>{t('partner.assign.choose')}</button>
                            <button className="btn primary" onClick={() => apply(project, decision, suggested.name)}>
                              <Icon name="check" size={20} />
                              {t('partner.assign.assign_suggested', { name: suggested.name.split(' ')[0] })}
                            </button>
                          </div>
                        </>
                      ) : (
                        <>
                          <div className="banner warn">
                            <Icon name="clock" />
                            <div className="stack tight">
                              <div className="strong">{t('partner.assign.nobody')}</div>
                              <div>{t('partner.assign.nobody_next')}</div>
                            </div>
                          </div>
                          <div className="job-actions">
                            <button className="btn outline" onClick={() => setChoosing(ref)}>{t('partner.assign.choose_first')}</button>
                            <button className="btn outline" onClick={() => moveDue(project, task.id, task.when.due)}>{t('partner.assign.move_due')}</button>
                          </div>
                        </>
                      )}
                    </article>
                  )
                })}
              </div>
            )}
          </section>
        </div>

        <div className="stack" style={{ gap: 20 }}>
          <section>
            <div className="section-head"><h2>{t('partner.assign.free_board')}</h2></div>
            <div className="list">
              {others.map((p) => {
                const slots = freeSlots(data, p.id, nowIso)
                const today = slots.filter((s) => sameDay(s.start, nowIso)).length
                return (
                  <div key={p.id} className="item">
                    <span className="tile quiet"><Icon name={ROLE_ICON[p.role]} /></span>
                    <span className="grow stack tight" style={{ gap: 2 }}>
                      <span className="item-title">{p.name}</span>
                      <span className="small">{t(`role.${p.role}`)}</span>
                      <span className="small">{slots[0] ? t('partner.assign.next_free', { slot: slotLabel(slots[0].start, slots[0].end, now, true) }) : t('partner.assign.no_free')}</span>
                    </span>
                    <span className={`chip ${today > 0 ? 'done' : slots.length === 0 ? 'blocked' : ''}`}>{t('partner.assign.free_today', { n: today })}</span>
                  </div>
                )
              })}
            </div>
          </section>

          <section>
            <div className="section-head"><h2>{t('partner.assign.in_hand')}</h2><span className="count">{withPartners.length}</span></div>
            {withPartners.length === 0 ? (
              <p className="small">{t('partner.assign.in_hand_empty')}</p>
            ) : (
              <div className="list">
                {withPartners.map(({ project, task }) => (
                  <div key={task.id} className="item">
                    <span className="grow stack tight" style={{ gap: 2 }}>
                      <span className="item-title">{lt(task.title)}</span>
                      <span className="small">
                        {partnerById(data, task.who.assignee_id)?.name}
                        {task.when.start && task.when.end ? `, ${slotLabel(task.when.start, task.when.end, now, true)}` : ''}
                      </span>
                      <span className="tiny">{customerOf(data, project)}</span>
                    </span>
                    <span className={`chip ${task.state === 'in_progress' ? 'current' : task.state === 'assigned' ? 'soon' : ''}`}>{t(`state.${task.state}`)}</span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>

      {choosing && (
        <ChooseSheet
          target={choosing}
          onClose={() => setChoosing(null)}
          onAssign={(decision, name) => {
            apply(choosing.project, decision, name)
            setChoosing(null)
          }}
        />
      )}
      {updates && <UpdatesSheet kind="partner" id={partner.id} onClose={() => setUpdates(false)} />}
    </div>
  )
}

/** Pick the person and the time by hand. Only free times are offered. */
function ChooseSheet({ target, onClose, onAssign }: { target: TaskRef; onClose: () => void; onAssign: (decision: Decision, name: string) => void }): ReactNode {
  const { data, now } = useStore()
  const [picked, setPicked] = useState<{ partnerId: string; slotId: string } | null>(null)
  if (!data) return null
  const { project, task } = target
  const step = stepFor(data, project, task) ?? { actor_role: task.actor_role }
  const people = eligiblePartners(data, step)
  const nowIso = now.toISOString()

  function assign(): void {
    if (!picked) return
    const person = people.find((p) => p.id === picked.partnerId)
    const slot = data?.availability.find((s) => s.id === picked.slotId)
    if (!person || !slot) return
    onAssign(
      {
        action: 'assign',
        step: task.step_id,
        task_id: task.id,
        assignee: person.id,
        when: { start: slot.start, end: slot.end, slot_id: slot.id },
        where: project.site.address,
        medium: person.contact_medium,
        reason: t('partner.assign.manual_reason')
      },
      person.name
    )
  }

  return (
    <Sheet title={t('partner.assign.choose_title')} onClose={onClose}>
      <p className="strong">{lt(task.title)}</p>
      {people.length === 0 && (
        <div className="banner warn"><Icon name="people" /><div>{t('partner.assign.nobody_listed')}</div></div>
      )}
      {people.map((person) => {
        const slots = freeSlots(data, person.id, nowIso).slice(0, 8)
        return (
          <div key={person.id} className="stack tight">
            <div className="row">
              <span className="tile quiet"><Icon name={ROLE_ICON[person.role]} /></span>
              <span className="grow">
                <span className="item-title" style={{ display: 'block' }}>{person.name}</span>
                <span className="small">{t(`medium.${person.contact_medium}`)}</span>
              </span>
            </div>
            {slots.length === 0 ? (
              <span className="chip blocked" style={{ alignSelf: 'flex-start' }}>{t('partner.assign.no_free')}</span>
            ) : (
              <div className="slots">
                {slots.map((s) => (
                  <button key={s.id} className="pick" aria-pressed={picked?.slotId === s.id} onClick={() => setPicked({ partnerId: person.id, slotId: s.id })}>
                    {dayName(s.start, now)}, {timeRange(s.start, s.end)}
                  </button>
                ))}
              </div>
            )}
          </div>
        )
      })}
      <button className="btn primary block" style={{ position: 'sticky', bottom: 0 }} disabled={!picked} onClick={assign}>
        {t('partner.assign.assign')}
      </button>
    </Sheet>
  )
}
