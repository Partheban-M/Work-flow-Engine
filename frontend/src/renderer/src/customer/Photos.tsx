// Photos & Reports: site photos day by day or week by week, each with a dark
// caption bar, and a short report for every month. Opened from More, and shown
// as the Gallery view of My Journey.
import { useState, type ReactNode } from 'react'
import type { Project, SitePhoto } from '@shared/types'
import { lt, t } from '@shared/strings'
import { currentStage, monthlySummaries, photosByDay, photosByWeek, type MonthSummary } from '@shared/engine/journey'
import { partnerById, type Viewer } from '@shared/engine/selectors'
import { partnerName } from '@shared/engine/util'
import { useStore } from '../store'
import { port } from '../port'
import { Photo } from '@ui/kit'
import { Icon } from '@ui/icons'
import { Art } from '@ui/art'
import { dayName } from '@ui/format'
import { ScreenPage } from './ScreenPage'
import { monthFmt } from './look'

type GalleryMode = 'daily' | 'weekly' | 'monthly'

const shortFmt = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short' })
const monthName = new Intl.DateTimeFormat('en-IN', { month: 'long' })

/** "Today, 10 Dec"; older days already carry their date. */
function photoDay(iso: string, now: Date): string {
  const name = dayName(iso, now)
  return /\d/.test(name) ? name : `${name}, ${shortFmt.format(new Date(iso))}`
}

/** One site photo, full width, with the day and caption on a dark bar along the bottom. */
function PhotoCard({ photo }: { photo: SitePhoto }): ReactNode {
  const { data, now } = useStore()
  const sample = photo.path.startsWith('sample:')
  const by = data ? (partnerById(data, photo.by)?.name ?? partnerName(data, photo.by)) : ''
  return (
    <figure className="photo-card" data-photo={photo.id}>
      {sample ? (
        <div className="pc-img sample">
          <Art name={photo.path.slice('sample:'.length)} size={92} />
          <span className="chip demo">{t('customer.journey.sample')}</span>
        </div>
      ) : (
        <div className="pc-img">
          <Photo path={photo.path} />
        </div>
      )}
      <figcaption className="pc-bar">
        <span className="pc-day">{[photoDay(photo.at, now), by].filter(Boolean).join(' · ')}</span>
        <span className="pc-caption">{photo.caption || t('common.photo')}</span>
      </figcaption>
    </figure>
  )
}

function MonthCard({ month, first }: { month: MonthSummary; first: boolean }): ReactNode {
  const startedOnly = month.stages_started.filter((s) => !month.stages_done.some((d) => d.id === s.id))
  const title =
    month.steps_done.length === 0 && month.payments_made === 0 ? 'customer.photos.month_quiet' : month.late > 0 ? 'customer.photos.month_slow' : 'customer.journey.month_good'
  const rows: { icon: string; text: string; tone?: string }[] = []
  if (month.stages_done.length > 0) for (const s of month.stages_done.slice(0, 2)) rows.push({ icon: '✅', text: t('customer.photos.stage_done', { title: lt(s.title) }) })
  else rows.push({ icon: '✅', text: t(month.steps_done.length === 1 ? 'customer.photos.step_done_one' : 'customer.photos.steps_done', { n: month.steps_done.length }) })
  for (const s of startedOnly.slice(0, 2)) rows.push({ icon: '🏗️', text: t('customer.photos.stage_started', { title: lt(s.title) }) })
  rows.push({ icon: '💳', text: month.payments_made === 0 ? t('customer.photos.no_payments') : t(month.payments_made === 1 ? 'customer.photos.payment_made_one' : 'customer.photos.payments_made', { n: month.payments_made }) })
  rows.push(month.late === 0 ? { icon: '📅', text: t('customer.photos.on_time') } : { icon: '⏰', text: t(month.late === 1 ? 'customer.photos.late_one' : 'customer.photos.late', { n: month.late }), tone: 'warn' })
  if (month.photos.length > 0) rows.push({ icon: '📷', text: t(month.photos.length === 1 ? 'customer.photos.photos_one' : 'customer.photos.photos_n', { n: month.photos.length }) })
  return (
    <section className="month-card" data-month={month.key}>
      <span className="eyebrow">{t('customer.photos.month_summary', { month: monthName.format(new Date(month.start)).toUpperCase() })}</span>
      <h2 className="month-title">{t(title)}</h2>
      <div className="month-bar">
        <div className="row">
          <span className="grow">{t(first ? 'customer.photos.house_ready' : 'customer.photos.house_ready_then', { month: monthFmt.format(new Date(month.start)) })}</span>
          <b>{month.percent}%</b>
        </div>
        <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={month.percent}>
          <i style={{ width: `${month.percent}%` }} />
        </div>
      </div>
      <ul className="month-rows">
        {rows.map((r) => (
          <li key={r.text} className={r.tone ?? ''} data-month-row>
            <span className="mr-icon" aria-hidden="true">{r.icon}</span>
            {r.text}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Daily | Weekly | Monthly. With a viewer, an upload button adds a photo to the current stage. */
export function GalleryView({ project, viewer }: { project: Project; viewer?: Viewer }): ReactNode {
  const { data, dispatch, toast, now } = useStore()
  const [mode, setMode] = useState<GalleryMode>('daily')
  const [caption, setCaption] = useState('')
  const [busy, setBusy] = useState(false)
  if (!data) return null
  const stage = currentStage(data, project)

  const upload = async (): Promise<void> => {
    if (!viewer || !stage) return
    setBusy(true)
    try {
      const path = await port.pickPhoto()
      if (!path) return toast(t('customer.journey.no_file_picked'))
      const result = await dispatch({ type: 'photo.add', project_id: project.id, stage_id: stage.id, path, caption, by: viewer.id }, t('customer.journey.photo_added'))
      if (result.ok) setCaption('')
    } finally {
      setBusy(false)
    }
  }

  const groups = mode === 'daily' ? photosByDay(project) : mode === 'weekly' ? photosByWeek(project) : []
  return (
    <div className="stack gallery">
      <div className="seg pill" role="tablist" aria-label={t('customer.photos.title')}>
        {(['daily', 'weekly', 'monthly'] as GalleryMode[]).map((m) => (
          <button key={m} role="tab" aria-selected={mode === m} data-gallery-mode={m} onClick={() => setMode(m)}>{t(`customer.journey.gallery_tabs.${m}`)}</button>
        ))}
      </div>

      {viewer && stage && mode !== 'monthly' && (
        <div className="upload-card" data-photo-upload>
          <input className="input" value={caption} maxLength={200} placeholder={t('customer.photos.caption_ph')} aria-label={t('customer.photos.caption_ph')} onChange={(e) => setCaption(e.target.value)} />
          <button className="btn primary block" data-upload-photo disabled={busy} onClick={() => void upload()}>
            <Icon name="camera" size={20} />
            {t('customer.photos.upload', { stage: lt(stage.title) })}
          </button>
        </div>
      )}

      {mode !== 'monthly' && project.site_photos.length === 0 && <p className="small">{t('customer.journey.gallery_empty')}</p>}
      {groups.map((group) => (
        <section key={group.key} className="stack tight">
          <div className="section-head">
            <h2>{mode === 'daily' ? photoDay(group.start, now) : t('customer.journey.week_of', { day: shortFmt.format(new Date(group.start)) })}</h2>
            <span className="count">{group.photos.length}</span>
          </div>
          {group.photos.map((photo) => <PhotoCard key={photo.id} photo={photo} />)}
        </section>
      ))}

      {mode === 'monthly' && monthlySummaries(data, project, now.toISOString()).map((month, i) => <MonthCard key={month.key} month={month} first={i === 0} />)}
    </div>
  )
}

/** More › Photos & Reports. */
export function PhotosScreen({ project, viewer, onClose }: { project: Project; viewer: Viewer; onClose: () => void }): ReactNode {
  return (
    <ScreenPage label={t('customer.photos.title')} title={t('customer.photos.title')} backLabel={t('customer.photos.back')} onBack={onClose} className="photos-screen">
      <GalleryView project={project} viewer={viewer} />
    </ScreenPage>
  )
}
