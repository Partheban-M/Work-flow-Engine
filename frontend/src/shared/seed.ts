// Demo data. "Reset demo data" rebuilds this from today's date, so the week of
// availability and the due dates are always current.
// Names are made up. No prices: every amount is empty and labelled "sample".
import journeysJson from '../../data/seed/journeys.json'
import type { CatalogueItem, Customer, Journey, Notification, Partner, Project, Slot, Task, WorkflowData } from './types'
import { lt } from './strings'
import { FILE_VERSION } from './types'
import { advance } from './engine/advance'
import { createProject, newPayment, pendingPaper } from './engine/actions'
import { addDays, atTime } from './engine/util'

export const SEED_JOURNEYS = journeysJson as unknown as Journey[]

/** The four bookable blocks in a day (local time). */
export const DAY_BLOCKS: [number, number][] = [
  [9, 11],
  [11, 13],
  [14, 16],
  [16, 18]
]

const DISTRICT = 'Coimbatore'

function partner(id: string, name: string, role: Partner['role'], extra: Partial<Partner>, created: string): Partner {
  return {
    id,
    name,
    role,
    skills: [],
    category: '',
    service_area: [DISTRICT],
    contact_medium: 'whatsapp',
    phone: '',
    about: '',
    onboarded: true,
    created_at: created,
    ...extra
  }
}

export function buildSeed(now: string = new Date().toISOString()): WorkflowData {
  const created = addDays(now, -40)
  const journeys: Journey[] = JSON.parse(JSON.stringify(SEED_JOURNEYS))

  const customers: Customer[] = [
    {
      id: 'cus_karthik',
      name: 'Karthik Subramanian',
      phone: '',
      family: [
        { id: 'fam_priya', name: 'Priya Karthik', relation: 'Wife', phone: '' },
        { id: 'fam_subramanian', name: 'Subramanian', relation: 'Father', phone: '' }
      ],
      location: { district: DISTRICT, town: 'Pollachi' },
      budget: { amount: null, label: 'sample' },
      created_at: created
    }
  ]

  const partners: Partner[] = [
    partner('par_meena', 'Meena Rajan', 'coordinator', { about: 'INIHOME coordinator for Coimbatore projects.', contact_medium: 'phone_call', service_area: [DISTRICT, 'Tiruppur'] }, created),
    partner('par_arun', 'Arun Prakash', 'architect', { skills: ['residential_design', 'site_measurement'], about: 'Architect. Designs independent houses.', contact_medium: 'email' }, created),
    partner('par_murugan', 'Sri Murugan Building Materials', 'vendor', { category: 'building_materials', about: 'Cement, steel, sand and bricks, delivered to site.', service_area: [DISTRICT, 'Tiruppur'] }, created),
    partner('par_kaveri', 'Kaveri Tiles and Sanitary', 'vendor', { category: 'tiles_sanitary', about: 'Floor tiles, wall tiles and bathroom fittings.' }, created),
    partner('par_selvam', 'Selvam and team', 'labour', { skills: ['masonry', 'site_work'], about: 'Mason team for foundation, walls and roof slab.', contact_medium: 'phone_call' }, created),
    partner('par_ravi', 'Ravi Kumar', 'labour', { skills: ['electrical_plumbing'], about: 'Electrician and plumber.' }, created),
    partner('par_mani', 'Mani', 'labour', { skills: ['painting', 'tiling'], about: 'Painter and tile layer.', contact_medium: 'phone_call' }, created),
    partner('par_lakshmi', 'Lakshmi Narayanan', 'quality_checker', { skills: ['building_inspection'], about: 'Freelance quality checker for house construction.' }, created),
    partner('par_kovai', 'Kovai Paints and Hardware', 'vendor', { category: 'paints', about: 'Wall paints, primers and painting tools.' }, created),
    partner('par_annam', 'Annam Caterers', 'vendor', { category: 'catering', about: 'Vegetarian food for family functions.', contact_medium: 'phone_call' }, created),
    partner('par_mangalam', 'Mangalam Decorators', 'vendor', { category: 'function_services', about: 'Pandal, chairs, flowers and lighting for functions.', contact_medium: 'phone_call' }, created)
  ]
  // Demo phone numbers (not real). The app shows them with a "demo number" tag.
  partners.forEach((p, i) => (p.phone = `+91 90000 ${10001 + i}`))

  // A week of availability from today. Mostly free, some busy, so the calendar looks real.
  const availability: Slot[] = []
  const busyPattern: Record<string, number[]> = {
    par_arun: [1, 5, 11, 17, 22],
    par_murugan: [3, 13, 20],
    par_kaveri: [0, 8, 14, 25],
    par_selvam: [5, 10, 15, 21],
    par_ravi: [2, 7, 16, 23],
    par_mani: [4, 12, 18, 26],
    par_lakshmi: [0, 1, 8, 19, 24],
    par_meena: [6, 13],
    par_kovai: [2, 9, 17],
    par_annam: [1, 6, 12, 20],
    par_mangalam: [3, 10, 15]
  }
  for (const p of partners) {
    let index = 0
    for (let day = 0; day < 7; day++) {
      for (const [from, to] of DAY_BLOCKS) {
        const start = atTime(addDays(now, day), from)
        const end = atTime(addDays(now, day), to)
        const busy = busyPattern[p.id]?.includes(index) ?? false
        availability.push({ id: `slt_${p.id.slice(4)}_${day}_${from}`, partner_id: p.id, start, end, status: busy ? 'busy' : 'free', booked_ref: null })
        index++
      }
    }
  }

  const item = (id: string, vendor_id: string, category: string, name: string, unit: string, lead: number): CatalogueItem => ({
    id,
    vendor_id,
    category,
    name,
    unit,
    lead_time_days: lead,
    price: null,
    price_label: 'sample'
  })
  const catalogue: CatalogueItem[] = [
    item('itm_cement', 'par_murugan', 'building_materials', 'Cement', 'bag (50 kg)', 1),
    item('itm_steel', 'par_murugan', 'building_materials', 'TMT steel bars', 'tonne', 3),
    item('itm_msand', 'par_murugan', 'building_materials', 'M-sand', 'load', 2),
    item('itm_bricks', 'par_murugan', 'building_materials', 'Clay bricks', '1,000 pieces', 2),
    item('itm_jelly', 'par_murugan', 'building_materials', 'Blue metal (jelly)', 'load', 2),
    item('itm_vitrified', 'par_kaveri', 'tiles_sanitary', 'Vitrified floor tiles', 'sq ft', 4),
    item('itm_walltile', 'par_kaveri', 'tiles_sanitary', 'Bathroom wall tiles', 'sq ft', 4),
    item('itm_athangudi', 'par_kaveri', 'tiles_sanitary', 'Athangudi tiles', 'sq ft', 14),
    item('itm_sanitary', 'par_kaveri', 'tiles_sanitary', 'Bathroom fittings set', 'set', 5),
    item('itm_wallpaint', 'par_kovai', 'paints', 'Inside wall paint', 'litre', 2),
    item('itm_primer', 'par_kovai', 'paints', 'Wall primer', 'litre', 2),
    item('itm_lunch', 'par_annam', 'catering', 'Vegetarian lunch', 'plate', 7),
    item('itm_chairs', 'par_mangalam', 'function_services', 'Chairs', 'piece', 3),
    item('itm_pandal', 'par_mangalam', 'function_services', 'Pandal and lighting', 'function', 5)
  ]

  const data: WorkflowData = {
    file_version: FILE_VERSION,
    meta: { revision: 0, updated_at: now, updated_by: 'seed' },
    customers,
    partners,
    availability,
    catalogue,
    journeys,
    projects: [],
    preferences: {
      cus_karthik: {
        style: 'Traditional Tamil',
        materials: ['Athangudi tiles', 'Teak wood doors'],
        priorities: ['Stay within budget', 'Good ventilation'],
        contact_medium: 'whatsapp',
        language: 'en'
      }
    },
    notifications: []
  }

  // ---- one project, midway through the build journey -------------------
  const journey = journeys.find((j) => j.id === 'build_new_house_tn')!
  const project: Project = createProject(customers[0], journey, 'Plot 14, Mahalingapuram, Pollachi', created)
  project.id = 'prj_karthik_home'
  project.title = 'Our house in Pollachi'
  project.site.plot = { length_ft: 60, width_ft: 40, facing: 'East', label: 'sample' }
  project.site.rooms = [
    { name: 'Living room', length_ft: 16, width_ft: 12 },
    { name: 'Kitchen', length_ft: 10, width_ft: 10 },
    { name: 'Bedroom 1', length_ft: 12, width_ft: 11 },
    { name: 'Bedroom 2', length_ft: 11, width_ft: 10 },
    { name: 'Pooja room', length_ft: 5, width_ft: 4 }
  ]
  project.drawings = [
    { id: 'drw_floor', name: 'Floor plan', status: 'approved' },
    { id: 'drw_elevation', name: 'Front elevation', status: 'approved' },
    { id: 'drw_structure', name: 'Structure drawing', status: 'shared' },
    { id: 'drw_electrical', name: 'Electrical layout', status: 'draft' },
    { id: 'drw_plumbing', name: 'Plumbing layout', status: 'pending' }
  ]
  project.change_requests = [
    { id: 'chg_window', text: 'Make the kitchen window wider.', raised_by: 'cus_karthik', at: addDays(now, -2), status: 'open', reply: '' }
  ]
  project.connections = [{ partner_id: 'par_arun', at: addDays(now, -38), medium: 'email' }]
  data.projects.push(project)

  const task = (stepId: string): Task => project.tasks.find((x) => x.step_id === stepId)!
  const whoDid: Record<string, string> = { architect: 'par_arun', vendor: 'par_murugan', labour: 'par_selvam', quality_checker: 'par_lakshmi', coordinator: 'par_meena', customer: 'cus_karthik' }

  // Finished steps, oldest first.
  const finished = [
    'req_share', 'req_site_visit', 'req_budget', 'des_concept', 'des_approve_plan', 'des_working',
    'pap_land_docs', 'pap_application', 'pap_approval', 'agr_estimate', 'agr_sign', 'agr_advance',
    'loan_docs', 'loan_apply', 'fun_gb_date', 'fun_gb_done', 'fnd_clearing', 'fnd_materials'
  ]
  finished.forEach((stepId, i) => {
    const x = task(stepId)
    const at = addDays(now, -36 + (i * 33) / finished.length)
    const by = whoDid[x.actor_role]
    x.state = 'done'
    x.who = { assignee_id: by, assigned_by: x.actor_role === 'customer' ? null : 'par_meena' }
    x.when = { due: at, start: at, end: at, slot_id: null }
    x.where = project.site.address
    x.medium = x.actor_role === 'customer' ? 'whatsapp' : partners.find((p) => p.id === by)!.contact_medium
    x.history = [{ at, by, from: 'pending', to: 'done', note: 'Completed before the demo starts.' }]
  })
  for (const x of project.tasks) {
    if (x.state === 'done') for (const sub of x.subtasks) Object.assign(sub, { done: true, by: x.who.assignee_id, at: x.when.end })
  }

  // Foundation work is going on today: Selvam's team, 9 to 11.
  const work = task('fnd_work')
  const workSlot = availability.find((s) => s.id === 'slt_selvam_0_9')!
  workSlot.status = 'booked'
  workSlot.booked_ref = { kind: 'task', project_id: project.id, id: work.id }
  const started = atTime(now, 9)
  work.state = 'in_progress'
  work.who = { assignee_id: 'par_selvam', assigned_by: 'par_meena' }
  work.when = { due: atTime(addDays(now, 1), 18), start: workSlot.start, end: workSlot.end, slot_id: workSlot.id }
  work.where = project.site.address
  work.medium = 'phone_call'
  work.history = [
    { at: addDays(now, -2), by: 'engine', from: 'pending', to: 'ready' },
    { at: addDays(now, -2), by: 'par_meena', from: 'ready', to: 'assigned', note: 'Selvam and team are free first.' },
    { at: addDays(now, -1), by: 'par_selvam', from: 'assigned', to: 'accepted' },
    { at: started, by: 'par_selvam', from: 'accepted', to: 'in_progress' }
  ]
  // the first two parts of the foundation work are already ticked
  work.subtasks.slice(0, 2).forEach((sub, i) => Object.assign(sub, { done: true, by: 'par_selvam', at: addDays(now, i - 2) }))

  // Sample site photos and papers. "sample:<picture>" means there is no real file: the app shows a picture
  // and a "Sample" tag in its place. Photos and papers the customer adds are real files in data/attachments.
  const stageOf = (stepId: string): string => journey.stages.find((st) => st.steps.some((x) => x.id === stepId))!.id
  const photo = (days: number, hour: number, stepId: string, caption: string, art: string, by: string): void => {
    project.site_photos.push({
      id: `pho_seed_${project.site_photos.length + 1}`,
      stage_id: stageOf(stepId),
      step_id: stepId,
      task_id: task(stepId).id,
      path: `sample:${art}`,
      caption,
      by,
      at: atTime(addDays(now, days), hour)
    })
  }
  photo(-35, 11, 'req_site_visit', 'The plot on the first site visit', 'home', 'par_arun')
  photo(-27, 15, 'des_concept', 'Concept sketch of the house', 'architect', 'par_arun')
  photo(-20, 12, 'pap_application', 'Plan approval papers filed', 'document', 'par_arun')
  photo(-12, 10, 'fnd_clearing', 'Plot cleared and levelled', 'work', 'par_selvam')
  photo(-8, 16, 'fnd_clearing', 'House outline marked with lime', 'work', 'par_selvam')
  photo(-4, 11, 'fnd_materials', 'Cement and steel delivered', 'building_materials', 'par_murugan')
  photo(-3, 14, 'fnd_materials', 'Sand and jelly at the site', 'supply', 'par_murugan')
  photo(-1, 17, 'fnd_work', 'Footing pits dug', 'work', 'par_selvam')
  photo(0, 9, 'fnd_work', 'PCC bed being laid', 'work', 'par_selvam')
  photo(0, 10, 'fnd_work', 'Footing steel tied', 'building_materials', 'cus_karthik')

  // Papers. The stages asked for these (see required_documents in journeys.json); fill in the ones done before the demo.
  const fill = (title: string, days: number, fileName: string, by: string, status: 'uploaded' | 'under_review' | 'approved', reviewer = 'par_meena'): void => {
    const doc = project.documents.find((d) => d.title === title)!
    const at = atTime(addDays(now, days), 12)
    Object.assign(doc, { path: 'sample:document', file_name: fileName, status, by, at })
    doc.history = [{ at, by, status: 'uploaded' }]
    if (status !== 'uploaded') doc.history.push({ at: atTime(addDays(now, days + 1), 11), by: reviewer, status })
  }
  fill('Patta', -31, 'patta.pdf', 'cus_karthik', 'approved')
  fill('Chitta', -31, 'chitta.pdf', 'cus_karthik', 'approved')
  fill('Encumbrance certificate', -30, 'encumbrance_certificate.pdf', 'cus_karthik', 'approved')
  fill('Building plan approval', -19, 'plan_approval.pdf', 'par_arun', 'approved', 'par_arun')
  fill('Signed construction agreement', -14, 'agreement_signed.pdf', 'par_meena', 'approved')
  fill('Income proof', -22, 'income_proof.pdf', 'cus_karthik', 'approved')
  fill('Bank statements (6 months)', -22, 'bank_statements.pdf', 'fam_priya', 'uploaded')
  fill('Soil test report', -11, 'soil_test_report.pdf', 'par_selvam', 'under_review', 'par_arun')
  const report = pendingPaper(stageOf('agr_advance'), null, 'November progress report', 'report')
  Object.assign(report, { required: false, path: 'sample:document', file_name: 'progress_report_november.pdf', status: 'approved', by: 'par_meena', at: atTime(addDays(now, -9), 17) })
  report.history = [{ at: report.at, by: 'par_meena', status: 'approved', note: 'Monthly report from your coordinator.' }]
  project.documents.push(report)

  // Payments. Amounts are samples. The agreement advance was paid by UPI and confirmed;
  // site clearing labour was paid in cash and confirmed; a cash advance for foundation materials
  // waits for the vendor to confirm. The foundation start payment is due (and late).
  const advancePay = project.payments.find((x) => x.task_id === task('agr_advance').id)!
  const paidAt = task('agr_advance').when.end!
  Object.assign(advancePay, {
    mode: 'upi', reference: 'UPI 4038 2219 7781', proof_path: 'sample:payment', proof_name: 'upi_screenshot.png', status: 'confirmed',
    payee_id: 'par_meena', submitted_by: 'cus_karthik', submitted_at: paidAt, confirmed_by: 'par_meena', confirmed_at: addDays(paidAt, 1)
  })
  advancePay.history = [
    { at: paidAt, by: 'cus_karthik', status: 'proof_uploaded' },
    { at: addDays(paidAt, 1), by: 'par_meena', status: 'confirmed' }
  ]
  const clearing = newPayment(stageOf('fnd_clearing'), null, { en: 'Site clearing labour' }, 20000, 'labour')
  Object.assign(clearing, {
    id: 'pay_seed_clearing', mode: 'cash', note: 'Paid to Selvam at the site.', status: 'confirmed', payee_id: 'par_selvam',
    submitted_by: 'cus_karthik', submitted_at: atTime(addDays(now, -10), 17), confirmed_by: 'par_selvam', confirmed_at: atTime(addDays(now, -10), 19),
    history: [
      { at: atTime(addDays(now, -10), 17), by: 'cus_karthik', status: 'awaiting_vendor_confirmation' },
      { at: atTime(addDays(now, -10), 19), by: 'par_selvam', status: 'confirmed' }
    ]
  })
  const materials = newPayment(stageOf('fnd_materials'), null, { en: 'Advance for foundation materials' }, 75000, 'vendor')
  Object.assign(materials, {
    id: 'pay_seed_materials', mode: 'cash', note: 'Handed over at the shop.', status: 'awaiting_vendor_confirmation', payee_id: 'par_murugan',
    submitted_by: 'cus_karthik', submitted_at: atTime(addDays(now, -1), 16),
    history: [{ at: atTime(addDays(now, -1), 16), by: 'cus_karthik', status: 'awaiting_vendor_confirmation', note: 'Handed over at the shop.' }]
  })
  project.payments.push(clearing, materials)
  data.notifications.push({
    id: 'ntf_seed_cash',
    to: { kind: 'partner', id: 'par_murugan' },
    severity: 'critical',
    type: 'payment_to_confirm',
    message: 'Karthik Subramanian says they paid you Rs 75,000 (sample) in cash for Advance for foundation materials. Confirm that you received it.',
    ref: { project_id: project.id },
    read: false,
    at: atTime(addDays(now, -1), 16)
  })

  // Let the engine open everything that is now unlocked.
  advance(data, now)

  // Make the demo show each kind of pop-up: one payment late, one approval due today.
  task('fnd_payment').when.due = atTime(addDays(now, -1), 18)
  const inFiveHours = new Date(new Date(now).getTime() + 5 * 60 * 60 * 1000).toISOString()
  const endOfToday = atTime(now, 23, 59)
  task('str_approve_list').when.due = inFiveHours < endOfToday ? inFiveHours : endOfToday
  task('fin_flooring_choice').when.due = atTime(addDays(now, 2), 18)

  // Karthik asked his father to decide the house-warming time, so the demo shows a handed-over to-do.
  const handed = task('fun_hw_plan')
  handed.delegate = { to: 'fam_subramanian', by: 'cus_karthik', at: addDays(now, -1), note: 'Appa, please decide this with the family.' }
  data.notifications.push({
    id: 'ntf_seed_delegated',
    to: { kind: 'customer', id: 'fam_subramanian' },
    severity: 'critical',
    type: 'delegated',
    message: 'Karthik Subramanian asked you to do this: Choose when to hold the house-warming',
    ref: { project_id: project.id, task_id: handed.id },
    read: false,
    at: addDays(now, -1)
  })

  // Appointments: one confirmed with the architect, one waiting for the tile vendor.
  const book = (slotId: string, id: string): Slot => {
    const slot = availability.find((s) => s.id === slotId)!
    slot.status = 'booked'
    slot.booked_ref = { kind: 'appointment', project_id: project.id, id }
    return slot
  }
  const a1 = book('slt_arun_1_14', 'apt_arun_review')
  const a2 = book('slt_kaveri_2_11', 'apt_kaveri_tiles')
  project.appointments = [
    {
      id: 'apt_arun_review',
      partner_id: 'par_arun',
      customer_id: 'cus_karthik',
      slot_id: a1.id,
      start: a1.start,
      end: a1.end,
      state: 'accepted',
      proposed_slot_id: null,
      purpose: 'Review the electrical layout',
      medium: 'in_person',
      where: project.site.address,
      step_id: null,
      history: [
        { at: addDays(now, -1), by: 'cus_karthik', state: 'requested' },
        { at: addDays(now, -1), by: 'par_arun', state: 'accepted' }
      ]
    },
    {
      id: 'apt_kaveri_tiles',
      partner_id: 'par_kaveri',
      customer_id: 'cus_karthik',
      slot_id: a2.id,
      start: a2.start,
      end: a2.end,
      state: 'requested',
      proposed_slot_id: null,
      purpose: 'See Athangudi tile samples',
      medium: 'in_person',
      where: project.site.address,
      step_id: null,
      history: [{ at: now, by: 'cus_karthik', state: 'requested' }]
    }
  ]
  data.notifications.push({
    id: 'ntf_seed_apt',
    to: { kind: 'partner', id: 'par_kaveri' },
    severity: 'critical',
    type: 'appointment_request',
    message: 'Karthik Subramanian asked for an appointment: See Athangudi tile samples',
    ref: { project_id: project.id, appointment_id: 'apt_kaveri_tiles' },
    read: false,
    at: now
  })

  // The team: Meena coordinates; the coordinator already put the electrician and the quality checker on
  // the project for the coming stages. Everyone doing a step or receiving a payment is on the team anyway.
  project.team = [
    { partner_id: 'par_meena', since: created, by: 'par_meena' },
    { partner_id: 'par_ravi', since: addDays(now, -5), by: 'par_meena' },
    { partner_id: 'par_lakshmi', since: addDays(now, -5), by: 'par_meena' }
  ]
  // Chats: Selvam sent an update the customer has not read yet; an older chat with the architect.
  const msg = (n: number, partnerId: string, from: 'customer' | 'partner', by: string, text: string, at: string, read: boolean): void => {
    project.messages.push({ id: `msg_seed_${n}`, partner_id: partnerId, from, by, text, at, read })
  }
  msg(1, 'par_arun', 'customer', 'cus_karthik', 'Can we make the kitchen window a little wider?', atTime(addDays(now, -3), 19), true)
  msg(2, 'par_arun', 'partner', 'par_arun', 'Yes, I will show you the change in the electrical layout review.', atTime(addDays(now, -3), 20), true)
  msg(3, 'par_selvam', 'customer', 'cus_karthik', 'What time do you start tomorrow?', atTime(addDays(now, -1), 18), true)
  msg(4, 'par_selvam', 'partner', 'par_selvam', 'We start at 9. The PCC bed will be laid in the morning.', atTime(addDays(now, -1), 19), true)
  msg(5, 'par_selvam', 'partner', 'par_selvam', 'Footing steel is tied. Please come and see it in the evening if you can.', atTime(now, 10, 30), false)
  project.calls = [{ id: 'cal_seed_1', partner_id: 'par_selvam', by: 'cus_karthik', at: atTime(addDays(now, -2), 8, 15) }]
  // Ratings the customer gave for finished work.
  const rate = (taskStep: string, partnerId: string, stars: number, comment: string, days: number): void => {
    const x = task(taskStep)
    const at = atTime(addDays(now, days), 20)
    project.ratings.push({ id: `rat_seed_${project.ratings.length + 1}`, partner_id: partnerId, task_id: x.id, stage_id: x.stage_id, by: 'cus_karthik', stars, comment, at, updated_at: at })
  }
  rate('des_concept', 'par_arun', 5, 'Listened to us and explained every room.', -26)
  rate('fnd_materials', 'par_murugan', 4, 'Delivered on time. One cement bag was torn.', -3)

  // Earlier updates the customer already read, so the notification center shows every kind.
  const past = (id: string, type: string, message: string, ref: Omit<Notification['ref'], 'project_id'>, at: string): void => {
    data.notifications.push({ id, to: { kind: 'customer', id: 'cus_karthik' }, severity: 'info', type, message, ref: { project_id: project.id, ...ref }, read: true, at })
  }
  past('ntf_seed_apt_ok', 'appointment_accepted', 'Arun Prakash accepted your appointment.', { appointment_id: 'apt_arun_review', partner_id: 'par_arun' }, addDays(now, -1))
  past('ntf_seed_paid', 'payment_confirmed', `Meena Rajan confirmed your payment: ${lt(advancePay.title)}, Rs 5,00,000 (sample)`, { payment_id: advancePay.id, task_id: advancePay.task_id ?? undefined }, advancePay.confirmed_at!)
  const planPaper = project.documents.find((d) => d.title === 'Building plan approval')!
  past('ntf_seed_plan', 'document_approved', 'Arun Prakash approved your paper: Building plan approval', { document_id: planPaper.id, stage_id: planPaper.stage_id }, addDays(now, -18))

  advance(data, now)
  return data
}

/** Light check that a parsed file has the sections the apps need. */
export function checkShape(data: unknown): string | null {
  if (!data || typeof data !== 'object') return 'The file is not a JSON object.'
  const d = data as Record<string, unknown>
  if (d.file_version !== FILE_VERSION) return `file_version must be ${FILE_VERSION}.`
  for (const key of ['customers', 'partners', 'availability', 'catalogue', 'journeys', 'projects', 'notifications']) {
    if (!Array.isArray(d[key])) return `"${key}" must be a list.`
  }
  if (!d.preferences || typeof d.preferences !== 'object') return '"preferences" is missing.'
  if (!d.meta || typeof d.meta !== 'object') return '"meta" is missing.'
  return null
}
