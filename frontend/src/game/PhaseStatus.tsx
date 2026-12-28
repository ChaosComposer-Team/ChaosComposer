import { useEffect, useState } from 'react'

export function LoadingStatus({ children }: { children: string }) {
  return <div className="phase-status phase-loading" role="status">
    <span className="phase-spinner" aria-hidden="true" />{children}
  </div>
}

/** What is happening now and what comes next. RoundTimer shows how long it takes. */
export function PhaseNotice({ title, next, deadline, now = Date.now }: {
  title: string; next: string; deadline?: string | null; now?: () => number
}) {
  const end = Date.parse(deadline ?? '')
  const [over, setOver] = useState(() => now() >= end)
  useEffect(() => {
    if (!Number.isFinite(end)) return
    const timer = window.setInterval(() => setOver(now() >= end), 250)
    return () => window.clearInterval(timer)
  }, [end, now])
  return <section className="phase-status" aria-label="Room phase">
    <strong role="status">{title}</strong>
    {!Number.isFinite(end) ? null : over ? <LoadingStatus>Waiting for the room to advance…</LoadingStatus> : <div>{next}</div>}
  </section>
}
