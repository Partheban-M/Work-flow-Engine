import { describe, expect, it } from 'vitest'
import { buildSeed } from '../src/shared/seed'
import { applyAction } from '../src/shared/engine/actions'
import { EngineError, primaryTask } from '../src/shared/engine/util'
import {
  currentStage,
  monthlySummaries,
  photosByDay,
  photosByWeek,
  stageTimeline,
  todayTodos,
  weekStart,
  weeklyProgress
} from '../src/shared/engine/journey'
import type { Action, Project, WorkflowData } from '../src/shared/types'

const NOW = new Date(2026, 11, 7, 8, 0, 0).toISOString() // Monday 8 am, local time
const fresh = (): WorkflowData => buildSeed(NOW)
const project = (data: WorkflowData): Project => data.projects[0]
const run = (data: WorkflowData, action: Action) => applyAction(data, action, { now: NOW })

describe('My Journey: stages', () => {
  it('lists every stage of every track, with done ones finished and dated', () => {
    const data = fresh()
    const stages = stageTimeline(data, project(data))
    expect(stages.length).toBe(data.journeys.find((j) => j.id === project(data).journey_id)!.stages.length)
    const requirement = stages.find((s) => s.id === 'requirement')!
    expect(requirement.status).toBe('done')
    expect(requirement.finished).not.toBeNull()
    expect(requirement.index).toBe(1)
    const handover = stages.find((s) => s.id === 'handover')!
    expect(handover.status).toBe('upcoming')
    expect(handover.finished).toBeNull()
  })

  it('current stage is the first construction stage under way', () => {
    const data = fresh()
    const stage = currentStage(data, project(data))!
    expect(stage.id).toBe('foundation')
    expect(['current', 'blocked']).toContain(stage.status)
    expect(stage.done).toBeGreaterThan(0)
    expect(stage.done).toBeLessThan(stage.total)
  })
})

describe('My Journey: today and subtasks', () => {
  it("today's list has the work going on and the late payment, late first", () => {
    const data = fresh()
    const today = todayTodos(project(data), NOW)
    const steps = today.map((x) => x.step_id)
    expect(steps).toContain('fnd_work')
    expect(steps).toContain('fnd_payment')
    expect(steps[0]).toBe('fnd_payment')
    expect(today.every((x) => !['done', 'pending', 'cancelled'].includes(x.state))).toBe(true)
  })

  it('tasks carry the subtasks of their step; ticking saves who and when, ticking again clears it', () => {
    const data = fresh()
    const p = project(data)
    const work = primaryTask(p, 'fnd_work')!
    expect(work.subtasks.length).toBe(5)
    expect(work.subtasks.filter((s) => s.done).length).toBe(2)
    const third = work.subtasks[2]
    run(data, { type: 'subtask.toggle', project_id: p.id, task_id: work.id, subtask_id: third.id, by: 'cus_karthik' })
    expect(primaryTask(project(data), 'fnd_work')!.subtasks[2]).toMatchObject({ done: true, by: 'cus_karthik', at: NOW })
    run(data, { type: 'subtask.toggle', project_id: p.id, task_id: work.id, subtask_id: third.id, by: 'fam_priya' })
    expect(primaryTask(project(data), 'fnd_work')!.subtasks[2]).toMatchObject({ done: false, by: null, at: null })
  })

  it('done steps in the seed have every subtask ticked', () => {
    const p = project(fresh())
    const done = p.tasks.filter((x) => x.state === 'done' && x.subtasks.length > 0)
    expect(done.length).toBeGreaterThan(0)
    expect(done.every((x) => x.subtasks.every((s) => s.done))).toBe(true)
  })

  it('a stranger cannot tick a subtask', () => {
    const data = fresh()
    const p = project(data)
    const work = primaryTask(p, 'fnd_work')!
    expect(() => run(data, { type: 'subtask.toggle', project_id: p.id, task_id: work.id, subtask_id: work.subtasks[0].id, by: 'nobody' })).toThrow(EngineError)
  })
})

describe('My Journey: papers and photos per stage', () => {
  it('adds a paper and a photo to a stage and keeps them in the data', () => {
    const data = fresh()
    const p = project(data)
    const docs = p.documents.length
    const photos = p.site_photos.length
    run(data, { type: 'document.add', project_id: p.id, stage_id: 'foundation', title: 'Soil test report', path: 'attachments/abc123.pdf', file_name: 'soil.pdf', by: 'cus_karthik' })
    run(data, { type: 'photo.add', project_id: p.id, stage_id: 'foundation', step_id: 'fnd_work', path: 'attachments/abc124.jpg', caption: 'Footing', by: 'fam_priya' })
    const after = project(data)
    expect(after.documents.length).toBe(docs + 1)
    expect(after.documents.at(-1)).toMatchObject({ stage_id: 'foundation', title: 'Soil test report', category: 'upload', status: 'uploaded', required: false, file_name: 'soil.pdf', at: NOW })
    expect(after.site_photos.length).toBe(photos + 1)
    expect(after.site_photos.at(-1)).toMatchObject({ stage_id: 'foundation', step_id: 'fnd_work', task_id: primaryTask(after, 'fnd_work')!.id, by: 'fam_priya' })
  })

  it('refuses files outside data/attachments and unknown stages', () => {
    const data = fresh()
    const p = project(data)
    expect(() => run(data, { type: 'photo.add', project_id: p.id, stage_id: 'foundation', path: '../../etc/passwd', by: 'cus_karthik' })).toThrow(EngineError)
    expect(() => run(data, { type: 'photo.add', project_id: p.id, stage_id: 'foundation', path: 'C:/x.jpg', by: 'cus_karthik' })).toThrow(EngineError)
    expect(() => run(data, { type: 'document.add', project_id: p.id, stage_id: 'nowhere', title: '', path: 'attachments/a.pdf', file_name: 'a.pdf', by: 'cus_karthik' })).toThrow(EngineError)
    expect(() => run(data, { type: 'photo.add', project_id: p.id, stage_id: 'foundation', step_id: 'str_work', path: 'attachments/a.jpg', by: 'cus_karthik' })).toThrow(EngineError)
  })

  it('a photo sent as proof of finished work goes to the gallery', () => {
    const data = fresh()
    const p = project(data)
    const work = primaryTask(p, 'fnd_work')!
    const before = p.site_photos.length
    run(data, { type: 'task.finish', project_id: p.id, task_id: work.id, by: 'par_selvam', note: 'Footing done', photo: 'attachments/proof.jpg' })
    const after = project(data)
    expect(after.site_photos.length).toBe(before + 1)
    expect(after.site_photos.at(-1)).toMatchObject({ task_id: work.id, stage_id: 'foundation', path: 'attachments/proof.jpg', caption: 'Footing done', by: 'par_selvam' })
  })
})

describe('Progress tracking and gallery', () => {
  it('weekly progress has 6 weeks ending this week and counts finished steps and photos', () => {
    const data = fresh()
    const p = project(data)
    const weeks = weeklyProgress(p, NOW)
    expect(weeks.length).toBe(6)
    expect(weeks[5].start).toBe(weekStart(NOW).toISOString())
    const steps = weeks.reduce((n, w) => n + w.steps_done, 0)
    expect(steps).toBeGreaterThan(0)
    const photos = weeks.reduce((n, w) => n + w.photos, 0)
    expect(photos).toBe(p.site_photos.filter((x) => new Date(x.at) >= new Date(weeks[0].start)).length)
  })

  it('photos group by day and by week, newest first, without losing any', () => {
    const p = project(fresh())
    const days = photosByDay(p)
    const weeks = photosByWeek(p)
    expect(days.reduce((n, g) => n + g.photos.length, 0)).toBe(p.site_photos.length)
    expect(weeks.reduce((n, g) => n + g.photos.length, 0)).toBe(p.site_photos.length)
    expect(days[0].start >= days[days.length - 1].start).toBe(true)
    expect(weeks.length).toBeLessThanOrEqual(days.length)
    // today has two photos
    expect(days[0].photos.length).toBe(2)
  })

  it('monthly summary covers every month with activity, newest first, and its percent never goes down', () => {
    const data = fresh()
    const months = monthlySummaries(data, project(data))
    expect(months.length).toBeGreaterThanOrEqual(2)
    expect(months[0].key > months[1].key).toBe(true)
    const percents = months.map((m) => m.percent).reverse()
    for (let i = 1; i < percents.length; i++) expect(percents[i]).toBeGreaterThanOrEqual(percents[i - 1])
    const steps = months.reduce((n, m) => n + m.steps_done.length, 0)
    expect(steps).toBe(project(data).tasks.filter((x) => x.rework_of === null && x.state === 'done').length)
  })

  it('monthly report: payments made, stages started and late steps add up', () => {
    const data = fresh()
    const p = project(data)
    const months = monthlySummaries(data, p, NOW)
    const paid = p.payments.filter((x) => x.status === 'confirmed' && x.confirmed_at).length
    expect(months.reduce((n, m) => n + m.payments_made, 0)).toBe(paid)
    const started = stageTimeline(data, p).filter((s) => s.started).length
    expect(months.reduce((n, m) => n + m.stages_started.length, 0)).toBe(started)
    for (const m of months) expect(m.late).toBeGreaterThanOrEqual(0)
    // a step due last week and still open is late in its month
    const open = p.tasks.find((x) => x.rework_of === null && x.state !== 'done' && x.state !== 'cancelled' && (!x.when.due || x.when.due > NOW))!
    const december = (): number => monthlySummaries(data, p, NOW).find((m) => m.key === '2026-12')!.late
    const before = december()
    open.when.due = new Date(2026, 11, 4, 18, 0, 0).toISOString()
    expect(december()).toBe(before + 1)

  })
})

