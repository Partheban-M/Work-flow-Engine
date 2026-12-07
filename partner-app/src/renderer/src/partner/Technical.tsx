import { useState, type ReactNode } from 'react'
import type { ChangeRequest, Drawing, Partner, Project } from '@shared/types'
import { lt, t } from '@shared/strings'
import { customerOf, journeyFor, progress } from '@shared/engine/selectors'
import { useStore } from '../store'
import { Empty, Field, PickOne, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { ago } from '@ui/format'

const DRAWING_STATES: Drawing['status'][] = ['pending', 'draft', 'shared', 'approved']

/** Architect: the technical view of a project. */
export function Technical({ partner }: { partner: Partner }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [projectId, setProjectId] = useState<string | null>(null)
  const [answering, setAnswering] = useState<ChangeRequest | null>(null)
  if (!data) return null
  void partner

  if (data.projects.length === 0) {
    return (
      <div className="page">
        <h1 className="display">{t('partner.project.title')}</h1>
        <div className="card"><Empty icon="blueprint" title={t('partner.project.none')} hint={t('partner.project.none_hint')} /></div>
      </div>
    )
  }
  const project: Project = data.projects.find((p) => p.id === projectId) ?? data.projects[0]
  const customer = data.customers.find((c) => c.id === project.customer_id)
  const prefs = data.preferences[project.customer_id]
  const journey = journeyFor(data, project)
  const { done, total } = progress(project)
  const plot = project.site.plot

  return (
    <div className="page wide">
      <header className="stack tight">
        <h1 className="display">{project.title}</h1>
        <span className="small">{customerOf(data, project)}, {lt(journey?.title)}. {t('customer.home.progress', { done, total })}</span>
        {data.projects.length > 1 && (
          <PickOne options={data.projects.map((p) => p.id)} value={project.id} onChange={setProjectId} labelOf={(id) => customerOf(data, data.projects.find((p) => p.id === id)!)} scroll />
        )}
      </header>

      <div className="two-col">
        <div className="stack" style={{ gap: 20 }}>
          <section className="card stack">
            <h2 className="subtitle">{t('partner.project.requirements')}</h2>
            <dl className="facts">
              <dt>{t('partner.project.location')}</dt>
              <dd>{project.site.address}</dd>
              <dt>{t('partner.project.style')}</dt>
              <dd>{prefs?.style || t('common.not_set')}</dd>
              <dt>{t('partner.project.materials')}</dt>
              <dd>{prefs?.materials.join(', ') || t('common.not_set')}</dd>
              <dt>{t('partner.project.priorities')}</dt>
              <dd>{prefs?.priorities.join(', ') || t('common.not_set')}</dd>
              <dt>{t('partner.project.budget')}</dt>
              <dd>{customer?.budget.amount == null ? t('common.not_set') : `₹ ${customer.budget.amount.toLocaleString('en-IN')} (${customer.budget.label})`}</dd>
            </dl>
          </section>

          <section className="card stack">
            <div className="row" style={{ justifyContent: 'space-between' }}>
              <h2 className="subtitle">{t('partner.project.plot')}</h2>
              <span className="chip demo">{t('common.sample')}</span>
            </div>
            <p className="strong">
              {plot.length_ft && plot.width_ft ? t('partner.project.plot_size', { l: plot.length_ft, w: plot.width_ft, f: plot.facing || '?' }) : t('partner.project.not_measured')}
            </p>
            {project.site.rooms.length > 0 && (
              <table className="table">
                <thead>
                  <tr><th>{t('partner.project.rooms')}</th><th /></tr>
                </thead>
                <tbody>
                  {project.site.rooms.map((room) => (
                    <tr key={room.name}>
                      <td className="strong">{room.name}</td>
                      <td>{room.length_ft && room.width_ft ? t('partner.project.room_size', { l: room.length_ft, w: room.width_ft }) : t('partner.project.not_measured')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <p className="tiny">{t('partner.project.sample_note')}</p>
          </section>

          <section className="card stack">
            <h2 className="subtitle">{t('partner.project.drawings')}</h2>
            {project.drawings.length === 0 && <p className="small">{t('partner.project.no_drawings')}</p>}
            {project.drawings.map((drawing) => (
              <div key={drawing.id} className="stack tight">
                <span className="strong">{drawing.name}</span>
                <PickOne<Drawing['status']>
                  options={DRAWING_STATES}
                  value={drawing.status}
                  onChange={(status) => void dispatch({ type: 'drawing.set_status', project_id: project.id, drawing_id: drawing.id, status })}
                  labelOf={(s) => t(`partner.project.drawing_status.${s}`)}
                  scroll
                />
              </div>
            ))}
          </section>
        </div>

        <div className="stack" style={{ gap: 20 }}>
          <section className="card stack">
            <h2 className="subtitle">{t('partner.project.changes')}</h2>
            {project.change_requests.length === 0 && <p className="small">{t('partner.project.no_changes')}</p>}
            {[...project.change_requests].reverse().map((request) => (
              <div key={request.id} className="stack tight" style={{ paddingBottom: 10, borderBottom: '1px solid var(--line)' }}>
                <div className="row" style={{ alignItems: 'flex-start' }}>
                  <span className="grow strong">{request.text}</span>
                  <span className={`chip ${request.status === 'open' ? 'soon' : request.status === 'accepted' ? 'done' : 'blocked'}`}>{t(`partner.project.change_status.${request.status}`)}</span>
                </div>
                <span className="tiny">{ago(request.at, now)}</span>
                {request.reply && <span className="small">{request.reply}</span>}
                {request.status === 'open' && (
                  <button className="btn outline sm" style={{ alignSelf: 'flex-start' }} onClick={() => setAnswering(request)}>
                    <Icon name="edit" size={18} />
                    {t('partner.project.answer')}
                  </button>
                )}
              </div>
            ))}
          </section>

          <section className="card stack">
            <h2 className="subtitle">{t('partner.project.approvals')}</h2>
            <div className="stack tight">
              {project.approvals.map((a) => (
                <div key={a.step_id} className="row">
                  <span className="grow">{a.title}</span>
                  <span className={`chip ${a.status === 'done' ? 'done' : a.status === 'needed' ? 'soon' : ''}`}>{t(`partner.project.approval_status.${a.status}`)}</span>
                </div>
              ))}
            </div>
            <span className="chip demo" style={{ alignSelf: 'flex-start' }}>{t('common.demo_tag')}</span>
          </section>
        </div>
      </div>

      {answering && <AnswerSheet project={project} request={answering} onClose={() => setAnswering(null)} />}
    </div>
  )
}

function AnswerSheet({ project, request, onClose }: { project: Project; request: ChangeRequest; onClose: () => void }): ReactNode {
  const { dispatch } = useStore()
  const [reply, setReply] = useState('')
  const answer = async (status: 'accepted' | 'rejected'): Promise<void> => {
    const result = await dispatch({ type: 'change_request.answer', project_id: project.id, request_id: request.id, status, reply }, t('partner.project.answered'))
    if (result.ok) onClose()
  }
  return (
    <Sheet title={t('partner.project.changes')} onClose={onClose}>
      <p className="strong">{request.text}</p>
      <Field label={t('partner.project.reply')}>
        <textarea className="input" value={reply} onChange={(e) => setReply(e.target.value)} />
      </Field>
      <div className="sheet-actions">
        <button className="btn outline" onClick={() => void answer('rejected')}>{t('partner.project.reject')}</button>
        <button className="btn primary" onClick={() => void answer('accepted')}>{t('partner.project.accept')}</button>
      </div>
    </Sheet>
  )
}
