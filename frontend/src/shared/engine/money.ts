// Read-only helpers for payments and papers. Nothing here changes data.
import type { DocumentCategory, Partner, Payment, Project, ProjectDocument, Task, WorkflowData } from '../types'
import { DOCUMENT_CATEGORIES } from '../types'

export function paymentTask(project: Project, payment: Payment): Task | undefined {
  return payment.task_id ? project.tasks.find((x) => x.id === payment.task_id) : undefined
}

export function paymentForTask(project: Project, taskId: string): Payment | undefined {
  return project.payments.find((x) => x.task_id === taskId)
}

/** Due date: the payment step's due date, or the payment's own. */
export function paymentDue(project: Project, payment: Payment): string | null {
  return paymentTask(project, payment)?.when.due ?? payment.due
}

/** Can the customer pay this now? Pending, and its step (if any) is open. */
export function payable(project: Project, payment: Payment): boolean {
  if (payment.status !== 'pending') return false
  const task = paymentTask(project, payment)
  return !task || task.state === 'ready'
}

export interface PaymentGroups {
  /** pending and open to pay now, earliest due first */
  toPay: Payment[]
  /** pending, but their step is not open yet */
  later: Payment[]
  /** logged by the customer, waiting for the receiver */
  waiting: Payment[]
  /** confirmed, newest first */
  history: Payment[]
}

export function paymentGroups(project: Project): PaymentGroups {
  const due = (p: Payment): string => paymentDue(project, p) ?? '9'
  const pending = project.payments.filter((p) => p.status === 'pending')
  return {
    toPay: pending.filter((p) => payable(project, p)).sort((a, b) => due(a).localeCompare(due(b))),
    later: pending.filter((p) => !payable(project, p)).sort((a, b) => due(a).localeCompare(due(b))),
    waiting: project.payments.filter((p) => p.status === 'proof_uploaded' || p.status === 'awaiting_vendor_confirmation').sort((a, b) => (b.submitted_at ?? '').localeCompare(a.submitted_at ?? '')),
    history: project.payments.filter((p) => p.status === 'confirmed').sort((a, b) => (b.confirmed_at ?? '').localeCompare(a.confirmed_at ?? ''))
  }
}

/** Sum of confirmed amounts (samples). Payments without an amount are left out. */
export function paidTotal(project: Project): number {
  return project.payments.filter((p) => p.status === 'confirmed').reduce((n, p) => n + (p.amount ?? 0), 0)
}

export interface PaymentRef {
  project: Project
  payment: Payment
}

/** Payments a partner should confirm: made to them, or any for a coordinator. */
export function paymentsToConfirm(data: WorkflowData, partner: Partner): PaymentRef[] {
  return data.projects.flatMap((project) =>
    project.payments
      .filter((p) => (p.status === 'proof_uploaded' || p.status === 'awaiting_vendor_confirmation') && (p.payee_id === partner.id || partner.role === 'coordinator'))
      .map((payment) => ({ project, payment }))
  )
}

/** Papers by category, in a fixed order: pending uploads first, then newest. */
export function papersByCategory(project: Project): { category: DocumentCategory; papers: ProjectDocument[] }[] {
  const rank = (d: ProjectDocument): number => (d.status === 'pending_upload' || d.status === 'rejected' ? 0 : 1)
  return DOCUMENT_CATEGORIES.map((category) => ({
    category,
    papers: project.documents.filter((d) => d.category === category).sort((a, b) => rank(a) - rank(b) || b.at.localeCompare(a.at))
  }))
}

export interface PaperRef {
  project: Project
  paper: ProjectDocument
}

/** Papers a reviewer should check: uploaded or under review. */
export function papersToReview(data: WorkflowData, partner: Partner): PaperRef[] {
  if (!['coordinator', 'architect', 'quality_checker'].includes(partner.role)) return []
  return data.projects.flatMap((project) =>
    project.documents.filter((d) => d.status === 'uploaded' || d.status === 'under_review').map((paper) => ({ project, paper }))
  )
}
