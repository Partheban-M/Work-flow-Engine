// Partner side of payments and papers: confirm money that reached you (cash or
// UPI/cheque proof), and, for reviewers, check the papers customers uploaded.
import { useState, type ReactNode } from 'react'
import type { Partner } from '@shared/types'
import { lt, t } from '@shared/strings'
import { customerOf } from '@shared/engine/selectors'
import { papersToReview, paymentsToConfirm, type PaperRef, type PaymentRef } from '@shared/engine/money'
import { useStore } from '../store'
import { port } from '../port'
import { Field, Photo } from '@ui/kit'
import { Icon } from '@ui/icons'
import { dayName } from '@ui/format'

function amountText(amount: number | null): string {
  return amount === null ? t('partner.checks.amount_none') : t('partner.checks.amount', { amount: amount.toLocaleString('en-IN') })
}

/** Shown on top of the partner's Today screen when something waits for them. */
export function Checks({ partner }: { partner: Partner }): ReactNode {
  const { data } = useStore()
  if (!data) return null
  const payments = paymentsToConfirm(data, partner)
  const papers = papersToReview(data, partner)
  if (payments.length === 0 && papers.length === 0) return null
  return (
    <>
      {payments.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('partner.checks.payments')}</h2><span className="count">{payments.length}</span></div>
          <div className="stack">{payments.map((ref) => <PaymentCheck key={ref.payment.id} partner={partner} item={ref} />)}</div>
        </section>
      )}
      {papers.length > 0 && (
        <section>
          <div className="section-head"><h2>{t('partner.checks.papers')}</h2><span className="count">{papers.length}</span></div>
          <div className="stack">{papers.map((ref) => <PaperCheck key={ref.paper.id} partner={partner} item={ref} />)}</div>
        </section>
      )}
    </>
  )
}

function PaymentCheck({ partner, item }: { partner: Partner; item: PaymentRef }): ReactNode {
  const { data, dispatch, now } = useStore()
  const [refusing, setRefusing] = useState(false)
  const [note, setNote] = useState('')
  const { project, payment } = item
  if (!data) return null
  const confirm = (received: boolean): void => {
    void dispatch(
      { type: 'payment.confirm', project_id: project.id, payment_id: payment.id, by: partner.id, received, note },
      t(received ? 'partner.checks.confirmed_toast' : 'partner.checks.refused_toast')
    )
  }
  const cash = payment.mode === 'cash'
  return (
    <article className="job">
      <div className="job-head">
        <span className="tile"><Icon name="payment" /></span>
        <div className="grow stack tight" style={{ gap: 4 }}>
          <h3 className="subtitle">{lt(payment.title)}</h3>
          <span className={`chip ${cash ? 'soon' : 'next'}`} style={{ alignSelf: 'flex-start' }}>{t(`partner.checks.status.${payment.status}`)}</span>
        </div>
      </div>
      <dl className="facts">
        <dt>{t('partner.checks.from')}</dt><dd>{customerOf(data, project)}</dd>
        <dt>{t('partner.checks.amount_label')}</dt><dd>{amountText(payment.amount)}</dd>
        <dt>{t('partner.checks.mode')}</dt><dd>{payment.mode ? t(`partner.checks.modes.${payment.mode}`) : ''}</dd>
        {payment.reference && (<><dt>{t('partner.checks.reference')}</dt><dd>{payment.reference}</dd></>)}
        {payment.note && (<><dt>{t('partner.checks.note')}</dt><dd>{payment.note}</dd></>)}
        {payment.submitted_at && (<><dt>{t('partner.checks.when')}</dt><dd>{dayName(payment.submitted_at, now)}</dd></>)}
      </dl>
      {payment.proof_path && !payment.proof_path.startsWith('sample:') && /\.(png|jpe?g|webp)$/i.test(payment.proof_path) && <Photo path={payment.proof_path} />}
      {payment.proof_path && !payment.proof_path.startsWith('sample:') && !/\.(png|jpe?g|webp)$/i.test(payment.proof_path) && (
        <button className="btn outline sm" onClick={() => void port.openFile(payment.proof_path!)}><Icon name="document" size={18} />{payment.proof_name}</button>
      )}
      {refusing ? (
        <div className="stack tight">
          <Field label={t('partner.checks.why_not')}>
            <input value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <div className="job-actions">
            <button className="btn outline" onClick={() => setRefusing(false)}>{t('common.cancel')}</button>
            <button className="btn danger" disabled={!note.trim()} onClick={() => confirm(false)}>{t('partner.checks.send_back')}</button>
          </div>
        </div>
      ) : (
        <div className="job-actions">
          <button className="btn outline" onClick={() => setRefusing(true)}>{t('partner.checks.not_received')}</button>
          <button className="btn primary" onClick={() => confirm(true)}><Icon name="check" size={20} />{t(cash ? 'partner.checks.cash_received' : 'partner.checks.received')}</button>
        </div>
      )}
    </article>
  )
}

function PaperCheck({ partner, item }: { partner: Partner; item: PaperRef }): ReactNode {
  const { data, dispatch, now, toast } = useStore()
  const [refusing, setRefusing] = useState(false)
  const [note, setNote] = useState('')
  const { project, paper } = item
  if (!data) return null
  const review = (status: 'under_review' | 'approved' | 'rejected'): void => {
    void dispatch({ type: 'document.review', project_id: project.id, document_id: paper.id, by: partner.id, status, note }, t(`partner.checks.paper_${status}`))
  }
  const open = (): void => {
    if (paper.path.startsWith('sample:')) toast(t('customer.journey.sample_file'))
    else void port.openFile(paper.path)
  }
  return (
    <article className="job">
      <div className="job-head">
        <span className="tile"><Icon name="document" /></span>
        <div className="grow stack tight" style={{ gap: 4 }}>
          <h3 className="subtitle">{paper.title}</h3>
          <span className="chip next" style={{ alignSelf: 'flex-start' }}>{t(`customer.papers.status.${paper.status}`)}</span>
        </div>
      </div>
      <dl className="facts">
        <dt>{t('partner.checks.from')}</dt><dd>{customerOf(data, project)}</dd>
        <dt>{t('partner.checks.kind')}</dt><dd>{t(`customer.papers.categories.${paper.category}`)}</dd>
        <dt>{t('partner.checks.file')}</dt><dd>{paper.file_name}</dd>
        {paper.at && (<><dt>{t('partner.checks.when')}</dt><dd>{dayName(paper.at, now)}</dd></>)}
      </dl>
      <button className="btn quiet sm" onClick={open}><Icon name="document" size={18} />{t('customer.papers.open_file')}</button>
      {refusing ? (
        <div className="stack tight">
          <Field label={t('partner.checks.why_back')}>
            <input value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <div className="job-actions">
            <button className="btn outline" onClick={() => setRefusing(false)}>{t('common.cancel')}</button>
            <button className="btn danger" disabled={!note.trim()} onClick={() => review('rejected')}>{t('partner.checks.send_back')}</button>
          </div>
        </div>
      ) : (
        <div className="job-actions">
          {paper.status === 'uploaded' && <button className="btn outline" onClick={() => review('under_review')}>{t('partner.checks.start_review')}</button>}
          <button className="btn outline" onClick={() => setRefusing(true)}>{t('partner.checks.send_back')}</button>
          <button className="btn primary" onClick={() => review('approved')}><Icon name="check" size={20} />{t('partner.checks.approve')}</button>
        </div>
      )}
    </article>
  )
}
