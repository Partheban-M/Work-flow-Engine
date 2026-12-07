import { Component, useEffect, useState, type ReactNode } from 'react'
import { t } from '@shared/strings'
import { useStore } from '../store'
import { port } from '../port'
import { Icon } from './icons'

export function Sheet({
  title,
  onClose,
  children,
  className = ''
}: {
  title: string
  onClose: () => void
  children: ReactNode
  className?: string
}): ReactNode {
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div className="backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`sheet ${className}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className="sheet-head">
          <h2 className="title">{title}</h2>
          <button className="icon-btn" onClick={onClose} aria-label={t('common.close')}>
            <Icon name="close" />
          </button>
        </div>
        {children}
      </div>
    </div>
  )
}

export function Toasts(): ReactNode {
  const { toasts, dismiss } = useStore()
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((x) => (
        <div key={x.id} className={`toast ${x.kind}`} role={x.kind === 'error' ? 'alert' : 'status'}>
          <Icon name={x.kind === 'error' ? 'alert' : 'check'} />
          <div className="grow">
            <div className="strong">{x.message}</div>
            {x.detail && <div className="small">{x.detail}</div>}
          </div>
          <button onClick={() => dismiss(x.id)} aria-label={t('common.close')}>
            <Icon name="close" size={18} />
          </button>
        </div>
      ))}
    </div>
  )
}

export function Empty({ icon, title, hint, children }: { icon: string; title: string; hint?: string; children?: ReactNode }): ReactNode {
  return (
    <div className="empty">
      <Icon name={icon} size={34} />
      <div className="strong">{title}</div>
      {hint && <div className="small">{hint}</div>}
      {children}
    </div>
  )
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }): ReactNode {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <span className="hint">{hint}</span>}
    </label>
  )
}

/** One or many choices as large pills. */
export function Picks<T extends string>({
  options,
  value,
  onChange,
  labelOf,
  scroll = false
}: {
  options: readonly T[]
  value: T[]
  onChange: (next: T[]) => void
  labelOf: (v: T) => string
  scroll?: boolean
}): ReactNode {
  return (
    <div className={`picks ${scroll ? 'scroll' : ''}`}>
      {options.map((o) => {
        const on = value.includes(o)
        return (
          <button key={o} type="button" className="pick" aria-pressed={on} onClick={() => onChange(on ? value.filter((v) => v !== o) : [...value, o])}>
            {labelOf(o)}
          </button>
        )
      })}
    </div>
  )
}

export function PickOne<T extends string>({
  options,
  value,
  onChange,
  labelOf,
  scroll = false
}: {
  options: readonly T[]
  value: T | ''
  onChange: (next: T) => void
  labelOf: (v: T) => string
  scroll?: boolean
}): ReactNode {
  return (
    <div className={`picks ${scroll ? 'scroll' : ''}`}>
      {options.map((o) => (
        <button key={o} type="button" className="pick" aria-pressed={value === o} onClick={() => onChange(o)}>
          {labelOf(o)}
        </button>
      ))}
    </div>
  )
}

export interface TabDef {
  id: string
  label: string
  icon: string
  badge?: number
}

export function Tabbar({ tabs, current, onChange }: { tabs: TabDef[]; current: string; onChange: (id: string) => void }): ReactNode {
  return (
    <nav className="tabbar" aria-label={t('common.navigation')}>
      {tabs.map((tab) => (
        <button key={tab.id} className="tab" aria-current={current === tab.id ? 'page' : undefined} onClick={() => onChange(tab.id)}>
          <Icon name={tab.icon} size={24} />
          {tab.label}
          {tab.badge ? <span className="badge">{tab.badge}</span> : null}
        </button>
      ))}
    </nav>
  )
}

/** Shown when the data file cannot be read. Never a blank screen. */
export function LoadProblem({ error }: { error: string }): ReactNode {
  const { reset } = useStore()
  return (
    <div className="page center-page">
      <div className="banner">
        <Icon name="alert" />
        <div className="stack tight">
          <div className="strong">{t('common.load_error_title')}</div>
          <div className="small">{error}</div>
          <div>{t('common.load_error_next')}</div>
        </div>
      </div>
      <button className="btn danger" onClick={() => void reset()}>
        {t('common.reset')}
      </button>
    </div>
  )
}

export function ResetDemo(): ReactNode {
  const { reset } = useStore()
  const [asking, setAsking] = useState(false)
  const [path, setPath] = useState('')
  useEffect(() => {
    void port.info().then((i) => setPath(i.dataPath))
  }, [])
  return (
    <div className="card stack">
      <div className="stack tight">
        <h2 className="subtitle">{t('common.demo_data')}</h2>
        <p className="small">{t('common.demo_data_hint')}</p>
        <p className="tiny" style={{ wordBreak: 'break-all' }}>{path}</p>
      </div>
      <div className="row wrap">
        <button className="btn outline" onClick={() => setAsking(true)}>
          <Icon name="refresh" size={20} />
          {t('common.reset')}
        </button>
        <button className="btn quiet" onClick={() => void port.showDataFile()}>
          {t('common.show_file')}
        </button>
      </div>
      {asking && (
        <Sheet title={t('common.reset_title')} onClose={() => setAsking(false)}>
          <p>{t('common.reset_body')}</p>
          <div className="sheet-actions">
            <button className="btn outline" onClick={() => setAsking(false)}>
              {t('common.cancel')}
            </button>
            <button
              className="btn danger"
              onClick={() => {
                setAsking(false)
                void reset()
              }}
            >
              {t('common.reset')}
            </button>
          </div>
        </Sheet>
      )}
    </div>
  )
}

/** Shows a photo stored in data/attachments. */
export function Photo({ path }: { path: string }): ReactNode {
  const [src, setSrc] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    void port.readPhoto(path).then((url) => live && setSrc(url))
    return () => {
      live = false
    }
  }, [path])
  if (!src) return null
  return <img className="photo" src={src} alt={t('common.photo')} />
}

/** If a screen crashes, say so and offer a way forward instead of a blank window. */
export class Safe extends Component<{ children: ReactNode }, { error: string | null }> {
  state = { error: null as string | null }
  static getDerivedStateFromError(error: unknown): { error: string } {
    return { error: error instanceof Error ? error.message : String(error) }
  }
  render(): ReactNode {
    if (!this.state.error) return this.props.children
    return (
      <div className="page center-page">
        <div className="banner">
          <Icon name="alert" />
          <div className="stack tight">
            <div className="strong">{t('common.crash_title')}</div>
            <div className="small">{this.state.error}</div>
            <div>{t('common.crash_next')}</div>
          </div>
        </div>
        <button className="btn primary" onClick={() => window.location.reload()}>
          {t('common.reload')}
        </button>
      </div>
    )
  }
}
