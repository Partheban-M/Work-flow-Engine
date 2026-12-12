// A full screen that slides over the tabs, with a Back button on top.
// Used for a stage's details and for paying, which have too much on them for a sheet.
import { useEffect, type ReactNode } from 'react'
import { t } from '@shared/strings'
import { Icon } from '@ui/icons'

export function ScreenPage({
  label,
  title,
  backLabel,
  onBack,
  top,
  className = '',
  children
}: {
  /** name read out by screen readers */
  label: string
  /** shown next to the Back button; leave out when `top` carries the title */
  title?: ReactNode
  /** words after the Back arrow, for example "More"; with no title it says "Back" */
  backLabel?: string
  onBack: () => void
  /** picture behind the Back button, for example a peek of the map */
  top?: ReactNode
  className?: string
  children: ReactNode
}): ReactNode {
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') onBack()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onBack])
  return (
    <div className={`screen-page ${className}`} role="dialog" aria-modal="true" aria-label={label}>
      <div className={`screen-top ${top ? 'with-peek' : ''}`}>
        {top}
        <div className="screen-bar">
          <button className="back-btn" data-back onClick={onBack} aria-label={t('common.back')}>
            <Icon name="back" size={20} />
            {backLabel ?? (!title && t('common.back'))}

          </button>
          {title && <h1 className="screen-title">{title}</h1>}
        </div>
      </div>
      <div className="screen-body">{children}</div>
    </div>
  )
}
