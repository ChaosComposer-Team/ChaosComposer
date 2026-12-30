import { useEffect, useRef, useState } from 'react'
import { GameApi } from './api'
import type { PlayerSession, SessionState } from './api'
import ConfirmModal from './ConfirmModal'
import './gameplay-ui.css'

type PendingAction = 'end' | 'advance' | 'leave' | null

interface PlayerStatusSidebarProps {
  session: PlayerSession
  room: SessionState
  apiBaseUrl?: string
  onState?: (next: SessionState) => void
  onExit?: () => void
}

const STAGE_CHIPS = [
  { key: 'prompt', title: 'Prompt', activeIn: ['prompt_submission'] },
  { key: 'compose', title: 'Compose', activeIn: ['composing', 'transitioning'] },
  { key: 'guess', title: 'Guess', activeIn: ['guessing'] },
  { key: 'vote', title: 'Vote', activeIn: ['voting'] },
] as const

const MODAL_COPY: Record<Exclude<PendingAction, null>, {
  message: string
  confirmLabel: string
  tone: 'advance' | 'danger' | 'leave'
}> = {
  advance: {
    message: 'Override the round timer and incomplete submissions to advance everyone to the next stage now?',
    confirmLabel: 'Advance Game',
    tone: 'advance',
  },
  end: {
    message: 'End this game immediately for all players? This cannot be undone.',
    confirmLabel: 'End Game',
    tone: 'danger',
  },
  leave: {
    message: 'Leave this game? Your session token will be revoked.',
    confirmLabel: 'Leave Game',
    tone: 'leave',
  },
}

export default function PlayerStatusSidebar({
  session,
  room,
  apiBaseUrl,
  onState,
  onExit,
}: PlayerStatusSidebarProps) {
  const [pending, setPending] = useState<PendingAction>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const abortRef = useRef<AbortController | null>(null)

  useEffect(() => () => {
    abortRef.current?.abort()
  }, [])

  const me = room.players.find((player) => player.player_id === session.player_id)
  const isHost = Boolean(me?.is_host)
  const isActive = room.status !== 'lobby' && room.status !== 'finished'
  const canLeave = room.status !== 'finished'

  const prompted = new Set(room.prompted_player_ids ?? [])
  const submitted = new Set(room.submitted_player_ids ?? [])
  const guessed = new Set(room.guessed_player_ids ?? [])
  const voted = new Set(room.voted_player_ids ?? [])

  function isDone(playerId: string, key: typeof STAGE_CHIPS[number]['key']): boolean {
    if (key === 'prompt') return prompted.has(playerId)
    if (key === 'compose') return submitted.has(playerId)
    if (key === 'guess') return guessed.has(playerId)
    return voted.has(playerId)
  }

  async function confirmAction() {
    if (!pending || busy) return
    setBusy(true)
    setError('')
    const api = new GameApi(session, apiBaseUrl)
    const controller = new AbortController()
    abortRef.current = controller
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])
    try {
      if (pending === 'leave') {
        await api.leaveGame(signal)
        if (controller.signal.aborted) return
        setPending(null)
        onExit?.()
        return
      }
      if (pending === 'end') {
        const next = await api.endGame(room.state_version, signal)
        if (controller.signal.aborted) return
        onState?.(next)
      } else if (pending === 'advance') {
        const next = await api.advanceGame(room.state_version, signal)
        if (controller.signal.aborted) return
        onState?.(next)
      }
      setPending(null)
    } catch (cause) {
      if (controller.signal.aborted) return
      setError(cause instanceof Error ? cause.message : 'Action failed. Please try again.')
      setPending(null)
    } finally {
      if (abortRef.current === controller) abortRef.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return (
    <>
      <aside className="player-status-sidebar" aria-label="Player completion status">
        <div className="player-status-sidebar-head">
          <h2>Status</h2>
          <span className="player-status-phase">{room.status.replace(/_/g, ' ')}</span>
        </div>

        <ul className="player-status-list">
          {room.players.map((player) => (
            <li key={player.player_id} className="player-status-row">
              <div className="player-status-row-head">
                <span className="player-status-avatar" aria-hidden="true">
                  {player.name.charAt(0).toUpperCase()}
                </span>
                <span className="player-status-name">
                  {player.name}{player.player_id === session.player_id ? ' (you)' : ''}
                </span>
                {player.is_host && <span className="player-status-host">HOST</span>}
              </div>
              <div className="player-status-chips">
                {STAGE_CHIPS.map((chip) => {
                  const done = isDone(player.player_id, chip.key)
                  const active = (chip.activeIn as readonly string[]).includes(room.status)
                  return (
                    <span
                      key={chip.key}
                      title={`${player.name} ${chip.title}: ${done ? 'done' : 'pending'}`}
                      aria-label={`${player.name} ${chip.title} ${done ? 'done' : 'pending'}`}
                      className={`player-status-chip${done ? ' is-done' : ''}${active ? ' is-active' : ''}`}
                    >
                      {chip.title} {done && '✓'}
                    </span>
                  )
                })}
              </div>
            </li>
          ))}
        </ul>

        {(isActive || canLeave) && (
          <div className="player-status-controls">
            {isHost && isActive && (
              <>
                <button
                  type="button"
                  className="gameplay-btn gameplay-btn-advance"
                  onClick={() => setPending('advance')}
                  disabled={busy}
                >
                  Advance Game
                </button>
                <button
                  type="button"
                  className="gameplay-btn gameplay-btn-danger"
                  onClick={() => setPending('end')}
                  disabled={busy}
                >
                  End Game
                </button>
              </>
            )}
            {canLeave && (
              <button
                type="button"
                className="gameplay-btn gameplay-btn-leave"
                onClick={() => setPending('leave')}
                disabled={busy}
              >
                Leave Game
              </button>
            )}
            {error && <p className="player-status-error" role="alert">{error}</p>}
          </div>
        )}
      </aside>

      {pending && (
        <ConfirmModal
          open
          title="Are You Sure?"
          message={MODAL_COPY[pending].message}
          confirmLabel={MODAL_COPY[pending].confirmLabel}
          tone={MODAL_COPY[pending].tone}
          busy={busy}
          onConfirm={() => void confirmAction()}
          onCancel={() => setPending(null)}
        />
      )}
    </>
  )
}
