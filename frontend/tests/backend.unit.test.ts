// The Customer app's HTTP adapter without a server: request shapes, retries and error mapping.
import { describe, expect, it } from 'vitest'
import { BackendClient, BackendError } from '../src/shared/backend/client'
import { IntegratedBackend, applyProfileAction, emptyProfile, routeOf } from '../src/shared/backend/integrated'
import { actorRoleFor, dashboardFor, errorFor, progressOf, roleLabel, stateFor, templateJourney } from '../src/shared/backend/mapping'
import type { Dashboard } from '../src/shared/backend/client'
import { t } from '../src/shared/strings'
import type { Action, OnboardCustomerInput } from '../src/shared/types'

type Call = { method: string; url: string; body: unknown }

function fakeFetch(answers: (Response | Error)[]): { fetchImpl: typeof fetch; calls: Call[] } {
  const calls: Call[] = []
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ method: init?.method ?? 'GET', url: String(input), body: init?.body ? JSON.parse(String(init.body)) : undefined })
    const next = answers.shift()
    if (!next) throw new Error('no more answers')
    if (next instanceof Error) throw next
    return next
  }) as typeof fetch
  return { fetchImpl, calls }
}

const json = (status: number, body: unknown): Response => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
const client = (answers: (Response | Error)[]) => {
  const fake = fakeFetch(answers)
  return { api: new BackendClient({ baseUrl: 'http://service.test/', fetchImpl: fake.fetchImpl, retryDelayMs: 1, timeoutMs: 200 }), calls: fake.calls }
}

async function failure(promise: Promise<unknown>): Promise<BackendError> {
  try {
    await promise
  } catch (error) {
    expect(error).toBeInstanceOf(BackendError)
    return error as BackendError
  }
  throw new Error('expected a failure')
}

describe('BackendClient', () => {
  it('calls only the documented paths and strips the trailing slash', async () => {
    const { api, calls } = client([json(200, []), json(200, []), json(200, {}), json(200, {}), json(200, {}), json(200, [])])
    await api.listWorkflows()
    await api.listInstances()
    await api.getInstance('I 1')
    await api.getTodo('I1')
    await api.getDashboard('I1')
    await api.getHistory('I1')
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual([
      'GET http://service.test/workflows',
      'GET http://service.test/instances',
      'GET http://service.test/instances/I%201',
      'GET http://service.test/instances/I1/todo',
      'GET http://service.test/instances/I1/dashboard',
      'GET http://service.test/instances/I1/history'
    ])
  })

  it('maps 404, 409, 422 and 403 to their kinds and keeps the service code', async () => {
    const { api } = client([
      json(404, { code: 'INSTANCE_NOT_FOUND', message: 'missing', details: {} }),
      json(409, { code: 'CONCURRENT_MODIFICATION', message: 'changed', details: {} }),
      json(422, { detail: [{ loc: ['body', 'amount'], msg: 'Input should be greater than 0' }] }),
      json(403, { code: 'WAIVER_APPROVALS_NOT_ACCEPTED', message: 'no', details: {} })
    ])
    const notFound = await failure(api.getInstance('x'))
    expect([notFound.kind, notFound.status, notFound.code]).toEqual(['not_found', 404, 'INSTANCE_NOT_FOUND'])
    const conflict = await failure(api.postAction('I1', { action: 'COMPLETE', task_id: 'C01.01' }))
    expect([conflict.kind, conflict.code]).toEqual(['conflict', 'CONCURRENT_MODIFICATION'])
    const invalid = await failure(api.addExpense('I1', { task_id: 'C01.01', amount: '0' }))
    expect(invalid.kind).toBe('validation')
    expect(invalid.message).toBe('amount: Input should be greater than 0')
    expect((await failure(api.postAction('I1', { action: 'COMPLETE', task_id: 'C01.01' }))).kind).toBe('forbidden')
  })

  it('tries a read again after a lost connection or a 5xx, and then succeeds', async () => {
    const { api, calls } = client([new TypeError('fetch failed'), json(503, {}), json(200, [{ workflow_id: 'W' }])])
    expect(await api.listWorkflows()).toEqual([{ workflow_id: 'W' }])
    expect(calls).toHaveLength(3)
  })

  it('never repeats an action by itself', async () => {
    const { api, calls } = client([new TypeError('fetch failed'), json(200, {})])
    expect((await failure(api.postAction('I1', { action: 'START', task_id: 'C01.01' }))).kind).toBe('network')
    expect(calls).toHaveLength(1)
  })

  it('a create whose answer was lost is sent again and is not created twice', async () => {
    const created = { instance_state: { instance_id: 'I1' }, task_states: [] }
    const { api, calls } = client([new TypeError('fetch failed'), json(409, { code: 'CONCURRENT_MODIFICATION', message: 'exists', details: {} }), json(200, created)])
    const result = await api.createInstance({ workflow_id: 'W', customer_id: 'c', instance_id: 'I1', total_budget: '0' })
    expect(result).toEqual(created)
    expect(calls.map((c) => c.method)).toEqual(['POST', 'POST', 'GET'])
  })

  it('reports a timeout', async () => {
    const slow = ((_: unknown, init?: RequestInit) =>
      new Promise((_resolve, reject) => init?.signal?.addEventListener('abort', () => reject(new Error('aborted'))))) as typeof fetch
    const api = new BackendClient({ baseUrl: 'http://service.test', fetchImpl: slow, timeoutMs: 20, readRetries: 0 })
    expect((await failure(api.listInstances())).kind).toBe('timeout')
  })
})

describe('mapping', () => {
  it('maps service statuses to the states the screens know', () => {
    expect(stateFor('NOT_STARTED', 'READY')).toBe('ready')
    expect(stateFor('NOT_STARTED', 'LOCKED')).toBe('pending')
    expect(stateFor('IN_PROGRESS', null)).toBe('in_progress')
    expect(stateFor('PENDING_APPROVAL', null)).toBe('awaiting_review')
    expect(stateFor('COMPLETED', null)).toBe('done')
    expect(stateFor('WAIVED', null)).toBe('done')
    expect(stateFor('BLOCKED', null)).toBe('blocked')
    expect(stateFor('REMEDIATING', null)).toBe('rework')
    expect(stateFor('CANCELLED', null)).toBe('cancelled')
  })

  it('tells the customer tasks from all others, and labels others by workbook role', () => {
    expect(actorRoleFor('R_CUSTOMER')).toBe('customer')
    for (const other of ['R_CONTRACTOR', 'R_LEGAL', 'R_SELLER', 'R_PROJECT_MANAGER', null]) expect(actorRoleFor(other)).not.toBe('customer')
    expect(roleLabel('R_SUB_REGISTRAR')).toBe('Sub registrar')
    expect(roleLabel('R_LEGAL')).toBe('Legal')
    expect(roleLabel('R_QA_ENGINEER')).toBe('QA engineer')
    expect(roleLabel('R_GOVT_AUTHORITY')).toBe('Government authority')
    expect(roleLabel(null)).toBe('')
  })

  it('every failure gets a message and a next step', () => {
    for (const kind of ['network', 'timeout', 'not_found', 'conflict', 'validation', 'forbidden', 'server', 'bad_response', 'client'] as const) {
      const error = errorFor(new BackendError(kind, 'detail text', 400, null), true)
      expect(error.message).not.toMatch(/^errors\./)
      expect(error.next_step).not.toMatch(/^errors\./)
    }
    expect(errorFor(new BackendError('conflict', 'x', 409, 'CONCURRENT_MODIFICATION'), true).code).toBe('backend_concurrent')
    expect(errorFor(new BackendError('conflict', 'x', 409, 'VERSION_CONFLICT'), true).code).toBe('backend_concurrent')
    expect(errorFor(new BackendError('conflict', 'x', 409, 'DATABASE_BUSY'), true).code).toBe('backend_concurrent')
    // a task that waits for its starting event is a conflict with a readable reason, not a retry
    expect(errorFor(new BackendError('conflict', 'waiting for the event', 409, 'AWAITING_TRIGGER'), true).code).toBe('backend_conflict')
    expect(errorFor(new BackendError('network', 'x'), true).next_step).toContain('Nothing was changed')
  })
})

describe('dashboard: a cancelled journey is not a finished one', () => {
  const dashboard = (over: Partial<Dashboard>): Dashboard => ({
    as_of: '2026-12-07T00:00:00Z',
    instance_status: 'ACTIVE',
    cancelled_tasks: 0,
    overall_percent_complete: '2.44',
    applicable_tasks: 41,
    closed_tasks: 1,
    ready_tasks: 1,
    in_progress_tasks: 0,
    pending_approval_tasks: 0,
    blocked_tasks: 0,
    remediating_tasks: 0,
    remaining_days: '193.00',
    expected_completion_at: null,
    sla_breached_task_ids: [],
    total_budget: '0.00',
    total_estimated_cost: '0.00',
    total_spent: '0.00',
    remaining_balance: '0.00',
    is_over_budget: false,
    ...over
  })

  it('an active journey keeps its numbers', () => {
    const view = dashboardFor(dashboard({}))
    expect(view.instance_status).toBe('ACTIVE')
    expect(progressOf(view)).toEqual({ cancelled: false, counts: { done: 1, total: 41, percent: 2.44 } })
  })

  it('a completed journey is 100%', () => {
    const view = dashboardFor(dashboard({ instance_status: 'COMPLETED', closed_tasks: 41, overall_percent_complete: '100.00' }))
    expect(progressOf(view)).toEqual({ cancelled: false, counts: { done: 41, total: 41, percent: 100 } })
  })

  it('a cancelled journey says so and counts the cancelled tasks as not done', () => {
    // what the service sends after a case is cancelled with one task done
    const view = dashboardFor(dashboard({ instance_status: 'CANCELLED', applicable_tasks: 1, closed_tasks: 1, cancelled_tasks: 40 }))
    expect(view.instance_status).toBe('CANCELLED')
    const progress = progressOf(view)
    expect(progress).toEqual({ cancelled: true, counts: { done: 1, total: 41, percent: 2.44 } })
    const line = t('backend.summary.progress_cancelled', progress.counts)
    expect(line).toContain('cancelled')
    expect(line).toContain('1 of 41')
    expect(line).not.toContain('100')
    expect(t('backend.summary.cancelled')).toBe('Cancelled')
  })
})

describe('starting a journey: what the workflow needs first', () => {
  const TYPES = ['PLOT', 'INDIVIDUAL_HOUSE', 'VILLA', 'APARTMENT', 'COMMERCIAL']
  const summary = (id: string, required: boolean) => ({
    workflow_id: id,
    workflow_version: '1.0.0',
    workflow_name: id,
    is_active: true,
    task_count: 3,
    phase_count: 1,
    variants: TYPES,
    required_context: required ? [{ variable_name: 'property_type', data_type: 'ENUM', allowed_values: TYPES }] : []
  })
  const workflows = [summary('WF_TN_NEWRES', false), summary('WF_TN_PURCHASE', true)]
  const created = { instance_state: { instance_id: 'I' }, task_states: [], events: [], external_actions: [] }
  const input = (journey: string, answers?: Record<string, string>): OnboardCustomerInput => ({
    name: 'Test Customer',
    phone: '',
    journey_id: journey,
    district: 'Coimbatore',
    town: '',
    site_address: '',
    budget_amount: null,
    preferences: { style: '', materials: [], priorities: [], contact_medium: 'whatsapp', language: 'en' },
    ...(answers ? { answers } : {})
  })

  it('the journey choice carries the property types the service allows, and nothing for construction', () => {
    expect(templateJourney(workflows[1]).required_inputs).toEqual([{ name: 'property_type', options: TYPES }])
    expect(templateJourney(workflows[0]).required_inputs).toEqual([])
    // a service that does not report required_context yet still gives a usable choice
    const { required_context: _dropped, ...older } = workflows[1]
    expect(templateJourney(older).required_inputs).toEqual([])
  })

  it.each(TYPES)('a purchase journey sends the chosen property type %s in the context', async (type) => {
    const { api, calls } = client([json(200, workflows), json(201, created)])
    const outcome = await new IntegratedBackend(api).run({ type: 'customer.onboard', input: input('WF_TN_PURCHASE', { property_type: type }) })
    expect(outcome.ok).toBe(true)
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual(['GET http://service.test/workflows', 'POST http://service.test/instances'])
    expect(calls[1].body).toMatchObject({ workflow_id: 'WF_TN_PURCHASE', context: { property_type: type }, total_budget: '0' })
    expect(calls[1].body).not.toHaveProperty('actor_role_id')
  })

  it.each([undefined, {}, { property_type: '' }, { property_type: 'BUNGALOW' }, { other: 'PLOT' }])('a purchase journey without a supported property type is refused before anything is created (%o)', async (answers) => {
    const { api, calls } = client([json(200, workflows)])
    const outcome = await new IntegratedBackend(api).run({ type: 'customer.onboard', input: input('WF_TN_PURCHASE', answers as Record<string, string> | undefined) })
    expect(outcome).toMatchObject({ ok: false, error: { code: 'journey_input_required' } })
    expect(outcome.ok ? '' : outcome.error.next_step).not.toBe('')
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0)
  })

  describe('a required value that is not a choice (the app cannot ask for it)', () => {
    // not the current dataset: property_value is not required today. This guards the app if a number ever is.
    const needsNumber = { ...summary('WF_TN_PURCHASE', true), required_context: [...summary('WF_TN_PURCHASE', true).required_context, { variable_name: 'property_value', data_type: 'NUMBER', allowed_values: [] as string[] }] }

    it('the journey choice says which value cannot be collected, and still offers the property types', () => {
      const journey = templateJourney(needsNumber)
      expect(journey.unsupported_inputs).toEqual(['property_value'])
      expect(journey.required_inputs).toEqual([{ name: 'property_type', options: TYPES }])
      expect(templateJourney(workflows[1]).unsupported_inputs).toEqual([])
      expect(templateJourney(workflows[0]).unsupported_inputs).toEqual([])
    })

    it.each([{ property_type: 'PLOT' }, { property_type: 'PLOT', property_value: '5000000' }, undefined])('the journey is refused with the missing input named, and nothing is created (%o)', async (answers) => {
      const { api, calls } = client([json(200, [workflows[0], needsNumber])])
      const outcome = await new IntegratedBackend(api).run({ type: 'customer.onboard', input: input('WF_TN_PURCHASE', answers as Record<string, string> | undefined) })
      expect(outcome).toMatchObject({ ok: false, error: { code: 'journey_input_unsupported' } })
      if (outcome.ok) throw new Error('expected a refusal')
      expect(outcome.error.message).toContain('property_value')
      expect(outcome.error.next_step).toContain('property_value')
      expect(outcome.error.message).not.toContain('{input}')
      // never sent without the value, and never with a made-up one
      expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0)
    })

    it('the property-type flow is unchanged when every required value is a choice', async () => {
      const { api, calls } = client([json(200, workflows), json(201, created)])
      const outcome = await new IntegratedBackend(api).run({ type: 'customer.onboard', input: input('WF_TN_PURCHASE', { property_type: 'VILLA' }) })
      expect(outcome.ok).toBe(true)
      expect(calls[1].body).toMatchObject({ workflow_id: 'WF_TN_PURCHASE', context: { property_type: 'VILLA' } })
      expect(Object.keys((calls[1].body as { context: Record<string, string> }).context)).toEqual(['property_type'])
    })
  })

  it('a construction journey sends no context: the service chooses and stores the approval route', async () => {
    const { api, calls } = client([json(200, workflows), json(201, created)])
    const outcome = await new IntegratedBackend(api).run({ type: 'customer.onboard', input: input('WF_TN_NEWRES', { property_type: 'PLOT' }) })
    expect(outcome.ok).toBe(true)
    expect(calls[1].body).toMatchObject({ workflow_id: 'WF_TN_NEWRES' })
    expect(calls[1].body).not.toHaveProperty('context')
  })
})

describe('integrated mode routing', () => {
  it('refuses what the service cannot do, without calling it', async () => {
    const unsupported: Action[] = [
      { type: 'appointment.cancel', project_id: 'p', appointment_id: 'a' },
      { type: 'todo.delegate', project_id: 'p', task_id: 't', member_id: 'm' },
      { type: 'availability.set', partner_id: 'p', start: '', end: '', status: 'free' },
      { type: 'catalogue.remove', vendor_id: 'v', item_id: 'i' },
      { type: 'task.reschedule', project_id: 'p', task_id: 't', by: 'b', due: '' },
      { type: 'inspection.record', project_id: 'p', task_id: 't', by: 'b', checklist: [] },
      { type: 'change_request.add', project_id: 'p', text: 'x', by: 'b' },
      // Partner work is outside the Customer integration
      { type: 'task.start', project_id: 'p', task_id: 't', by: 'b' },
      { type: 'task.finish', project_id: 'p', task_id: 't', by: 'b', note: 'done' },
      { type: 'task.unblock', project_id: 'p', task_id: 't', by: 'b' },
      { type: 'partner.onboard', input: { name: 'Test Mason', role: 'labour', skills: ['masonry'], category: '', service_area: ['Coimbatore'], contact_medium: 'phone_call', phone: '', about: '' } }
    ]
    for (const action of unsupported) expect(routeOf(action)).toBe('unsupported')
    const { api, calls } = client([])
    for (const action of unsupported) {
      const outcome = await new IntegratedBackend(api).run(action)
      expect(outcome).toMatchObject({ ok: false, error: { code: 'not_in_backend' } })
    }
    expect(calls).toHaveLength(0)
  })

  it('keeps people in the device profile and never creates workflow state there', () => {
    const profile = emptyProfile()
    const now = '2026-12-07T10:00:00.000Z'
    profile.customers.push({ id: 'cus_1', name: 'Test Customer', phone: '', family: [], location: { district: 'Coimbatore', town: '' }, budget: { amount: null, label: 'sample' }, created_at: now })
    const { created_id } = applyProfileAction(profile, { type: 'family.add', customer_id: 'cus_1', name: 'Test Sister', relation: 'sister' }, now)
    expect(profile.customers[0].family.map((m) => m.id)).toEqual([created_id])
    expect(Object.keys(profile)).toEqual(['profile_version', 'customers', 'preferences', 'notifications', 'sites'])
    expect(() => applyProfileAction(profile, { type: 'todo.complete', project_id: 'p', task_id: 't', by: 'b' } as Action, now)).toThrow()
    expect(() => applyProfileAction(profile, { type: 'partner.onboard', input: { name: 'Test Mason', role: 'labour', skills: [], category: '', service_area: [], contact_medium: 'phone_call', phone: '', about: '' } }, now)).toThrow()
  })

  it('an expense is checked before anything is sent, and a service failure comes back as a message with a next step', async () => {
    // bad amount: refused without a single request
    const none = client([])
    const bad = await new IntegratedBackend(none.api).run({ type: 'expense.add', project_id: 'I1', task_id: 'T1', amount: 'abc', by: 'c1' })
    expect(bad).toMatchObject({ ok: false, error: { code: 'expense_invalid' } })
    expect(none.calls).toEqual([])
    // the service answers 500 while the app looks the task up: no expense is posted
    const broken = client([json(500, { code: 'INTERNAL', message: 'boom', details: {} }), json(500, { code: 'INTERNAL', message: 'boom', details: {} }), json(500, { code: 'INTERNAL', message: 'boom', details: {} })])
    const failed = await new IntegratedBackend(broken.api).run({ type: 'expense.add', project_id: 'I1', task_id: 'T1', amount: '100', by: 'c1' })
    expect(failed.ok).toBe(false)
    if (!failed.ok) {
      expect(failed.error.message).toBeTruthy()
      expect(failed.error.next_step).toBeTruthy()
    }
    expect(broken.calls.every((c) => c.method === 'GET')).toBe(true)
  })

  it('shows the last known state and says so when the service is down', async () => {
    const { api } = client([new TypeError('fetch failed'), new TypeError('fetch failed'), new TypeError('fetch failed')])
    const backend = new IntegratedBackend(api)
    const snapshot = await backend.snapshot()
    expect(snapshot.link.reachable).toBe(false)
    const data = backend.compose(emptyProfile(), snapshot, 1)
    expect(data.meta.backend).toMatchObject({ reachable: false, auth: 'not_implemented' })
    expect(data.projects).toEqual([])
    expect(data.partners).toEqual([])
  })
})
