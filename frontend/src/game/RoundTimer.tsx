import { useEffect, useState } from 'react'
import type { CSSProperties } from 'react'
import { timerState } from './timerState'
import './round-timer.css'

type Props = {
  /** Server timestamps of the current stage. The ring needs both to know the full length. */
  startedAt?: string | null
  deadline?: string | null
  /** Server clock estimate, in milliseconds. */
  now?: () => number
  label: string
  /** Announce once when time is nearly up. Stages without a task do not need it. */
  warn?: boolean
  paused?: boolean
}

/** The one countdown for all timed screens. It shows nothing when there is no deadline. */
export function RoundTimer(props: Props) {
  const end = Date.parse(props.deadline ?? '')
  // A new deadline is a new countdown, so no value can carry over from the last stage.
  return Number.isFinite(end) ? <Dial key={`${props.startedAt}:${props.deadline}`} {...props} end={end} /> : null
}

function Dial({ startedAt, end, now = Date.now, label, warn = true, paused = false }: Props & { end: number }) {
  const [time, setTime] = useState(now)
  const [firstSeen] = useState(time)
  useEffect(() => {
    const timer = window.setInterval(() => setTime(now()), 200)
    return () => window.clearInterval(timer)
  }, [now])
  const start = Date.parse(startedAt ?? '')
  const { text, fraction, level } = timerState(Number.isFinite(start) ? start : firstSeen, end, time)
  return <div className={`round-timer is-${level}${paused ? ' is-paused' : ''}`}>
    <svg viewBox="0 0 48 48" aria-hidden="true">
      <circle className="round-timer-track" cx="24" cy="24" r="20" />
      <circle className="round-timer-arc" cx="24" cy="24" r="20" pathLength={1} style={{ '--left': fraction } as CSSProperties} />
    </svg>
    <span role="timer" aria-label={label}>{[...text].map((character, index) => <i key={index}>{character}</i>)}</span>
    {paused && <span className="round-timer-paused" role="status">Paused</span>}
    {warn && <span className="round-timer-warning" role="status">{level === 'low' && !paused ? 'Time running out' : ''}</span>}
  </div>
}
