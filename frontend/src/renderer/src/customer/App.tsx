import { useEffect, useState, type ReactNode } from 'react'
import type { Language } from '@shared/types'
import { t } from '@shared/strings'
import { draftsFor, projectOf, todosFor, unread, viewerOf } from '@shared/engine/selectors'
import { useSession, useStore } from '../store'
import { FEATURES } from '@shared/features'
import { LoadProblem, Tabbar, Toasts } from '@ui/kit'
import { SwatchDefs } from '@ui/art'
import { Welcome } from './Welcome'
import { Onboarding } from './Onboarding'
import { Home } from './Home'
import { Roadmap } from './Roadmap'
import { Vendors } from './Vendors'
import { Me } from './Me'
import { TaskSheet } from './TaskSheet'
import { CriticalPopups } from './Popups'
import { BookingSheet, ChangeSheet } from './Sheets'
import { PapersSheet, PaymentFlowSheet, PaymentsSheet } from './Money'

export type Tab = 'home' | 'roadmap' | 'vendors' | 'me'

export interface BookingStart {
  partnerId?: string
  /** set when the visit is booked inside a step, as an add-on to that work */
  stepId?: string
  purpose?: string
}

/** Things any screen can open. Kept in one place so every action is one tap away. */
export interface Nav {
  go(tab: Tab, trackId?: string): void
  openTask(taskId: string): void
  book(start?: BookingStart): void
  askChange(): void
  /** open the 3-step flow to log this payment */
  pay(paymentId: string): void
  /** open a page from the More tab */
  more(page: MorePage): void
}

export type MorePage = 'payments' | 'papers'

const SIZE_KEY = 'inihome.textsize'
export const TEXT_SIZES = ['1', '1.12', '1.25'] as const

/** Text size is kept on this device. The customer app starts one step larger, for older eyes. */
export function useTextSize(): [string, (size: string) => void] {
  const [size, setSize] = useState(() => localStorage.getItem(SIZE_KEY) ?? '1.12')
  useEffect(() => {
    document.documentElement.style.zoom = size
    localStorage.setItem(SIZE_KEY, size)
  }, [size])
  return [size, setSize]
}

export function App(): ReactNode {
  const { data, loadError } = useStore()
  const [customerId, setCustomerId] = useSession('inihome.customer')
  const [memberId, setMemberId] = useSession('inihome.member')
  const [textSize, setTextSize] = useTextSize()
  const [tab, setTab] = useState<Tab>('home')
  const [trackId, setTrackId] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [taskId, setTaskId] = useState<string | null>(null)
  const [booking, setBooking] = useState<BookingStart | null>(null)
  const [changing, setChanging] = useState(false)
  const [paying, setPaying] = useState<string | null>(null)
  const [morePage, setMorePage] = useState<MorePage | null>(null)

  if (loadError) return (<><LoadProblem error={loadError} /><Toasts /></>)
  if (!data) return <div className="page center-page small">{t('common.loading')}</div>

  const viewer = viewerOf(data, customerId, memberId)
  const project = viewer ? projectOf(data, viewer.customer.id) : undefined
  const pick = (customer: string | null, member: string | null): void => {
    setCustomerId(customer)
    setMemberId(member)
    setTab('home')
  }

  if (creating) {
    return (
      <>
        <Onboarding
          onBack={() => setCreating(false)}
          onDone={(id) => {
            pick(id, null)
            setCreating(false)
          }}
        />
        <Toasts />
      </>
    )
  }
  if (!viewer || !project) {
    return (
      <>
        <Welcome onPick={pick} onNew={() => setCreating(true)} />
        <Toasts />
      </>
    )
  }

  const language: Language = data.preferences[viewer.customer.id]?.language ?? 'en'
  const nav: Nav = {
    go: (next, track) => {
      if (track) setTrackId(track)
      setTab(next)
    },
    openTask: setTaskId,
    book: (start) => setBooking(start ?? {}),
    askChange: () => setChanging(true),
    pay: (id) => {
      setTaskId(null)
      setPaying(id)
    },
    more: setMorePage
  }
  const todoCount =
    todosFor(data, project, viewer).mine.length + (FEATURES.voice ? draftsFor(project, viewer).length : 0) + (viewer.member ? 0 : project.appointments.filter((a) => a.state === 'proposed').length)
  const tabs = [
    { id: 'home', label: t('customer.tabs.home'), icon: 'home', badge: todoCount },
    { id: 'roadmap', label: t('customer.tabs.roadmap'), icon: 'map' },
    { id: 'vendors', label: t('customer.tabs.vendors'), icon: 'shop' },
    { id: 'me', label: t('customer.tabs.me'), icon: 'person' }
  ]
  const task = taskId ? project.tasks.find((x) => x.id === taskId) : undefined
  const payment = paying ? project.payments.find((x) => x.id === paying) : undefined

  return (
    <div className="app">
      <SwatchDefs />
      <main className="screen" key={tab}>
        {tab === 'home' && <Home viewer={viewer} project={project} nav={nav} />}
        {tab === 'roadmap' && <Roadmap project={project} viewer={viewer} nav={nav} trackId={trackId} onTrack={setTrackId} />}
        {tab === 'vendors' && <Vendors project={project} nav={nav} />}
        {tab === 'me' && <Me viewer={viewer} project={project} nav={nav} onSwitch={() => pick(null, null)} textSize={textSize} onTextSize={setTextSize} />}
      </main>
      <Tabbar tabs={tabs} current={tab} onChange={(id) => setTab(id as Tab)} />
      {task && <TaskSheet project={project} task={task} viewer={viewer} language={language} nav={nav} onClose={() => setTaskId(null)} />}
      {booking && <BookingSheet project={project} viewer={viewer} language={language} start={booking} onClose={() => setBooking(null)} />}
      {changing && <ChangeSheet project={project} viewer={viewer} language={language} onClose={() => setChanging(false)} />}
      {morePage === 'payments' && !payment && <PaymentsSheet project={project} onPay={nav.pay} onClose={() => setMorePage(null)} />}
      {morePage === 'papers' && <PapersSheet project={project} viewer={viewer} onClose={() => setMorePage(null)} />}
      {payment && <PaymentFlowSheet project={project} payment={payment} viewer={viewer} onClose={() => setPaying(null)} />}
      {!task && !booking && !changing && !payment && !morePage && <CriticalPopups notifications={unread(data, 'customer', viewer.id, 'critical')} nav={nav} />}
      <Toasts />
    </div>
  )
}
