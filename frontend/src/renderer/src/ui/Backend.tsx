// Pieces shown only in integrated mode, when the data comes from the workflow service.
import { useRef, useState, type ReactNode } from 'react'
import type { BackendLink, Project, Task } from '@shared/types'
import { t } from '@shared/strings'
import { progressOf, roleLabel } from '@shared/backend/mapping'
import { useStore } from '../store'
import { Field } from './kit'
import { Icon } from './icons'
import { ago } from './format'

/** The link to the workflow service, or null in demo mode. */
export function useBackend(): BackendLink | null {
  const { data } = useStore()
  return data?.meta.backend ?? null
}

/** Label of a task state. The service's "pending approval" is not the demo's "waiting for inspection". */
export function stateText(state: string, integrated: boolean): string {
  return integrated && state === 'awaiting_review' ? t('backend.state.awaiting_review') : t(`state.${state}`)
}

/** Who a step belongs to when it is not the customer's: the workbook role, as the service names it. */
export function otherRoleText(task: Task): string {
  return roleLabel(task.backend?.role_id ?? null) || t('backend.task.other_role')
}

const rupees = (value: string): string => {
  const n = Number(value)
  return Number.isFinite(n) ? `₹ ${n.toLocaleString('en-IN', { maximumFractionDigits: 2 })}` : value
}

/** Says so when the service cannot be reached. The app keeps asking, so this clears by itself. */
export function OfflineBanner(): ReactNode {
  const backend = useBackend()
  if (!backend || backend.reachable) return null
  return (
    <div className="banner warn" role="status" aria-live="polite" style={{ margin: '10px 14px 0' }}>
      <Icon name="alert" />
      <div>{t('backend.offline')}</div>
    </div>
  )
}

/** Me tab: where the data comes from, and that there is no sign-in yet. */
export function BackendPanel({ gaps }: { gaps: string[] }): ReactNode {
  const backend = useBackend()
  if (!backend) return null
  return (
    <div className="card stack">
      <div className="stack tight">
        <h2 className="subtitle">{t('backend.title')}</h2>
        <p className="small">{t('backend.hint')}</p>
      </div>
      <dl className="facts">
        <dt>{t('backend.connected')}</dt>
        <dd>
          <span className={`chip ${backend.reachable ? 'done' : 'blocked'}`}>{t(backend.reachable ? 'backend.state_ok' : 'backend.state_down')}</span>
        </dd>
        <dt>{t('backend.auth')}</dt>
        <dd>{t('backend.auth_none')}</dd>
      </dl>
      {gaps.length > 0 && (
        <div className="stack tight">
          <h3 className="small strong">{t('backend.gap_title')}</h3>
          <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
            {gaps.map((g) => (
              <li key={g}>{t(`backend.gap.${g}`)}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

/** Progress, time and money exactly as the workflow service calculated them. */
export function BackendSummary({ project }: { project: Project }): ReactNode {
  const { now } = useStore()
  const d = project.backend?.dashboard
  if (!d) return null
  // no budget was given: the service holds 0, so "over budget" and a balance would mislead
  const hasBudget = Number(d.total_budget) > 0
  const progress = progressOf(d)
  const cancelled = progress.cancelled
  return (
    <section className="card stack" aria-label={t('backend.summary.title')}>
      <div className="section-head" style={{ marginBottom: 0 }}>
        <h2>{t('backend.summary.title')}</h2>
        {cancelled && <span className="chip blocked">{t('backend.summary.cancelled')}</span>}
        {hasBudget && d.is_over_budget && <span className="chip blocked">{t('backend.summary.over_budget')}</span>}
      </div>
      {cancelled ? (
        <>
          <div className="strong">{t('backend.summary.progress_cancelled', progress.counts)}</div>
          <p className="small">{t('backend.summary.cancelled_next')}</p>
        </>
      ) : (
        <div className="strong">{t('backend.summary.progress', progress.counts)}</div>
      )}
      <div className="row wrap" style={{ gap: 6 }}>
        {d.pending_approval_tasks > 0 && <span className="chip soon">{t('backend.summary.waiting_approval')}: {d.pending_approval_tasks}</span>}
        {d.blocked_tasks + d.remediating_tasks > 0 && <span className="chip blocked">{t('backend.summary.blocked')}: {d.blocked_tasks + d.remediating_tasks}</span>}
        {d.overdue_tasks > 0 && <span className="chip late">{t('backend.summary.overdue')}: {d.overdue_tasks}</span>}
      </div>
      <dl className="facts">
        <dt>{t('backend.summary.budget')}</dt>
        <dd>{hasBudget ? rupees(d.total_budget) : t('common.not_set')}</dd>
        <dt>{t('backend.summary.estimated')}</dt>
        <dd>{Number(d.total_estimated_cost) > 0 ? rupees(d.total_estimated_cost) : t('common.not_set')}</dd>
        <dt>{t('backend.summary.spent')}</dt>
        <dd>{rupees(d.total_spent)}</dd>
        <dt>{t('backend.summary.balance')}</dt>
        <dd>{hasBudget ? rupees(d.remaining_balance) : t('common.not_set')}</dd>
        <dt>{t('backend.summary.days_left')}</dt>
        <dd>{Number(d.remaining_days)}</dd>
      </dl>
      <span className="tiny">{t('backend.summary.as_of', { when: ago(d.as_of, now) })}</span>
    </section>
  )
}

/** What the service says about one task: role, status, documents, checklist, money. */
export function BackendTaskFacts({ task }: { task: Task }): ReactNode {
  const info = task.backend
  if (!info) return null
  return (
    <div className="stack tight">
      {info.approval_required && task.state !== 'done' && <div className="banner info"><Icon name="check" /><div>{t(task.state === 'awaiting_review' ? 'backend.task.waiting_approval' : 'backend.task.approval_needed')}</div></div>}
      {info.is_hard_stop && task.state !== 'done' && <div className="banner warn"><Icon name="alert" /><div>{t('backend.task.hard_stop')}</div></div>}
      <dl className="facts">
        <dt>{t('backend.task.status')}</dt>
        <dd>{stateText(task.state, true)}</dd>
        <dt>{t('backend.task.done_by')}</dt>
        <dd>{task.actor_role === 'customer' ? t('backend.task.you') : otherRoleText(task)}</dd>
        {Number(info.actual_spent) > 0 && (
          <>
            <dt>{t('backend.task.spent')}</dt>
            <dd>{rupees(info.actual_spent)}</dd>
          </>
        )}
      </dl>
      {info.documents.length > 0 && (
        <div>
          <h3 className="small strong">{t('backend.task.documents')}</h3>
          <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{info.documents.map((d) => <li key={d}>{d}</li>)}</ul>
        </div>
      )}
      {info.checklist.length > 0 && (
        <div>
          <h3 className="small strong">{t('backend.task.checklist')}</h3>
          <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{info.checklist.map((c, i) => <li key={i}>{c}</li>)}</ul>
        </div>
      )}
    </div>
  )
}

/** Records money spent on a task in the service's expense ledger. */
export function ExpenseForm({ project, task, by }: { project: Project; task: Task; by: string }): ReactNode {
  const { dispatch } = useStore()
  const [open, setOpen] = useState(false)
  const [amount, setAmount] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  // a second tap before the screen redraws must not record the money twice
  const sending = useRef(false)
  // only on the customer's own to-dos; the adapter refuses anything else as well
  if (!task.backend || task.state === 'cancelled' || task.actor_role !== 'customer') return null
  if (!open) {
    return (
      <button className="btn outline block" onClick={() => setOpen(true)}>
        <Icon name="plus" size={20} />
        {t('backend.task.add_expense')}
      </button>
    )
  }
  async function save(): Promise<void> {
    if (sending.current) return
    sending.current = true
    setBusy(true)
    const result = await dispatch({ type: 'expense.add', project_id: project.id, task_id: task.id, amount, description: note || undefined, by }, t('backend.task.expense_saved'))
    sending.current = false
    setBusy(false)
    if (result.ok) {
      setAmount('')
      setNote('')
      setOpen(false)
    }
  }
  return (
    <div className="card stack">
      <Field label={t('backend.task.amount')}>
        <input className="input" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
      </Field>
      <Field label={t('backend.task.expense_note')}>
        <input className="input" value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <div className="sheet-actions">
        <button className="btn outline" onClick={() => setOpen(false)}>{t('common.cancel')}</button>
        <button className="btn primary" disabled={busy || amount.trim() === ''} onClick={() => void save()}>{t('common.save')}</button>
      </div>
    </div>
  )
}
