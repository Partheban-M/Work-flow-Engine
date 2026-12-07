import { useState, type ReactNode } from 'react'
import type { Role } from '@shared/types'
import { t } from '@shared/strings'
import { appointmentsFor, assignable, tasksFor } from '@shared/engine/selectors'
import { useSession, useStore } from '../store'
import { LoadProblem, Tabbar, Toasts, type TabDef } from '@ui/kit'
import { Welcome } from './Welcome'
import { ProfileForm } from './ProfileForm'
import { Today } from './Today'
import { Calendar } from './Calendar'
import { Requests } from './Requests'
import { Catalogue } from './Catalogue'
import { Technical } from './Technical'
import { Assign } from './Assign'
import { Me } from './Me'
import { RoleWork } from './RoleWork'
import { OfflineBanner } from '@ui/Backend'

type Tab = 'today' | 'calendar' | 'requests' | 'catalogue' | 'project' | 'assign' | 'me'

// One app; the tabs change with the role.
const TABS: Record<Role, Tab[]> = {
  vendor: ['today', 'calendar', 'requests', 'catalogue', 'me'],
  architect: ['today', 'calendar', 'requests', 'project', 'me'],
  labour: ['today', 'calendar', 'me'],
  quality_checker: ['today', 'calendar', 'me'],
  coordinator: ['assign', 'today', 'calendar', 'me']
}
const ICONS: Record<Tab, string> = { today: 'list', calendar: 'calendar', requests: 'people', catalogue: 'store', project: 'blueprint', assign: 'spark', me: 'user' }

export function App(): ReactNode {
  const { data, loadError } = useStore()
  const [partnerId, setPartnerId] = useSession('inihome.partner')
  const [tab, setTab] = useState<Tab | null>(null)
  const [joining, setJoining] = useState(false)

  if (loadError) return (<><LoadProblem error={loadError} /><Toasts /></>)
  if (!data) return <div className="page center-page small">{t('common.loading')}</div>

  const partner = data.partners.find((p) => p.id === partnerId)

  if (joining) {
    return (
      <>
        <div className="screen" style={{ height: '100%' }}>
          <ProfileForm
            onBack={() => setJoining(false)}
            onSaved={(id) => {
              setPartnerId(id)
              setTab(null)
              setJoining(false)
            }}
          />
        </div>
        <Toasts />
      </>
    )
  }
  if (!partner) {
    return (
      <>
        <Welcome
          onPick={(id) => {
            setPartnerId(id)
            setTab(null)
          }}
          onNew={() => setJoining(true)}
        />
        <Toasts />
      </>
    )
  }

  // integrated mode: only what the workflow service supports is offered
  const integrated = !!data.meta.backend
  const allowed: Tab[] = integrated ? ['today', 'me'] : TABS[partner.role]
  const current: Tab = tab && allowed.includes(tab) ? tab : allowed[0]
  const waiting = tasksFor(data, partner.id).filter((x) => x.task.state === 'assigned').length
  const requests = appointmentsFor(data, partner.id).filter((x) => x.appointment.state === 'requested').length
  const badges: Partial<Record<Tab, number>> = { today: waiting, requests, assign: assignable(data).length }
  const tabs: TabDef[] = allowed.map((id) => ({ id, label: t(`partner.tabs.${id}`), icon: ICONS[id], badge: badges[id] }))

  return (
    <div className="app">
      <OfflineBanner />
      <main className="screen" key={`${partner.id}-${current}`}>
        {current === 'today' && (integrated ? <RoleWork partner={partner} /> : <Today partner={partner} />)}
        {current === 'calendar' && <Calendar partner={partner} />}
        {current === 'requests' && <Requests partner={partner} />}
        {current === 'catalogue' && <Catalogue partner={partner} />}
        {current === 'project' && <Technical partner={partner} />}
        {current === 'assign' && <Assign partner={partner} />}
        {current === 'me' && <Me partner={partner} onSwitch={() => setPartnerId(null)} />}
      </main>
      <Tabbar tabs={tabs} current={current} onChange={(id) => setTab(id as Tab)} />
      <Toasts />
    </div>
  )
}
