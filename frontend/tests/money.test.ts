import { describe, expect, it } from 'vitest'
import { buildSeed } from '../src/shared/seed'
import { applyAction } from '../src/shared/engine/actions'
import { EngineError, primaryTask } from '../src/shared/engine/util'
import { actionAlerts } from '../src/shared/engine/selectors'
import { papersByCategory, papersToReview, paymentForTask, paymentGroups, paymentsToConfirm } from '../src/shared/engine/money'
import type { Action, Project, WorkflowData } from '../src/shared/types'

const NOW = new Date(2026, 11, 7, 8, 0, 0).toISOString()
const fresh = (): WorkflowData => buildSeed(NOW)
const project = (data: WorkflowData): Project => data.projects[0]
const run = (data: WorkflowData, action: Action) => applyAction(data, action, { now: NOW })
const partner = (data: WorkflowData, id: string) => data.partners.find((p) => p.id === id)!
const fndPayment = (data: WorkflowData) => paymentForTask(project(data), primaryTask(project(data), 'fnd_payment')!.id)!

describe('Payments: seed and lists', () => {
  it('every payment step has a payment with a sample amount', () => {
    const p = project(fresh())
    const steps = p.tasks.filter((x) => x.kind === 'payment' && x.rework_of === null)
    expect(steps.length).toBe(4)
    for (const x of steps) {
      const pay = paymentForTask(p, x.id)!
      expect(pay.amount_label).toBe('sample')
      expect(pay.amount).toBeGreaterThan(0)
    }
  })

  it('groups: the late foundation payment to pay, cash advance waiting, two confirmed in history, later ones apart', () => {
    const data = fresh()
    const g = paymentGroups(project(data))
    expect(g.toPay.map((x) => x.id)).toEqual([fndPayment(data).id])
    expect(g.waiting.map((x) => x.status)).toEqual(['awaiting_vendor_confirmation'])
    expect(g.history.length).toBe(2)
    expect(g.history.every((x) => x.status === 'confirmed')).toBe(true)
    expect(g.later.length).toBe(2)
  })
})

describe('Payments: 3-step flow and confirmation', () => {
  it('UPI needs proof; cheque needs its number; files must be inside attachments', () => {
    const data = fresh()
    const base = { type: 'payment.submit' as const, project_id: project(data).id, payment_id: fndPayment(data).id, by: 'cus_karthik' }
    expect(() => run(data, { ...base, mode: 'upi' })).toThrow(EngineError)
    expect(() => run(data, { ...base, mode: 'cheque', proof_path: 'attachments/chq.jpg' })).toThrow(EngineError)
    expect(() => run(data, { ...base, mode: 'upi', proof_path: '../x.png' })).toThrow(EngineError)
    expect(() => run(data, { ...base, mode: 'upi', proof_path: 'attachments/upi.png', by: 'par_selvam' })).toThrow(EngineError)
    expect(fndPayment(data).status).toBe('pending')
  })

  it('UPI with proof: proof uploaded, step waits (no longer late), receiver confirms, step done', () => {
    const data = fresh()
    const p = project(data)
    expect(actionAlerts(p, NOW).some((a) => a.title === 'Pay the foundation start payment')).toBe(true)
    run(data, { type: 'payment.submit', project_id: p.id, payment_id: fndPayment(data).id, mode: 'upi', reference: 'UTR 1', proof_path: 'attachments/upi.png', proof_name: 'upi.png', by: 'cus_karthik' })
    const pay = fndPayment(data)
    expect(pay).toMatchObject({ status: 'proof_uploaded', mode: 'upi', proof_path: 'attachments/upi.png', payee_id: 'par_selvam', submitted_by: 'cus_karthik' })
    const task = primaryTask(project(data), 'fnd_payment')!
    expect(task.state).toBe('awaiting_review')
    expect(actionAlerts(project(data), NOW).some((a) => a.task_id === task.id)).toBe(false)
    expect(paymentsToConfirm(data, partner(data, 'par_selvam')).map((x) => x.payment.id)).toContain(pay.id)
    expect(data.notifications.some((n) => n.to.id === 'par_selvam' && n.type === 'payment_to_confirm')).toBe(true)
    // another vendor cannot confirm it
    expect(() => run(data, { type: 'payment.confirm', project_id: p.id, payment_id: pay.id, by: 'par_murugan', received: true })).toThrow(EngineError)
    run(data, { type: 'payment.confirm', project_id: p.id, payment_id: pay.id, by: 'par_selvam', received: true })
    expect(fndPayment(data)).toMatchObject({ status: 'confirmed', confirmed_by: 'par_selvam', confirmed_at: NOW })
    expect(primaryTask(project(data), 'fnd_payment')!.state).toBe('done')
    expect(data.notifications.some((n) => n.to.id === 'cus_karthik' && n.type === 'payment_confirmed')).toBe(true)
  })

  it('cash waits for the vendor; "not received" needs a reason and sends it back to pending', () => {
    const data = fresh()
    const p = project(data)
    run(data, { type: 'payment.submit', project_id: p.id, payment_id: fndPayment(data).id, mode: 'cash', by: 'fam_priya' })
    expect(fndPayment(data).status).toBe('awaiting_vendor_confirmation')
    expect(() => run(data, { type: 'payment.confirm', project_id: p.id, payment_id: fndPayment(data).id, by: 'par_selvam', received: false })).toThrow(EngineError)
    run(data, { type: 'payment.confirm', project_id: p.id, payment_id: fndPayment(data).id, by: 'par_selvam', received: false, note: 'Not handed over yet' })
    expect(fndPayment(data).status).toBe('pending')
    expect(primaryTask(project(data), 'fnd_payment')!.state).toBe('ready')
    expect(data.notifications.some((n) => n.type === 'payment_not_received' && n.severity === 'critical')).toBe(true)
  })

  it('the seeded cash advance can be confirmed by the vendor it was paid to', () => {
    const data = fresh()
    const murugan = partner(data, 'par_murugan')
    const [ref] = paymentsToConfirm(data, murugan)
    expect(ref.payment.id).toBe('pay_seed_materials')
    run(data, { type: 'payment.confirm', project_id: ref.project.id, payment_id: ref.payment.id, by: murugan.id, received: true })
    expect(project(data).payments.find((x) => x.id === 'pay_seed_materials')!.status).toBe('confirmed')
    expect(paymentsToConfirm(data, murugan)).toEqual([])
  })

  it('a payment whose step is not open yet cannot be logged', () => {
    const data = fresh()
    const later = paymentForTask(project(data), primaryTask(project(data), 'str_payment')!.id)!
    expect(() => run(data, { type: 'payment.submit', project_id: project(data).id, payment_id: later.id, mode: 'cash', by: 'cus_karthik' })).toThrow(EngineError)
  })
})

describe('Documents: categories, required papers, review', () => {
  it('papers come in four categories, with required ones pending upload', () => {
    const p = project(fresh())
    const groups = papersByCategory(p)
    expect(groups.map((g) => g.category)).toEqual(['upload', 'approval', 'certificate', 'report'])
    expect(groups.every((g) => g.papers.length > 0)).toBe(true)
    const pending = p.documents.filter((d) => d.status === 'pending_upload')
    expect(pending.length).toBeGreaterThan(0)
    expect(pending.every((d) => d.required && d.path === '' && d.at === '')).toBe(true)
    const statuses = new Set(p.documents.map((d) => d.status))
    for (const s of ['pending_upload', 'uploaded', 'under_review', 'approved']) expect(statuses.has(s as never)).toBe(true)
  })

  it('uploading into a required paper fills it; the coordinator reviews and approves', () => {
    const data = fresh()
    const p = project(data)
    const sanction = p.documents.find((d) => d.title === 'Loan sanction letter')!
    expect(sanction.status).toBe('pending_upload')
    run(data, { type: 'document.add', project_id: p.id, document_id: sanction.id, stage_id: sanction.stage_id, title: '', path: 'attachments/sanction.pdf', file_name: 'sanction.pdf', by: 'cus_karthik' })
    const filled = project(data).documents.find((d) => d.id === sanction.id)!
    expect(filled).toMatchObject({ status: 'uploaded', path: 'attachments/sanction.pdf', file_name: 'sanction.pdf', title: 'Loan sanction letter', by: 'cus_karthik', at: NOW })
    expect(papersToReview(data, partner(data, 'par_meena')).some((x) => x.paper.id === sanction.id)).toBe(true)
    expect(papersToReview(data, partner(data, 'par_murugan'))).toEqual([])
    // filling it twice is refused
    expect(() => run(data, { type: 'document.add', project_id: p.id, document_id: sanction.id, stage_id: sanction.stage_id, title: '', path: 'attachments/b.pdf', file_name: 'b.pdf', by: 'cus_karthik' })).toThrow(EngineError)
    expect(() => run(data, { type: 'document.review', project_id: p.id, document_id: sanction.id, by: 'par_murugan', status: 'approved' })).toThrow(EngineError)
    run(data, { type: 'document.review', project_id: p.id, document_id: sanction.id, by: 'par_meena', status: 'under_review' })
    run(data, { type: 'document.review', project_id: p.id, document_id: sanction.id, by: 'par_meena', status: 'approved' })
    const done = project(data).documents.find((d) => d.id === sanction.id)!
    expect(done.status).toBe('approved')
    expect(done.history.map((h) => h.status)).toEqual(['uploaded', 'under_review', 'approved'])
  })

  it('sending a paper back needs a reason, and the customer can upload it again', () => {
    const data = fresh()
    const p = project(data)
    const bank = p.documents.find((d) => d.title === 'Bank statements (6 months)')!
    expect(() => run(data, { type: 'document.review', project_id: p.id, document_id: bank.id, by: 'par_meena', status: 'rejected' })).toThrow(EngineError)
    run(data, { type: 'document.review', project_id: p.id, document_id: bank.id, by: 'par_meena', status: 'rejected', note: 'Two months are missing' })
    expect(data.notifications.some((n) => n.type === 'document_rejected' && n.to.id === 'cus_karthik')).toBe(true)
    run(data, { type: 'document.add', project_id: p.id, document_id: bank.id, stage_id: bank.stage_id, title: '', path: 'attachments/bank2.pdf', file_name: 'bank2.pdf', by: 'cus_karthik' })
    expect(project(data).documents.find((d) => d.id === bank.id)!.status).toBe('uploaded')
  })

  it('a pending paper cannot be reviewed', () => {
    const data = fresh()
    const p = project(data)
    const cert = p.documents.find((d) => d.title === 'Completion certificate')!
    expect(() => run(data, { type: 'document.review', project_id: p.id, document_id: cert.id, by: 'par_meena', status: 'approved' })).toThrow(EngineError)
  })
})
