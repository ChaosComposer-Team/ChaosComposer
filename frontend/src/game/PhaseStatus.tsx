import { useEffect, useState } from 'react'

export function LoadingStatus({ children }: { children: string }) {
  return <div className="phase-status phase-loading" role="status">
    <span className="phase-spinner" aria-hidden="true" />{children}
  </div>
}

export function Countdown({ seconds, label, warn = true }: { seconds: number; label: string; warn?: boolean }) {
  const urgent = warn && seconds > 0 && seconds < 20
  return <>
    <span className={urgent ? 'phase-countdown is-urgent' : 'phase-countdown'} role="timer" aria-label={label}>
      {Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, '0')}
    </span>
    {warn && <span className="phase-time-warning" role="status">{urgent ? ' Time running out' : ''}</span>}
  </>
}

export function PhaseNotice({ title, next, deadline, now = Date.now, warn = true }: {
  title: string; next: string; deadline?: string | null; now?: () => number; warn?: boolean
}) {
  const end = Date.parse(deadline ?? '')
  const [seconds, setSeconds] = useState(() => Math.max(0, Math.ceil((end - now()) / 1000)))
  useEffect(() => {
    if (!Number.isFinite(end)) return
    const tick = () => setSeconds(Math.max(0, Math.ceil((end - now()) / 1000)))
    const timer = window.setInterval(tick, 250)
    return () => window.clearInterval(timer)
  }, [end, now])
  return <section className="phase-status" aria-label="Room phase">
    <strong role="status">{title}</strong>
    {!Number.isFinite(end) ? null : seconds > 0
      ? <div>{next} in <Countdown seconds={seconds} label={next} warn={warn} /></div>
      : <LoadingStatus>Waiting for the room to advance…</LoadingStatus>}
  </section>
}
