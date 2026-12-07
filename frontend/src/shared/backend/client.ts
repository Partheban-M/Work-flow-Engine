// HTTP client for the Python workflow service (workflow_engine/api/app.py).
// Pure TypeScript: no Electron and no DOM, only fetch. It calls exactly the
// endpoints the service has today and nothing else.
//
// There is no login contract yet, so no credentials are sent. `actor_role_id`
// is never sent either: the service would trust whatever role the client claims.

export type BackendStatus =
  | 'NOT_STARTED'
  | 'IN_PROGRESS'
  | 'PENDING_APPROVAL'
  | 'COMPLETED'
  | 'BLOCKED'
  | 'REMEDIATING'
  | 'WAIVED'
  | 'NOT_APPLICABLE'
  | 'CANCELLED'

/** The task actions the app sends. SKIP, WAIVE, FAIL, REPORT_ISSUE and CANCEL are not offered (see INTEGRATION.md). */
/** The only actions the Customer app sends. The service has more (approve, resolve, skip, waive, cancel). */
export type BackendAction = 'START' | 'SUBMIT_FOR_APPROVAL' | 'COMPLETE'

/** A context variable the service needs when an instance of the workflow is created. */
export interface RequiredVariable {
  variable_name: string
  data_type: string
  /** the values the workbook allows; empty when it is not a choice */
  allowed_values: string[]
}

export interface WorkflowSummary {
  workflow_id: string
  workflow_version: string
  workflow_name: string
  is_active: boolean
  task_count: number
  phase_count: number
  variants: string[]
  /** absent on a service that does not report it yet */
  required_context?: RequiredVariable[]
}

export interface InstanceState {
  instance_id: string
  workflow_id: string
  workflow_version: string
  customer_id: string
  current_status: string
  variant_code: string | null
  /** the variables the instance was created with, as the service stored them */
  context_json?: Record<string, unknown>
  total_budget: string
  created_at: string
  updated_at: string
  completed_at: string | null
}

export interface TaskInstance {
  task_instance_id: string
  task_id: string
  instance_key: string | null
  status: BackendStatus
  status_reason: string | null
  version_no: number
  started_at: string | null
  due_at: string | null
  completed_at: string | null
}

export interface TransitionResult {
  instance_state: InstanceState
  task_states: TaskInstance[]
}

export interface TodoItem {
  task_instance_id: string
  task_id: string
  task_name: string
  instance_key: string | null
  phase_id: string
  phase_name: string
  phase_sequence_no: number
  sequence_no: number
  status: BackendStatus
  status_reason: string | null
  approval_required: boolean
  is_hard_stop: boolean
  assigned_role_id: string | null
  assigned_user_id: string | null
  role_ids: string[]
  due_at: string | null
  is_overdue: boolean
  blocking_task_ids: string[]
  allowed_actions: string[]
  checklist_items: { item_text: string }[]
  required_documents: { document_name: string }[]
  estimated_cost: string
  actual_spent: string
}

export interface TodoList {
  instance_id: string
  generated_at: string
  actionable_now: TodoItem[]
  in_progress: TodoItem[]
  blocked_or_remediating: TodoItem[]
  upcoming_locked: TodoItem[]
  completed_or_closed: TodoItem[]
}

export interface HistoryEvent {
  history_id: string
  task_instance_id: string | null
  task_id: string | null
  old_status: BackendStatus | null
  new_status: BackendStatus | null
  status_reason: string | null
  changed_at: string
  changed_by_user_id: string | null
  note: string | null
}

export interface Dashboard {
  as_of: string
  /** case status: ACTIVE, COMPLETED, CANCELLED ... A cancelled case is not "complete". */
  instance_status: string
  cancelled_tasks: number
  overall_percent_complete: string
  applicable_tasks: number
  closed_tasks: number
  ready_tasks: number
  in_progress_tasks: number
  pending_approval_tasks: number
  blocked_tasks: number
  remediating_tasks: number
  remaining_days: string
  expected_completion_at: string | null
  sla_breached_task_ids: string[]
  total_budget: string
  total_estimated_cost: string
  total_spent: string
  remaining_balance: string
  is_over_budget: boolean
}

export interface CreateInstanceBody {
  workflow_id: string
  customer_id: string
  instance_id: string
  total_budget: string
  /** the workflow's required variables, for example { property_type: 'PLOT' } */
  context?: Record<string, string>
  /** who started it. Not verified by the service: there is no login yet. */
  actor_user_id?: string
}

export interface ActionBody {
  action: BackendAction
  task_id: string
  instance_key?: string | null
  note?: string
  actor_user_id?: string
  /** optimistic check on the task's version_no */
  expected_version_no?: number
}

export type BackendErrorKind = 'network' | 'timeout' | 'not_found' | 'conflict' | 'validation' | 'forbidden' | 'server' | 'bad_response' | 'client'

export class BackendError extends Error {
  kind: BackendErrorKind
  status: number | null
  /** the service's own error code, for example CONCURRENT_MODIFICATION or INVALID_TRANSITION */
  code: string | null
  details: unknown
  constructor(kind: BackendErrorKind, message: string, status: number | null = null, code: string | null = null, details: unknown = null) {
    super(message)
    this.name = 'BackendError'
    this.kind = kind
    this.status = status
    this.code = code
    this.details = details
  }
}

export interface ClientOptions {
  baseUrl: string
  fetchImpl?: typeof fetch
  timeoutMs?: number
  /** extra tries for reads only. Writes are never repeated automatically. */
  readRetries?: number
  retryDelayMs?: number
}

const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms))

function kindFor(status: number): BackendErrorKind {
  if (status === 404) return 'not_found'
  if (status === 409) return 'conflict'
  if (status === 422) return 'validation'
  if (status === 401 || status === 403) return 'forbidden'
  if (status >= 500) return 'server'
  return 'client'
}

/** Reads the two error bodies the service produces: {code, message, details} and FastAPI's {detail: [...]}. */
function readError(status: number, body: unknown): BackendError {
  let code: string | null = null
  let message = `The workflow service answered ${status}.`
  let details: unknown = null
  if (body && typeof body === 'object') {
    const b = body as Record<string, unknown>
    if (typeof b.code === 'string') code = b.code
    if (typeof b.message === 'string' && b.message) message = b.message
    details = b.details ?? null
    if (Array.isArray(b.detail)) {
      details = b.detail
      const parts = b.detail
        .map((d) => {
          const item = d as { loc?: unknown[]; msg?: unknown }
          const where = Array.isArray(item.loc) ? item.loc.filter((x) => x !== 'body').join('.') : ''
          return `${where ? `${where}: ` : ''}${typeof item.msg === 'string' ? item.msg : ''}`.trim()
        })
        .filter(Boolean)
      if (parts.length > 0) message = parts.join('; ')
      code = code ?? 'REQUEST_VALIDATION'
    } else if (typeof b.detail === 'string') {
      message = b.detail
    }
  }
  return new BackendError(kindFor(status), message, status, code, details)
}

export class BackendClient {
  readonly baseUrl: string
  private readonly fetchImpl: typeof fetch
  private readonly timeoutMs: number
  private readonly readRetries: number
  private readonly retryDelayMs: number

  constructor(options: ClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, '')
    this.fetchImpl = options.fetchImpl ?? fetch
    this.timeoutMs = options.timeoutMs ?? 8000
    this.readRetries = options.readRetries ?? 2
    this.retryDelayMs = options.retryDelayMs ?? 300
  }

  private async once<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), this.timeoutMs)
    let response: Response
    try {
      response = await this.fetchImpl(`${this.baseUrl}${path}`, {
        method,
        headers: body === undefined ? { accept: 'application/json' } : { accept: 'application/json', 'content-type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal
      })
    } catch (error) {
      if (controller.signal.aborted) throw new BackendError('timeout', `No answer from the workflow service within ${this.timeoutMs} ms.`)
      throw new BackendError('network', error instanceof Error ? error.message : String(error))
    } finally {
      clearTimeout(timer)
    }
    let parsed: unknown = null
    const text = await response.text().catch(() => '')
    if (text) {
      try {
        parsed = JSON.parse(text)
      } catch {
        if (response.ok) throw new BackendError('bad_response', 'The workflow service sent an answer that is not JSON.', response.status)
      }
    }
    if (!response.ok) throw readError(response.status, parsed)
    return parsed as T
  }

  /** Reads are safe to repeat, so a lost connection or a 5xx is tried again. */
  private async get<T>(path: string): Promise<T> {
    let last: unknown
    for (let attempt = 0; attempt <= this.readRetries; attempt++) {
      try {
        return await this.once<T>('GET', path)
      } catch (error) {
        last = error
        const retry = error instanceof BackendError && (error.kind === 'network' || error.kind === 'timeout' || error.kind === 'server')
        if (!retry || attempt === this.readRetries) break
        await sleep(this.retryDelayMs * (attempt + 1))
      }
    }
    throw last
  }

  private id(value: string): string {
    return encodeURIComponent(value)
  }

  listWorkflows(): Promise<WorkflowSummary[]> {
    return this.get('/workflows')
  }

  listInstances(): Promise<InstanceState[]> {
    return this.get('/instances')
  }

  getInstance(instanceId: string): Promise<TransitionResult> {
    return this.get(`/instances/${this.id(instanceId)}`)
  }

  getTodo(instanceId: string): Promise<TodoList> {
    return this.get(`/instances/${this.id(instanceId)}/todo`)
  }

  getDashboard(instanceId: string): Promise<Dashboard> {
    return this.get(`/instances/${this.id(instanceId)}/dashboard`)
  }

  getHistory(instanceId: string): Promise<HistoryEvent[]> {
    return this.get(`/instances/${this.id(instanceId)}/history`)
  }

  /**
   * The instance id is chosen by the caller, so a create whose answer was lost can be
   * sent again: the service answers 409 for the second one and nothing is created twice.
   */
  async createInstance(body: CreateInstanceBody): Promise<TransitionResult> {
    try {
      return await this.once<TransitionResult>('POST', '/instances', body)
    } catch (error) {
      if (!(error instanceof BackendError) || (error.kind !== 'network' && error.kind !== 'timeout')) throw error
      await sleep(this.retryDelayMs)
      try {
        return await this.once<TransitionResult>('POST', '/instances', body)
      } catch (second) {
        // the first request did arrive
        if (second instanceof BackendError && second.kind === 'conflict') return this.getInstance(body.instance_id)
        throw second
      }
    }
  }

  postAction(instanceId: string, body: ActionBody): Promise<TransitionResult> {
    return this.once('POST', `/instances/${this.id(instanceId)}/actions`, body)
  }

  addExpense(instanceId: string, body: { task_id: string; amount: string; instance_key?: string; description?: string }): Promise<unknown> {
    return this.once('POST', `/instances/${this.id(instanceId)}/expenses`, body)
  }
}
