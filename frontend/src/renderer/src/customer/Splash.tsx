// The opening screen: the INIHOME mark on white for a moment, then it fades and
// slides away to show the app underneath. Tap to skip. It can be played again
// from More > Settings, for demos.
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { t } from '@shared/strings'

const SHOW_MS = 1200
const LEAVE_MS = 450

export function HouseMark({ size = 92 }: { size?: number }): ReactNode {
  return (
    <span className="house-mark" style={{ width: size, height: size, borderRadius: size * 0.28 }} aria-hidden="true">
      <svg viewBox="0 0 48 48" width={size * 0.56} height={size * 0.56} fill="none" stroke="#fff" strokeWidth="3.6" strokeLinecap="round" strokeLinejoin="round">
        <path d="M7 22 24 8l17 14" />
        <path d="M12 19v20h24V19" />
        <path d="M20 39V28h8v11" />
      </svg>
    </span>
  )
}

export function Splash({ onDone }: { onDone: () => void }): ReactNode {
  const [leaving, setLeaving] = useState(false)
  const done = useRef(onDone)
  done.current = onDone
  useEffect(() => {
    const timer = window.setTimeout(() => setLeaving(true), SHOW_MS)
    return () => window.clearTimeout(timer)
  }, [])
  useEffect(() => {
    if (!leaving) return
    const timer = window.setTimeout(() => done.current(), LEAVE_MS)
    return () => window.clearTimeout(timer)
  }, [leaving])
  return (
    <div className={`splash ${leaving ? 'leaving' : ''}`} data-splash role="status" aria-label={t('customer.splash.brand')} onClick={() => setLeaving(true)}>
      <HouseMark />
      <span className="splash-brand">{t('customer.splash.brand')}</span>
      <span className="splash-tag">{t('customer.splash.tagline')}</span>
    </div>
  )
}
