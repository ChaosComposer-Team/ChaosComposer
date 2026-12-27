import { useEffect } from 'react'
import './gameplay-ui.css'

interface ConfirmModalProps {
  open: boolean
  title?: string
  message: string
  confirmLabel: string
  cancelLabel?: string
  tone?: 'advance' | 'danger' | 'leave'
  busy?: boolean
  onConfirm: () => void
  onCancel: () => void
}

export default function ConfirmModal({
  open,
  title = 'Are You Sure?',
  message,
  confirmLabel,
  cancelLabel = 'Cancel',
  tone = 'danger',
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmModalProps) {
  useEffect(() => {
    if (!open) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) onCancel()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, busy, onCancel])

  if (!open) return null

  return (
    <div className="gameplay-confirm-overlay" role="presentation" onClick={() => !busy && onCancel()}>
      <div
        className="gameplay-confirm-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="gameplay-confirm-title"
        onClick={(event) => event.stopPropagation()}
      >
        <h2 id="gameplay-confirm-title" className="gameplay-confirm-title">{title}</h2>
        <p className="gameplay-confirm-message">{message}</p>
        <div className="gameplay-confirm-actions">
          <button
            type="button"
            className="gameplay-btn gameplay-btn-cancel"
            onClick={onCancel}
            disabled={busy}
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            className={`gameplay-btn gameplay-btn-${tone}`}
            onClick={onConfirm}
            disabled={busy}
          >
            {busy ? 'Working…' : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
