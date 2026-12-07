// End to end against the real Python workflow service. Nothing is mocked.
//
//   INIHOME_BACKEND_URL=http://127.0.0.1:8000 npm run test:integration
//
// Skipped when the address is not set, so `npm test` needs no server.
// The customer session and the partner session are two separate adapters, as in the
// two apps; they share only the device profile and the service.
import { describe, expect, it } from 'vitest'
import { BackendClient } from '../src/shared/backend/client'
import { IntegratedBackend, applyProfileAction, emptyProfile, type LocalProfile } from '../src/shared/backend/integrated'
import type { Action, Preferences, Project, Task, WorkflowData } from '../src/shared/types'
import { customerBuckets } from '../src/shared/engine/selectors'

const URL = process.env.INIHOME_BACKEND_URL
const PREFS: Preferences = { style: '', materials: [], priorities: [], contact_medium: 'whatsapp', language: 'en' }

describe.skipIf(!URL)('customer app and partner app against the workflow service', () => {
  const customerApp = new IntegratedBackend(new BackendClient({ baseUrl: URL ?? '' }))
  const partnerApp = new IntegratedBackend(new BackendClient({ baseUrl: URL ?? '' }))
  const raw = new BackendClient({ baseUrl: URL ?? '' })
  const profile: LocalProfile = emptyProfile()
  let customerId = ''
  let projectId = ''
  let coordinatorId = ''

  const view = async (app: IntegratedBackend): Promise<WorkflowData> => app.compose(profile, await app.snapshot(), 0, 'test')
  const projectIn = (data: WorkflowData): Project => {
    const p = data.projects.find((x) => x.id === projectId)
    if (!p) throw new Error('project missing')
    return p
  }
  const taskIn = (data: WorkflowData, backendTaskId: string): Task => {
    const task = projectIn(data).tasks.find((x) => x.backend?.task_id === backendTaskId)
    if (!task) throw new Error(`task ${backendTaskId} missing`)
    return task
  }
  const run = async (app: IntegratedBackend, action: Action): Promise<void> => {
    const outcome = await app.run(action)
    if (!outcome.ok) throw new Error(`${action.type}: ${outcome.error.code} ${outcome.error.message}`)
    if (outcome.profile) outcome.profile(profile)
  }

  it('1-2. customer starts a journey and the service creates the instance', async () => {
    const before = await view(customerApp)
    expect(before.meta.backend).toMatchObject({ reachable: true, auth: 'not_implemented' })
    const choices = before.journeys.filter((j) => !j.project_id).map((j) => j.id)
    expect(choices).toEqual(expect.arrayContaining(['WF_TN_NEWRES', 'WF_TN_PURCHASE']))

    const outcome = await customerApp.run({
      type: 'customer.onboard',
      input: { name: 'Test Customer', phone: '', journey_id: 'WF_TN_NEWRES', district: 'Coimbatore', town: 'Pollachi', site_address: '', budget_amount: 2500000, preferences: PREFS }
    })
    if (!outcome.ok) throw new Error(outcome.error.message)
    outcome.profile?.(profile)
    customerId = outcome.created_id ?? ''
    expect(profile.customers.map((c) => c.id)).toEqual([customerId])

    const instances = (await raw.listInstances()).filter((i) => i.customer_id === customerId)
    expect(instances).toHaveLength(1)
    expect(instances[0]).toMatchObject({ workflow_id: 'WF_TN_NEWRES', current_status: 'ACTIVE', total_budget: '2500000.00' })
    projectId = instances[0].instance_id

    applyProfileAction(
      profile,
      { type: 'partner.onboard', input: { name: 'Test Coordinator', role: 'coordinator', skills: [], category: '', service_area: ['Coimbatore'], contact_medium: 'phone_call', phone: '', about: '' } },
      new Date().toISOString()
    )
    coordinatorId = profile.partners[0].id
  })

  it('3-4. dashboard and to-do list show the state of the service', async () => {
    const data = await view(customerApp)
    const project = projectIn(data)
    const todo = await raw.getTodo(projectId)
    const dashboard = await raw.getDashboard(projectId)
    expect(project.backend?.dashboard).toMatchObject({ applicable_tasks: dashboard.applicable_tasks, closed_tasks: 0, total_budget: '2500000.00' })
    expect(project.tasks.filter((x) => x.state === 'ready').map((x) => x.id).sort()).toEqual(todo.actionable_now.map((i) => i.task_instance_id).sort())
    expect(project.tasks.filter((x) => x.state === 'pending')).toHaveLength(todo.upcoming_locked.length)
    // the journey of the project is the instance's task list, by phase
    const journey = data.journeys.find((j) => j.id === project.journey_id)
    expect(journey?.stages[0].title.en).toBe('Customer Onboarding')
    expect(journey?.stages.flatMap((s) => s.steps)).toHaveLength(project.tasks.length)
    // the first task belongs to the project manager; the customer's KYC to-do waits for it
    expect(taskIn(data, 'C01.01')).toMatchObject({ state: 'ready', actor_role: 'coordinator' })
    expect(taskIn(data, 'C01.02')).toMatchObject({ state: 'pending', actor_role: 'customer' })
    expect(customerBuckets(data, project).todos.some((x) => x.backend?.task_id === 'C01.02')).toBe(false)
  })

  it('6. partner starts and completes work of their role', async () => {
    const first = taskIn(await view(partnerApp), 'C01.01')
    await run(partnerApp, { type: 'task.start', project_id: projectId, task_id: first.id, by: coordinatorId })
    expect(taskIn(await view(partnerApp), 'C01.01').state).toBe('in_progress')
    await run(partnerApp, { type: 'task.finish', project_id: projectId, task_id: first.id, by: coordinatorId, note: 'Enquiry captured' })
    expect(taskIn(await view(partnerApp), 'C01.01').state).toBe('done')
  })

  it('12. the other session sees the change on its next refresh', async () => {
    const data = await view(customerApp)
    expect(taskIn(data, 'C01.01').state).toBe('done')
    const todos = customerBuckets(data, projectIn(data)).todos
    expect(todos.length).toBeGreaterThan(0)
    expect(todos.every((x) => x.actor_role === 'customer' && x.backend?.allowed_actions.includes('COMPLETE'))).toBe(true)
  })

  it('8. a blocked task shows as blocked in both apps, and the coordinator resolves it', async () => {
    // the API does not list a task's outcome codes, so the apps cannot raise this themselves;
    // DOCUMENT_MISSING on C01.02 is taken from the workbook for the test
    await raw.postAction(projectId, { action: 'REPORT_ISSUE', task_id: 'C01.02', outcome_code: 'DOCUMENT_MISSING' } as never)
    const seen = await view(customerApp)
    const task = taskIn(seen, 'C01.02')
    expect(task.state).toBe('blocked')
    expect(projectIn(seen).roadmap_progress[task.step_id]).toBe('blocked')
    expect(projectIn(seen).issues.find((i) => i.task_id === task.id)).toMatchObject({ type: 'blocked', resolved: false })
    expect(projectIn(seen).backend?.dashboard?.blocked_tasks).toBe(1)
    expect(customerBuckets(seen, projectIn(seen)).todos.some((x) => x.id === task.id)).toBe(false)

    const partnerSees = taskIn(await view(partnerApp), 'C01.02')
    expect(partnerSees.backend?.allowed_actions).toContain('RESOLVE_EXCEPTION')
    await run(partnerApp, { type: 'task.unblock', project_id: projectId, task_id: task.id, by: coordinatorId })
    const after = await view(customerApp)
    expect(taskIn(after, 'C01.02').state).toBe('ready')
    expect(projectIn(after).issues.filter((i) => i.type === 'blocked')).toEqual([])
  })

  it('5. customer completes an eligible task', async () => {
    const task = taskIn(await view(customerApp), 'C01.02')
    expect(task.state).toBe('ready')
    await run(customerApp, { type: 'todo.complete', project_id: projectId, task_id: task.id, note: 'KYC shared', by: customerId })
    const after = await view(customerApp)
    expect(taskIn(after, 'C01.02').state).toBe('done')
    expect(projectIn(after).backend?.dashboard?.closed_tasks).toBe(2)
  })

  it('a locked task is refused by the service with 409 and nothing changes', async () => {
    const locked = projectIn(await view(customerApp)).tasks.find((x) => x.state === 'pending')!
    const outcome = await partnerApp.run({ type: 'task.start', project_id: projectId, task_id: locked.id, by: coordinatorId })
    expect(outcome).toMatchObject({ ok: false, error: { code: 'bad_state' } })
    // straight to the service: it refuses too
    await expect(raw.postAction(projectId, { action: 'START', task_id: locked.backend!.task_id })).rejects.toMatchObject({ kind: 'conflict', status: 409 })
    expect(taskIn(await view(customerApp), locked.backend!.task_id).state).toBe('pending')
  })

  it('7. a task that needs approval goes through the approval flow of the service', async () => {
    for (const id of ['C01.03', 'C01.04', 'C01.05', 'C01.06']) {
      const data = await view(customerApp)
      const task = taskIn(data, id)
      if (task.state === 'done') continue
      await run(customerApp, { type: 'todo.complete', project_id: projectId, task_id: task.id, by: customerId })
    }
    const proposal = taskIn(await view(customerApp), 'C01.07')
    expect(proposal.backend).toMatchObject({ approval_required: true, status: 'NOT_STARTED', status_reason: 'READY' })
    expect(proposal.backend?.allowed_actions).not.toContain('COMPLETE')

    // the customer cannot complete it in one step: it is submitted and waits
    await run(customerApp, { type: 'todo.complete', project_id: projectId, task_id: proposal.id, note: 'Agreement signed', by: customerId })
    const waiting = await view(partnerApp)
    expect(taskIn(waiting, 'C01.07')).toMatchObject({ state: 'awaiting_review' })
    expect(taskIn(waiting, 'C01.07').backend?.status).toBe('PENDING_APPROVAL')
    expect(projectIn(waiting).approvals.find((a) => a.step_id === proposal.step_id)?.status).toBe('needed')

    await run(partnerApp, { type: 'task.approve', project_id: projectId, task_id: proposal.id, by: coordinatorId })
    expect(taskIn(await view(customerApp), 'C01.07').state).toBe('done')
  })

  it('9. history shows the actions the service recorded', async () => {
    const history = await raw.getHistory(projectId)
    const steps = history.filter((h) => h.task_id === 'C01.07').map((h) => h.new_status)
    expect(steps.slice(-3)).toEqual(['IN_PROGRESS', 'PENDING_APPROVAL', 'COMPLETED'])
    const task = taskIn(await view(customerApp), 'C01.07')
    expect(task.history.slice(-3).map((h) => h.to)).toEqual(['in_progress', 'awaiting_review', 'done'])
    expect(task.history.at(-1)?.by).toBe(coordinatorId)
    expect(task.history.at(-2)).toMatchObject({ by: customerId, note: 'Agreement signed' })
  })

  it('10. progress and expenses come from the service', async () => {
    const task = taskIn(await view(customerApp), 'C01.02')
    await run(customerApp, { type: 'expense.add', project_id: projectId, task_id: task.id, amount: '12500.50', description: 'Document fees', by: customerId })
    const bad = await customerApp.run({ type: 'expense.add', project_id: projectId, task_id: task.id, amount: '-5', by: customerId })
    expect(bad).toMatchObject({ ok: false, error: { code: 'expense_invalid' } })
    // the service itself answers 422 for a bad amount
    await expect(raw.addExpense(projectId, { task_id: 'C01.02', amount: '10.999' })).rejects.toMatchObject({ kind: 'validation', status: 422 })

    const dashboard = await raw.getDashboard(projectId)
    const shown = projectIn(await view(partnerApp))
    expect(dashboard.total_spent).toBe('12500.50')
    expect(shown.backend?.dashboard).toMatchObject({ total_spent: '12500.50', closed_tasks: dashboard.closed_tasks, percent_complete: dashboard.overall_percent_complete })
    expect(shown.tasks.find((x) => x.backend?.task_id === 'C01.02')?.backend?.actual_spent).toBe('12500.50')
    expect(dashboard.closed_tasks).toBe(7)
  })

  it('11. a fresh app (restart) reads the same state back', async () => {
    const restarted = new IntegratedBackend(new BackendClient({ baseUrl: URL ?? '' }))
    const fresh = projectIn(await view(restarted))
    const known = projectIn(await view(customerApp))
    expect(fresh.tasks.map((x) => [x.id, x.state])).toEqual(known.tasks.map((x) => [x.id, x.state]))
    expect(fresh.backend?.dashboard?.total_spent).toBe('12500.50')
  })

  it('a journey started on another device is shown with the id only', async () => {
    const data = await customerApp.compose(emptyProfile(), await customerApp.snapshot(), 0, 'test')
    expect(data.customers.find((c) => c.id === customerId)?.name).toBe(customerId)
  })

  it('unknown instance: 404 becomes a message with a next step', async () => {
    await expect(raw.getInstance('NO-SUCH-INSTANCE')).rejects.toMatchObject({ kind: 'not_found', status: 404, code: 'INSTANCE_NOT_FOUND' })
    const outcome = await customerApp.run({ type: 'task.start', project_id: 'NO-SUCH-INSTANCE', task_id: 'x', by: customerId })
    expect(outcome).toMatchObject({ ok: false, error: { code: 'not_found' } })
  })

  it('the client cannot waive: the service refuses waiver approvals with 403', async () => {
    const ready = projectIn(await view(customerApp)).tasks.find((x) => x.state === 'ready')!
    await expect(raw.postAction(projectId, { action: 'COMPLETE', task_id: ready.backend!.task_id, waiver_approvals: ['R_PROJECT_MANAGER'] } as never)).rejects.toMatchObject({ kind: 'forbidden', status: 403 })
  })
})
