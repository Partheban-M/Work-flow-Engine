// Shape of data/workflow_data.json. Pure types: no Electron, no DOM.

export const FILE_VERSION = 2

export type Role = 'vendor' | 'architect' | 'labour' | 'quality_checker' | 'coordinator'
export type ActorRole = Role | 'customer'
export type AppKind = 'customer' | 'partner'

export const ROLES: Role[] = ['vendor', 'architect', 'labour', 'quality_checker', 'coordinator']

export type Medium = 'whatsapp' | 'phone_call' | 'sms' | 'email' | 'in_person'
export const MEDIA: Medium[] = ['whatsapp', 'phone_call', 'sms', 'email', 'in_person']

export type Language = 'en' | 'ta'

/** Text that lives in the data file. Tamil can be added next to English later. */
export interface LText {
  en: string
  ta?: string
}

export type TaskState =
  | 'pending'
  | 'ready'
  | 'assigned'
  | 'accepted'
  | 'in_progress'
  | 'awaiting_review'
  | 'done'
  | 'blocked'
  | 'rework'
  | 'cancelled'

export type StepKind =
  | 'approval'
  | 'payment'
  | 'document'
  | 'choice'
  | 'work'
  | 'supply'
  | 'inspection'

/** A family member or friend the customer can hand a to-do to. No login: they pick their name. */
export interface FamilyMember {
  id: string
  name: string
  relation: string
  phone: string
}

export interface Customer {
  id: string
  name: string
  phone: string
  family: FamilyMember[]
  location: { district: string; town: string }
  /** Entered by the customer. Never filled in by the app. */
  budget: { amount: number | null; label: 'sample' }
  created_at: string
}

export interface Partner {
  id: string
  name: string
  role: Role
  /** labour, architect, quality checker: what they can do */
  skills: string[]
  /** vendor: what they sell */
  category: string
  service_area: string[]
  contact_medium: Medium
  phone: string
  about: string
  onboarded: boolean
  created_at: string
}

export type SlotStatus = 'free' | 'busy' | 'booked'

export interface SlotRef {
  kind: 'task' | 'appointment'
  project_id: string
  id: string
}

export interface Slot {
  id: string
  partner_id: string
  start: string
  end: string
  status: SlotStatus
  booked_ref: SlotRef | null
}

export interface CatalogueItem {
  id: string
  vendor_id: string
  category: string
  name: string
  unit: string
  lead_time_days: number | null
  /** Prices are never invented. Empty until a real source is connected. */
  price: number | null
  price_label: 'sample'
}

/** A choice the customer can pick. `art` names the picture shown with it. */
export interface OptionText extends LText {
  art?: string
  /** other ways people say this option, used to understand voice */
  words?: string[]
}

/** Several tracks of one journey run side by side, for example construction, loan and functions. */
export interface Track {
  id: string
  title: LText
  /** picture shown for the track */
  art: string
}

export interface Step {
  id: string
  title: LText
  kind: StepKind
  actor_role: ActorRole
  depends_on: string[]
  /** labour steps: skill the assignee needs */
  skill?: string
  /** vendor steps: category the vendor must sell */
  category?: string
  /** choice steps: what the customer picks from */
  options?: OptionText[]
  /** choice steps: the big product library the customer browses (for example "flooring") */
  library?: string
  /** vendor categories the app recommends booking inside this step, as an add-on */
  addons?: string[]
  /** inspection steps: what the quality checker ticks */
  checklist?: LText[]
  /** demo value, to be validated */
  due_in_days?: number
}

export interface Stage {
  id: string
  title: LText
  /** which track this stage belongs to; the first track when missing */
  track?: string
  steps: Step[]
}

export interface Journey {
  id: string
  title: LText
  summary: LText
  validation_status: string
  /** true for the one journey that is worked out end to end */
  detailed: boolean
  /** other ways people say this journey, used to understand voice */
  words?: string[]
  tracks?: Track[]
  stages: Stage[]
  /** integrated mode: this journey is the task list of one backend instance, not a choice at onboarding */
  project_id?: string
  /** integrated mode: choices the workflow service needs before it can start this journey */
  required_inputs?: JourneyInput[]
  /** integrated mode: variables the service requires that this app has no way to ask for; the journey cannot be started here */
  unsupported_inputs?: string[]
}

/** One choice the service requires at the start, with the values its workbook allows. */
export interface JourneyInput {
  /** the service's variable name, for example property_type */
  name: string
  options: string[]
}

export interface TaskHistory {
  at: string
  by: string
  from: TaskState | null
  to: TaskState
  note?: string
  photo?: string
}

export interface TaskResult {
  choice?: string
  note?: string
  photo?: string
  checklist?: { item: string; pass: boolean }[]
  outcome?: 'pass' | 'fail'
  /** a product picked from the big library */
  item?: PickedItem
  /** voice message kept with the answer (path inside data/) */
  voice?: string
}

/** Enough of a library item to show it again without the library file. */
export interface PickedItem {
  id: string
  name: string
  type: string
  colour: string
  colour_hex: string
  pattern: string
  finish: string
  size: string
}

/** One product in the big sample library. Never priced. */
export interface LibraryItem extends PickedItem {
  category: string
  seed: number
  price: null
  price_label: 'sample'
}

export interface Delegation {
  /** family member id */
  to: string
  by: string
  at: string
  note: string
}

export interface Task {
  id: string
  step_id: string
  stage_id: string
  title: LText
  kind: StepKind
  actor_role: ActorRole
  state: TaskState
  who: { assignee_id: string | null; assigned_by: string | null }
  when: { due: string | null; start: string | null; end: string | null; slot_id: string | null }
  where: string
  medium: Medium | null
  history: TaskHistory[]
  rework_of: string | null
  decision: Decision | null
  result: TaskResult | null
  /** set when the customer asked a family member or friend to do this to-do */
  delegate: Delegation | null
  /** integrated mode only: the workflow service's own view of this task. The UI never changes it. */
  backend?: BackendTaskInfo
}

/** What the workflow service says about one task (integrated mode). Read-only for the UI. */
export interface BackendTaskInfo {
  task_id: string
  instance_key: string | null
  status: string
  status_reason: string | null
  /** actions the service will accept right now, for example START or COMPLETE */
  allowed_actions: string[]
  version_no: number | null
  approval_required: boolean
  is_hard_stop: boolean
  /** role id from the workbook, for example R_CONTRACTOR */
  role_id: string | null
  role_ids: string[]
  is_overdue: boolean
  estimated_cost: string
  actual_spent: string
  documents: string[]
  checklist: string[]
}

/** Progress, time and money of one journey, as calculated by the workflow service. */
export interface BackendDashboard {
  as_of: string
  /** case status as the service reports it, for example ACTIVE or CANCELLED */
  instance_status: string
  /** tasks cancelled with the case: unfinished work, not work that was done */
  cancelled_tasks: number
  percent_complete: string
  applicable_tasks: number
  closed_tasks: number
  ready_tasks: number
  in_progress_tasks: number
  pending_approval_tasks: number
  blocked_tasks: number
  remediating_tasks: number
  overdue_tasks: number
  remaining_days: string
  expected_completion_at: string | null
  total_budget: string
  total_estimated_cost: string
  total_spent: string
  remaining_balance: string
  is_over_budget: boolean
}

export interface BackendProjectInfo {
  workflow_id: string
  workflow_version: string
  status: string
  updated_at: string
  dashboard: BackendDashboard | null
}

export type AppointmentState = 'requested' | 'accepted' | 'declined' | 'proposed' | 'cancelled'

export interface Appointment {
  id: string
  partner_id: string
  customer_id: string
  slot_id: string
  start: string
  end: string
  state: AppointmentState
  proposed_slot_id: string | null
  purpose: string
  medium: Medium
  where: string
  /** set when the visit was booked inside a step, as an add-on to that work */
  step_id: string | null
  history: { at: string; by: string; state: AppointmentState; note?: string }[]
}

export type IssueType =
  | 'declined'
  | 'no_one_free'
  | 'missed_deadline'
  | 'failed_inspection'
  | 'invalid_input'
  /** integrated mode: the workflow service holds the task as blocked or under remediation */
  | 'blocked'

export interface Issue {
  id: string
  type: IssueType
  task_id: string | null
  message: string
  next_step: string
  resolved: boolean
  at: string
  resolved_at: string | null
}

export type RoadmapStatus = 'done' | 'current' | 'next' | 'blocked' | 'upcoming'

export interface Drawing {
  id: string
  name: string
  status: 'pending' | 'draft' | 'shared' | 'approved'
}

export interface ChangeRequest {
  id: string
  text: string
  raised_by: string
  at: string
  status: 'open' | 'accepted' | 'rejected'
  reply: string
}

/** Something started but not finished, for example a booking said by voice with no time yet. */
export interface Draft {
  id: string
  kind: 'booking' | 'todo' | 'change'
  by: string
  at: string
  ref: { task_id?: string; partner_id?: string; step_id?: string }
  values: Record<string, string>
  /** keys of the details still needed */
  missing: string[]
  transcript: string
}

export interface Project {
  id: string
  customer_id: string
  journey_id: string
  title: string
  site: {
    address: string
    plot: { length_ft: number | null; width_ft: number | null; facing: string; label: 'sample' }
    rooms: { name: string; length_ft: number | null; width_ft: number | null }[]
  }
  tasks: Task[]
  appointments: Appointment[]
  issues: Issue[]
  roadmap_progress: Record<string, RoadmapStatus>
  drawings: Drawing[]
  approvals: { step_id: string; title: string; status: 'waiting' | 'needed' | 'done' }[]
  change_requests: ChangeRequest[]
  connections: { partner_id: string; at: string; medium: Medium }[]
  /** library items saved for a choice step, by step id */
  shortlists: Record<string, PickedItem[]>
  drafts: Draft[]
  created_at: string
  /** integrated mode only */
  backend?: BackendProjectInfo
}

export interface Preferences {
  style: string
  materials: string[]
  priorities: string[]
  contact_medium: Medium
  language: Language
}

export interface Notification {
  id: string
  to: { kind: 'customer' | 'partner'; id: string }
  severity: 'info' | 'critical'
  type: string
  message: string
  ref: { project_id: string | null; task_id?: string; appointment_id?: string }
  read: boolean
  at: string
}

export interface WorkflowData {
  file_version: number
  meta: { revision: number; updated_at: string; updated_by: string; backend?: BackendLink }
  customers: Customer[]
  partners: Partner[]
  availability: Slot[]
  catalogue: CatalogueItem[]
  journeys: Journey[]
  projects: Project[]
  preferences: Record<string, Preferences>
  notifications: Notification[]
}

/**
 * Present when the app runs against the workflow service instead of the demo file.
 * Task state then comes only from the service; the TypeScript engine does not change it.
 */
export interface BackendLink {
  url: string
  reachable: boolean
  /** why the last request failed, when not reachable */
  error: string | null
  checked_at: string
  /** there is no login contract yet: the service trusts every caller */
  auth: 'not_implemented'
}

// ---- decide() interface -------------------------------------------------

export type DecisionAction = 'assign' | 'request_customer_action' | 'escalate' | 'wait'

/**
 * What decide(context) returns. A small language model will produce this
 * later, so it is plain JSON and is always validated before it is applied.
 */
export interface Decision {
  action: DecisionAction
  /** step id in the journey */
  step: string | null
  /** set when the decision is about one specific task (for example a rework task) */
  task_id?: string | null
  assignee: string | null
  when: { start: string | null; end: string | null; slot_id: string | null } | null
  where: string | null
  medium: Medium | null
  reason: string
}

export interface DecideContext {
  data: WorkflowData
  project_id: string
  /** look only at this task; otherwise the most urgent open task is used */
  task_id?: string
  now: string
}

// ---- actions the UI can send -------------------------------------------

export interface OnboardCustomerInput {
  name: string
  phone: string
  journey_id: string
  district: string
  town: string
  site_address: string
  budget_amount: number | null
  preferences: Preferences
  /** integrated mode: the answers to the journey's required_inputs, by variable name */
  answers?: Record<string, string>
}

export interface OnboardPartnerInput {
  name: string
  role: Role
  skills: string[]
  category: string
  service_area: string[]
  contact_medium: Medium
  phone: string
  about: string
}

export type Action =
  | { type: 'engine.tick' }
  | { type: 'customer.onboard'; input: OnboardCustomerInput }
  | { type: 'preferences.update'; customer_id: string; preferences: Preferences }
  | {
      type: 'todo.complete'
      project_id: string
      task_id: string
      choice?: string
      note?: string
      item?: PickedItem
      voice?: string
      /** who ticked it: the customer, or the family member it was handed to */
      by?: string
    }
  | { type: 'family.add'; customer_id: string; name: string; relation: string; phone?: string }
  | { type: 'family.remove'; customer_id: string; member_id: string }
  | { type: 'todo.delegate'; project_id: string; task_id: string; member_id: string | null; note?: string }
  | { type: 'shortlist.toggle'; project_id: string; step_id: string; item: PickedItem; by: string }
  | { type: 'draft.save'; project_id: string; draft: Omit<Draft, 'id' | 'at'> }
  | { type: 'draft.clear'; project_id: string; draft_id: string }
  | { type: 'connection.add'; project_id: string; partner_id: string }
  | {
      type: 'appointment.request'
      project_id: string
      partner_id: string
      slot_id: string
      purpose: string
      medium: Medium
      step_id?: string
      by?: string
    }
  | {
      type: 'appointment.respond'
      project_id: string
      appointment_id: string
      response: 'accept' | 'decline' | 'propose'
      slot_id?: string
      note?: string
    }
  | { type: 'appointment.answer_proposal'; project_id: string; appointment_id: string; accept: boolean }
  | { type: 'appointment.cancel'; project_id: string; appointment_id: string }
  | { type: 'change_request.add'; project_id: string; text: string; by: string }
  | {
      type: 'change_request.answer'
      project_id: string
      request_id: string
      status: 'accepted' | 'rejected'
      reply: string
    }
  | { type: 'drawing.set_status'; project_id: string; drawing_id: string; status: Drawing['status'] }
  | { type: 'partner.onboard'; input: OnboardPartnerInput }
  | { type: 'partner.update'; partner_id: string; input: OnboardPartnerInput }
  | {
      type: 'availability.set'
      partner_id: string
      start: string
      end: string
      status: 'free' | 'busy' | 'clear'
    }
  | { type: 'decision.apply'; project_id: string; decision: Decision; by: string }
  | { type: 'task.respond'; project_id: string; task_id: string; by: string; accept: boolean; note?: string }
  | { type: 'task.start'; project_id: string; task_id: string; by: string }
  | { type: 'task.finish'; project_id: string; task_id: string; by: string; note?: string; photo?: string }
  | {
      type: 'inspection.record'
      project_id: string
      task_id: string
      by: string
      checklist: { item: string; pass: boolean }[]
      note?: string
      photo?: string
    }
  | { type: 'task.reschedule'; project_id: string; task_id: string; by: string; due: string }
  | { type: 'task.unblock'; project_id: string; task_id: string; by: string; note?: string }
  | {
      type: 'catalogue.save'
      vendor_id: string
      item: { id?: string; category: string; name: string; unit: string; lead_time_days: number | null }
    }
  | { type: 'catalogue.remove'; vendor_id: string; item_id: string }
  | { type: 'notification.read'; ids: string[] }
  // ---- integrated mode only (Customer app): maps to a workflow service call ----
  /** record money spent on a task (POST /instances/{id}/expenses) */
  | { type: 'expense.add'; project_id: string; task_id: string; amount: string; description?: string; by: string }

/** What the UI gets back from dispatch(). Errors always carry a next step. */
export type DispatchResult =
  | { ok: true; data: WorkflowData; created_id?: string }
  | { ok: false; error: { code: string; message: string; next_step: string } }

/** The small API the UI is given. Electron today; web or mobile later. */
export interface DataPort {
  appKind: AppKind
  getData(): Promise<{ ok: true; data: WorkflowData } | { ok: false; error: string }>
  dispatch(action: Action): Promise<DispatchResult>
  onDataChanged(cb: (data: WorkflowData) => void): () => void
  resetDemo(): Promise<DispatchResult>
  pickPhoto(): Promise<string | null>
  readPhoto(path: string): Promise<string | null>
  info(): Promise<{ dataPath: string }>
  /** the big sample product library (read-only, kept outside the workflow file) */
  getLibrary(): Promise<LibraryItem[]>
  /** is speech-to-text set up on this computer? */
  voiceStatus(): Promise<VoiceStatus>
  /** turns a recording (16 kHz mono WAV) into English text and keeps the recording */
  transcribe(wav: ArrayBuffer, language: Language): Promise<VoiceResult>
}

export interface VoiceStatus {
  ready: boolean
  message: string
  next_step: string
}

export type VoiceResult =
  | { ok: true; text: string; path: string }
  | { ok: false; path: string | null; error: { code: string; message: string; next_step: string } }
