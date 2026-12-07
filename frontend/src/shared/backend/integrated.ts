// Integrated mode: the Python workflow service is the only source of workflow state.
//
//   - journeys, projects, tasks, history, progress, money  -> read from the service
//   - every task change                                     -> one of the service's actions
//   - names, family, partner profiles, preferences          -> a small profile kept on this
//     device, because the service has no people yet. It holds no workflow state.
//   - everything the service cannot do                      -> refused with a clear message
//
// Pure TypeScript (fetch only), so a web or mobile build can use it unchanged.
import type { Action, BackendLink, Customer, Journey, Notification, Partner, Preferences, Project, Task, WorkflowData } from '../types'
import { FILE_VERSION } from '../types'
import { applyAction } from '../engine/actions'
import { EngineError, newId } from '../engine/util'
import { BackendClient, BackendError, type ActionBody, type BackendAction, type WorkflowSummary } from './client'
import { buildProject, errorFor, templateJourney, uiError, type InstanceBundle, type UiError } from './mapping'

export const PROFILE_VERSION = 1

/** People and preferences kept on this device. No tasks, no states, no progress. */
export interface LocalProfile {
  profile_version: number
  customers: Customer[]
  partners: Partner[]
  preferences: Record<string, Preferences>
  notifications: Notification[]
  /** site address typed at onboarding, by customer id */
  sites: Record<string, string>
}

export function emptyProfile(): LocalProfile {
  return { profile_version: PROFILE_VERSION, customers: [], partners: [], preferences: {}, notifications: [], sites: {} }
}

export function checkProfile(value: unknown): string | null {
  if (!value || typeof value !== 'object') return 'The profile file is not a JSON object.'
  const p = value as Record<string, unknown>
  if (p.profile_version !== PROFILE_VERSION) return `profile_version must be ${PROFILE_VERSION}.`
  for (const key of ['customers', 'partners', 'notifications']) if (!Array.isArray(p[key])) return `"${key}" must be a list.`
  for (const key of ['preferences', 'sites']) if (!p[key] || typeof p[key] !== 'object') return `"${key}" is missing.`
  return null
}

/** Changes to people and preferences. They never touch a task. */
const PROFILE_ACTIONS = new Set(['preferences.update', 'family.add', 'family.remove', 'partner.onboard', 'partner.update', 'notification.read'])
/** Changes the workflow service carries out. */
const WORKFLOW_ACTIONS = new Set(['customer.onboard', 'todo.complete', 'task.start', 'task.finish', 'task.approve', 'task.unblock', 'expense.add'])

export type ActionRoute = 'profile' | 'workflow' | 'refresh' | 'unsupported'

export function routeOf(action: Action): ActionRoute {
  if (action.type === 'engine.tick') return 'refresh'
  if (PROFILE_ACTIONS.has(action.type)) return 'profile'
  if (WORKFLOW_ACTIONS.has(action.type)) return 'workflow'
  return 'unsupported'
}

/**
 * Applies a people-or-preferences action to the profile. The existing validation is
 * reused by running the action on a document that has no journeys and no projects.
 */
export function applyProfileAction(profile: LocalProfile, action: Action, now: string): { created_id?: string } {
  if (!PROFILE_ACTIONS.has(action.type)) throw new EngineError('unknown_action')
  const scratch: WorkflowData = {
    file_version: FILE_VERSION,
    meta: { revision: 0, updated_at: now, updated_by: 'profile' },
    customers: profile.customers,
    partners: profile.partners,
    availability: [],
    catalogue: [],
    journeys: [],
    projects: [],
    preferences: profile.preferences,
    notifications: profile.notifications
  }
  const outcome = applyAction(scratch, action, { now })
  profile.customers = scratch.customers
  profile.partners = scratch.partners
  profile.preferences = scratch.preferences
  profile.notifications = scratch.notifications.slice(-200)
  return { created_id: outcome.created_id }
}

export interface Snapshot {
  workflows: WorkflowSummary[]
  bundles: InstanceBundle[]
  link: BackendLink
}

export type WorkflowOutcome = { ok: true; created_id?: string; profile?: (profile: LocalProfile) => void } | { ok: false; error: UiError }

interface Cached {
  key: string
  at: number
  bundle: InstanceBundle
}

const CACHE_MS = 30_000
const MONEY = /^\d{1,16}(\.\d{1,2})?$/

export class IntegratedBackend {
  readonly client: BackendClient
  private readonly clock: () => Date
  private cache = new Map<string, Cached>()
  private workflows: { at: number; list: WorkflowSummary[] } | null = null
  private last: Snapshot | null = null

  constructor(client: BackendClient, clock: () => Date = () => new Date()) {
    this.client = client
    this.clock = clock
  }

  private link(reachable: boolean, error: string | null): BackendLink {
    return { url: this.client.baseUrl, reachable, error, checked_at: this.clock().toISOString(), auth: 'not_implemented' }
  }

  private async loadBundle(instanceId: string, updatedAt: string, fresh: boolean): Promise<InstanceBundle> {
    const hit = this.cache.get(instanceId)
    const nowMs = this.clock().getTime()
    const reuse = !fresh && hit && hit.key === updatedAt && nowMs - hit.at < CACHE_MS
    // money can change without the instance changing (expenses), so the dashboard is always read
    const dashboard = await this.client.getDashboard(instanceId).catch((error: unknown) => {
      if (error instanceof BackendError && (error.kind === 'network' || error.kind === 'timeout')) throw error
      return null
    })
    if (reuse) {
      hit.bundle = { ...hit.bundle, dashboard }
      return hit.bundle
    }
    const [detail, todo, history] = await Promise.all([this.client.getInstance(instanceId), this.client.getTodo(instanceId), this.client.getHistory(instanceId)])
    const bundle: InstanceBundle = { instance: detail.instance_state, detail, todo, history, dashboard }
    this.cache.set(instanceId, { key: detail.instance_state.updated_at, at: nowMs, bundle })
    return bundle
  }

  /** Everything the screens need from the service. When it cannot be reached, the last known state is returned and marked. */
  async snapshot(): Promise<Snapshot> {
    try {
      const nowMs = this.clock().getTime()
      if (!this.workflows || nowMs - this.workflows.at > 60_000) this.workflows = { at: nowMs, list: await this.client.listWorkflows() }
      const instances = await this.client.listInstances()
      const bundles = await Promise.all(instances.map((i) => this.loadBundle(i.instance_id, i.updated_at, false)))
      for (const id of [...this.cache.keys()]) if (!instances.some((i) => i.instance_id === id)) this.cache.delete(id)
      this.last = { workflows: this.workflows.list, bundles, link: this.link(true, null) }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      this.last = { workflows: this.last?.workflows ?? [], bundles: this.last?.bundles ?? [], link: this.link(false, message) }
    }
    return this.last
  }

  /** The whole document for the screens: the device's people plus the service's journeys and projects. */
  compose(profile: LocalProfile, snapshot: Snapshot, revision: number, appKind: string): WorkflowData {
    const customers = [...profile.customers]
    const journeys: Journey[] = snapshot.workflows.filter((w) => w.is_active).map(templateJourney)
    const projects: Project[] = []
    for (const bundle of snapshot.bundles) {
      const id = bundle.instance.customer_id
      let customer = customers.find((c) => c.id === id)
      if (!customer) {
        // started on another device: the service knows only the id
        customer = { id, name: id, phone: '', family: [], location: { district: '', town: '' }, budget: { amount: null, label: 'sample' }, created_at: bundle.instance.created_at }
        customers.push(customer)
      }
      const name = snapshot.workflows.find((w) => w.workflow_id === bundle.instance.workflow_id && w.workflow_version === bundle.instance.workflow_version)?.workflow_name ?? bundle.instance.workflow_id
      const view = buildProject(bundle, name, customer, profile.sites[id] ?? '')
      projects.push(view.project)
      journeys.push(view.journey)
    }
    return {
      file_version: FILE_VERSION,
      meta: { revision, updated_at: snapshot.link.checked_at, updated_by: appKind, backend: snapshot.link },
      customers,
      partners: profile.partners,
      availability: [],
      catalogue: [],
      journeys,
      projects,
      preferences: profile.preferences,
      notifications: profile.notifications
    }
  }

  private async findTask(projectId: string, taskId: string): Promise<{ task: Task; customerId: string }> {
    // always act on the newest state of the instance
    const list = await this.client.listInstances()
    const instance = list.find((i) => i.instance_id === projectId)
    if (!instance) throw new EngineError('not_found')
    const bundle = await this.loadBundle(projectId, instance.updated_at, true)
    const task = buildProject(bundle, '', undefined, '').project.tasks.find((x) => x.id === taskId)
    if (!task?.backend) throw new EngineError('not_found')
    return { task, customerId: instance.customer_id }
  }

  private async send(projectId: string, task: Task, action: BackendAction, by: string, note?: string): Promise<void> {
    const info = task.backend!
    const body: ActionBody = { action, task_id: info.task_id }
    if (info.instance_key) body.instance_key = info.instance_key
    if (note && note.trim()) body.note = note.trim().slice(0, 2000)
    if (by) body.actor_user_id = by
    if (info.version_no !== null) body.expected_version_no = info.version_no
    await this.client.postAction(projectId, body)
  }

  /** Runs one workflow action against the service. Nothing is changed on this device. */
  async run(action: Action): Promise<WorkflowOutcome> {
    const projectId = 'project_id' in action ? action.project_id : null
    try {
      switch (action.type) {
        case 'customer.onboard': {
          const input = action.input
          const name = typeof input?.name === 'string' ? input.name.trim() : ''
          if (!name) throw new EngineError('name_required')
          const workflows = await this.client.listWorkflows()
          const workflow = workflows.find((w) => w.workflow_id === input.journey_id && w.is_active)
          if (!workflow) throw new EngineError('journey_required')
          const district = typeof input.district === 'string' ? input.district.trim() : ''
          if (!district) throw new EngineError('location_required')
          const amount = input.budget_amount
          if (amount !== null && (typeof amount !== 'number' || !Number.isFinite(amount) || amount <= 0)) throw new EngineError('budget_invalid')
          const now = this.clock().toISOString()
          const customer: Customer = {
            id: newId('cus'),
            name,
            phone: typeof input.phone === 'string' ? input.phone.trim() : '',
            family: [],
            location: { district, town: typeof input.town === 'string' ? input.town.trim() : '' },
            budget: { amount, label: 'sample' },
            created_at: now
          }
          const instanceId = `INST-${newId('app').slice(4).toUpperCase()}`
          // only ids and the budget go to the service: it has no fields for a name, phone or address
          await this.client.createInstance({
            workflow_id: workflow.workflow_id,
            customer_id: customer.id,
            instance_id: instanceId,
            total_budget: amount === null ? '0' : amount.toFixed(2),
            actor_user_id: customer.id
          })
          const site = typeof input.site_address === 'string' && input.site_address.trim() ? input.site_address.trim() : [customer.location.town, district].filter(Boolean).join(', ')
          return {
            ok: true,
            created_id: customer.id,
            profile: (profile) => {
              profile.customers.push(customer)
              profile.preferences[customer.id] = input.preferences
              profile.sites[customer.id] = site
            }
          }
        }

        case 'todo.complete': {
          const { task, customerId } = await this.findTask(action.project_id, action.task_id)
          if (task.actor_role !== 'customer') throw new EngineError('not_your_task')
          const by = action.by?.trim() || customerId
          // handing a to-do to family is not stored by the service, so only the customer can act
          if (by !== customerId) throw new EngineError('not_delegated')
          const allowed = task.backend!.allowed_actions
          if (allowed.includes('COMPLETE')) {
            await this.send(action.project_id, task, 'COMPLETE', by, action.note)
          } else if (allowed.includes('START') && task.backend!.approval_required) {
            await this.send(action.project_id, task, 'START', by)
            await this.send(action.project_id, task, 'SUBMIT_FOR_APPROVAL', by, action.note)
          } else if (allowed.includes('SUBMIT_FOR_APPROVAL')) {
            await this.send(action.project_id, task, 'SUBMIT_FOR_APPROVAL', by, action.note)
          } else {
            throw new EngineError(task.state === 'done' ? 'already_done' : 'bad_state', { state: task.backend!.status })
          }
          return { ok: true }
        }

        case 'task.start': {
          const { task } = await this.findTask(action.project_id, action.task_id)
          if (!task.backend!.allowed_actions.includes('START')) throw new EngineError('bad_state', { state: task.backend!.status })
          await this.send(action.project_id, task, 'START', action.by)
          return { ok: true }
        }

        case 'task.finish': {
          if (action.photo) return { ok: false, error: uiError('attachments_not_in_backend') }
          const { task } = await this.findTask(action.project_id, action.task_id)
          const allowed = task.backend!.allowed_actions
          if (task.backend!.status !== 'IN_PROGRESS') throw new EngineError('bad_state', { state: task.backend!.status })
          if (allowed.includes('SUBMIT_FOR_APPROVAL')) await this.send(action.project_id, task, 'SUBMIT_FOR_APPROVAL', action.by, action.note)
          else if (allowed.includes('COMPLETE')) await this.send(action.project_id, task, 'COMPLETE', action.by, action.note)
          else throw new EngineError('bad_state', { state: task.backend!.status })
          return { ok: true }
        }

        case 'task.approve': {
          const { task } = await this.findTask(action.project_id, action.task_id)
          if (task.backend!.status !== 'PENDING_APPROVAL' || !task.backend!.allowed_actions.includes('COMPLETE')) throw new EngineError('bad_state', { state: task.backend!.status })
          await this.send(action.project_id, task, 'COMPLETE', action.by, action.note)
          return { ok: true }
        }

        case 'task.unblock': {
          const { task } = await this.findTask(action.project_id, action.task_id)
          if (!task.backend!.allowed_actions.includes('RESOLVE_EXCEPTION')) throw new EngineError('bad_state', { state: task.backend!.status })
          await this.send(action.project_id, task, 'RESOLVE_EXCEPTION', action.by, action.note)
          return { ok: true }
        }

        case 'expense.add': {
          const amount = action.amount.trim()
          if (!MONEY.test(amount) || Number(amount) <= 0) return { ok: false, error: uiError('expense_invalid') }
          const { task } = await this.findTask(action.project_id, action.task_id)
          const description = action.description?.trim()
          await this.client.addExpense(action.project_id, { task_id: task.backend!.task_id, amount, ...(description ? { description: description.slice(0, 500) } : {}) })
          return { ok: true }
        }

        default:
          return { ok: false, error: uiError('not_in_backend') }
      }
    } catch (error) {
      if (error instanceof EngineError) return { ok: false, error: { code: error.code, message: error.message, next_step: error.next_step } }
      return { ok: false, error: errorFor(error, true) }
    } finally {
      // whatever happened, read this instance again before showing it
      if (projectId) this.cache.delete(projectId)
    }
  }
}
