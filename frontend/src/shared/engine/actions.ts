// Every change to the data goes through applyAction(). The main process calls
// it on a fresh copy of the file, inside a lock, then saves the result.
import type {
  Action,
  Customer,
  Payment,
  ProjectDocument,
  Decision,
  Journey,
  OnboardPartnerInput,
  Partner,
  PickedItem,
  Preferences,
  Project,
  Task,
  WorkflowData
} from '../types'
import { DOCUMENT_CATEGORIES, MEDIA, PAYMENT_MODES, ROLES } from '../types'
import { lt, t } from '../strings'
import { advance } from './advance'
import {
  ASSIGNABLE_STATES,
  bookSlot,
  notify,
  notifyCoordinators,
  openIssue,
  releaseSlot,
  resolveIssues,
  setState
} from './rules'
import { EngineError, findProject, findTask, journeyOf, newId, overlaps, partnerName, primaryTask } from './util'
import { onTeam } from './team'
import { validateDecision } from './validate'

export interface ActionContext {
  now: string
}

export interface ActionOutcome {
  created_id?: string
}

/** Applies one action in place. Throws EngineError with a message and a next step. */
export function applyAction(data: WorkflowData, action: Action, ctx: ActionContext): ActionOutcome {
  const outcome = run(data, action, ctx.now)
  advance(data, ctx.now)
  return outcome
}

export function newTask(step: Journey['stages'][number]['steps'][number], stageId: string): Task {
  return {
    id: newId('tsk'),
    step_id: step.id,
    stage_id: stageId,
    title: step.title,
    kind: step.kind,
    actor_role: step.actor_role,
    state: 'pending',
    who: { assignee_id: null, assigned_by: null },
    when: { due: null, start: null, end: null, slot_id: null },
    where: '',
    medium: null,
    history: [],
    rework_of: null,
    decision: null,
    result: null,
    delegate: null,
    subtasks: (step.subtasks ?? []).map((title, i) => ({ id: `sub_${step.id}_${i + 1}`, title, done: false, by: null, at: null }))
  }
}

export function createProject(customer: Customer, journey: Journey, siteAddress: string, now: string): Project {
  const project: Project = {
    id: newId('prj'),
    customer_id: customer.id,
    journey_id: journey.id,
    title: `${lt(journey.title)}, ${customer.location.town || customer.location.district}`,
    site: {
      address: siteAddress || [customer.location.town, customer.location.district].filter(Boolean).join(', '),
      plot: { length_ft: null, width_ft: null, facing: '', label: 'sample' },
      rooms: []
    },
    tasks: journey.stages.flatMap((stage) => stage.steps.map((step) => newTask(step, stage.id))),
    appointments: [],
    issues: [],
    roadmap_progress: {},
    drawings: [],
    approvals: [],
    change_requests: [],
    connections: [],
    shortlists: {},
    drafts: [],
    documents: [],
    site_photos: [],
    payments: [],
    team: [],
    messages: [],
    calls: [],
    ratings: [],
    reminders: [],
    created_at: now
  }
  for (const stage of journey.stages) {
    for (const step of stage.steps) {
      const task = project.tasks.find((x) => x.step_id === step.id)!
      if (step.kind === 'payment') project.payments.push(newPayment(stage.id, task.id, step.title, step.payment?.amount ?? null, step.payment?.payee_role ?? 'coordinator'))
      for (const paper of step.required_documents ?? []) project.documents.push(pendingPaper(stage.id, step.id, lt(paper.title), paper.category))
    }
  }
  return project
}

export function newPayment(stageId: string, taskId: string | null, title: Payment['title'], amount: number | null, payeeRole: Payment['payee_role']): Payment {
  return {
    id: newId('pay'),
    task_id: taskId,
    stage_id: stageId,
    title,
    amount,
    amount_label: 'sample',
    due: null,
    payee_id: null,
    payee_role: payeeRole,
    mode: null,
    reference: '',
    note: '',
    proof_path: null,
    proof_name: '',
    status: 'pending',
    submitted_by: null,
    submitted_at: null,
    confirmed_by: null,
    confirmed_at: null,
    history: []
  }
}

/** A paper the stage asks for, waiting to be uploaded. */
export function pendingPaper(stageId: string, stepId: string | null, title: string, category: ProjectDocument['category']): ProjectDocument {
  return { id: newId('doc'), stage_id: stageId, step_id: stepId, title, category, path: '', file_name: '', status: 'pending_upload', required: true, by: '', at: '', history: [] }
}

/** Who receives a payment: the partner working that stage in the payee's role, else anyone in that role on the project, else the first one. */
export function payeeFor(data: WorkflowData, project: Project, payment: Payment): string | null {
  if (payment.payee_id) return payment.payee_id
  const role = payment.payee_role
  const onStage = project.tasks.find((x) => x.stage_id === payment.stage_id && x.actor_role === role && x.who.assignee_id)
  if (onStage) return onStage.who.assignee_id
  const onProject = [...project.tasks].reverse().find((x) => x.actor_role === role && x.who.assignee_id)
  if (onProject) return onProject.who.assignee_id
  return data.partners.find((p) => p.role === role && p.onboarded)?.id ?? null
}

function rupees(amount: number | null): string {
  return amount === null ? t('engine.amount_unknown') : `Rs ${amount.toLocaleString('en-IN')} (${t('engine.sample')})`
}

/** A file the app copied into data/attachments. Nothing outside that folder is accepted. */
function attachmentPath(value: unknown): string {
  const path = text(value)
  if (!/^attachments\/[A-Za-z0-9._-]+$/.test(path)) throw new EngineError('file_required')
  return path
}

/** The customer, one of their family, or a partner. */
function personOf(data: WorkflowData, project: Project, id: unknown): string {
  const by = text(id)
  const customer = data.customers.find((c) => c.id === project.customer_id)
  if (by === project.customer_id || customer?.family.some((m) => m.id === by) || data.partners.some((p) => p.id === by)) return by
  throw new EngineError('not_your_task')
}

/** Stage of the journey, and the step inside it when one is given. */
function stageAndStep(data: WorkflowData, project: Project, stageId: unknown, stepId: unknown): { stage_id: string; step_id: string | null } {
  const stage = journeyOf(data, project).stages.find((s) => s.id === stageId)
  if (!stage) throw new EngineError('not_found')
  const step = text(stepId)
  if (step && !stage.steps.some((s) => s.id === step)) throw new EngineError('not_found')
  return { stage_id: stage.id, step_id: step || null }
}

/** A photo sent as proof of work also goes to the progress gallery. */
function keepSitePhoto(project: Project, task: Task, photo: string, caption: string, by: string, now: string): void {
  if (!photo) return
  project.site_photos.push({ id: newId('pho'), stage_id: task.stage_id, step_id: task.step_id, task_id: task.id, path: photo, caption: caption || lt(task.title), by, at: now })
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function cleanItem(item: PickedItem): PickedItem {
  return {
    id: text(item.id),
    name: text(item.name),
    type: text(item.type),
    colour: text(item.colour),
    colour_hex: /^#[0-9a-f]{6}$/i.test(text(item.colour_hex)) ? text(item.colour_hex) : '#cccccc',
    pattern: text(item.pattern),
    finish: text(item.finish),
    size: text(item.size)
  }
}

function checkPreferences(p: Preferences): Preferences {
  if (!p || !MEDIA.includes(p.contact_medium)) throw new EngineError('medium_required')
  return {
    style: text(p.style),
    materials: Array.isArray(p.materials) ? p.materials.map(text).filter(Boolean) : [],
    priorities: Array.isArray(p.priorities) ? p.priorities.map(text).filter(Boolean) : [],
    contact_medium: p.contact_medium,
    language: p.language === 'ta' ? 'ta' : 'en'
  }
}

function checkPartnerInput(input: OnboardPartnerInput): OnboardPartnerInput {
  const name = text(input?.name)
  if (!name) throw new EngineError('name_required')
  if (!ROLES.includes(input.role)) throw new EngineError('role_required')
  if (!MEDIA.includes(input.contact_medium)) throw new EngineError('medium_required')
  const skills = (input.skills ?? []).map(text).filter(Boolean)
  const area = (input.service_area ?? []).map(text).filter(Boolean)
  const category = text(input.category)
  if (input.role === 'vendor' && !category) throw new EngineError('category_required')
  if ((input.role === 'labour' || input.role === 'architect' || input.role === 'quality_checker') && skills.length === 0) {
    throw new EngineError('skills_required')
  }
  if (input.role !== 'coordinator' && area.length === 0) throw new EngineError('area_required')
  return {
    name,
    role: input.role,
    skills,
    category: input.role === 'vendor' ? category : '',
    service_area: area,
    contact_medium: input.contact_medium,
    phone: text(input.phone),
    about: text(input.about)
  }
}

function run(data: WorkflowData, action: Action, now: string): ActionOutcome {
  switch (action.type) {
    case 'engine.tick':
      return {}

    // ---------------------------------------------------------- customer
    case 'customer.onboard': {
      const input = action.input
      const name = text(input?.name)
      if (!name) throw new EngineError('name_required')
      const journey = data.journeys.find((j) => j.id === input.journey_id)
      if (!journey) throw new EngineError('journey_required')
      if (!text(input.district)) throw new EngineError('location_required')
      const amount = input.budget_amount
      if (amount !== null && (typeof amount !== 'number' || !Number.isFinite(amount) || amount <= 0)) {
        throw new EngineError('budget_invalid')
      }
      const customer: Customer = {
        id: newId('cus'),
        name,
        phone: text(input.phone),
        family: [],
        location: { district: text(input.district), town: text(input.town) },
        budget: { amount, label: 'sample' },
        created_at: now
      }
      data.customers.push(customer)
      data.preferences[customer.id] = checkPreferences(input.preferences)
      const project = createProject(customer, journey, text(input.site_address), now)
      data.projects.push(project)
      notifyCoordinators(data, 'info', 'new_customer', t('engine.new_customer', { name, journey: lt(journey.title) }), { project_id: project.id }, now)
      return { created_id: customer.id }
    }

    case 'preferences.update': {
      if (!data.customers.some((c) => c.id === action.customer_id)) throw new EngineError('not_found')
      data.preferences[action.customer_id] = checkPreferences(action.preferences)
      return {}
    }

    case 'todo.complete': {
      const project = findProject(data, action.project_id)
      const task = findTask(project, action.task_id)
      if (task.actor_role !== 'customer') throw new EngineError('not_your_task')
      // the customer can always tick it; a family member only when it was handed to them
      const by = text(action.by) || project.customer_id
      if (by !== project.customer_id && task.delegate?.to !== by) throw new EngineError('not_delegated')
      const journey = journeyOf(data, project)
      const step = journey.stages.flatMap((s) => s.steps).find((s) => s.id === task.step_id)
      const options = (step?.options ?? []).map((o) => o.en)
      const item = action.item && text(action.item.id) && text(action.item.name) ? cleanItem(action.item) : undefined
      let choice: string | undefined
      if (task.kind === 'choice' && item && step?.library) {
        choice = `${item.name} (${item.type})`
      } else if (task.kind === 'choice' && options.length > 0) {
        choice = text(action.choice)
        if (!options.includes(choice)) throw new EngineError('choice_required')
      }
      const note = text(action.note)
      const voice = text(action.voice)
      setState(task, 'done', by, now, { note: choice ? `${choice}${note ? ` (${note})` : ''}` : note })
      task.result = { ...(choice ? { choice } : {}), ...(note ? { note } : {}), ...(item ? { item } : {}), ...(voice ? { voice } : {}) }
      project.drafts = project.drafts.filter((d) => d.ref.task_id !== task.id)
      const customer = partnerName(data, project.customer_id)
      const doer = partnerName(data, by)
      const title = lt(task.title)
      notifyCoordinators(
        data,
        'info',
        'todo_done',
        t(`engine.todo_done.${task.kind}`, { customer: by === project.customer_id ? customer : `${doer} (${customer})`, title, choice: choice ?? '' }),
        { project_id: project.id, task_id: task.id },
        now
      )
      if (by !== project.customer_id) {
        notify(data, { kind: 'customer', id: project.customer_id }, 'info', 'delegate_done', t(choice ? 'engine.delegate_done_choice' : 'engine.delegate_done', { name: doer, title, choice: choice ?? '' }), { project_id: project.id, task_id: task.id }, now)
      }
      return {}
    }

    // ------------------------------------------------- family and friends
    case 'family.add': {
      const customer = data.customers.find((c) => c.id === action.customer_id)
      if (!customer) throw new EngineError('not_found')
      const name = text(action.name)
      if (!name) throw new EngineError('name_required')
      const relation = text(action.relation)
      if (!relation) throw new EngineError('relation_required')
      if (customer.family.some((m) => m.name.toLowerCase() === name.toLowerCase())) throw new EngineError('member_exists')
      const id = newId('fam')
      customer.family.push({ id, name, relation, phone: text(action.phone) })
      return { created_id: id }
    }

    case 'family.remove': {
      const customer = data.customers.find((c) => c.id === action.customer_id)
      if (!customer) throw new EngineError('not_found')
      customer.family = customer.family.filter((m) => m.id !== action.member_id)
      // anything handed to them comes back to the customer
      for (const project of data.projects.filter((p) => p.customer_id === customer.id)) {
        for (const task of project.tasks) if (task.delegate?.to === action.member_id) task.delegate = null
      }
      return {}
    }

    case 'todo.delegate': {
      const project = findProject(data, action.project_id)
      const task = findTask(project, action.task_id)
      if (task.actor_role !== 'customer') throw new EngineError('not_your_task')
      if (task.kind === 'payment' || task.kind === 'approval') throw new EngineError('cannot_delegate')
      if (task.state === 'done' || task.state === 'cancelled') throw new EngineError('already_done')
      const customer = data.customers.find((c) => c.id === project.customer_id)
      const title = lt(task.title)
      const ref = { project_id: project.id, task_id: task.id }
      if (action.member_id === null) {
        if (task.delegate) {
          notify(data, { kind: 'customer', id: task.delegate.to }, 'info', 'delegate_back', t('engine.delegate_back', { name: customer?.name ?? '', title }), ref, now)
        }
        task.delegate = null
        return {}
      }
      const member = customer?.family.find((m) => m.id === action.member_id)
      if (!member) throw new EngineError('member_required')
      task.delegate = { to: member.id, by: project.customer_id, at: now, note: text(action.note) }
      // whatever the customer had started on it is now in the other person's hands
      project.drafts = project.drafts.filter((d) => d.ref.task_id !== task.id)
      notify(data, { kind: 'customer', id: member.id }, 'critical', 'delegated', t('engine.delegated', { name: customer?.name ?? '', title }), ref, now)
      return {}
    }

    case 'shortlist.toggle': {
      const project = findProject(data, action.project_id)
      if (!action.item || !text(action.item.id)) throw new EngineError('not_found')
      const list = project.shortlists[action.step_id] ?? []
      const has = list.some((i) => i.id === action.item.id)
      if (!has && list.length >= 12) throw new EngineError('shortlist_full')
      project.shortlists[action.step_id] = has ? list.filter((i) => i.id !== action.item.id) : [...list, cleanItem(action.item)]
      return {}
    }

    // ---------------------------------------- started but not finished
    case 'draft.save': {
      const project = findProject(data, action.project_id)
      const d = action.draft
      if (!d || !['booking', 'todo', 'change'].includes(d.kind)) throw new EngineError('unknown_action')
      const same = (x: Project['drafts'][number]): boolean =>
        x.kind === d.kind && (x.ref.task_id ?? '') === (d.ref.task_id ?? '') && (x.ref.partner_id ?? '') === (d.ref.partner_id ?? '') && (x.ref.step_id ?? '') === (d.ref.step_id ?? '')
      const existing = project.drafts.find(same)
      const missing = (d.missing ?? []).map(text).filter(Boolean)
      const values: Record<string, string> = {}
      for (const [key, value] of Object.entries(d.values ?? {})) if (text(value)) values[key] = text(value)
      const id = existing?.id ?? newId('drf')
      const draft = { id, kind: d.kind, by: text(d.by) || project.customer_id, at: now, ref: d.ref ?? {}, values, missing, transcript: text(d.transcript) }
      project.drafts = [...project.drafts.filter((x) => x.id !== id), draft]
      if (!existing) {
        const what =
          d.kind === 'booking'
            ? t('engine.draft.booking', { name: partnerName(data, d.ref.partner_id ?? null) || t('engine.draft.someone') })
            : d.kind === 'change'
              ? t('engine.draft.change')
              : t('engine.draft.todo', { title: lt(project.tasks.find((x) => x.id === d.ref.task_id)?.title) })
        notify(data, { kind: 'customer', id: draft.by }, 'info', 'missing_details', t('engine.draft.message', { what, missing: missing.map((m) => t(`details.${m}`)).join(', ') }), { project_id: project.id, ...(d.ref.task_id ? { task_id: d.ref.task_id } : {}) }, now)
      }
      return { created_id: id }
    }

    case 'draft.clear': {
      const project = findProject(data, action.project_id)
      project.drafts = project.drafts.filter((d) => d.id !== action.draft_id)
      return {}
    }

    case 'connection.add': {
      const project = findProject(data, action.project_id)
      const partner = data.partners.find((p) => p.id === action.partner_id)
      if (!partner) throw new EngineError('not_found')
      if (project.connections.some((c) => c.partner_id === partner.id)) return {}
      project.connections.push({ partner_id: partner.id, at: now, medium: partner.contact_medium })
      notify(
        data,
        { kind: 'partner', id: partner.id },
        'info',
        'connection',
        t('engine.connection', { customer: partnerName(data, project.customer_id) }),
        { project_id: project.id },
        now
      )
      return {}
    }

    // ------------------------------------------------------ appointments
    case 'appointment.request': {
      const project = findProject(data, action.project_id)
      const partner = data.partners.find((p) => p.id === action.partner_id)
      if (!partner) throw new EngineError('not_found')
      const purpose = text(action.purpose)
      if (!purpose) throw new EngineError('purpose_required')
      if (!MEDIA.includes(action.medium)) throw new EngineError('medium_required')
      const id = newId('apt')
      const slot = bookSlot(data, action.slot_id, partner.id, { kind: 'appointment', project_id: project.id, id }, now)
      project.appointments.push({
        id,
        partner_id: partner.id,
        customer_id: project.customer_id,
        slot_id: slot.id,
        start: slot.start,
        end: slot.end,
        state: 'requested',
        proposed_slot_id: null,
        purpose,
        medium: action.medium,
        where: action.medium === 'in_person' ? project.site.address : '',
        step_id: text(action.step_id) || null,
        history: [{ at: now, by: text(action.by) || project.customer_id, state: 'requested' }]
      })
      project.drafts = project.drafts.filter((d) => !(d.kind === 'booking' && d.ref.partner_id === partner.id))
      notify(
        data,
        { kind: 'partner', id: partner.id },
        'critical',
        'appointment_request',
        t('engine.appointment_request', { customer: partnerName(data, project.customer_id), purpose }),
        { project_id: project.id, appointment_id: id },
        now
      )
      return { created_id: id }
    }

    case 'appointment.respond': {
      const project = findProject(data, action.project_id)
      const appt = project.appointments.find((a) => a.id === action.appointment_id)
      if (!appt) throw new EngineError('not_found')
      if (appt.state !== 'requested') throw new EngineError('appointment_closed')
      const partner = partnerName(data, appt.partner_id)
      const to = { kind: 'customer' as const, id: appt.customer_id }
      const ref = { project_id: project.id, appointment_id: appt.id }
      if (action.response === 'accept') {
        appt.state = 'accepted'
        notify(data, to, 'info', 'appointment_accepted', t('engine.appointment_accepted', { partner }), ref, now)
      } else if (action.response === 'decline') {
        releaseSlot(data, appt.slot_id)
        appt.state = 'declined'
        notify(data, to, 'critical', 'appointment_declined', t('engine.appointment_declined', { partner }), ref, now)
      } else {
        if (!action.slot_id || action.slot_id === appt.slot_id) throw new EngineError('slot_not_free')
        bookSlot(data, action.slot_id, appt.partner_id, { kind: 'appointment', project_id: project.id, id: appt.id }, now)
        releaseSlot(data, appt.slot_id)
        appt.proposed_slot_id = action.slot_id
        appt.state = 'proposed'
        notify(data, to, 'critical', 'appointment_proposed', t('engine.appointment_proposed', { partner }), ref, now)
      }
      appt.history.push({ at: now, by: appt.partner_id, state: appt.state, ...(text(action.note) ? { note: text(action.note) } : {}) })
      return {}
    }

    case 'appointment.answer_proposal': {
      const project = findProject(data, action.project_id)
      const appt = project.appointments.find((a) => a.id === action.appointment_id)
      if (!appt) throw new EngineError('not_found')
      if (appt.state !== 'proposed' || !appt.proposed_slot_id) throw new EngineError('appointment_closed')
      const customer = partnerName(data, appt.customer_id)
      const ref = { project_id: project.id, appointment_id: appt.id }
      if (action.accept) {
        const slot = data.availability.find((s) => s.id === appt.proposed_slot_id)
        if (!slot) throw new EngineError('slot_not_free')
        appt.slot_id = slot.id
        appt.start = slot.start
        appt.end = slot.end
        appt.proposed_slot_id = null
        appt.state = 'accepted'
        notify(data, { kind: 'partner', id: appt.partner_id }, 'info', 'appointment_accepted', t('engine.proposal_accepted', { customer }), ref, now)
      } else {
        releaseSlot(data, appt.proposed_slot_id)
        appt.proposed_slot_id = null
        appt.state = 'cancelled'
        notify(data, { kind: 'partner', id: appt.partner_id }, 'info', 'appointment_cancelled', t('engine.proposal_rejected', { customer }), ref, now)
      }
      appt.history.push({ at: now, by: appt.customer_id, state: appt.state })
      return {}
    }

    case 'appointment.cancel': {
      const project = findProject(data, action.project_id)
      const appt = project.appointments.find((a) => a.id === action.appointment_id)
      if (!appt) throw new EngineError('not_found')
      if (appt.state === 'declined' || appt.state === 'cancelled') throw new EngineError('appointment_closed')
      releaseSlot(data, appt.proposed_slot_id ?? appt.slot_id)
      appt.proposed_slot_id = null
      appt.state = 'cancelled'
      appt.history.push({ at: now, by: appt.customer_id, state: 'cancelled' })
      notify(
        data,
        { kind: 'partner', id: appt.partner_id },
        'info',
        'appointment_cancelled',
        t('engine.appointment_cancelled', { customer: partnerName(data, appt.customer_id) }),
        { project_id: project.id, appointment_id: appt.id },
        now
      )
      return {}
    }

    // ------------------------------------------------- architect's view
    case 'change_request.add': {
      const project = findProject(data, action.project_id)
      const body = text(action.text)
      if (!body) throw new EngineError('text_required')
      const id = newId('chg')
      project.change_requests.push({ id, text: body, raised_by: action.by, at: now, status: 'open', reply: '' })
      project.drafts = project.drafts.filter((d) => d.kind !== 'change')
      const message = t('engine.change_request', { name: partnerName(data, action.by), text: body })
      for (const p of data.partners.filter((x) => x.role === 'architect' || x.role === 'coordinator')) {
        notify(data, { kind: 'partner', id: p.id }, 'info', 'change_request', message, { project_id: project.id }, now)
      }
      return { created_id: id }
    }

    case 'change_request.answer': {
      const project = findProject(data, action.project_id)
      const request = project.change_requests.find((r) => r.id === action.request_id)
      if (!request) throw new EngineError('not_found')
      request.status = action.status === 'accepted' ? 'accepted' : 'rejected'
      request.reply = text(action.reply)
      notify(
        data,
        { kind: 'customer', id: project.customer_id },
        'info',
        'change_request',
        t(`engine.change_request_${request.status}`, { text: request.text }),
        { project_id: project.id },
        now
      )
      return {}
    }

    case 'drawing.set_status': {
      const project = findProject(data, action.project_id)
      const drawing = project.drawings.find((d) => d.id === action.drawing_id)
      if (!drawing) throw new EngineError('not_found')
      if (!['pending', 'draft', 'shared', 'approved'].includes(action.status)) throw new EngineError('not_found')
      drawing.status = action.status
      return {}
    }

    // ------------------------------------------------------------ partner
    case 'partner.onboard': {
      const input = checkPartnerInput(action.input)
      const partner: Partner = { id: newId('par'), ...input, onboarded: true, created_at: now }
      data.partners.push(partner)
      return { created_id: partner.id }
    }

    case 'partner.update': {
      const partner = data.partners.find((p) => p.id === action.partner_id)
      if (!partner) throw new EngineError('not_found')
      const input = checkPartnerInput({ ...action.input, role: partner.role })
      Object.assign(partner, input, { onboarded: true })
      return {}
    }

    case 'availability.set': {
      const partner = data.partners.find((p) => p.id === action.partner_id)
      if (!partner) throw new EngineError('not_found')
      const start = new Date(action.start)
      const end = new Date(action.end)
      if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || end <= start) throw new EngineError('time_invalid')
      const mine = data.availability.filter((s) => s.partner_id === partner.id)
      const same = mine.find((s) => s.start === action.start && s.end === action.end)
      if (same) {
        if (same.status === 'booked') throw new EngineError('slot_booked_edit')
        if (action.status === 'clear') data.availability = data.availability.filter((s) => s.id !== same.id)
        else same.status = action.status
        return {}
      }
      if (action.status === 'clear') return {}
      if (mine.some((s) => overlaps(s.start, s.end, action.start, action.end))) throw new EngineError('overlap')
      const id = newId('slt')
      data.availability.push({ id, partner_id: partner.id, start: action.start, end: action.end, status: action.status, booked_ref: null })
      return { created_id: id }
    }

    case 'decision.apply': {
      const project = findProject(data, action.project_id)
      return applyDecision(data, project, action.decision, action.by, now)
    }

    case 'task.respond': {
      const project = findProject(data, action.project_id)
      const task = findTask(project, action.task_id)
      if (task.who.assignee_id !== action.by) throw new EngineError('not_your_task')
      if (task.state !== 'assigned') throw new EngineError('bad_state', { state: t(`state.${task.state}`) })
      if (action.accept) {
        setState(task, 'accepted', action.by, now)
        notifyCoordinators(data, 'info', 'task_accepted', t('engine.task_accepted', { name: partnerName(data, action.by), title: lt(task.title) }), { project_id: project.id, task_id: task.id }, now)
        return {}
      }
      const note = text(action.note)
      const name = partnerName(data, action.by)
      releaseSlot(data, task.when.slot_id)
      setState(task, task.rework_of ? 'rework' : 'ready', action.by, now, { note: note || t('engine.declined_note') })
      task.who = { assignee_id: null, assigned_by: null }
      task.when = { ...task.when, start: null, end: null, slot_id: null }
      task.medium = null
      task.decision = null
      const message = t('engine.declined', { name, title: lt(task.title) })
      if (openIssue(project, 'declined', task.id, message, t('engine.declined_next'), now)) {
        notifyCoordinators(data, 'critical', 'declined', message, { project_id: project.id, task_id: task.id }, now)
      }
      return {}
    }

    case 'task.start': {
      const project = findProject(data, action.project_id)
      const task = findTask(project, action.task_id)
      if (task.who.assignee_id !== action.by) throw new EngineError('not_your_task')
      setState(task, 'in_progress', action.by, now)
      return {}
    }

    case 'task.finish': {
      const project = findProject(data, action.project_id)
      const task = findTask(project, action.task_id)
      if (task.who.assignee_id !== action.by) throw new EngineError('not_your_task')
      if (task.kind === 'inspection') throw new EngineError('use_checklist')
      const note = text(action.note)
      const photo = text(action.photo)
      if (!note && !photo) throw new EngineError('proof_required')
      const journey = journeyOf(data, project)
      const inspected = journey.stages.some((s) => s.steps.some((st) => st.kind === 'inspection' && st.depends_on.includes(task.step_id)))
      const to = inspected && !task.rework_of ? 'awaiting_review' : 'done'
      setState(task, to, action.by, now, { note, photo })
      task.result = { ...(note ? { note } : {}), ...(photo ? { photo } : {}) }
      keepSitePhoto(project, task, photo, note, action.by, now)
      const title = lt(task.title)
      const ref = { project_id: project.id, task_id: task.id }
      notify(data, { kind: 'customer', id: project.customer_id }, 'info', 'task_done', t(to === 'done' ? 'engine.work_done' : 'engine.work_awaiting_review', { title }), ref, now)
      if (task.rework_of) {
        // rework finished: the blocked inspection can be done again
        for (const insp of project.tasks) {
          if (insp.kind !== 'inspection' || insp.state !== 'blocked') continue
          const step = journey.stages.flatMap((s) => s.steps).find((s) => s.id === insp.step_id)
          if (!step?.depends_on.includes(task.step_id)) continue
          setState(insp, 'ready', 'engine', now, { note: t('engine.reinspect_note') })
          insp.who = { assignee_id: null, assigned_by: null }
          insp.when = { ...insp.when, start: null, end: null, slot_id: null }
          insp.decision = null
          insp.result = null
          notifyCoordinators(data, 'info', 'task_ready', t('engine.reinspect_ready', { title: lt(insp.title) }), { project_id: project.id, task_id: insp.id }, now)
        }
      }
      return {}
    }

    case 'inspection.record': {
      const project = findProject(data, action.project_id)
      const task = findTask(project, action.task_id)
      if (task.who.assignee_id !== action.by) throw new EngineError('not_your_task')
      if (task.kind !== 'inspection') throw new EngineError('not_found')
      if (task.state !== 'in_progress') throw new EngineError('bad_state', { state: t(`state.${task.state}`) })
      const journey = journeyOf(data, project)
      const step = journey.stages.flatMap((s) => s.steps).find((s) => s.id === task.step_id)
      const items = (step?.checklist ?? []).map((c) => c.en)
      const answers = Array.isArray(action.checklist) ? action.checklist : []
      const checklist = items.map((item) => {
        const answer = answers.find((a) => a.item === item)
        if (!answer || typeof answer.pass !== 'boolean') throw new EngineError('checklist_incomplete')
        return { item, pass: answer.pass }
      })
      const note = text(action.note)
      const photo = text(action.photo)
      const passed = checklist.every((c) => c.pass)
      if (!passed && !note) throw new EngineError('fail_note_required')
      task.result = { checklist, outcome: passed ? 'pass' : 'fail', ...(note ? { note } : {}), ...(photo ? { photo } : {}) }
      keepSitePhoto(project, task, photo, note, action.by, now)
      const title = lt(task.title)
      const ref = { project_id: project.id, task_id: task.id }
      const reviewed = (step?.depends_on ?? [])
        .map((id) => primaryTask(project, id))
        .filter((x): x is Task => !!x && x.state === 'awaiting_review')

      if (passed) {
        setState(task, 'done', action.by, now, { note: note || t('engine.inspection_passed_note'), photo })
        for (const work of reviewed) setState(work, 'done', action.by, now, { note: t('engine.passed_inspection_note') })
        resolveIssues(project, 'failed_inspection', task.id, now)
        notify(data, { kind: 'customer', id: project.customer_id }, 'info', 'inspection_passed', t('engine.inspection_passed', { title }), ref, now)
        notifyCoordinators(data, 'info', 'inspection_passed', t('engine.inspection_passed', { title }), ref, now)
        return {}
      }

      setState(task, 'blocked', action.by, now, { note, photo })
      const failed = checklist.filter((c) => !c.pass).map((c) => c.item)
      let created: string | undefined
      for (const work of reviewed) {
        const rework: Task = {
          ...newTask({ id: work.step_id, title: { en: t('engine.rework_title', { title: lt(work.title) }) }, kind: work.kind, actor_role: work.actor_role, depends_on: [] }, work.stage_id),
          state: 'rework',
          rework_of: work.id,
          where: work.where,
          when: { due: new Date(new Date(now).getTime() + 2 * 24 * 60 * 60 * 1000).toISOString(), start: null, end: null, slot_id: null },
          history: [{ at: now, by: action.by, from: null, to: 'rework', note: `${t('engine.rework_reason')} ${failed.join('; ')}. ${note}` }]
        }
        project.tasks.push(rework)
        created = rework.id
      }
      const message = t('engine.inspection_failed', { title })
      const next = reviewed.length > 0 ? t('engine.inspection_failed_next') : t('engine.inspection_failed_next_review')
      openIssue(project, 'failed_inspection', task.id, message, next, now)
      notify(data, { kind: 'customer', id: project.customer_id }, 'critical', 'inspection_failed', t('engine.inspection_failed_customer', { title }), ref, now)
      notifyCoordinators(data, 'critical', 'inspection_failed', `${message} ${next}`, ref, now)
      return { created_id: created }
    }

    case 'task.reschedule': {
      const project = findProject(data, action.project_id)
      const task = findTask(project, action.task_id)
      const due = new Date(action.due)
      if (Number.isNaN(due.getTime()) || due <= new Date(now)) throw new EngineError('due_invalid')
      if (task.state === 'done' || task.state === 'cancelled') throw new EngineError('bad_state', { state: t(`state.${task.state}`) })
      task.when.due = due.toISOString()
      task.history.push({ at: now, by: action.by, from: task.state, to: task.state, note: t('engine.rescheduled_note') })
      return {}
    }

    case 'task.unblock': {
      const project = findProject(data, action.project_id)
      const task = findTask(project, action.task_id)
      setState(task, 'ready', action.by, now, { note: text(action.note) })
      task.who = { assignee_id: null, assigned_by: null }
      task.when = { ...task.when, start: null, end: null, slot_id: null }
      task.decision = null
      resolveIssues(project, 'failed_inspection', task.id, now)
      return {}
    }

    // ---------------------------------------------------------- catalogue
    case 'catalogue.save': {
      const vendor = data.partners.find((p) => p.id === action.vendor_id && p.role === 'vendor')
      if (!vendor) throw new EngineError('not_found')
      const name = text(action.item?.name)
      const unit = text(action.item?.unit)
      if (!name || !unit) throw new EngineError('item_required')
      const lead = action.item.lead_time_days
      if (lead !== null && (typeof lead !== 'number' || !Number.isFinite(lead) || lead < 0)) throw new EngineError('lead_time_invalid')
      const category = text(action.item.category) || vendor.category
      const existing = action.item.id ? data.catalogue.find((c) => c.id === action.item.id && c.vendor_id === vendor.id) : undefined
      if (existing) {
        Object.assign(existing, { name, unit, category, lead_time_days: lead })
        return {}
      }
      const id = newId('itm')
      data.catalogue.push({ id, vendor_id: vendor.id, category, name, unit, lead_time_days: lead, price: null, price_label: 'sample' })
      return { created_id: id }
    }

    case 'catalogue.remove': {
      const before = data.catalogue.length
      data.catalogue = data.catalogue.filter((c) => !(c.id === action.item_id && c.vendor_id === action.vendor_id))
      if (data.catalogue.length === before) throw new EngineError('not_found')
      return {}
    }

    case 'notification.read': {
      const ids = new Set(action.ids)
      for (const n of data.notifications) if (ids.has(n.id)) n.read = true
      return {}
    }

    // ------------------------------------------- journey: subtasks, papers, photos
    case 'subtask.toggle': {
      const project = findProject(data, action.project_id)
      const task = findTask(project, action.task_id)
      const by = personOf(data, project, action.by)
      if (task.state === 'cancelled') throw new EngineError('bad_state', { state: t('state.cancelled') })
      const sub = task.subtasks.find((x) => x.id === action.subtask_id)
      if (!sub) throw new EngineError('not_found')
      sub.done = !sub.done
      sub.by = sub.done ? by : null
      sub.at = sub.done ? now : null
      return {}
    }

    case 'document.add': {
      const project = findProject(data, action.project_id)
      const by = personOf(data, project, action.by)
      const where = stageAndStep(data, project, action.stage_id, action.step_id)
      const path = attachmentPath(action.path)
      const fileName = text(action.file_name) || path.slice('attachments/'.length)
      let doc: ProjectDocument
      if (action.document_id) {
        // fills a paper the stage asked for (or one sent back to be uploaded again)
        const found = project.documents.find((d) => d.id === action.document_id)
        if (!found) throw new EngineError('not_found')
        if (found.status !== 'pending_upload' && found.status !== 'rejected') throw new EngineError('paper_has_file')
        Object.assign(found, { path, file_name: fileName, title: text(action.title) || found.title, status: 'uploaded', by, at: now })
        doc = found
      } else {
        const category = action.category && DOCUMENT_CATEGORIES.includes(action.category) ? action.category : 'upload'
        doc = { id: newId('doc'), ...where, title: text(action.title) || fileName, category, path, file_name: fileName, status: 'uploaded', required: false, by, at: now, history: [] }
        project.documents.push(doc)
      }
      doc.history.push({ at: now, by, status: 'uploaded' })
      const id = doc.id
      const title = doc.title
      if (by === project.customer_id || !data.partners.some((p) => p.id === by)) {
        notifyCoordinators(data, 'info', 'document_added', t('engine.document_added', { name: partnerName(data, by), title }), { project_id: project.id, document_id: id }, now)
      }
      if (by !== project.customer_id) {
        notify(data, { kind: 'customer', id: project.customer_id }, 'info', 'document_added', t('engine.document_added', { name: partnerName(data, by), title }), { project_id: project.id, document_id: id }, now)
      }
      return { created_id: id }
    }

    case 'document.review': {
      const project = findProject(data, action.project_id)
      const reviewer = data.partners.find((p) => p.id === action.by)
      if (!reviewer || !['coordinator', 'architect', 'quality_checker'].includes(reviewer.role)) throw new EngineError('review_not_allowed')
      const doc = project.documents.find((d) => d.id === action.document_id)
      if (!doc) throw new EngineError('not_found')
      if (doc.status === 'pending_upload') throw new EngineError('paper_not_uploaded')
      if (!['under_review', 'approved', 'rejected'].includes(action.status)) throw new EngineError('bad_state', { state: String(action.status) })
      const note = text(action.note)
      if (action.status === 'rejected' && !note) throw new EngineError('reason_required')
      doc.status = action.status
      doc.history.push({ at: now, by: reviewer.id, status: action.status, ...(note ? { note } : {}) })
      if (action.status !== 'under_review') {
        notify(
          data,
          { kind: 'customer', id: project.customer_id },
          action.status === 'rejected' ? 'critical' : 'info',
          `document_${action.status}`,
          t(`engine.document_${action.status}`, { title: doc.title, name: reviewer.name, note }),
          { project_id: project.id, document_id: doc.id },
          now
        )
      }
      return {}
    }

    case 'payment.submit': {
      const project = findProject(data, action.project_id)
      const by = text(action.by)
      const customer = data.customers.find((c) => c.id === project.customer_id)
      if (by !== project.customer_id && !customer?.family.some((m) => m.id === by)) throw new EngineError('not_your_task')
      const payment = project.payments.find((x) => x.id === action.payment_id)
      if (!payment) throw new EngineError('not_found')
      if (payment.status !== 'pending') throw new EngineError('payment_closed')
      const task = payment.task_id ? findTask(project, payment.task_id) : undefined
      if (task && task.state !== 'ready') throw new EngineError('payment_not_due')
      if (!PAYMENT_MODES.includes(action.mode)) throw new EngineError('mode_required')
      const reference = text(action.reference)
      const note = text(action.note)
      const proof = action.proof_path ? attachmentPath(action.proof_path) : ''
      if (action.mode === 'cheque' && !reference) throw new EngineError('cheque_number_required')
      if (action.mode !== 'cash' && !proof) throw new EngineError('payment_proof_required')
      const status = action.mode === 'cash' ? 'awaiting_vendor_confirmation' : 'proof_uploaded'
      Object.assign(payment, {
        mode: action.mode,
        reference,
        note,
        proof_path: proof || null,
        proof_name: proof ? text(action.proof_name) || proof.slice('attachments/'.length) : '',
        status,
        payee_id: payeeFor(data, project, payment),
        submitted_by: by,
        submitted_at: now
      })
      payment.history.push({ at: now, by, status, ...(note ? { note } : {}) })
      if (task) setState(task, 'awaiting_review', by, now, { note: t('engine.payment_logged_note', { mode: t(`engine.mode.${action.mode}`) }) })
      const vars = { customer: partnerName(data, project.customer_id), title: lt(payment.title), amount: rupees(payment.amount), mode: t(`engine.mode.${action.mode}`) }
      const ref = { project_id: project.id, payment_id: payment.id, ...(task ? { task_id: task.id } : {}) }
      if (payment.payee_id) notify(data, { kind: 'partner', id: payment.payee_id }, 'critical', 'payment_to_confirm', t(action.mode === 'cash' ? 'engine.cash_to_confirm' : 'engine.payment_to_confirm', vars), ref, now)
      if (!data.partners.some((p) => p.id === payment.payee_id && p.role === 'coordinator')) {
        notifyCoordinators(data, 'info', 'payment_logged', t('engine.payment_logged', vars), ref, now)
      }
      return {}
    }

    case 'payment.confirm': {
      const project = findProject(data, action.project_id)
      const payment = project.payments.find((x) => x.id === action.payment_id)
      if (!payment) throw new EngineError('not_found')
      const partner = data.partners.find((p) => p.id === action.by)
      if (!partner || (partner.id !== payment.payee_id && partner.role !== 'coordinator')) throw new EngineError('not_payee')
      if (payment.status !== 'proof_uploaded' && payment.status !== 'awaiting_vendor_confirmation') throw new EngineError('payment_closed')
      const note = text(action.note)
      const task = payment.task_id ? findTask(project, payment.task_id) : undefined
      const vars = { name: partner.name, title: lt(payment.title), amount: rupees(payment.amount), note }
      const ref = { project_id: project.id, payment_id: payment.id, ...(task ? { task_id: task.id } : {}) }
      if (action.received) {
        payment.status = 'confirmed'
        payment.confirmed_by = partner.id
        payment.confirmed_at = now
        payment.history.push({ at: now, by: partner.id, status: 'confirmed', ...(note ? { note } : {}) })
        if (task && task.state === 'awaiting_review') setState(task, 'done', partner.id, now, { note: t('engine.payment_confirmed_note', { name: partner.name }) })
        notify(data, { kind: 'customer', id: project.customer_id }, 'info', 'payment_confirmed', t('engine.payment_confirmed', vars), ref, now)
        return {}
      }
      if (!note) throw new EngineError('reason_required')
      payment.status = 'pending'
      payment.history.push({ at: now, by: partner.id, status: 'pending', note })
      if (task && task.state === 'awaiting_review') setState(task, 'ready', partner.id, now, { note })
      notify(data, { kind: 'customer', id: project.customer_id }, 'critical', 'payment_not_received', t('engine.payment_not_received', vars), ref, now)
      return {}
    }

    // ------------------------------------------------- team: chat, calls, ratings
    case 'chat.send': {
      const project = findProject(data, action.project_id)
      const partner = data.partners.find((p) => p.id === action.partner_id)
      if (!partner) throw new EngineError('not_found')
      if (!onTeam(data, project, partner.id)) throw new EngineError('not_on_team', { name: partner.name })
      const body = text(action.text)
      if (!body) throw new EngineError('message_required')
      if (body.length > 1000) throw new EngineError('message_too_long')
      const from = action.from === 'partner' ? 'partner' : 'customer'
      const by = from === 'partner' ? (action.by === partner.id ? partner.id : '') : personOf(data, project, action.by)
      if (!by || (from === 'customer' && data.partners.some((p) => p.id === by))) throw new EngineError('not_your_task')
      const id = newId('msg')
      project.messages.push({ id, partner_id: partner.id, from, by, text: body, at: now, read: false })
      return { created_id: id }
    }

    case 'chat.read': {
      const project = findProject(data, action.project_id)
      for (const m of project.messages) if (m.partner_id === action.partner_id && m.from !== action.reader) m.read = true
      return {}
    }

    case 'call.log': {
      const project = findProject(data, action.project_id)
      const partner = data.partners.find((p) => p.id === action.partner_id)
      if (!partner) throw new EngineError('not_found')
      if (!onTeam(data, project, partner.id)) throw new EngineError('not_on_team', { name: partner.name })
      const by = personOf(data, project, action.by)
      const id = newId('cal')
      project.calls.push({ id, partner_id: partner.id, by, at: now })
      notify(data, { kind: 'partner', id: partner.id }, 'info', 'call', t('engine.call', { name: partnerName(data, by), phone: partner.phone }), { project_id: project.id, partner_id: partner.id }, now)
      return { created_id: id }
    }

    case 'rating.save': {
      const project = findProject(data, action.project_id)
      const by = text(action.by)
      const customer = data.customers.find((c) => c.id === project.customer_id)
      if (by !== project.customer_id && !customer?.family.some((m) => m.id === by)) throw new EngineError('not_your_task')
      const task = findTask(project, action.task_id)
      if (task.state !== 'done' || task.who.assignee_id !== action.partner_id) throw new EngineError('rating_not_allowed')
      const stars = Number(action.stars)
      if (!Number.isInteger(stars) || stars < 1 || stars > 5) throw new EngineError('stars_required')
      const comment = text(action.comment)
      const found = project.ratings.find((r) => r.task_id === task.id && r.by === by)
      if (found) {
        Object.assign(found, { stars, comment, updated_at: now })
      } else {
        project.ratings.push({ id: newId('rat'), partner_id: action.partner_id, task_id: task.id, stage_id: task.stage_id, by, stars, comment, at: now, updated_at: now })
      }
      notify(
        data,
        { kind: 'partner', id: action.partner_id },
        'info',
        'rating',
        t('engine.rated', { name: partnerName(data, by), stars, title: lt(task.title) }),
        { project_id: project.id, task_id: task.id },
        now
      )
      return { created_id: found?.id ?? project.ratings[project.ratings.length - 1].id }
    }

    // ------------------------------------------------------ own reminders
    case 'reminder.add': {
      const project = findProject(data, action.project_id)
      const by = personOf(data, project, action.by)
      if (data.partners.some((p) => p.id === by)) throw new EngineError('not_your_task')
      const body = text(action.text)
      if (!body) throw new EngineError('reminder_text_required')
      if (body.length > 300) throw new EngineError('message_too_long')
      let due: string | null = null
      if (action.due) {
        const d = new Date(action.due)
        if (Number.isNaN(d.getTime())) throw new EngineError('reminder_time_invalid')
        due = d.toISOString()
      }
      const id = newId('rem')
      project.reminders.push({ id, text: body, due, by, at: now, done: false, done_at: null, source: action.source === 'manual' ? 'manual' : 'assistant' })
      return { created_id: id }
    }

    case 'reminder.done': {
      const project = findProject(data, action.project_id)
      personOf(data, project, action.by)
      const reminder = project.reminders.find((r) => r.id === action.reminder_id)
      if (!reminder) throw new EngineError('not_found')
      reminder.done = !!action.done
      reminder.done_at = reminder.done ? now : null
      return {}
    }

    case 'photo.add': {
      const project = findProject(data, action.project_id)
      const by = personOf(data, project, action.by)
      const where = stageAndStep(data, project, action.stage_id, action.step_id)
      const path = attachmentPath(action.path)
      const id = newId('pho')
      const task = where.step_id ? primaryTask(project, where.step_id) : undefined
      project.site_photos.push({ id, ...where, task_id: task?.id ?? null, path, caption: text(action.caption), by, at: now })
      return { created_id: id }
    }

    default:
      throw new EngineError('unknown_action')
  }
}

/** Validates a decision, then applies it. Invalid decisions change nothing. */
export function applyDecision(data: WorkflowData, project: Project, decision: Decision, by: string, now: string): ActionOutcome {
  const check = validateDecision(data, project, decision, now)
  if (!check.ok) throw new EngineError('decision_invalid', { detail: check.detail })
  const task = check.task
  if (!task || decision.action === 'wait' || decision.action === 'request_customer_action') return {}

  const title = lt(task.title)
  if (decision.action === 'escalate') {
    if (openIssue(project, 'no_one_free', task.id, t('engine.no_one_free', { title }), t('engine.no_one_free_next'), now)) {
      notifyCoordinators(data, 'critical', 'no_one_free', t('engine.no_one_free', { title }), { project_id: project.id, task_id: task.id }, now)
    }
    return {}
  }

  // assign
  if (!ASSIGNABLE_STATES.includes(task.state) || !decision.assignee || !decision.when?.slot_id) {
    throw new EngineError('decision_invalid', { detail: t('validate.task_not_open') })
  }
  const slot = bookSlot(data, decision.when.slot_id, decision.assignee, { kind: 'task', project_id: project.id, id: task.id }, now)
  task.who = { assignee_id: decision.assignee, assigned_by: by }
  task.when = { ...task.when, start: slot.start, end: slot.end, slot_id: slot.id }
  task.where = decision.where || project.site.address
  task.medium = decision.medium ?? data.partners.find((p) => p.id === decision.assignee)?.contact_medium ?? null
  task.decision = decision
  setState(task, 'assigned', by, now, { note: decision.reason })
  resolveIssues(project, 'declined', task.id, now)
  notify(
    data,
    { kind: 'partner', id: decision.assignee },
    'critical',
    'task_assigned',
    t('engine.task_for_you', { title, customer: partnerName(data, project.customer_id) }),
    { project_id: project.id, task_id: task.id },
    now
  )
  return {}
}
