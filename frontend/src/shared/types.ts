// Shape of data/workflow_data.json. Pure types: no Electron, no DOM.

export const FILE_VERSION = 6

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
  /** small parts of the step that can be ticked one by one */
  subtasks?: LText[]
  /** payment steps: sample amount and who receives the money */
  payment?: { amount: number | null; payee_role: Role }
  /** papers this step needs; each becomes a "pending upload" row in the project's documents */
  required_documents?: { title: LText; category: DocumentCategory }[]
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
  /** copied from the step when the task is made; ticked one by one */
  subtasks: Subtask[]
}

export interface Subtask {
  id: string
  title: LText
  done: boolean
  by: string | null
  at: string | null
}

export type DocumentCategory = 'upload' | 'approval' | 'certificate' | 'report'
export const DOCUMENT_CATEGORIES: DocumentCategory[] = ['upload', 'approval', 'certificate', 'report']
export type DocumentStatus = 'pending_upload' | 'uploaded' | 'under_review' | 'approved' | 'rejected'

/** A paper kept with the project. The file is a copy inside data/attachments. */
export interface ProjectDocument {
  id: string
  stage_id: string
  step_id: string | null
  title: string
  category: DocumentCategory
  /** path inside data/ ("attachments/...") or "sample:<picture>" for demo rows without a file; "" while pending upload */
  path: string
  file_name: string
  status: DocumentStatus
  /** set when the stage asked for this paper */
  required: boolean
  /** who uploaded it and when; empty while pending upload */
  by: string
  at: string
  history: { at: string; by: string; status: DocumentStatus; note?: string }[]
}

export type PaymentMode = 'upi' | 'cash' | 'cheque'
export const PAYMENT_MODES: PaymentMode[] = ['upi', 'cash', 'cheque']
export type PaymentStatus = 'pending' | 'proof_uploaded' | 'awaiting_vendor_confirmation' | 'confirmed'

/** One payment the customer makes. The demo never moves money: the customer logs it, the receiver confirms. */
export interface Payment {
  id: string
  /** the payment step it belongs to; null for a payment outside the journey steps (for example a vendor advance) */
  task_id: string | null
  stage_id: string
  title: LText
  /** demo value, labelled "sample" */
  amount: number | null
  amount_label: 'sample'
  due: string | null
  /** partner who receives the money; set when the customer submits, if not known before */
  payee_id: string | null
  payee_role: Role
  mode: PaymentMode | null
  /** UPI transaction id or cheque number */
  reference: string
  note: string
  /** proof photo or file inside data/attachments, or "sample:<picture>" */
  proof_path: string | null
  proof_name: string
  status: PaymentStatus
  submitted_by: string | null
  submitted_at: string | null
  confirmed_by: string | null
  confirmed_at: string | null
  history: { at: string; by: string; status: PaymentStatus; note?: string }[]
}

/** One message in the chat between the customer side and one partner on the project. */
export interface ChatMessage {
  id: string
  partner_id: string
  /** which side wrote it */
  from: 'customer' | 'partner'
  /** customer, family member or partner id */
  by: string
  text: string
  at: string
  /** read by the other side */
  read: boolean
}

/** A call the customer started from the app. The demo does not place real calls: it keeps a log. */
export interface CallLog {
  id: string
  partner_id: string
  by: string
  at: string
}

/** The customer's rating of a partner for one finished piece of work. */
export interface Rating {
  id: string
  partner_id: string
  task_id: string
  stage_id: string
  by: string
  /** 1 to 5 */
  stars: number
  comment: string
  at: string
  updated_at: string
}

/** A reminder the customer (or a family member) made, for example with the voice assistant. */
export interface Reminder {
  id: string
  text: string
  /** when to remind; null for "some time" */
  due: string | null
  by: string
  at: string
  done: boolean
  done_at: string | null
  /** how it was made */
  source: 'assistant' | 'manual'
}

/** A partner the coordinator put on the project ahead of their work (for example the electrician). */
export interface TeamMember {
  partner_id: string
  since: string
  by: string
}

/** A photo of the site. Daily and weekly views and the monthly summary are worked out from `at`. */
export interface SitePhoto {
  id: string
  stage_id: string
  step_id: string | null
  task_id: string | null
  /** path inside data/ ("attachments/...") or "sample:<picture>" for demo rows without a file */
  path: string
  caption: string
  by: string
  at: string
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
  /** papers uploaded per stage */
  documents: ProjectDocument[]
  /** site photos, for the progress gallery */
  site_photos: SitePhoto[]
  /** payments the customer logged, one per payment step plus any extra ones */
  payments: Payment[]
  /** partners put on the project ahead of their work; people already doing a step are on the team anyway */
  team: TeamMember[]
  /** chat with each partner on the team */
  messages: ChatMessage[]
  calls: CallLog[]
  ratings: Rating[]
  /** the customer's own reminders */
  reminders: Reminder[]
  created_at: string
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
  /** what the notification is about; the app opens it when tapped */
  ref: {
    project_id: string | null
    task_id?: string
    appointment_id?: string
    payment_id?: string
    document_id?: string
    stage_id?: string
    partner_id?: string
    reminder_id?: string
  }
  read: boolean
  at: string
}

export interface WorkflowData {
  file_version: number
  meta: { revision: number; updated_at: string; updated_by: string }
  customers: Customer[]
  partners: Partner[]
  availability: Slot[]
  catalogue: CatalogueItem[]
  journeys: Journey[]
  projects: Project[]
  preferences: Record<string, Preferences>
  notifications: Notification[]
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
  | { type: 'subtask.toggle'; project_id: string; task_id: string; subtask_id: string; by: string }
  | {
      type: 'document.add'
      project_id: string
      /** fill a "pending upload" paper the stage asked for */
      document_id?: string
      stage_id: string
      step_id?: string | null
      title: string
      category?: DocumentCategory
      path: string
      file_name: string
      by: string
    }
  | {
      type: 'document.review'
      project_id: string
      document_id: string
      by: string
      status: 'under_review' | 'approved' | 'rejected'
      note?: string
    }
  | {
      type: 'payment.submit'
      project_id: string
      payment_id: string
      mode: PaymentMode
      reference?: string
      note?: string
      proof_path?: string
      proof_name?: string
      by: string
    }
  | { type: 'payment.confirm'; project_id: string; payment_id: string; by: string; received: boolean; note?: string }
  | { type: 'chat.send'; project_id: string; partner_id: string; from: 'customer' | 'partner'; by: string; text: string }
  | { type: 'chat.read'; project_id: string; partner_id: string; reader: 'customer' | 'partner' }
  | { type: 'call.log'; project_id: string; partner_id: string; by: string }
  | { type: 'reminder.add'; project_id: string; text: string; due: string | null; by: string; source?: 'assistant' | 'manual' }
  | { type: 'reminder.done'; project_id: string; reminder_id: string; by: string; done: boolean }
  | { type: 'rating.save'; project_id: string; partner_id: string; task_id: string; by: string; stars: number; comment?: string }
  | { type: 'photo.add'; project_id: string; stage_id: string; step_id?: string | null; path: string; caption?: string; by: string }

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
  /** copies a chosen paper (PDF, photo, Word, Excel) into data/attachments */
  pickDocument(): Promise<{ path: string; name: string } | null>
  /** opens an attached file with the computer's own app */
  openFile(path: string): Promise<boolean>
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
