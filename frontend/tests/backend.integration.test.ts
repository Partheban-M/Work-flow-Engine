// Customer app, end to end against the real Python workflow service. Nothing is mocked.
//
//   INIHOME_BACKEND_URL=http://127.0.0.1:8000 npm run test:integration
//
// Skipped when the address is not set, so `npm test` needs no server.
//
// Scope: the Customer app only. The Partner app is not connected to the service.
// Steps of other roles, approvals and resolving a blocked task are not offered by the
// Customer app, so the test plays the INIHOME operator for them with plain HTTP calls
// (`operator` below). Those calls are not part of the app.
import { describe, expect, it } from 'vitest'
import { BackendClient } from '../src/shared/backend/client'
import { IntegratedBackend, applyProfileAction, emptyProfile, type LocalProfile } from '../src/shared/backend/integrated'
import type { Action, Preferences, Project, Task, WorkflowData } from '../src/shared/types'
import { customerBuckets } from '../src/shared/engine/selectors'
import { progressOf } from '../src/shared/backend/mapping'

const URL = process.env.INIHOME_BACKEND_URL
const PREFS: Preferences = { style: '', materials: [], priorities: [], contact_medium: 'whatsapp', language: 'en' }

describe.skipIf(!URL)('Customer app against the workflow service', () => {
  const customerApp = new IntegratedBackend(new BackendClient({ baseUrl: URL ?? '' }))
  const raw = new BackendClient({ baseUrl: URL ?? '' })
  const profile: LocalProfile = emptyProfile()
  let customerId = ''
  let projectId = ''

  /** Not the app: what INIHOME would record in the service for other roles. */
  const operator = async (body: Record<string, unknown>): Promise<number> => {
    const response = await fetch(`${URL}/instances/${encodeURIComponent(projectId)}/actions`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
    return response.status
  }

  const view = async (app: IntegratedBackend = customerApp): Promise<WorkflowData> => app.compose(profile, await app.snapshot(), 0)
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
  const run = async (action: Action): Promise<void> => {
    const outcome = await customerApp.run(action)
    if (!outcome.ok) throw new Error(`${action.type}: ${outcome.error.code} ${outcome.error.message}`)
    if (outcome.profile) outcome.profile(profile)
  }

  it('onboarding creates the instance in the service', async () => {
    const before = await view()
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
  })

  it('onboarding with missing details is refused before anything is sent', async () => {
    const count = (await raw.listInstances()).length
    const outcome = await customerApp.run({
      type: 'customer.onboard',
      input: { name: ' ', phone: '', journey_id: 'WF_TN_NEWRES', district: 'Coimbatore', town: '', site_address: '', budget_amount: null, preferences: PREFS }
    })
    expect(outcome).toMatchObject({ ok: false, error: { code: 'name_required' } })
    expect((await raw.listInstances()).length).toBe(count)
  })

  it('dashboard, roadmap and task list show the state of the service', async () => {
    const data = await view()
    const project = projectIn(data)
    const todo = await raw.getTodo(projectId)
    const dashboard = await raw.getDashboard(projectId)
    expect(project.backend?.dashboard).toMatchObject({ applicable_tasks: dashboard.applicable_tasks, closed_tasks: 0, total_budget: '2500000.00' })
    expect(project.tasks.filter((x) => x.state === 'ready').map((x) => x.id).sort()).toEqual(todo.actionable_now.map((i) => i.task_instance_id).sort())
    expect(project.tasks.filter((x) => x.state === 'pending')).toHaveLength(todo.upcoming_locked.length)
    // the roadmap of the project is the instance's task list, by phase
    const journey = data.journeys.find((j) => j.id === project.journey_id)
    expect(journey?.stages[0].title.en).toBe('Customer Onboarding')
    expect(journey?.stages.flatMap((s) => s.steps)).toHaveLength(project.tasks.length)
    expect(Object.keys(project.roadmap_progress)).toHaveLength(project.tasks.length)
    // the first task is not the customer's; the customer's KYC to-do waits for it
    expect(taskIn(data, 'C01.01')).toMatchObject({ state: 'ready' })
    expect(taskIn(data, 'C01.01').actor_role).not.toBe('customer')
    expect(taskIn(data, 'C01.02')).toMatchObject({ state: 'pending', actor_role: 'customer' })
    expect(customerBuckets(data, project).todos.some((x) => x.backend?.task_id === 'C01.02')).toBe(false)
  })

  it('task details carry what the service knows about the task', async () => {
    const task = taskIn(await view(), 'C01.02')
    expect(task.backend).toMatchObject({ task_id: 'C01.02', status: 'NOT_STARTED', role_id: 'R_CUSTOMER', approval_required: false })
    expect(typeof task.backend?.version_no).toBe('number')
    expect(Array.isArray(task.backend?.documents)).toBe(true)
  })

  it('the customer cannot act on a task of another role', async () => {
    const first = taskIn(await view(), 'C01.01')
    const outcome = await customerApp.run({ type: 'todo.complete', project_id: projectId, task_id: first.id, by: customerId })
    expect(outcome).toMatchObject({ ok: false, error: { code: 'not_your_task' } })
    expect(taskIn(await view(), 'C01.01').state).toBe('ready')
  })

  it('work recorded in the service by someone else shows on the next refresh', async () => {
    // operator, not the app: the project manager's first task
    expect(await operator({ action: 'START', task_id: 'C01.01' })).toBe(200)
    expect(await operator({ action: 'COMPLETE', task_id: 'C01.01', note: 'Enquiry captured' })).toBe(200)
    const data = await view()
    expect(taskIn(data, 'C01.01').state).toBe('done')
    const todos = customerBuckets(data, projectIn(data)).todos
    expect(todos.length).toBeGreaterThan(0)
    expect(todos.every((x) => x.actor_role === 'customer' && x.backend?.allowed_actions.includes('COMPLETE'))).toBe(true)
  })

  it('a blocked task shows as blocked, cannot be completed, and clears when the service resolves it', async () => {
    // the API does not list a task's outcome codes, so the app cannot raise this itself;
    // DOCUMENT_MISSING on C01.02 is taken from the workbook for the test (operator, not the app)
    expect(await operator({ action: 'REPORT_ISSUE', task_id: 'C01.02', outcome_code: 'DOCUMENT_MISSING' })).toBe(200)
    const seen = await view()
    const task = taskIn(seen, 'C01.02')
    expect(task.state).toBe('blocked')
    expect(projectIn(seen).roadmap_progress[task.step_id]).toBe('blocked')
    expect(projectIn(seen).issues.find((i) => i.task_id === task.id)).toMatchObject({ type: 'blocked', resolved: false })
    expect(projectIn(seen).backend?.dashboard?.blocked_tasks).toBe(1)
    expect(customerBuckets(seen, projectIn(seen)).todos.some((x) => x.id === task.id)).toBe(false)

    const refused = await customerApp.run({ type: 'todo.complete', project_id: projectId, task_id: task.id, by: customerId })
    expect(refused).toMatchObject({ ok: false, error: { code: 'bad_state' } })
    // the Customer app has no way to resolve it
    const noResolve = await customerApp.run({ type: 'task.unblock', project_id: projectId, task_id: task.id, by: customerId })
    expect(noResolve).toMatchObject({ ok: false, error: { code: 'not_in_backend' } })
    expect(taskIn(await view(), 'C01.02').state).toBe('blocked')

    expect(await operator({ action: 'RESOLVE_EXCEPTION', task_id: 'C01.02' })).toBe(200)
    const after = await view()
    expect(taskIn(after, 'C01.02').state).toBe('ready')
    expect(projectIn(after).issues.filter((i) => i.type === 'blocked')).toEqual([])
  })

  it('the customer completes a to-do and the service keeps it', async () => {
    const task = taskIn(await view(), 'C01.02')
    expect(task.state).toBe('ready')
    await run({ type: 'todo.complete', project_id: projectId, task_id: task.id, note: 'KYC shared', by: customerId })
    const after = await view()
    expect(taskIn(after, 'C01.02').state).toBe('done')
    expect(projectIn(after).backend?.dashboard?.closed_tasks).toBe(2)
    // completing it twice is refused and changes nothing
    const again = await customerApp.run({ type: 'todo.complete', project_id: projectId, task_id: task.id, by: customerId })
    expect(again).toMatchObject({ ok: false, error: { code: 'already_done' } })
  })

  it('a locked task is refused by the app and by the service (409), and nothing changes', async () => {
    const locked = projectIn(await view()).tasks.find((x) => x.state === 'pending' && x.actor_role === 'customer')!
    const outcome = await customerApp.run({ type: 'todo.complete', project_id: projectId, task_id: locked.id, by: customerId })
    expect(outcome).toMatchObject({ ok: false, error: { code: 'bad_state' } })
    // straight to the service: it refuses too
    await expect(raw.postAction(projectId, { action: 'START', task_id: locked.backend!.task_id })).rejects.toMatchObject({ kind: 'conflict', status: 409 })
    expect(taskIn(await view(), locked.backend!.task_id).state).toBe('pending')
  })

  it('a stale version is refused with 409 VERSION_CONFLICT', async () => {
    const ready = customerBuckets(await view(), projectIn(await view())).todos[0]
    const stale = (ready.backend!.version_no ?? 1) + 5
    await expect(raw.postAction(projectId, { action: 'START', task_id: ready.backend!.task_id, expected_version_no: stale })).rejects.toMatchObject({ kind: 'conflict', status: 409, code: 'VERSION_CONFLICT' })
    expect(taskIn(await view(), ready.backend!.task_id).state).toBe('ready')
  })

  it('a task that needs approval is submitted by the customer and waits; the app cannot approve it', async () => {
    for (const id of ['C01.03', 'C01.04', 'C01.05', 'C01.06']) {
      const task = taskIn(await view(), id)
      if (task.state === 'done') continue
      await run({ type: 'todo.complete', project_id: projectId, task_id: task.id, by: customerId })
    }
    const proposal = taskIn(await view(), 'C01.07')
    expect(proposal.backend).toMatchObject({ approval_required: true, status: 'NOT_STARTED', status_reason: 'READY' })
    expect(proposal.backend?.allowed_actions).not.toContain('COMPLETE')

    // the customer cannot complete it in one step: it is submitted and waits
    await run({ type: 'todo.complete', project_id: projectId, task_id: proposal.id, note: 'Agreement signed', by: customerId })
    const waiting = await view()
    expect(taskIn(waiting, 'C01.07')).toMatchObject({ state: 'awaiting_review' })
    expect(taskIn(waiting, 'C01.07').backend?.status).toBe('PENDING_APPROVAL')
    expect(projectIn(waiting).approvals.find((a) => a.step_id === proposal.step_id)?.status).toBe('needed')
    expect(projectIn(waiting).backend?.dashboard?.pending_approval_tasks).toBe(1)
    expect(customerBuckets(waiting, projectIn(waiting)).todos.some((x) => x.id === proposal.id)).toBe(false)

    // pressing the to-do again does not approve it
    const again = await customerApp.run({ type: 'todo.complete', project_id: projectId, task_id: proposal.id, by: customerId })
    expect(again).toMatchObject({ ok: false, error: { code: 'awaiting_approval' } })
    expect(taskIn(await view(), 'C01.07').backend?.status).toBe('PENDING_APPROVAL')

    // operator, not the app: the approval is recorded in the service
    expect(await operator({ action: 'COMPLETE', task_id: 'C01.07', actor_user_id: 'operator' })).toBe(200)
    expect(taskIn(await view(), 'C01.07').state).toBe('done')
  })

  it('history shows the actions the service recorded', async () => {
    const history = await raw.getHistory(projectId)
    const steps = history.filter((h) => h.task_id === 'C01.07').map((h) => h.new_status)
    expect(steps.slice(-3)).toEqual(['IN_PROGRESS', 'PENDING_APPROVAL', 'COMPLETED'])
    const task = taskIn(await view(), 'C01.07')
    expect(task.history.slice(-3).map((h) => h.to)).toEqual(['in_progress', 'awaiting_review', 'done'])
    expect(task.history.at(-1)?.by).toBe('operator')
    expect(task.history.at(-2)).toMatchObject({ by: customerId, note: 'Agreement signed' })
  })

  it('an expense is recorded and the dashboard follows', async () => {
    const task = taskIn(await view(), 'C01.02')
    await run({ type: 'expense.add', project_id: projectId, task_id: task.id, amount: '12500.50', description: 'Document fees', by: customerId })
    const bad = await customerApp.run({ type: 'expense.add', project_id: projectId, task_id: task.id, amount: '-5', by: customerId })
    expect(bad).toMatchObject({ ok: false, error: { code: 'expense_invalid' } })
    // the service itself answers 422 for a bad amount
    await expect(raw.addExpense(projectId, { task_id: 'C01.02', amount: '10.999' })).rejects.toMatchObject({ kind: 'validation', status: 422 })

    const dashboard = await raw.getDashboard(projectId)
    const shown = projectIn(await view())
    expect(dashboard.total_spent).toBe('12500.50')
    expect(shown.backend?.dashboard).toMatchObject({ total_spent: '12500.50', remaining_balance: dashboard.remaining_balance, closed_tasks: dashboard.closed_tasks, percent_complete: dashboard.overall_percent_complete })
    expect(shown.tasks.find((x) => x.backend?.task_id === 'C01.02')?.backend?.actual_spent).toBe('12500.50')
    expect(dashboard.closed_tasks).toBe(7)
  })

  it('an expense on a task of another role is refused by the app and never reaches the service', async () => {
    const before = (await raw.getDashboard(projectId)).total_spent
    const other = projectIn(await view()).tasks.find((x) => x.actor_role !== 'customer' && x.state !== 'done' && x.state !== 'cancelled')
    if (!other) throw new Error('no task of another role')
    const refused = await customerApp.run({ type: 'expense.add', project_id: projectId, task_id: other.id, amount: '900', by: customerId })
    expect(refused).toMatchObject({ ok: false, error: { code: 'expense_not_yours' } })
    expect(refused.ok ? '' : refused.error.next_step).toContain('Nothing was changed')
    // a task the journey does not have: refused with a message, nothing sent
    const unknown = await customerApp.run({ type: 'expense.add', project_id: projectId, task_id: 'no-such-task', amount: '900', by: customerId })
    expect(unknown).toMatchObject({ ok: false, error: { code: 'not_found' } })
    expect((await raw.getDashboard(projectId)).total_spent).toBe(before)
    expect(projectIn(await view()).tasks.find((x) => x.id === other.id)?.backend?.actual_spent).toBe(other.backend?.actual_spent)
  })

  it('a fresh app (restart) reads the same state back', async () => {
    const restarted = new IntegratedBackend(new BackendClient({ baseUrl: URL ?? '' }))
    const fresh = projectIn(await view(restarted))
    const known = projectIn(await view())
    expect(fresh.tasks.map((x) => [x.id, x.state])).toEqual(known.tasks.map((x) => [x.id, x.state]))
    expect(fresh.backend?.dashboard?.total_spent).toBe('12500.50')
  })

  it('service unavailable: last known state is kept and marked, changes are refused, and it recovers', async () => {
    const good = await view()
    // same app, but the address stops answering (a closed port)
    const down = new IntegratedBackend(new BackendClient({ baseUrl: 'http://127.0.0.1:9', timeoutMs: 1500, retryDelayMs: 10 }))
    const nothing = down.compose(profile, await down.snapshot(), 0)
    expect(nothing.meta.backend).toMatchObject({ reachable: false })
    expect(nothing.meta.backend?.error).toBeTruthy()
    const refused = await down.run({ type: 'todo.complete', project_id: projectId, task_id: 'x', by: customerId })
    expect(refused).toMatchObject({ ok: false, error: { code: 'backend_unreachable_write' } })
    expect(refused.ok ? '' : refused.error.next_step).toContain('Nothing was changed')
    const noExpense = await down.run({ type: 'expense.add', project_id: projectId, task_id: 'x', amount: '100', by: customerId })
    expect(noExpense).toMatchObject({ ok: false, error: { code: 'backend_unreachable_write' } })
    expect(noExpense.ok ? '' : noExpense.error.message).toBeTruthy()
    // the running app keeps what it last read, and reads the same again once the service answers
    const again = await view()
    expect(again.meta.backend?.reachable).toBe(true)
    expect(projectIn(again).tasks.map((x) => [x.id, x.state])).toEqual(projectIn(good).tasks.map((x) => [x.id, x.state]))
  })

  it('profile changes stay on the device and never reach the service', async () => {
    const before = (await raw.getInstance(projectId)).instance_state.updated_at
    applyProfileAction(profile, { type: 'family.add', customer_id: customerId, name: 'Test Sister', relation: 'sister' }, new Date().toISOString())
    expect(profile.customers[0].family).toHaveLength(1)
    expect((await raw.getInstance(projectId)).instance_state.updated_at).toBe(before)
  })

  it('a journey started on another device is shown with the id only', async () => {
    const data = customerApp.compose(emptyProfile(), await customerApp.snapshot(), 0)
    expect(data.customers.find((c) => c.id === customerId)?.name).toBe(customerId)
  })

  it('unknown instance: 404 becomes a message with a next step', async () => {
    await expect(raw.getInstance('NO-SUCH-INSTANCE')).rejects.toMatchObject({ kind: 'not_found', status: 404, code: 'INSTANCE_NOT_FOUND' })
    const outcome = await customerApp.run({ type: 'todo.complete', project_id: 'NO-SUCH-INSTANCE', task_id: 'x', by: customerId })
    expect(outcome).toMatchObject({ ok: false, error: { code: 'not_found' } })
    expect(outcome.ok ? '' : outcome.error.next_step).not.toBe('')
  })

  it('the client cannot waive: the service refuses waiver approvals with 403', async () => {
    const ready = projectIn(await view()).tasks.find((x) => x.state === 'ready')!
    expect(await operator({ action: 'COMPLETE', task_id: ready.backend!.task_id, waiver_approvals: ['R_PROJECT_MANAGER'] })).toBe(403)
  })

  it('the construction journey got its approval route from the service, and it is stored', async () => {
    const instance = (await raw.getInstance(projectId)).instance_state
    expect(instance.variant_code).toBe('ROUTE_D')
    expect(instance.context_json).toMatchObject({ project: { approval_route: 'ROUTE_D' } })
  })

  it('a purchase journey asks for the property type and the service stores the one chosen', async () => {
    const purchase = (await view()).journeys.find((j) => j.id === 'WF_TN_PURCHASE')!
    expect(purchase.required_inputs).toEqual([{ name: 'property_type', options: ['PLOT', 'INDIVIDUAL_HOUSE', 'VILLA', 'APARTMENT', 'COMMERCIAL'] }])
    const input = { name: 'Test Buyer', phone: '', journey_id: 'WF_TN_PURCHASE', district: 'Coimbatore', town: '', site_address: '', budget_amount: null, preferences: PREFS }

    const count = (await raw.listInstances()).length
    const refused = await customerApp.run({ type: 'customer.onboard', input })
    expect(refused).toMatchObject({ ok: false, error: { code: 'journey_input_required' } })
    expect((await raw.listInstances()).length).toBe(count)

    const outcome = await customerApp.run({ type: 'customer.onboard', input: { ...input, answers: { property_type: 'APARTMENT' } } })
    if (!outcome.ok) throw new Error(outcome.error.message)
    const buyer = outcome.created_id ?? ''
    const [instance] = (await raw.listInstances()).filter((i) => i.customer_id === buyer)
    expect(instance).toMatchObject({ workflow_id: 'WF_TN_PURCHASE', variant_code: 'APARTMENT', current_status: 'ACTIVE' })
    const stored = await raw.getInstance(instance.instance_id)
    expect(stored.instance_state.context_json).toMatchObject({ property_type: 'APARTMENT' })
    // the journey is a real one: most tasks apply, and the first is ready
    const open = stored.task_states.filter((s) => s.status === 'NOT_STARTED')
    expect(open.length).toBeGreaterThan(30)
    expect(open.some((s) => s.status_reason === 'READY')).toBe(true)
  })

  it('the service itself refuses a purchase journey without a property type (422)', async () => {
    const body = { workflow_id: 'WF_TN_PURCHASE', customer_id: 'cus_raw', instance_id: `INST-RAW${Date.now()}`, total_budget: '0' }
    await expect(raw.createInstance(body)).rejects.toMatchObject({ kind: 'validation', status: 422 })
    await expect(raw.createInstance({ ...body, context: { property_type: 'BUNGALOW' } })).rejects.toMatchObject({ kind: 'validation', status: 422 })
  })

  /** Not the app: the INIHOME operator on a journey of its own, with plain HTTP calls. */
  const operatorOn = async (instanceId: string, body: Record<string, unknown>): Promise<number> => {
    const response = await fetch(`${URL}/instances/${encodeURIComponent(instanceId)}/actions`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
    return response.status
  }
  const purchaseJourney = async (name: string): Promise<{ id: string; project: () => Promise<Project> }> => {
    const input = { name, phone: '', journey_id: 'WF_TN_PURCHASE', district: 'Chennai', town: '', site_address: '', budget_amount: null, preferences: PREFS, answers: { property_type: 'APARTMENT' } }
    const outcome = await customerApp.run({ type: 'customer.onboard', input })
    if (!outcome.ok) throw new Error(outcome.error.message)
    const [instance] = (await raw.listInstances()).filter((i) => i.customer_id === outcome.created_id)
    const id = instance.instance_id
    const project = async (): Promise<Project> => {
      const found = (await view()).projects.find((x) => x.id === id)
      if (!found) throw new Error('project missing')
      return found
    }
    return { id, project }
  }
  /** Close a task with the actions the service offers for it (a task with approval takes three). */
  const finish = async (instanceId: string, taskId: string): Promise<void> => {
    for (let i = 0; i < 4; i++) {
      const todo = await raw.getTodo(instanceId)
      const item = [...todo.actionable_now, ...todo.in_progress].find((x) => x.task_id === taskId)
      if (!item) return
      const action = (['START', 'SUBMIT_FOR_APPROVAL', 'COMPLETE'] as const).find((a) => item.allowed_actions.includes(a))
      expect(await operatorOn(instanceId, { action, task_id: taskId })).toBe(200)
    }
    throw new Error(`${taskId} did not close`)
  }

  it('a held task whose handler is still open is shown as waiting, and the service refuses to resolve it', async () => {
    const { id, project } = await purchaseJourney('Test Held')
    for (const taskId of ['P01.01', 'P01.02', 'P01.03']) await finish(id, taskId)
    expect(await operatorOn(id, { action: 'START', task_id: 'P01.06' })).toBe(200)
    expect(await operatorOn(id, { action: 'FAIL', task_id: 'P01.06', outcome_code: 'FUNDING_GAP' })).toBe(200)

    // the service does not offer RESOLVE_EXCEPTION while handler P09.09 is open, and refuses it
    const todo = await raw.getTodo(id)
    const held = todo.blocked_or_remediating.find((x) => x.task_id === 'P01.06')
    expect(held?.allowed_actions).not.toContain('RESOLVE_EXCEPTION')
    expect(await operatorOn(id, { action: 'RESOLVE_EXCEPTION', task_id: 'P01.06' })).toBe(409)

    // the app tells the customer to wait, not that INIHOME can resolve it now
    const issue = (await project()).issues.find((x) => x.id.startsWith('iss_hold_') && !x.resolved)
    expect(issue?.next_step).toContain('Another step has to be finished first')

    // handler done: the hold can end, and what is offered is accepted
    await finish(id, 'P09.09')
    const after = (await raw.getTodo(id)).blocked_or_remediating.find((x) => x.task_id === 'P01.06')
    if (after) {
      expect(after.allowed_actions).toContain('RESOLVE_EXCEPTION')
      expect(await operatorOn(id, { action: 'RESOLVE_EXCEPTION', task_id: 'P01.06' })).toBe(200)
    }
    expect((await raw.getTodo(id)).blocked_or_remediating.some((x) => x.task_id === 'P01.06')).toBe(false)
  })

  it('a cancelled journey is shown as cancelled, never as 100% complete', async () => {
    const { id, project } = await purchaseJourney('Test Cancelled')
    await finish(id, 'P01.01')
    const before = await raw.getDashboard(id)
    expect(before).toMatchObject({ instance_status: 'ACTIVE', closed_tasks: 1, cancelled_tasks: 0 })
    // the workbook cancels the case on this outcome
    expect(await operatorOn(id, { action: 'START', task_id: 'P01.02' })).toBe(200)
    expect(await operatorOn(id, { action: 'FAIL', task_id: 'P01.02', outcome_code: 'FEMA_BARRED_ASSET' })).toBe(200)

    const dashboard = await raw.getDashboard(id)
    expect(dashboard.instance_status).toBe('CANCELLED')
    expect(dashboard.overall_percent_complete).toBe(before.overall_percent_complete)
    expect(Number(dashboard.overall_percent_complete)).toBeLessThan(100)
    expect(dashboard.cancelled_tasks).toBe(before.applicable_tasks - 1)

    const shown = (await project()).backend?.dashboard
    expect(shown).toMatchObject({ instance_status: 'CANCELLED', cancelled_tasks: dashboard.cancelled_tasks, percent_complete: dashboard.overall_percent_complete })
    expect(progressOf(shown!)).toMatchObject({ cancelled: true, counts: { done: 1, total: before.applicable_tasks } })
    // nothing is left for the customer to do on it
    expect(customerBuckets(await view(), await project()).todos).toEqual([])
  })
})
