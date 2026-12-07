// The HTTP adapter without a server: request shapes, retries and error mapping.
import { describe, expect, it } from 'vitest'
import { BackendClient, BackendError } from '../src/shared/backend/client'
import { IntegratedBackend, applyProfileAction, emptyProfile, routeOf } from '../src/shared/backend/integrated'
import { actorRoleFor, errorFor, stateFor } from '../src/shared/backend/mapping'
import type { Action } from '../src/shared/types'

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

  it('shows unlisted workbook roles to the coordinator', () => {
    expect(actorRoleFor('R_CUSTOMER')).toBe('customer')
    expect(actorRoleFor('R_CONTRACTOR')).toBe('labour')
    expect(actorRoleFor('R_LEGAL')).toBe('coordinator')
    expect(actorRoleFor(null)).toBe('coordinator')
  })

  it('every failure gets a message and a next step', () => {
    for (const kind of ['network', 'timeout', 'not_found', 'conflict', 'validation', 'forbidden', 'server', 'bad_response', 'client'] as const) {
      const error = errorFor(new BackendError(kind, 'detail text', 400, null), true)
      expect(error.message).not.toMatch(/^errors\./)
      expect(error.next_step).not.toMatch(/^errors\./)
    }
    expect(errorFor(new BackendError('conflict', 'x', 409, 'CONCURRENT_MODIFICATION'), true).code).toBe('backend_concurrent')
    expect(errorFor(new BackendError('network', 'x'), true).next_step).toContain('Nothing was changed')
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
      { type: 'change_request.add', project_id: 'p', text: 'x', by: 'b' }
    ]
    for (const action of unsupported) expect(routeOf(action)).toBe('unsupported')
    const { api, calls } = client([])
    const outcome = await new IntegratedBackend(api).run(unsupported[0])
    expect(outcome.ok).toBe(false)
    expect(calls).toHaveLength(0)
  })

  it('keeps people in the device profile and never creates workflow state there', () => {
    const profile = emptyProfile()
    const now = '2026-12-07T10:00:00.000Z'
    const { created_id } = applyProfileAction(
      profile,
      { type: 'partner.onboard', input: { name: 'Test Mason', role: 'labour', skills: ['masonry'], category: '', service_area: ['Coimbatore'], contact_medium: 'phone_call', phone: '', about: '' } },
      now
    )
    expect(profile.partners.map((p) => p.id)).toEqual([created_id])
    expect(Object.keys(profile)).toEqual(['profile_version', 'customers', 'partners', 'preferences', 'notifications', 'sites'])
    expect(() => applyProfileAction(profile, { type: 'task.start', project_id: 'p', task_id: 't', by: 'b' }, now)).toThrow()
  })

  it('a photo is refused instead of being dropped silently', async () => {
    const { api, calls } = client([])
    const outcome = await new IntegratedBackend(api).run({ type: 'task.finish', project_id: 'p', task_id: 't', by: 'b', photo: 'attachments/x.jpg' })
    expect(outcome).toMatchObject({ ok: false, error: { code: 'attachments_not_in_backend' } })
    expect(calls).toHaveLength(0)
  })

  it('shows the last known state and says so when the service is down', async () => {
    const { api } = client([new TypeError('fetch failed'), new TypeError('fetch failed'), new TypeError('fetch failed')])
    const backend = new IntegratedBackend(api)
    const snapshot = await backend.snapshot()
    expect(snapshot.link.reachable).toBe(false)
    const data = backend.compose(emptyProfile(), snapshot, 1, 'customer')
    expect(data.meta.backend).toMatchObject({ reachable: false, auth: 'not_implemented' })
    expect(data.projects).toEqual([])
  })
})
