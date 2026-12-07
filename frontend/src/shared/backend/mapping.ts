// Turns what the workflow service returns into the shapes the screens already use.
// Presentation only: nothing here decides or changes a task's state.
import type { ActorRole, BackendDashboard, Customer, Issue, Journey, Project, RoadmapStatus, Stage, Step, StepKind, Task, TaskHistory, TaskState } from '../types'
import { t } from '../strings'
import { BackendError, type BackendStatus, type Dashboard, type HistoryEvent, type InstanceState, type TodoItem, type TodoList, type TransitionResult, type WorkflowSummary } from './client'

/** The workbook role whose tasks are the customer's own to-dos. */
export const CUSTOMER_ROLE_ID = 'R_CUSTOMER'

/**
 * The Customer app needs one thing from a role: is this task the customer's or not.
 * The workbook's other 26 roles are NOT mapped onto app roles here; "coordinator" is
 * only the type's placeholder for "not the customer" and is never shown. The screens
 * label such a step with the workbook role itself (see roleLabel).
 * Display only: not access control, and never sent to the service.
 */
export function actorRoleFor(roleId: string | null): ActorRole {
  return roleId === CUSTOMER_ROLE_ID ? 'customer' : 'coordinator'
}

const SHORT_FORMS = new Set(['qa', 'qc', 'mep', 'eb', 'hr', 'it', 'kyc', 'ca'])

/** "R_SUB_REGISTRAR" -> "Sub registrar", "R_QA_ENGINEER" -> "QA engineer". The service returns role ids only, no role names. */
export function roleLabel(roleId: string | null): string {
  if (!roleId) return ''
  // short forms the workbook uses in role ids, written the way a person reads them
  const words = roleId
    .replace(/^R_/, '')
    .toLowerCase()
    .split('_')
    .map((w) => (SHORT_FORMS.has(w) ? w.toUpperCase() : w === 'govt' ? 'government' : w))
    .join(' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function stateFor(status: BackendStatus | null, reason: string | null): TaskState {
  switch (status) {
    case 'NOT_STARTED':
      return reason === 'READY' ? 'ready' : 'pending'
    case 'IN_PROGRESS':
      return 'in_progress'
    case 'PENDING_APPROVAL':
      return 'awaiting_review'
    case 'COMPLETED':
    case 'WAIVED':
      return 'done'
    case 'BLOCKED':
      return 'blocked'
    case 'REMEDIATING':
      return 'rework'
    case 'CANCELLED':
    case 'NOT_APPLICABLE':
      return 'cancelled'
    default:
      return 'pending'
  }
}

function kindFor(item: TodoItem, role: ActorRole): StepKind {
  return role === 'customer' && item.required_documents.length > 0 ? 'document' : 'work'
}

/** "BLOCKED:DOCUMENT_MISSING" -> "document missing". The service gives a code, not a sentence. */
export function reasonText(reason: string | null): string {
  const words = (reason ?? '').replace(/^[A-Z_]+:/, '').replace(/_/g, ' ').trim().toLowerCase()
  return words || t('backend.issue.no_reason')
}

function titleOf(item: TodoItem): string {
  return item.instance_key ? `${item.task_name} (${item.instance_key.replace(/_/g, ' ')})` : item.task_name
}

/** Shown at onboarding: one choice per active workflow of the service. */
export function templateJourney(workflow: WorkflowSummary): Journey {
  return {
    id: workflow.workflow_id,
    title: { en: workflow.workflow_name },
    summary: { en: t('backend.journey_summary', { tasks: workflow.task_count, phases: workflow.phase_count, version: workflow.workflow_version }) },
    validation_status: 'workflow service',
    detailed: true,
    // only choices can be asked for here: the service names the values its workbook allows
    required_inputs: (workflow.required_context ?? []).filter((v) => v.allowed_values.length > 0).map((v) => ({ name: v.variable_name, options: v.allowed_values })),
    // a required value that is not a choice (a number, a date) cannot be collected here: the journey is refused, never started without it
    unsupported_inputs: (workflow.required_context ?? []).filter((v) => v.allowed_values.length === 0).map((v) => v.variable_name),
    // the picture tile only needs the count; the real task list arrives with the instance
    stages: [{ id: 'all', title: { en: '' }, steps: Array.from({ length: workflow.task_count }, (_, i) => placeholderStep(i)) }]
  }
}

function placeholderStep(i: number): Step {
  return { id: `step_${i}`, title: { en: '' }, kind: 'work', actor_role: 'coordinator', depends_on: [] }
}

export function allItems(todo: TodoList): TodoItem[] {
  return [...todo.actionable_now, ...todo.in_progress, ...todo.blocked_or_remediating, ...todo.upcoming_locked, ...todo.completed_or_closed].sort(
    (a, b) => a.phase_sequence_no - b.phase_sequence_no || a.sequence_no - b.sequence_no || a.task_id.localeCompare(b.task_id) || (a.instance_key ?? '').localeCompare(b.instance_key ?? '', undefined, { numeric: true })
  )
}

export function dashboardFor(d: Dashboard): BackendDashboard {
  return {
    as_of: d.as_of,
    instance_status: d.instance_status,
    cancelled_tasks: d.cancelled_tasks,
    percent_complete: d.overall_percent_complete,
    applicable_tasks: d.applicable_tasks,
    closed_tasks: d.closed_tasks,
    ready_tasks: d.ready_tasks,
    in_progress_tasks: d.in_progress_tasks,
    pending_approval_tasks: d.pending_approval_tasks,
    blocked_tasks: d.blocked_tasks,
    remediating_tasks: d.remediating_tasks,
    overdue_tasks: d.sla_breached_task_ids.length,
    remaining_days: d.remaining_days,
    expected_completion_at: d.expected_completion_at,
    total_budget: d.total_budget,
    total_estimated_cost: d.total_estimated_cost,
    total_spent: d.total_spent,
    remaining_balance: d.remaining_balance,
    is_over_budget: d.is_over_budget
  }
}

/**
 * The progress line of a journey. A cancelled journey is not a finished one: the tasks
 * cancelled with it stay in the total, so it reads "1 of 41", never "1 of 1".
 */
export function progressOf(d: BackendDashboard): { cancelled: boolean; counts: { done: number; total: number; percent: number } } {
  const cancelled = d.instance_status === 'CANCELLED'
  return { cancelled, counts: { done: d.closed_tasks, total: d.applicable_tasks + (cancelled ? d.cancelled_tasks : 0), percent: Number(d.percent_complete) } }
}

export interface InstanceBundle {
  instance: InstanceState
  detail: TransitionResult
  todo: TodoList
  history: HistoryEvent[]
  dashboard: Dashboard | null
}

export interface ProjectView {
  project: Project
  journey: Journey
}

/** One backend instance as a project plus its own journey (the instance's applicable tasks, by phase). */
export function buildProject(bundle: InstanceBundle, workflowName: string, customer: Customer | undefined, siteAddress: string): ProjectView {
  const { instance, detail, todo, history, dashboard } = bundle
  const items = allItems(todo)
  const versions = new Map(detail.task_states.map((s) => [s.task_instance_id, s.version_no]))

  // "C01.02" or "C07.03:floor_1" -> task instance ids
  const byKey = new Map<string, string[]>()
  for (const item of items) {
    const exact = `${item.task_id}:${item.instance_key ?? ''}`
    byKey.set(exact, [item.task_instance_id])
    byKey.set(item.task_id, [...(byKey.get(item.task_id) ?? []), item.task_instance_id])
  }
  const resolve = (ref: string): string[] => byKey.get(ref.includes(':') ? ref : `${ref}:`) ?? byKey.get(ref) ?? []

  const eventsOf = new Map<string, HistoryEvent[]>()
  for (const event of history) {
    if (!event.task_instance_id) continue
    eventsOf.set(event.task_instance_id, [...(eventsOf.get(event.task_instance_id) ?? []), event])
  }

  const stages: Stage[] = []
  const tasks: Task[] = []
  const issues: Issue[] = []
  for (const item of items) {
    const role = actorRoleFor(item.assigned_role_id)
    const kind = kindFor(item, role)
    const title = { en: titleOf(item) }
    const dependsOn = item.blocking_task_ids.flatMap(resolve)
    let stage = stages.find((s) => s.id === item.phase_id)
    if (!stage) {
      stage = { id: item.phase_id, title: { en: item.phase_name }, steps: [] }
      stages.push(stage)
    }
    stage.steps.push({ id: item.task_instance_id, title, kind, actor_role: role, depends_on: dependsOn })

    const events = eventsOf.get(item.task_instance_id) ?? []
    const taskHistory: TaskHistory[] = events
      .filter((e) => e.new_status !== null)
      .map((e) => ({
        at: e.changed_at,
        by: e.changed_by_user_id ?? 'workflow service',
        from: e.old_status ? stateFor(e.old_status, null) : null,
        to: stateFor(e.new_status, e.status_reason),
        ...(e.note ? { note: e.note } : {})
      }))
    const state = stateFor(item.status, item.status_reason)
    tasks.push({
      id: item.task_instance_id,
      step_id: item.task_instance_id,
      stage_id: item.phase_id,
      title,
      kind,
      actor_role: role,
      state,
      who: { assignee_id: item.assigned_user_id, assigned_by: null },
      when: { due: item.due_at, start: null, end: null, slot_id: null },
      where: '',
      medium: null,
      history: taskHistory,
      rework_of: null,
      decision: null,
      result: null,
      delegate: null,
      backend: {
        task_id: item.task_id,
        instance_key: item.instance_key,
        status: item.status,
        status_reason: item.status_reason,
        allowed_actions: [...item.allowed_actions],
        version_no: versions.get(item.task_instance_id) ?? null,
        approval_required: item.approval_required,
        is_hard_stop: item.is_hard_stop,
        role_id: item.assigned_role_id,
        role_ids: [...item.role_ids],
        is_overdue: item.is_overdue,
        estimated_cost: item.estimated_cost,
        actual_spent: item.actual_spent,
        // the workbook writes some document names as field names ("property_type")
        documents: item.required_documents.map((d) => d.document_name.replace(/_/g, ' ')),
        checklist: item.checklist_items.map((c) => c.item_text)
      }
    })

    const at = events.at(-1)?.changed_at ?? instance.updated_at
    if (item.status === 'BLOCKED' || item.status === 'REMEDIATING') {
      issues.push({
        id: `iss_hold_${item.task_instance_id}`,
        type: 'blocked',
        task_id: item.task_instance_id,
        message: t(item.status === 'BLOCKED' ? 'backend.issue.blocked' : 'backend.issue.remediating', { title: title.en, reason: reasonText(item.status_reason) }),
        next_step: t(item.allowed_actions.includes('RESOLVE_EXCEPTION') ? 'backend.issue.resolve_next' : 'backend.issue.wait_next'),
        resolved: false,
        at,
        resolved_at: null
      })
    } else if (item.is_overdue) {
      issues.push({
        id: `iss_late_${item.task_instance_id}`,
        type: 'missed_deadline',
        task_id: item.task_instance_id,
        message: t('backend.issue.overdue', { title: title.en }),
        next_step: t('backend.issue.overdue_next'),
        resolved: false,
        at: item.due_at ?? at,
        resolved_at: null
      })
    }
  }

  const stateOf = new Map(tasks.map((x) => [x.id, x.state]))
  const roadmap: Record<string, RoadmapStatus> = {}
  for (const task of tasks) {
    if (task.state === 'done') roadmap[task.id] = 'done'
    else if (task.state === 'blocked' || task.state === 'rework') roadmap[task.id] = 'blocked'
    else if (task.state === 'cancelled') roadmap[task.id] = 'upcoming'
    else if (task.state !== 'pending') roadmap[task.id] = 'current'
    else {
      const deps = stages.flatMap((s) => s.steps).find((s) => s.id === task.id)?.depends_on ?? []
      roadmap[task.id] = deps.every((d) => stateOf.get(d) !== 'pending') ? 'next' : 'upcoming'
    }
  }

  const journeyId = `instance:${instance.instance_id}`
  const place = customer ? customer.location.town || customer.location.district : ''
  const project: Project = {
    id: instance.instance_id,
    customer_id: instance.customer_id,
    journey_id: journeyId,
    title: place ? `${workflowName}, ${place}` : workflowName,
    site: { address: siteAddress, plot: { length_ft: null, width_ft: null, facing: '', label: 'sample' }, rooms: [] },
    tasks,
    appointments: [],
    issues,
    roadmap_progress: roadmap,
    drawings: [],
    approvals: tasks
      .filter((x) => x.backend?.approval_required)
      .map((x) => ({ step_id: x.step_id, title: x.title.en, status: x.state === 'done' ? ('done' as const) : x.state === 'awaiting_review' ? ('needed' as const) : ('waiting' as const) })),
    change_requests: [],
    connections: [],
    shortlists: {},
    drafts: [],
    created_at: instance.created_at,
    backend: {
      workflow_id: instance.workflow_id,
      workflow_version: instance.workflow_version,
      status: instance.current_status,
      updated_at: instance.updated_at,
      dashboard: dashboard ? dashboardFor(dashboard) : null
    }
  }
  const journey: Journey = {
    id: journeyId,
    title: { en: workflowName },
    summary: { en: '' },
    validation_status: 'workflow service',
    detailed: true,
    stages,
    project_id: instance.instance_id
  }
  return { project, journey }
}

export interface UiError {
  code: string
  message: string
  next_step: string
}

export function uiError(code: string, vars: Record<string, string | number> = {}): UiError {
  return { code, message: t(`errors.${code}.message`, vars), next_step: t(`errors.${code}.next`, vars) }
}

/** Every failure of the service becomes a message with a next step. `write` says a change was being sent. */
export function errorFor(error: unknown, write: boolean): UiError {
  if (!(error instanceof BackendError)) {
    return uiError('backend_error', { detail: error instanceof Error ? error.message : String(error) })
  }
  const detail = error.message
  switch (error.kind) {
    case 'network':
      return uiError(write ? 'backend_unreachable_write' : 'backend_unreachable')
    case 'timeout':
      return uiError(write ? 'backend_timeout_write' : 'backend_unreachable')
    case 'not_found':
      return uiError('backend_not_found', { detail })
    case 'conflict':
      // DATABASE_BUSY: the service's database was locked for a moment; the same advice applies (try again)
      return error.code === 'CONCURRENT_MODIFICATION' || error.code === 'VERSION_CONFLICT' || error.code === 'DATABASE_BUSY' ? uiError('backend_concurrent') : uiError('backend_conflict', { detail })
    case 'validation':
      return uiError('backend_validation', { detail })
    case 'forbidden':
      return uiError('backend_forbidden', { detail })
    case 'server':
    case 'bad_response':
      return uiError('backend_server', { detail })
    default:
      return uiError('backend_error', { detail })
  }
}
