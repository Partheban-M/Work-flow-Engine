import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { Language, Project, Task } from '@shared/types'
import { label, lt, t } from '@shared/strings'
import { understand } from '@shared/voice'
import { addonPartners, customerNextKey, journeyFor, memberById, nextFree, openIssues, waitingFor, type Viewer } from '@shared/engine/selectors'
import { allSteps } from '@shared/engine/util'
import { useStore } from '../store'
import { Field, Photo, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Art, PictureTiles, Swatch, seedOf } from '@ui/art'
import { Avatar, NoAvatar } from '@ui/people'
import { Missing, VoiceBar, VoiceNote } from '@ui/voice'
import { ago, dueLabel, slotLabel } from '@ui/format'
import type { Nav } from './App'
import { personOn } from './Tracks'
import { CatalogueSheet, filtersFromVoice, loadLibrary, type CatalogueStart } from './Catalogue'
import { DelegateSheet } from './Family'
import { BackendTaskFacts, ExpenseForm, otherRoleText, stateText } from '@ui/Backend'

const ACTION_LABEL: Record<string, string> = {
  approval: 'customer.todo.approve',
  payment: 'customer.todo.pay',
  document: 'customer.todo.share',
  choice: 'customer.todo.choose',
  work: 'customer.todo.mark_done'
}

/** Everything about one step: who, when, where, through what, and the tick-off action if it is the customer's. */
export function TaskSheet({ project, task, viewer, language, nav, onClose }: { project: Project; task: Task; viewer: Viewer; language: Language; nav: Nav; onClose: () => void }): ReactNode {
  const { data, dispatch, now } = useStore()
  const draft = project.drafts.find((d) => d.kind === 'todo' && d.ref.task_id === task.id && d.by === viewer.id)
  const [choice, setChoice] = useState(draft?.values.choice ?? '')
  const [note, setNote] = useState(draft?.values.note ?? '')
  const [voice, setVoice] = useState(draft?.values.voice ?? '')
  const [heard, setHeard] = useState(draft?.transcript ?? '')
  const [busy, setBusy] = useState(false)
  const [catalogue, setCatalogue] = useState<CatalogueStart | null>(null)
  const [delegating, setDelegating] = useState(false)
  const finished = useRef(false)
  const sending = useRef(false)
  // the newest values, for the reminder that is saved when the sheet closes
  const latest = useRef({ choice, note, voice, heard, handedOver: false })
  latest.current = { choice, note, voice, heard, handedOver: !viewer.member && !!task.delegate }

  const journey = data ? journeyFor(data, project) : undefined
  const step = journey ? allSteps(journey).find((s) => s.id === task.step_id) : undefined
  const mine = task.actor_role === 'customer'
  const handedTo = data ? memberById(data, task.delegate?.to) : undefined
  const allowed = !viewer.member || task.delegate?.to === viewer.member.id
  const integrated = !!data?.meta.backend
  // integrated mode: a to-do the customer already started can still be finished
  const canAct = mine && (task.state === 'ready' || (integrated && task.state === 'in_progress')) && allowed
  // integrated mode: the service finishes this to-do only after an approval
  const needsApproval = integrated && !!task.backend?.approval_required
  const choices = (step?.options ?? []).map((o) => lt(o))
  const needsChoice = task.kind === 'choice' && choices.length > 0

  // Closing with something said or typed but not finished leaves a reminder on the home screen.
  useEffect(() => {
    return () => {
      const v = latest.current
      // reminders for unfinished input are not kept by the workflow service
      if (finished.current || !canAct || v.handedOver || integrated) return
      const dirty = v.note.trim() !== '' || v.heard.trim() !== '' || v.choice !== ''
      if (!dirty) return
      const missing = needsChoice && !v.choice ? ['choice'] : ['confirm']
      void dispatch({
        type: 'draft.save',
        project_id: project.id,
        draft: { kind: 'todo', by: viewer.id, ref: { task_id: task.id }, values: { choice: v.choice, note: v.note, voice: v.voice }, missing, transcript: v.heard }
      })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (!data) return null

  const stageIndex = journey ? journey.stages.findIndex((s) => s.id === task.stage_id) : -1
  const person = personOn(data, project, task)
  const issues = openIssues(project, task.id)
  const due = dueLabel(task.when.due, now)
  const title = lt(task.title)
  const status = project.roadmap_progress[task.step_id] ?? 'upcoming'
  const waits = waitingFor(data, project, task)
  const addons = task.state === 'done' || task.state === 'cancelled' ? [] : addonPartners(data, step)
  const visits = project.appointments.filter((a) => a.step_id === task.step_id && a.state !== 'cancelled' && a.state !== 'declined')
  const saved = project.shortlists[task.step_id] ?? []
  const canDelegate = canAct && !integrated && !viewer.member && task.kind !== 'payment' && task.kind !== 'approval'
  const when = task.when.start && task.when.end ? slotLabel(task.when.start, task.when.end, now) : task.when.due ? due.text : t('customer.roadmap.not_scheduled')

  async function complete(): Promise<void> {
    // a second tap before the screen redraws must not send the action twice
    if (finished.current || sending.current) return
    sending.current = true
    setBusy(true)
    const result = await dispatch(
      { type: 'todo.complete', project_id: project.id, task_id: task.id, choice: choice || undefined, note: note || undefined, voice: voice || undefined, by: viewer.id },
      t(needsApproval ? 'backend.todo.submitted' : 'customer.todo.done', { title })
    )
    sending.current = false
    setBusy(false)
    if (result.ok) {
      finished.current = true
      onClose()
    }
  }

  /** Voice: a choice by name, filters for the big catalogue, or a spoken note. */
  async function onVoice(text: string, path: string): Promise<void> {
    setHeard(text)
    setVoice(path)
    if (task.kind !== 'choice') {
      setNote(text)
      return
    }
    const found = understand(text, [{ key: 'choice', kind: 'option', options: (step?.options ?? []).map((o) => ({ value: lt(o), words: o.words })) }]).values.choice
    if (typeof found === 'string') setChoice(found)
    if (step?.library) {
      const filters = filtersFromVoice(text, await loadLibrary(), step.library)
      if (Object.keys(filters).length > 0) setCatalogue(filters)
    }
  }

  if (catalogue && step) {
    return (
      <CatalogueSheet
        project={project}
        task={task}
        step={step}
        viewer={viewer}
        language={language}
        start={catalogue}
        onClose={() => setCatalogue(null)}
        onChosen={() => {
          finished.current = true
          onClose()
        }}
      />
    )
  }
  if (delegating) return <DelegateSheet project={project} task={task} viewer={viewer} language={language} onClose={() => setDelegating(false)} />

  return (
    <Sheet title={title} onClose={onClose}>
      <div className="row wrap" style={{ gap: 6 }}>
        <Art name={task.kind} size={34} />
        <span className={`chip ${task.rework_of ? 'blocked' : status}`}>{stateText(task.state, integrated)}</span>
        {task.state !== 'done' && task.when.due && <span className={`chip ${due.tone}`}>{due.text}</span>}
        <span className="chip">{t(`kind.${task.kind}`)}</span>
      </div>

      {issues.map((issue) => (
        <div key={issue.id} className="banner">
          <Icon name="alert" />
          <div className="stack tight">
            <div className="strong">{issue.message}</div>
            <div>{t(customerNextKey(project, issue))}</div>
          </div>
        </div>
      ))}

      {mine && handedTo && task.state === 'ready' && (
        <div className="banner info">
          <Avatar id={handedTo.id} name={handedTo.name} role="family" size={44} />
          <div className="stack tight grow">
            <div className="strong">
              {viewer.member ? t('customer.family.asked_you', { name: viewer.customer.name.split(' ')[0] }) : t('customer.family.you_asked', { name: handedTo.name, relation: handedTo.relation })}
            </div>
            {task.delegate?.note && <div>“{task.delegate.note}”</div>}
            {!viewer.member && (
              <button className="btn outline sm" style={{ alignSelf: 'flex-start' }} onClick={() => void dispatch({ type: 'todo.delegate', project_id: project.id, task_id: task.id, member_id: null }, t('customer.family.taken_back'))}>
                <Icon name="undo" size={18} />
                {t('customer.family.take_back')}
              </button>
            )}
          </div>
        </div>
      )}

      {mine && task.state === 'ready' && !allowed && <p className="small">{t('customer.family.only_owner', { name: viewer.customer.name.split(' ')[0] })}</p>}

      {canAct && (
        <div className="stack">
          <p>{needsApproval ? t('backend.todo.explain_approval') : integrated && task.kind === 'document' ? t('backend.todo.explain_document') : t(`customer.todo.explain.${task.kind}`)}</p>
          {task.kind === 'payment' && (
            <dl className="facts">
              <dt>{t('customer.todo.amount')}</dt>
              <dd>{t('customer.todo.amount_empty')}</dd>
            </dl>
          )}

          {(task.kind === 'choice' || task.kind === 'document') && (
            <VoiceBar language={language} hint={integrated ? t('backend.todo.voice_hint') : t(`customer.todo.voice_hint.${task.kind}`)} onResult={(text, path) => void onVoice(text, path)} />
          )}
          {heard && needsChoice && !choice && <Missing keys={['choice']} />}

          {needsChoice && (
            <PictureTiles
              options={choices}
              value={choice}
              onChange={setChoice}
              labelOf={(c) => c}
              artOf={(c) => step?.options?.find((o) => lt(o) === c)?.art ?? ''}
              columns={2}
            />
          )}

          {step?.library && (
            <div className="card stack library-card">
              <div className="row">
                <span className="art teal" style={{ width: 46, height: 46 }}><Icon name="layers" size={26} /></span>
                <div className="grow stack tight" style={{ gap: 2 }}>
                  <span className="strong">{t('customer.catalogue.title')}</span>
                  <span className="small">{t('customer.catalogue.hint')}</span>
                </div>
              </div>
              {saved.length > 0 && (
                <div className="saved-row">
                  {saved.map((item) => (
                    <button key={item.id} className="saved-chip" onClick={() => setCatalogue({})} aria-label={item.name}>
                      <Swatch pattern={item.pattern} colour_hex={item.colour_hex} seed={seedOf(item.id)} size={48} />
                    </button>
                  ))}
                  <span className="small">{t('customer.catalogue.saved', { n: saved.length })}</span>
                </div>
              )}
              <button className="btn outline block" onClick={() => setCatalogue(choice && step.library === 'flooring' ? { type: choice } : {})}>
                <Icon name="search" size={20} />
                {t('customer.catalogue.browse')}
              </button>
            </div>
          )}

          {(task.kind === 'document' || integrated) && (
            <Field label={t('customer.todo.note')}>
              <input className="input" value={note} onChange={(e) => setNote(e.target.value)} />
            </Field>
          )}

          <button className="btn primary block" disabled={busy || (needsChoice && !choice)} onClick={() => void complete()}>
            <Icon name="check" />
            {t(needsApproval ? 'backend.todo.submit' : (ACTION_LABEL[task.kind] ?? 'customer.todo.approve'))}
          </button>

          {canDelegate && !handedTo && (
            <button className="btn outline block" onClick={() => setDelegating(true)}>
              <Icon name="users" size={20} />
              {t('customer.family.ask_button')}
            </button>
          )}
        </div>
      )}

      {integrated && <BackendTaskFacts task={task} />}
      {integrated && !viewer.member && <ExpenseForm project={project} task={task} by={viewer.id} />}

      <div className="who-card">
        {person ? <Avatar id={person.id} name={person.name} role={person.role} size={52} /> : <NoAvatar size={52} />}
        <div className="grow">
          <div className="strong">{person ? (person.role === 'customer' && !viewer.member ? t('customer.home.you') : person.name) : task.backend ? t('backend.task.role_does_it', { role: otherRoleText(task) }) : t('customer.roadmap.not_assigned')}</div>
          <div className="small">{person ? person.sub : task.backend ? t('backend.task.no_person') : t(`role.${task.actor_role}`)}</div>
        </div>
      </div>
      <div className="fact-rows">
        <div><Icon name="clock" size={22} /><span>{when}</span></div>
        <div><Icon name="pin" size={22} /><span>{task.where || project.site.address}</span></div>
        <div>{task.medium ? <Art name={task.medium} size={24} /> : <Icon name="chat" size={22} />}<span>{task.medium ? t(`medium.${task.medium}`) : t('common.not_set')}</span></div>
      </div>

      {waits.length > 0 && (
        <div className="stack tight">
          <h3 className="small strong">{t('customer.roadmap.waiting_for')}</h3>
          {waits.map(({ step: s, track }) => (
            <div key={s.id} className="row" style={{ gap: 8 }}>
              {track && <Art name={track.art} size={28} />}
              <span>{lt(s.title)}</span>
            </div>
          ))}
        </div>
      )}

      {(addons.length > 0 || visits.length > 0) && (
        <div className="addon stack">
          <div className="row" style={{ gap: 8 }}>
            <span className="chip next">{t('customer.addon.tag')}</span>
            <h3 className="subtitle grow">{t('customer.addon.title')}</h3>
          </div>
          <p className="small">{t('customer.addon.hint')}</p>
          {visits.map((a) => {
            const partner = data.partners.find((p) => p.id === a.partner_id)
            return (
              <div key={a.id} className="row">
                {partner ? <Avatar id={partner.id} name={partner.name} role={partner.role} size={40} /> : <NoAvatar size={40} />}
                <span className="grow">
                  <span className="strong" style={{ display: 'block' }}>{partner?.name}</span>
                  <span className="small">{slotLabel(a.start, a.end, now)}</span>
                </span>
                <span className={`chip ${a.state === 'accepted' ? 'done' : 'soon'}`}>{t(`customer.appointment.${a.state}`)}</span>
              </div>
            )
          })}
          {addons.map((partner) => {
            const slot = nextFree(data, partner.id, now.toISOString())
            return (
              <div key={partner.id} className="row">
                <Avatar id={partner.id} name={partner.name} role={partner.role} size={46} />
                <span className="grow">
                  <span className="strong" style={{ display: 'block' }}>{partner.name}</span>
                  <span className="small">
                    {partner.role === 'architect' ? t('role.architect') : label('category', partner.category)}
                    {slot ? `, ${t('customer.vendors.next_free', { slot: slotLabel(slot.start, slot.end, now, true) })}` : ''}
                  </span>
                </span>
                <button
                  className="btn sm"
                  disabled={!slot}
                  onClick={() => {
                    onClose()
                    nav.book({ partnerId: partner.id, stepId: task.step_id, purpose: t('customer.addon.purpose', { title }) })
                  }}
                >
                  <Icon name="calendar" size={18} />
                  {t('customer.addon.book')}
                </button>
              </div>
            )
          })}
        </div>
      )}

      {task.result?.item && (
        <div className="row">
          <Swatch pattern={task.result.item.pattern} colour_hex={task.result.item.colour_hex} seed={seedOf(task.result.item.id)} size={64} />
          <div>
            <div className="strong">{task.result.item.name}</div>
            <div className="small">{[task.result.item.type, task.result.item.colour, task.result.item.finish, task.result.item.size].filter(Boolean).join(', ')}</div>
          </div>
        </div>
      )}
      {task.result?.choice && !task.result.item && <p className="strong">{task.result.choice}</p>}
      {task.result?.checklist && (
        <ul className="timeline">
          {task.result.checklist.map((c) => (
            <li key={c.item} style={{ borderColor: c.pass ? 'var(--green)' : 'var(--red)' }}>
              {c.item}
            </li>
          ))}
        </ul>
      )}
      {task.result?.note && <p>{task.result.note}</p>}
      {task.result?.voice && <VoiceNote path={task.result.voice} />}
      {task.result?.photo && <Photo path={task.result.photo} />}

      {task.history.length > 0 && (
        <div className="stack tight">
          <h3 className="small strong">{t('customer.roadmap.history')}</h3>
          <ul className="timeline">
            {task.history.slice(-4).reverse().map((h, i) => (
              <li key={i}>
                <span className="strong">{stateText(h.to, integrated)}</span>, {ago(h.at, now)}
                {/* integrated mode: the service's own event codes (CREATED, UNLOCKED) are not notes from a person */}
                {h.note && !(integrated && /^[A-Z][A-Z_]*$/.test(h.note)) ? <div>{h.note}</div> : null}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="row wrap" style={{ gap: 6 }}>
        {journey && stageIndex >= 0 && <span className="tiny">{lt(journey.stages[stageIndex].title)}</span>}
        {!integrated && <span className="chip demo">{t('common.demo_tag')}</span>}
      </div>
    </Sheet>
  )
}
