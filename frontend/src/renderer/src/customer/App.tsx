import { useEffect, useState, type ReactNode } from 'react'
import type { Language, Notification } from '@shared/types'
import { notificationTarget, type NotificationCategory } from '@shared/engine/team'
import { UpdatesSheet } from '@ui/Updates'
import { TeamProfile, type ProfileFocus } from './Team'
import { StageSheet, type JourneyView } from './Journey'
import { AssistantButton, AssistantSheet } from './Assistant'
import type { AssistantPlace } from '@shared/assistant'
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
import { Splash } from './Splash'
import { TaskSheet } from './TaskSheet'
import { CriticalPopups } from './Popups'
import { BookingSheet, ChangeSheet } from './Sheets'
import { PaperSheet, PapersSheet, PaymentDetailSheet, PaymentFlowSheet, PaymentsSheet } from './Money'
import { PhotosScreen } from './Photos'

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
  /** open a team member's profile, optionally straight into chat, call, booking or one meeting */
  vendor(partnerId: string, focus?: ProfileFocus): void
  /** the notification center */
  inbox(category?: NotificationCategory): void
  /** jump to what a notification is about */
  follow(n: Notification): void
  stage(stageId: string): void
  /** My Journey, on its roadmap or gallery */
  journey(view: JourneyView): void
  payment(paymentId: string): void
  paper(documentId: string): void
}

export type MorePage = 'payments' | 'papers' | 'photos'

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
  const [vendorOpen, setVendorOpen] = useState<{ id: string; focus: ProfileFocus } | null>(null)
  const [inbox, setInbox] = useState<NotificationCategory | 'all' | null>(null)
  const [stageOpen, setStageOpen] = useState<string | null>(null)
  const [paymentOpen, setPaymentOpen] = useState<string | null>(null)
  const [paperOpen, setPaperOpen] = useState<string | null>(null)
  const [journeyView, setJourneyView] = useState<JourneyView>('map')
  const [assistant, setAssistant] = useState(false)
  // the opening screen plays once when the app starts, and again from More > Settings
  const [splash, setSplash] = useState(true)
  const splashEl = splash ? <Splash onDone={() => setSplash(false)} /> : null

  if (loadError) return (<><LoadProblem error={loadError} /><Toasts /></>)
  if (!data) return <div className="app customer">{splashEl}<div className="page center-page small">{t('common.loading')}</div></div>

  const viewer = viewerOf(data, customerId, memberId)
  const project = viewer ? projectOf(data, viewer.customer.id) : undefined
  const pick = (customer: string | null, member: string | null): void => {
    setCustomerId(customer)
    setMemberId(member)
    setTab('home')
  }

  if (creating) {
    return (
      <div className="app customer">
        <main className="screen">
          <Onboarding
            onBack={() => setCreating(false)}
            onDone={(id) => {
              pick(id, null)
              setCreating(false)
            }}
          />
        </main>
        {splashEl}
        <Toasts />
      </div>
    )
  }
  if (!viewer || !project) {
    return (
      <div className="app customer">
        <main className="screen">
          <Welcome onPick={pick} onNew={() => setCreating(true)} />
        </main>
        {splashEl}
        <Toasts />
      </div>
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
      setPaymentOpen(null)
      setPaying(id)
    },
    more: setMorePage,
    vendor: (id, focus = null) => setVendorOpen({ id, focus }),
    inbox: (category) => setInbox(category ?? 'all'),
    stage: setStageOpen,
    journey: (view) => {
      setJourneyView(view)
      setTab('roadmap')
    },
    payment: setPaymentOpen,
    paper: setPaperOpen,
    follow: (n) => {
      const target = notificationTarget(data, n)
      setInbox(null)
      if (target.kind === 'payment') setPaymentOpen(target.id)
      else if (target.kind === 'paper') setPaperOpen(target.id)
      else if (target.kind === 'meeting') setVendorOpen({ id: target.partner_id, focus: { meeting: target.id } })
      else if (target.kind === 'task') setTaskId(target.id)
      else if (target.kind === 'stage') setStageOpen(target.id)
      else if (target.kind === 'vendor') setVendorOpen({ id: target.id, focus: null })
      else setTab('home')
    }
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
  const vendor = vendorOpen ? data.partners.find((p) => p.id === vendorOpen.id) : undefined
  const paymentDetail = paymentOpen ? project.payments.find((x) => x.id === paymentOpen) : undefined
  const paper = paperOpen ? project.documents.find((x) => x.id === paperOpen) : undefined
  const sheetOpen = !!(task || booking || changing || payment || morePage || vendor || inbox || stageOpen || paymentDetail || paper || assistant)
  /** where the voice assistant sends the customer */
  const goTo = (place: AssistantPlace): void => {
    setAssistant(false)
    if (place.kind === 'tab') setTab(place.tab)
    else if (place.kind === 'journey') {
      setJourneyView(place.view)
      setTab('roadmap')
    } else if (place.kind === 'stage') setStageOpen(place.id)
    else if (place.kind === 'more') setMorePage(place.page)
    else if (place.kind === 'inbox') setInbox('all')
    else setVendorOpen({ id: place.id, focus: null })
  }

  return (
    <div className="app customer">
      <SwatchDefs />
      <main className="screen" key={tab}>
        {tab === 'home' && <Home viewer={viewer} project={project} nav={nav} />}
        {tab === 'roadmap' && <Roadmap project={project} viewer={viewer} nav={nav} trackId={trackId} onTrack={setTrackId} view={journeyView} onView={setJourneyView} />}
        {tab === 'vendors' && <Vendors project={project} nav={nav} />}
        {tab === 'me' && <Me viewer={viewer} project={project} nav={nav} onSwitch={() => pick(null, null)} textSize={textSize} onTextSize={setTextSize} onSplash={() => setSplash(true)} />}
      </main>
      <Tabbar tabs={tabs} current={tab} onChange={(id) => setTab(id as Tab)} />
      {/* the stage screen sits under every sheet, so Back from a payment or paper returns to it */}
      {stageOpen && <StageSheet project={project} viewer={viewer} stageId={stageOpen} onStage={setStageOpen} onClose={() => setStageOpen(null)} nav={nav} />}
      {task && <TaskSheet project={project} task={task} viewer={viewer} language={language} nav={nav} onClose={() => setTaskId(null)} />}
      {booking && <BookingSheet project={project} viewer={viewer} language={language} start={booking} onClose={() => setBooking(null)} />}
      {changing && <ChangeSheet project={project} viewer={viewer} language={language} onClose={() => setChanging(false)} />}
      {morePage === 'payments' && !payment && <PaymentsSheet project={project} onPay={nav.pay} onClose={() => setMorePage(null)} />}
      {morePage === 'papers' && <PapersSheet project={project} viewer={viewer} onClose={() => setMorePage(null)} />}
      {morePage === 'photos' && <PhotosScreen project={project} viewer={viewer} onClose={() => setMorePage(null)} />}

      {vendor && <TeamProfile key={`${vendor.id}-${JSON.stringify(vendorOpen?.focus)}`} partner={vendor} project={project} viewer={viewer} focus={vendorOpen?.focus ?? null} onClose={() => setVendorOpen(null)} />}
      {payment && <PaymentFlowSheet project={project} payment={payment} viewer={viewer} onClose={() => setPaying(null)} />}
      {paymentDetail && !payment && <PaymentDetailSheet project={project} payment={paymentDetail} onPay={nav.pay} onClose={() => setPaymentOpen(null)} />}
      {paper && <PaperSheet project={project} paper={paper} viewer={viewer} onClose={() => setPaperOpen(null)} />}
      {inbox && <UpdatesSheet kind="customer" id={viewer.id} start={inbox} onOpen={nav.follow} onClose={() => setInbox(null)} />}
      {!sheetOpen && <AssistantButton onOpen={() => setAssistant(true)} />}
      {assistant && <AssistantSheet project={project} viewer={viewer} language={language} onGo={goTo} onClose={() => setAssistant(false)} />}
      {!sheetOpen && <CriticalPopups notifications={unread(data, 'customer', viewer.id, 'critical')} nav={nav} />}
      {splashEl}
      <Toasts />
    </div>
  )
}
