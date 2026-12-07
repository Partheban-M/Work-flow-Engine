import type { ReactNode } from 'react'
import type { Partner } from '@shared/types'
import { t } from '@shared/strings'
import { ResetDemo } from '@ui/kit'
import { ProfileForm } from './ProfileForm'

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
      </div>
      <ProfileForm key={partner.id} partner={partner} onSaved={() => undefined} />
      <div className="page" style={{ paddingTop: 0 }}>
        <ResetDemo />
      </div>
    </div>
  )
}
