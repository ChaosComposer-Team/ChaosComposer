import { useEffect, useRef, useState } from 'react'
import { GameApi } from './api'
import type { PlayerSession, SessionState } from './api'
import { RoundTimer } from './RoundTimer'

/** The countdown of the current stage. The host can also pause and resume it for the whole room. */
export function GameTimer({ session, room, apiBaseUrl, now, label, warn, onState }: {
  session: PlayerSession; room: SessionState; apiBaseUrl?: string
  /** The game clock, which stands still during a pause. */
  now: () => number
  label: string; warn?: boolean; onState: (state: SessionState) => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const request = useRef<AbortController | null>(null)
  useEffect(() => () => request.current?.abort(), [])
  if (!Number.isFinite(Date.parse(room.round_deadline ?? ''))) return null
  const paused = Boolean(room.paused_at)
  const isHost = room.players.some(player => player.player_id === session.player_id && player.is_host)

  async function toggle() {
    if (request.current) return
    const controller = new AbortController()
    request.current = controller
    setBusy(true); setError('')
    try {
      const latest = await new GameApi(session, apiBaseUrl).setPaused(!paused,
        AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]))
      if (!controller.signal.aborted) onState(latest)
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'The timer could not be changed.')
    } finally {
      request.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return <div className="game-timer">
    <RoundTimer startedAt={room.round_started_at} deadline={room.round_deadline} now={now} label={label} warn={warn} paused={paused} />
    {isHost && <button type="button" className="game-timer-pause" disabled={busy} onClick={() => void toggle()}
      aria-label={`${paused ? 'Resume' : 'Pause'} timer for everyone`}>{paused ? '▶ Resume' : 'Ⅱ Pause'}</button>}
    {error && <small role="alert">{error}</small>}
  </div>
}
