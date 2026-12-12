// Payments (pending, waiting, history, the 3-step "log a payment" flow) and
// My Papers (papers by category, details, upload). Both open from the More tab.
import { Fragment, useState, type ReactNode } from 'react'
import type { DocumentCategory, Payment, PaymentMode, Project, ProjectDocument, WorkflowData } from '@shared/types'
import { DOCUMENT_CATEGORIES, PAYMENT_MODES } from '@shared/types'
import { lt, t } from '@shared/strings'
import { journeyFor, partnerById, type Viewer } from '@shared/engine/selectors'
import { currentStage } from '@shared/engine/journey'
import { paidTotal, papersByCategory, payable, paymentDue, paymentGroups } from '@shared/engine/money'
import { partnerName } from '@shared/engine/util'
import { useStore } from '../store'
import { port } from '../port'
import { Field, PickOne, Photo, Sheet } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Art } from '@ui/art'
import { dayName, dueLabel } from '@ui/format'

// ---------------------------------------------------------------- shared bits

export function money(amount: number | null): string {
  return amount === null ? t('customer.money.amount_none') : t('customer.money.amount_sample', { amount: amount.toLocaleString('en-IN') })
}

// green = done, blue = with someone else now, amber = waiting on the customer or for cash, red = sent back
const PAY_TONE: Record<Payment['status'], string> = { pending: 'soon', proof_uploaded: 'current', awaiting_vendor_confirmation: 'soon', confirmed: 'done' }
const PAPER_TONE: Record<ProjectDocument['status'], string> = { pending_upload: 'soon', uploaded: 'current', under_review: 'current', approved: 'done', rejected: 'blocked' }

export function PaymentBadge({ payment }: { payment: Payment }): ReactNode {
  return <span className={`chip ${PAY_TONE[payment.status]}`}>{t(`customer.money.status.${payment.status}`)}</span>
}

export function PaperBadge({ paper }: { paper: ProjectDocument }): ReactNode {
  return <span className={`chip ${PAPER_TONE[paper.status]}`}>{t(`customer.papers.status.${paper.status}`)}</span>
}

function stageTitle(data: WorkflowData | null, project: Project, stageId: string): string {
  const journey = data ? journeyFor(data, project) : undefined
  return lt(journey?.stages.find((s) => s.id === stageId)?.title) || stageId
}

/** Proof or paper file: a real file opens with the computer's own app; a sample says so. */
async function openAttachment(path: string, toast: ReturnType<typeof useStore>['toast']): Promise<void> {
  if (path.startsWith('sample:')) return toast(t('customer.journey.sample_file'))
  const ok = await port.openFile(path)
  if (!ok) toast(t('customer.journey.open_failed'), 'error', t('customer.journey.open_failed_next'))
}

function isImage(path: string): boolean {
  return /\.(png|jpe?g|webp)$/i.test(path)
}

function FilePreview({ path, name }: { path: string; name: string }): ReactNode {
  const { toast } = useStore()
  if (path.startsWith('sample:')) {
    return (
      <div className="row">
        <Art name={path.slice('sample:'.length) === 'payment' ? 'payment' : 'document'} size={44} />
        <span className="grow small">{name}</span>
        <span className="chip demo">{t('customer.journey.sample')}</span>
      </div>
    )
  }
  return (
    <div className="stack tight">
      {isImage(path) && <Photo path={path} />}
      <button className="btn outline sm" onClick={() => void openAttachment(path, toast)}>
        <Icon name="document" size={18} />
        {t('customer.papers.open_file')}: {name}
      </button>
    </div>
  )
}

// ---------------------------------------------------------------- payments

/** The payments page: to pay now, coming later, waiting for confirmation, history. */
export function PaymentsSheet({ project, onPay, onClose }: { project: Project; onPay: (paymentId: string) => void; onClose: () => void }): ReactNode {
  const [open, setOpen] = useState<string | null>(null)
  const groups = paymentGroups(project)
  const shown = open ? project.payments.find((p) => p.id === open) : undefined
  if (shown) return <PaymentDetailSheet project={project} payment={shown} onPay={onPay} onClose={() => setOpen(null)} />
  const list = (items: Payment[], empty?: string): ReactNode =>
    items.length === 0 ? (empty ? <p className="small">{empty}</p> : null) : (
      <div className="list">
        {items.map((p) => (
          <PaymentRow key={p.id} project={project} payment={p} onOpen={() => setOpen(p.id)} />
        ))}
      </div>
    )
  return (
    <Sheet title={t('customer.money.title')} onClose={onClose}>
      <p className="small">{t('customer.money.demo')}</p>
      <p className="strong">{t('customer.money.paid_total', { amount: money(paidTotal(project)) })}</p>
      <section>
        <div className="section-head"><h2>{t('customer.money.to_pay')}</h2><span className="count">{groups.toPay.length}</span></div>
        {groups.toPay.length === 0 ? (
          <p className="small">{t('customer.money.to_pay_empty')}</p>
        ) : (
          <div className="stack">
            {groups.toPay.map((p) => (
              <div key={p.id} className="card stack tight">
                <PaymentRow project={project} payment={p} onOpen={() => setOpen(p.id)} />
                <button className="btn primary block" onClick={() => onPay(p.id)}>
                  <Icon name="payment" />
                  {t('customer.money.pay')}
                </button>
              </div>
            ))}
          </div>
        )}
      </section>
      {groups.waiting.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('customer.money.waiting')}</h2><span className="count">{groups.waiting.length}</span></div>
          {list(groups.waiting)}
        </section>
      )}
      <section>
        <div className="section-head"><h2>{t('customer.money.history')}</h2><span className="count">{groups.history.length}</span></div>
        {list(groups.history, t('customer.money.history_empty'))}
      </section>
      {groups.later.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('customer.money.later')}</h2><span className="count">{groups.later.length}</span></div>
          {list(groups.later)}
        </section>
      )}
    </Sheet>
  )
}

function PaymentRow({ project, payment, onOpen }: { project: Project; payment: Payment; onOpen: () => void }): ReactNode {
  const { data, now } = useStore()
  const due = paymentDue(project, payment)
  // pending: when it is due; logged: when it was logged; confirmed: when it was confirmed
  const dueText =
    payment.status === 'confirmed' && payment.confirmed_at
      ? dayName(payment.confirmed_at, now)
      : payment.status !== 'pending' && payment.submitted_at
        ? `${t('customer.money.logged')} ${dayName(payment.submitted_at, now)}`
        : due
          ? dueLabel(due, now).text
          : ''
  return (
    <button className="item" onClick={onOpen}>
      <Icon name="payment" />
      <span className="grow stack tight" style={{ gap: 2 }}>
        <span className="item-title">{lt(payment.title)}</span>
        <span className="small">{[money(payment.amount), stageTitle(data, project, payment.stage_id)].join(' · ')}</span>
        {dueText && <span className={`tiny ${due && payment.status === 'pending' ? dueLabel(due, now).tone : ''}`}>{dueText}</span>}
      </span>
      <PaymentBadge payment={payment} />
    </button>
  )
}

/** One payment with everything about it: amount, stage, due, mode, reference, proof and history. */
export function PaymentDetailSheet({ project, payment, onPay, onClose }: { project: Project; payment: Payment; onPay: (id: string) => void; onClose: () => void }): ReactNode {
  const { data, now } = useStore()
  if (!data) return null
  const due = paymentDue(project, payment)
  const payee = payment.payee_id ? partnerById(data, payment.payee_id)?.name ?? partnerName(data, payment.payee_id) : t('customer.money.to_unknown')
  return (
    <Sheet title={lt(payment.title)} onClose={onClose}>
      <div className="row"><span className="grow strong">{money(payment.amount)}</span><PaymentBadge payment={payment} /></div>
      <dl className="facts">
        <dt>{t('customer.money.stage')}</dt><dd>{stageTitle(data, project, payment.stage_id)}</dd>
        {due && (<><dt>{t('customer.money.due')}</dt><dd>{dueLabel(due, now).text}</dd></>)}
        <dt>{t('customer.money.to')}</dt><dd>{payee}</dd>
        {payment.mode && (<><dt>{t('customer.money.mode')}</dt><dd>{t(`customer.money.modes.${payment.mode}`)}</dd></>)}
        {payment.reference && (<><dt>{t('customer.money.reference')}</dt><dd>{payment.reference}</dd></>)}
        {payment.note && (<><dt>{t('customer.money.note')}</dt><dd>{payment.note}</dd></>)}
        {payment.submitted_at && (<><dt>{t('customer.money.logged')}</dt><dd>{dayName(payment.submitted_at, now)}</dd></>)}
        {payment.confirmed_at && (<><dt>{t('customer.money.confirmed')}</dt><dd>{dayName(payment.confirmed_at, now)}, {partnerName(data, payment.confirmed_by)}</dd></>)}
      </dl>
      {payment.mode && (
        <section className="stack tight">
          <h3 className="small strong">{t('customer.money.proof')}</h3>
          {payment.proof_path ? <FilePreview path={payment.proof_path} name={payment.proof_name} /> : <p className="small">{t('customer.money.no_proof')}</p>}
        </section>
      )}
      {payment.history.length > 0 && (
        <section className="stack tight">
          <h3 className="small strong">{t('customer.money.history_title')}</h3>
          {payment.history.map((h, i) => (
            <div key={i} className="small">
              {dayName(h.at, now)} · {partnerName(data, h.by)} · {t(`customer.money.status.${h.status}`)}{h.note ? ` · ${h.note}` : ''}
            </div>
          ))}
        </section>
      )}
      {payable(project, payment) ? (
        <button className="btn primary block" onClick={() => onPay(payment.id)}>
          <Icon name="payment" />
          {t('customer.money.pay')}
        </button>
      ) : payment.status === 'pending' ? (
        <p className="small">{t('customer.money.not_due')}</p>
      ) : null}
    </Sheet>
  )
}

/** Log a payment in 3 steps: how it was paid, the proof, then check and submit. */
export function PaymentFlowSheet({ project, payment, viewer, onClose }: { project: Project; payment: Payment; viewer: Viewer; onClose: () => void }): ReactNode {
  const { data, dispatch, toast } = useStore()
  const [step, setStep] = useState<1 | 2 | 3>(1)
  const [mode, setMode] = useState<PaymentMode | ''>('')
  const [reference, setReference] = useState('')
  const [note, setNote] = useState('')
  const [proof, setProof] = useState<{ path: string; name: string } | null>(null)
  const [busy, setBusy] = useState(false)
  if (!data) return null

  const stepOneOk = mode !== '' && (mode !== 'cheque' || reference.trim() !== '')
  const stepTwoOk = mode === 'cash' || proof !== null

  const pick = async (kind: 'photo' | 'file'): Promise<void> => {
    if (kind === 'photo') {
      const path = await port.pickPhoto()
      if (path) setProof({ path, name: path.slice('attachments/'.length) })
      else toast(t('customer.journey.no_file_picked'))
    } else {
      const file = await port.pickDocument()
      if (file) setProof(file)
      else toast(t('customer.journey.no_file_picked'))
    }
  }
  const submit = async (): Promise<void> => {
    if (!mode) return
    setBusy(true)
    const result = await dispatch({
      type: 'payment.submit',
      project_id: project.id,
      payment_id: payment.id,
      mode,
      reference,
      note,
      ...(proof ? { proof_path: proof.path, proof_name: proof.name } : {}),
      by: viewer.id
    })
    setBusy(false)
    if (!result.ok) return
    const saved = result.data.projects.find((p) => p.id === project.id)?.payments.find((p) => p.id === payment.id)
    const payee = saved?.payee_id ? partnerName(result.data, saved.payee_id) : ''
    toast(mode === 'cash' ? t('customer.money.submitted_cash', { name: payee }) : t('customer.money.submitted'))
    onClose()
  }

  return (
    <Sheet title={t('customer.money.pay_title')} onClose={onClose}>
      <div className="pay-amount">
        <b>{money(payment.amount)}</b>
        <span className="strong">{lt(payment.title)}</span>
        {payment.payee_id && <span className="small">{t('customer.money.to_name', { name: partnerName(data, payment.payee_id) })}</span>}
      </div>
      <ol className="stepper" aria-label={t('customer.money.step', { n: step })} data-stepper>
        {[1, 2, 3].map((n) => (
          <Fragment key={n}>
            {n > 1 && <span className={`line ${n <= step ? 'done' : ''}`} aria-hidden="true" />}
            <li className={`s ${n < step ? 'done' : n === step ? 'current' : ''}`} aria-current={n === step ? 'step' : undefined}>
              <i>{n < step ? '✓' : n}</i>
              {t(`customer.money.step_titles.${n}`)}
            </li>
          </Fragment>
        ))}
      </ol>

      {step === 1 && (
        <div className="stack">
          <span className="strong">{t('customer.money.how_paid')}</span>
          <div className="stack tight" style={{ gap: 8 }} role="radiogroup">
            {PAYMENT_MODES.map((m) => (
              <button key={m} type="button" className="method" aria-pressed={mode === m} data-mode={m} onClick={() => setMode(m)}>
                <span className={`icon-tile ${m === 'upi' ? 'blue' : m === 'cash' ? 'green' : 'violet'}`}><Icon name={m === 'cheque' ? 'document' : 'payment'} size={22} /></span>
                <span className="grow stack tight" style={{ gap: 1 }}>
                  <span className="item-title">{t(`customer.money.modes.${m}`)}</span>
                  <span className="small">{t(`customer.money.mode_hints.${m}`)}</span>
                </span>
                <span className="radio" aria-hidden="true" />
              </button>
            ))}
          </div>
          {mode && (
            <Field label={t(`customer.money.ref_${mode}`)}>
              <input value={reference} onChange={(e) => setReference(e.target.value)} />
            </Field>
          )}
          <Field label={t('customer.money.note_label')}>
            <input value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          {mode === 'cash' && <p className="small">{t('customer.money.cash_hint')}</p>}
          <button className="btn primary block" disabled={!stepOneOk} onClick={() => setStep(2)}>{t('customer.money.next')}</button>
        </div>
      )}

      {step === 2 && mode && (
        <div className="stack">
          <p className="small">{t(`customer.money.proof_hint_${mode}`)}</p>
          {proof ? (
            <div className="stack tight">
              <FilePreview path={proof.path} name={proof.name} />
              <span className="small">{t('customer.money.proof_chosen', { name: proof.name })}</span>
              <button className="btn quiet sm" onClick={() => setProof(null)}>{t('customer.money.remove_proof')}</button>
            </div>
          ) : (
            <div className="dropzone" data-dropzone>
              <span className="icon-tile blue" style={{ width: 48, height: 48, borderRadius: 14 }}><Icon name="camera" size={26} /></span>
              <span className="strong">{t('customer.money.drop_title')}</span>
              <span className="small">{t(mode === 'cash' ? 'customer.money.drop_hint_cash' : 'customer.money.drop_hint')}</span>
              <div className="row wrap">
                <button className="btn primary sm" onClick={() => void pick('photo')}><Icon name="camera" size={18} />{t('customer.money.add_photo')}</button>
                <button className="btn outline sm" onClick={() => void pick('file')}><Icon name="document" size={18} />{t('customer.money.add_file')}</button>
              </div>
            </div>
          )}
          <div className="sheet-actions">
            <button className="btn outline" onClick={() => setStep(1)}>{t('customer.money.back')}</button>
            <button className="btn primary" disabled={!stepTwoOk} onClick={() => setStep(3)}>{t('customer.money.next')}</button>
          </div>
        </div>
      )}

      {step === 3 && mode && (
        <div className="stack">
          <dl className="facts pay-summary">
            <dt>{t('customer.money.amount')}</dt><dd>{money(payment.amount)}</dd>
            <dt>{t('customer.money.mode')}</dt><dd>{t(`customer.money.modes.${mode}`)}</dd>
            {reference && (<><dt>{t('customer.money.reference')}</dt><dd>{reference}</dd></>)}
            {note && (<><dt>{t('customer.money.note')}</dt><dd>{note}</dd></>)}
            <dt>{t('customer.money.proof')}</dt><dd>{proof ? proof.name : t('customer.money.no_proof')}</dd>
            <dt>{t('customer.money.status.pending')}</dt>
            <dd>{t(`customer.money.status.${mode === 'cash' ? 'awaiting_vendor_confirmation' : 'proof_uploaded'}`)}</dd>
          </dl>
          <button className="btn primary block" data-send disabled={busy} onClick={() => void submit()}><Icon name="send" />{t('customer.money.submit')}</button>
          <button className="btn quiet block" onClick={() => setStep(2)}>{t('customer.money.back')}</button>
        </div>
      )}
    </Sheet>
  )
}

// ---------------------------------------------------------------- papers

/** My Papers: the four kinds of papers, each with an upload button. */
export function PapersSheet({ project, viewer, onClose }: { project: Project; viewer: Viewer; onClose: () => void }): ReactNode {
  const [open, setOpen] = useState<string | null>(null)
  const [uploading, setUploading] = useState<DocumentCategory | null>(null)
  const shown = open ? project.documents.find((d) => d.id === open) : undefined
  if (shown) return <PaperSheet project={project} paper={shown} viewer={viewer} onClose={() => setOpen(null)} />
  if (uploading) return <UploadPaperSheet project={project} viewer={viewer} category={uploading} onClose={() => setUploading(null)} />
  return (
    <Sheet title={t('customer.papers.title')} onClose={onClose}>
      {papersByCategory(project).map(({ category, papers }) => (
        <section key={category} className="stack tight">
          <div className="section-head">
            <h2>{t(`customer.papers.categories.${category}`)}</h2>
            <span className="count">{papers.length}</span>
          </div>
          {papers.length === 0 ? <p className="small">{t('customer.papers.empty')}</p> : <PaperRows project={project} papers={papers} onOpen={setOpen} />}
          <button className="btn outline sm" onClick={() => setUploading(category)}>
            <Icon name="plus" size={18} />
            {t('customer.papers.upload_here', { category: t(`customer.papers.categories.${category}`) })}
          </button>
        </section>
      ))}
    </Sheet>
  )
}

export function PaperRows({ project, papers, onOpen }: { project: Project; papers: ProjectDocument[]; onOpen: (id: string) => void }): ReactNode {
  const { data, now } = useStore()
  return (
    <div className="list">
      {papers.map((paper) => (
        <button key={paper.id} className="item" onClick={() => onOpen(paper.id)}>
          <span className={`icon-tile ${paper.status === 'approved' ? 'green' : paper.status === 'rejected' ? 'red' : paper.status === 'pending_upload' ? 'amber' : 'blue'}`}><Icon name="document" size={20} /></span>
          <span className="grow stack tight" style={{ gap: 2 }}>
            <span className="item-title">{paper.title}</span>
            <span className="small">
              {[stageTitle(data, project, paper.stage_id), paper.file_name, paper.at ? dayName(paper.at, now) : '', paper.by && data ? partnerName(data, paper.by) : ''].filter(Boolean).join(' · ')}
            </span>
          </span>
          {paper.status === 'pending_upload' || paper.status === 'rejected' ? <span className="pill-btn" data-upload>{t('customer.papers.upload')}</span> : <PaperBadge paper={paper} />}
        </button>
      ))}
    </div>
  )
}

/** One paper: everything known about it, its history, and open / upload buttons. */
export function PaperSheet({ project, paper, viewer, onClose }: { project: Project; paper: ProjectDocument; viewer: Viewer; onClose: () => void }): ReactNode {
  const { data, dispatch, now, toast } = useStore()
  const [busy, setBusy] = useState(false)
  if (!data) return null
  const journey = journeyFor(data, project)
  const step = paper.step_id ? journey?.stages.flatMap((s) => s.steps).find((s) => s.id === paper.step_id) : undefined
  const canUpload = paper.status === 'pending_upload' || paper.status === 'rejected'
  const upload = async (): Promise<void> => {
    setBusy(true)
    try {
      const file = await port.pickDocument()
      if (!file) return toast(t('customer.journey.no_file_picked'))
      await dispatch(
        { type: 'document.add', project_id: project.id, document_id: paper.id, stage_id: paper.stage_id, step_id: paper.step_id, title: '', path: file.path, file_name: file.name, by: viewer.id },
        t('customer.papers.uploaded_toast')
      )
    } finally {
      setBusy(false)
    }
  }
  return (
    <Sheet title={paper.title} onClose={onClose}>
      <div className="row wrap" style={{ gap: 6 }}>
        <PaperBadge paper={paper} />
        {paper.required && <span className="chip">{t('customer.papers.required')}</span>}
      </div>
      <dl className="facts">
        <dt>{t('customer.papers.category')}</dt><dd>{t(`customer.papers.categories.${paper.category}`)}</dd>
        <dt>{t('customer.papers.stage')}</dt><dd>{stageTitle(data, project, paper.stage_id)}</dd>
        {step && (<><dt>{t('customer.papers.step')}</dt><dd>{lt(step.title)}</dd></>)}
        <dt>{t('customer.papers.file')}</dt><dd>{paper.file_name || t('customer.papers.not_yet')}</dd>
        <dt>{t('customer.papers.uploaded')}</dt><dd>{paper.at ? dayName(paper.at, now) : t('customer.papers.not_yet')}</dd>
        {paper.by && (<><dt>{t('customer.papers.by')}</dt><dd>{partnerName(data, paper.by)}</dd></>)}
      </dl>
      {paper.path && <FilePreview path={paper.path} name={paper.file_name} />}
      {paper.history.length > 0 && (
        <section className="stack tight">
          <h3 className="small strong">{t('customer.papers.history')}</h3>
          {paper.history.map((h, i) => (
            <div key={i} className="small">
              {dayName(h.at, now)} · {partnerName(data, h.by)} · {t(`customer.papers.status.${h.status}`)}{h.note ? ` · ${h.note}` : ''}
            </div>
          ))}
        </section>
      )}
      {canUpload && (
        <button className="btn primary block" disabled={busy} onClick={() => void upload()}>
          <Icon name="document" />
          {paper.status === 'rejected' ? t('customer.papers.replace_file') : t('customer.papers.upload_file')}
        </button>
      )}
    </Sheet>
  )
}

/** Upload a new paper of one kind. The stage defaults to the one the house is at. */
function UploadPaperSheet({ project, viewer, category, onClose }: { project: Project; viewer: Viewer; category: DocumentCategory; onClose: () => void }): ReactNode {
  const { data, dispatch, toast } = useStore()
  const journey = data ? journeyFor(data, project) : undefined
  const [title, setTitle] = useState('')
  const [kind, setKind] = useState<DocumentCategory>(category)
  const [stageId, setStageId] = useState(() => (data ? currentStage(data, project)?.id : undefined) ?? journey?.stages[0]?.id ?? '')
  const [busy, setBusy] = useState(false)
  if (!data || !journey) return null
  const upload = async (): Promise<void> => {
    setBusy(true)
    try {
      const file = await port.pickDocument()
      if (!file) return toast(t('customer.journey.no_file_picked'))
      const result = await dispatch(
        { type: 'document.add', project_id: project.id, stage_id: stageId, title, category: kind, path: file.path, file_name: file.name, by: viewer.id },
        t('customer.papers.uploaded_toast')
      )
      if (result.ok) onClose()
    } finally {
      setBusy(false)
    }
  }
  return (
    <Sheet title={t('customer.papers.upload_title')} onClose={onClose}>
      <Field label={t('customer.papers.category')}>
        <PickOne<DocumentCategory> options={DOCUMENT_CATEGORIES} value={kind} onChange={setKind} labelOf={(c) => t(`customer.papers.categories.${c}`)} />
      </Field>
      <Field label={t('customer.papers.name')} hint={t('customer.journey.paper_name_hint')}>
        <input value={title} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <Field label={t('customer.papers.stage')}>
        <select value={stageId} onChange={(e) => setStageId(e.target.value)}>
          {journey.stages.map((s) => (
            <option key={s.id} value={s.id}>{lt(s.title)}</option>
          ))}
        </select>
      </Field>
      <button className="btn primary block" disabled={busy || !stageId} onClick={() => void upload()}>
        <Icon name="document" />
        {t('customer.papers.choose_file')}
      </button>
    </Sheet>
  )
}
