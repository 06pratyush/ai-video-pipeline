import { ReactNode, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import Icon from './Icon'

/** A frosted dialog. Escape closes it; focus moves in on open and back out on close. */
export default function Modal({
  title, subtitle, onClose, width = 'max-w-2xl', actions, footer, children,
}: {
  title: string
  subtitle?: ReactNode
  onClose: () => void
  width?: string
  actions?: ReactNode
  footer?: ReactNode
  children: ReactNode
}) {
  const panel = useRef<HTMLDivElement>(null)
  const [before] = useState(() => document.activeElement as HTMLElement | null)
  const close = useRef(onClose)
  close.current = onClose

  useEffect(() => {
    if (!panel.current?.contains(document.activeElement)) panel.current?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      // Only the topmost dialog closes when one is opened over another.
      const all = document.querySelectorAll('[data-modal]')
      if (all[all.length - 1] === panel.current) close.current()
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      before?.focus?.()
    }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  return createPortal(
    <div className="scrim">
      <div ref={panel} data-modal role="dialog" aria-modal="true" aria-label={title} tabIndex={-1}
        className={`glass w-full ${width} max-h-[85vh] flex flex-col animate-scale-in outline-none`}>
        <div className="flex items-start gap-3 px-5 py-4 border-b border-border-subtle shrink-0">
          <div className="flex-1 min-w-0">
            <h2 className="text-[17px] leading-snug font-semibold text-text-primary truncate">{title}</h2>
            {subtitle && <div className="text-xs text-text-secondary mt-1">{subtitle}</div>}
          </div>
          {actions}
          <button className="icon-btn" aria-label="Close" onClick={onClose}><Icon name="close" /></button>
        </div>
        <div className="flex-1 min-h-0 overflow-y-auto p-5">{children}</div>
        {footer && (
          <div className="flex justify-end gap-2 px-5 py-3 border-t border-border-subtle shrink-0">{footer}</div>
        )}
      </div>
    </div>,
    document.body,
  )
}
