import type { ReactNode } from 'react'
import type { Partner } from '@shared/types'
import { lt, t } from '@shared/strings'
import { averageRating, ratingsOf } from '@shared/engine/team'
import { partnerName } from '@shared/engine/util'
import { useStore } from '../store'
import { ResetDemo } from '@ui/kit'
import { ago } from '@ui/format'
import { ProfileForm } from './ProfileForm'

/** What customers said about this partner's finished work. */
function MyRatings({ partner }: { partner: Partner }): ReactNode {
  const { data, now } = useStore()
  if (!data) return null
  const list = ratingsOf(data, partner.id)
  const { average, count } = averageRating(data, partner.id)
  const taskTitle = (projectId: string, taskId: string): string => lt(data.projects.find((p) => p.id === projectId)?.tasks.find((x) => x.id === taskId)?.title)
  const projectOfRating = (id: string): string => data.projects.find((p) => p.ratings.some((r) => r.id === id))?.id ?? ''
  return (
    <section className="card stack tight" data-ratings>
      <h2>{t('partner.ratings.title')}</h2>
      {count === 0 ? (
        <p className="small">{t('partner.ratings.empty')}</p>
      ) : (
        <>
          <p className="strong">{t('partner.ratings.average', { average: average ?? 0, count })}</p>
          <ul className="plain">
            {list.map((r) => (
              <li key={r.id} className="stack tight" style={{ gap: 2 }}>
                <span>{'★'.repeat(r.stars)}{'☆'.repeat(5 - r.stars)} · {taskTitle(projectOfRating(r.id), r.task_id)}</span>
                {r.comment && <span className="small">"{r.comment}"</span>}
                <span className="tiny">{partnerName(data, r.by)} · {ago(r.updated_at, now)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}

export function Me({ partner, onSwitch }: { partner: Partner; onSwitch: () => void }): ReactNode {
  return (
    <div>
      <div className="page" style={{ paddingBottom: 0 }}>
        <header className="stack tight">
          <h1 className="display">{t('partner.profile.edit_title')}</h1>
          <div className="row wrap">
            <span className="small grow">{t('common.using_as', { name: partner.name })} ({t(`role.${partner.role}`)})</span>
            <button className="btn quiet sm" onClick={onSwitch}>{t('common.switch_person')}</button>
          </div>
        </header>
        <MyRatings partner={partner} />
      </div>
      <ProfileForm key={partner.id} partner={partner} onSaved={() => undefined} />
      <div className="page" style={{ paddingTop: 0 }}>
        <ResetDemo />
      </div>
    </div>
  )
}
