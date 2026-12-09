import { useEffect, useState } from 'react'
import type { PlayerSession } from '../game/api'
import { LobbyApi, LobbyApiError } from './api'
import type { LobbyState } from './api'

const api = new LobbyApi()

type LobbyRoomProps = {
  session: PlayerSession
  onExit: () => void
  onOpenEditor: () => void
}

type Action = 'refresh' | 'ready' | 'leave' | null

function messageFrom(error: unknown): string {
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.'
}

function isInvalidSession(error: unknown): boolean {
  return error instanceof LobbyApiError && (error.status === 401 || error.status === 404)
}

export default function LobbyRoom({ session, onExit, onOpenEditor }: LobbyRoomProps) {
  const [room, setRoom] = useState<LobbyState | null>(null)
  const [loading, setLoading] = useState(true)
  const [action, setAction] = useState<Action>(null)
  const [error, setError] = useState('')
  const [invalidSession, setInvalidSession] = useState(false)
  const [copyFeedback, setCopyFeedback] = useState('')

  useEffect(() => {
    const controller = new AbortController()

    async function loadInitialRoom() {
      try {
        const result = await api.getRoom(session, controller.signal)
        if (!controller.signal.aborted) {
          setRoom(result)
          setError('')
          setInvalidSession(false)
        }
      } catch (cause) {
        if (!controller.signal.aborted) {
          setError(messageFrom(cause))
          setInvalidSession(isInvalidSession(cause))
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }

    void loadInitialRoom()
    return () => controller.abort()
  }, [session])

  const me = room?.players.find((player) => player.player_id === session.player_id)
  const isLobby = room?.status === 'lobby'
  const players = room?.players ?? []
  const capacity = room?.max_players ?? 6
  const slots = Array.from({ length: capacity }, (_, index) => players[index] ?? null)
  const allReady = players.length >= 4 && players.every((player) => player.is_ready)

  async function refresh() {
    if (loading || action) return
    setAction('refresh')
    setError('')
    try {
      const latest = await api.getRoom(session)
      setRoom(latest)
      setInvalidSession(false)
    } catch (cause) {
      setError(messageFrom(cause))
      setInvalidSession(isInvalidSession(cause))
    } finally {
      setAction(null)
    }
  }

  async function toggleReady() {
    if (!isLobby || !me || loading || action) return
    setAction('ready')
    setError('')
    try {
      const latest = await api.setReady(session, !me.is_ready)
      setRoom(latest)
    } catch (cause) {
      setError(messageFrom(cause))
      setInvalidSession(isInvalidSession(cause))
    } finally {
      setAction(null)
    }
  }

  async function leave() {
    if (!isLobby || loading || action) return
    setAction('leave')
    setError('')
    try {
      await api.leaveRoom(session)
      onExit()
    } catch (cause) {
      setError(messageFrom(cause))
      setInvalidSession(isInvalidSession(cause))
    } finally {
      setAction(null)
    }
  }

  async function copyCode() {
    try {
      await navigator.clipboard.writeText(session.session_code)
      setCopyFeedback('Copied!')
    } catch {
      setCopyFeedback('Select the room code to copy it.')
    }
  }

  return (
    <main className="arcade-lobby-stage" aria-labelledby="arcade-lobby-heading">
      <section className="arcade-live-lobby">
        <div className="arcade-lobby-top">
          <div>
            <span className="arcade-lobby-kicker">MULTIPLAYER LOBBY</span>
            <h1 id="arcade-lobby-heading">Your room</h1>
          </div>
          <div className="arcade-lobby-invite">
            <div className="arcade-lobby-code" aria-label={`Room code ${session.session_code}`}>
              <span>Room code</span>
              <strong>{session.session_code}</strong>
            </div>
            <button type="button" className="arcade-copy arcade-lobby-copy" onClick={() => void copyCode()}>
              Copy code
            </button>
          </div>
        </div>

        {copyFeedback && <p className="arcade-lobby-feedback" role="status">{copyFeedback}</p>}

        {loading ? (
          <div className="arcade-lobby-message" role="status">Loading room…</div>
        ) : !room || invalidSession ? (
          <div className="arcade-lobby-message">
            <p role="alert">{error || 'This room is no longer available.'}</p>
            <div className="arcade-lobby-message-actions">
              {!invalidSession && <button type="button" className="arcade-primary" onClick={() => void refresh()} disabled={!!action}>Retry</button>}
              <button type="button" className="arcade-secondary" onClick={onExit}>Back to rooms</button>
            </div>
          </div>
        ) : (
          <div className="arcade-lobby-columns">
            <section className="arcade-lobby-roster" aria-labelledby="arcade-roster-heading">
              <div className="arcade-lobby-section-head">
                <h2 id="arcade-roster-heading">Players</h2>
                <span className="arcade-lobby-count">{players.length} / {capacity}</span>
              </div>
              <div className="arcade-player-grid">
                {slots.map((player, index) => (
                  <div key={player?.player_id ?? `empty-${index}`} className={`arcade-player-tile ${player ? 'is-filled' : 'is-empty'}`}>
                    <div className={`arcade-player-avatar arcade-avatar-${index % 6}`} aria-hidden="true">
                      {player ? player.name.charAt(0).toUpperCase() : '+'}
                    </div>
                    <div className="arcade-player-meta">
                      <span className="arcade-player-name">{player ? player.name : 'Open slot'}{player?.player_id === session.player_id ? ' (you)' : ''}</span>
                      <div className="arcade-player-tags">
                        {player?.is_host && <span className="arcade-player-host">HOST</span>}
                        {player && <span className={player.is_ready ? 'arcade-player-ready' : 'arcade-player-waiting'}>{player.is_ready ? 'READY' : 'NOT READY'}</span>}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </section>

            <aside className="arcade-lobby-side" aria-label="Your lobby controls">
              <div className="arcade-lobby-section-head">
                <h2>Your status</h2>
                <span className={`arcade-lobby-state ${isLobby ? 'is-open' : ''}`}>
                  {isLobby ? 'LOBBY' : room.status.replace(/_/g, ' ').toUpperCase()}
                </span>
              </div>
              <div className="arcade-lobby-you">
                <div className="arcade-lobby-you-avatar" aria-hidden="true">♫</div>
                <div>
                  <strong>{me?.name ?? 'Player'}</strong>
                  <span>{me?.is_host ? 'Room host' : 'Room member'}</span>
                </div>
              </div>
              {isLobby ? (
                <>
                  <button
                    type="button"
                    className={`arcade-lobby-ready-button ${me?.is_ready ? 'is-ready' : ''}`}
                    disabled={!me || !!action}
                    onClick={() => void toggleReady()}
                    aria-pressed={me?.is_ready ?? false}
                  >
                    {action === 'ready' ? 'Updating…' : me?.is_ready ? '✓ Ready — change' : "I'm ready!"}
                  </button>
                  <p className="arcade-lobby-hint">
                    {players.length < 4
                      ? `Waiting for ${4 - players.length} more ${4 - players.length === 1 ? 'player' : 'players'}.`
                      : allReady ? 'Everyone is ready!' : 'Waiting for everyone to get ready.'}
                  </p>
                  <div className="arcade-lobby-divider" />
                  <div className="arcade-lobby-bottom-actions">
                    <button type="button" className="arcade-secondary" onClick={() => void refresh()} disabled={!!action}>
                      {action === 'refresh' ? 'Refreshing…' : 'Refresh players'}
                    </button>
                    <button type="button" className="arcade-lobby-leave" onClick={() => void leave()} disabled={!!action}>
                      {action === 'leave' ? 'Leaving…' : 'Leave room'}
                    </button>
                  </div>
                </>
              ) : (
                <>
                  <p className="arcade-lobby-hint">The game has started. Readiness is now locked.</p>
                  {room.status === 'composing' && (
                    <button type="button" className="arcade-primary" onClick={onOpenEditor}>Open music editor</button>
                  )}
                  <button type="button" className="arcade-secondary" onClick={() => void refresh()} disabled={!!action}>
                    {action === 'refresh' ? 'Refreshing…' : 'Refresh status'}
                  </button>
                </>
              )}
              {error && <p className="arcade-error" role="alert">{error}</p>}
            </aside>
          </div>
        )}
      </section>
    </main>
  )
}
