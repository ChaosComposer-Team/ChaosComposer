import { useEffect, useRef, useState } from 'react'
import type { PlayerSession } from '../game/api'
import { LobbyApi, LobbyApiError } from './api'
import type { LobbyState } from './api'
import { connectLobbyRealtime } from './realtime'
import type { ChatBridge } from './chat'
import PromptSubmission from '../game/PromptSubmission'
import { clearPendingPrompt } from './session'
import Endgame from '../game/Endgame'
import { LoadingStatus } from '../game/PhaseStatus'
import { GameTimer } from '../game/GameTimer'
import { useGameClock, useServerClock } from '../game/useServerClock'
import PlayerStatusSidebar from '../game/PlayerStatusSidebar'
import { endingStages } from '../game/endgameTypes'
import { BAR_OPTIONS, barsText, STEPS_PER_BAR } from '../sequencer/pattern'

const api = new LobbyApi()
const REFRESH_INTERVAL_MS = 5000
const REALTIME_SAFETY_SYNC_MS = 30000
const PROMPTS_HOLD_MS = 2000

type LobbyRoomProps = {
  session: PlayerSession
  onExit: () => void
  onOpenEditor: () => void
  autoOpenEditor?: boolean
  chatBridge?: ChatBridge
}

type Action = 'refresh' | 'ready' | 'leave' | 'start' | 'kick' | 'settings' | null
type SyncState = 'connecting' | 'connected' | 'reconnecting' | 'expired'

function messageFrom(error: unknown): string {
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.'
}

function isInvalidSession(error: unknown): boolean {
  return error instanceof LobbyApiError && (error.status === 401 || error.status === 404)
}

/** Everyone sees the setting. Only the host gets a switch. */
function MatchingSetting({ enabled, busy, onToggle }: { enabled: boolean; busy?: boolean; onToggle?: () => void }) {
  const state = enabled ? 'On' : 'Off'
  return <div className="arcade-lobby-field">
    <div className="arcade-lobby-setting">
      <span id="arcade-matching-label">Musical Chain Prompt Matching</span>
      {onToggle
        ? <button type="button" role="switch" className="arcade-switch" aria-checked={enabled} aria-labelledby="arcade-matching-label"
          aria-describedby="arcade-matching-hint" disabled={busy} onClick={onToggle}><i aria-hidden="true" />{state}</button>
        : <strong className={enabled ? 'is-on' : ''}>{state}</strong>}
    </div>
    <p id="arcade-matching-hint" className="arcade-lobby-start-hint">
      AI evaluates how closely the final musical chain matches its original prompt. Song recognition is not supported.
    </p>
  </div>
}

export function LobbyRoom({ session, onExit, onOpenEditor, autoOpenEditor = true, chatBridge }: LobbyRoomProps) {
  const [room, setRoom] = useState<LobbyState | null>(null)
  const [loading, setLoading] = useState(true)
  const [action, setAction] = useState<Action>(null)
  const [error, setError] = useState('')
  const [relayCircles, setRelayCircles] = useState(1)
  const [gameMode, setGameMode] = useState<'player_created' | 'ai_secret'>('player_created')
  const [challengeTheme, setChallengeTheme] = useState('')
  const [bars, setBars] = useState(1)
  const [invalidSession, setInvalidSession] = useState(false)
  const [copyFeedback, setCopyFeedback] = useState('')
  const [syncState, setSyncState] = useState<SyncState>('connecting')
  const [syncError, setSyncError] = useState('')
  const [liveUpdates, setLiveUpdates] = useState(false)
  const [promptsCompleteHold, setPromptsCompleteHold] = useState(false)
  const previousStatus = useRef<string | null>(null)
  const holdTimer = useRef<number | null>(null)
  const clock = useServerClock()
  const gameNow = useGameClock(clock.now, room?.paused_at)
  const endingActive = Boolean(room && endingStages.includes(room.status))

  const mutationInFlight = useRef(false)
  const invalidSessionRef = useRef(false)
  const liveUpdatesRef = useRef(false)
  const pendingRefresh = useRef(false)
  const refreshFromEventRef = useRef<(() => void) | null>(null)

  function finishMutation() {
    mutationInFlight.current = false
    if (pendingRefresh.current) {
      pendingRefresh.current = false
      refreshFromEventRef.current?.()
    }
  }

  useEffect(() => {
    if (endingActive) return // The ceremony owns its connection and polling after restoration.
    let disposed = false
    let reading = false
    let lastFetchStarted = 0
    const current = { request: null as AbortController | null }

    async function fetchRoom(fromEvent = false) {
      if (disposed || invalidSessionRef.current || document.hidden) return
      if (reading || mutationInFlight.current) {
        if (fromEvent) pendingRefresh.current = true
        return
      }
      reading = true
      lastFetchStarted = Date.now()
      const controller = new AbortController()
      current.request = controller

      try {
        const sentAt = performance.now()
        const latest = await api.getRoom(session, controller.signal)
        if (disposed || controller.signal.aborted || invalidSessionRef.current) return
        clock.observe(latest, sentAt)
        setRoom(previous => previous && previous.state_version > latest.state_version ? previous : latest)
        setSyncState('connected')
        setSyncError('')
      } catch (cause) {
        if (disposed || controller.signal.aborted) return
        const invalid = isInvalidSession(cause)
        if (invalid) {
          invalidSessionRef.current = true
          setInvalidSession(true)
        }
        setSyncState(invalid ? 'expired' : 'reconnecting')
        setSyncError(messageFrom(cause))
      } finally {
        reading = false
        if (current.request === controller) current.request = null
        if (!disposed) setLoading(false)
        if (!disposed && pendingRefresh.current && !mutationInFlight.current) {
          pendingRefresh.current = false
          void fetchRoom(true)
        }
      }
    }

    refreshFromEventRef.current = () => void fetchRoom(true)
    const stopRealtime = connectLobbyRealtime(session, {
      onRoomChanged: () => void fetchRoom(true),
      onChatMessage: message => chatBridge?.onMessage(message),
      onConnectedChange: online => {
        if (disposed) return
        liveUpdatesRef.current = online
        setLiveUpdates(online)
        chatBridge?.onLive(online)
        if (!online) void fetchRoom(true)
      },
    })

    const interval = window.setInterval(() => {
      if (!liveUpdatesRef.current || Date.now() - lastFetchStarted >= REALTIME_SAFETY_SYNC_MS) {
        void fetchRoom()
      }
    }, REFRESH_INTERVAL_MS)
    const onVisibility = () => { if (!document.hidden) void fetchRoom() }
    document.addEventListener('visibilitychange', onVisibility)
    void fetchRoom()

    return () => {
      disposed = true
      stopRealtime()
      chatBridge?.onLive(false)
      liveUpdatesRef.current = false
      refreshFromEventRef.current = null
      pendingRefresh.current = false
      current.request?.abort()
      window.clearInterval(interval)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [session, endingActive, chatBridge, clock])

  function updateRoom(latest: LobbyState) {
    setRoom(previous => previous && previous.state_version > latest.state_version ? previous : latest)
    setSyncState('connected')
    setSyncError('')
  }

  function handleRequestError(cause: unknown) {
    setError(messageFrom(cause))
    if (isInvalidSession(cause)) {
      invalidSessionRef.current = true
      setInvalidSession(true)
      setSyncState('expired')
    } else if (!(cause instanceof LobbyApiError) || cause.status === 0 || (cause.status >= 500 && cause.status !== 501)) {
      setSyncState('reconnecting')
    }
  }

  const me = room?.players.find((player) => player.player_id === session.player_id)
  const isLobby = room?.status === 'lobby'
  const promptMatching = room?.prompt_matching ?? true
  const players = room?.players ?? []
  const capacity = room?.max_players ?? 6
  const slots = Array.from({ length: capacity }, (_, index) => players[index] ?? null)
  const allowedCircles = players.length >= 5 ? [1, 2] : [1, 2, 3]
  const selectedCircles = allowedCircles.includes(relayCircles) ? relayCircles : 1
  const allReady = players.length >= 3 && players.every((player) => player.is_ready)
  const canStart = Boolean(isLobby && me?.is_host && allReady && syncState === 'connected' && !action)

  useEffect(() => () => {
    if (holdTimer.current !== null) window.clearTimeout(holdTimer.current)
  }, [])

  useEffect(() => {
    if (!room || invalidSession) return
    const prev = previousStatus.current
    previousStatus.current = room.status
    if (room.status !== 'lobby' && room.status !== 'prompt_submission') clearPendingPrompt(session)
    if (autoOpenEditor && (room.status === 'composing' || room.status === 'transitioning')) {
      if (prev === 'prompt_submission') {
        if (holdTimer.current === null) {
          setPromptsCompleteHold(true)
          holdTimer.current = window.setTimeout(() => {
            holdTimer.current = null
            setPromptsCompleteHold(false)
            onOpenEditor()
          }, PROMPTS_HOLD_MS)
        }
      } else if (holdTimer.current === null) {
        onOpenEditor()
      }
    }
  }, [room, session, onOpenEditor, invalidSession, autoOpenEditor])

  async function refresh() {
    if (loading || action || mutationInFlight.current || invalidSessionRef.current) return
    mutationInFlight.current = true
    setAction('refresh')
    setError('')
    try {
      updateRoom(await api.getRoom(session))
    } catch (cause) {
      handleRequestError(cause)
    } finally {
      finishMutation()
      setAction(null)
    }
  }

  async function toggleReady() {
    if (!isLobby || !me || loading || action || mutationInFlight.current || invalidSessionRef.current) return
    mutationInFlight.current = true
    setAction('ready')
    setError('')
    try {
      updateRoom(await api.setReady(session, !me.is_ready))
    } catch (cause) {
      handleRequestError(cause)
    } finally {
      finishMutation()
      setAction(null)
    }
  }

  async function togglePromptMatching() {
    if (!isLobby || !me?.is_host || loading || action || mutationInFlight.current || invalidSessionRef.current) return
    mutationInFlight.current = true
    setAction('settings')
    setError('')
    try {
      updateRoom(await api.setPromptMatching(session, !promptMatching))
    } catch (cause) {
      handleRequestError(cause)
    } finally {
      finishMutation()
      setAction(null)
    }
  }

  async function startGame() {
    if (!canStart || !room || mutationInFlight.current || invalidSessionRef.current) return
    mutationInFlight.current = true
    setAction('start')
    setError('')
    try {
      const normalisedTheme = gameMode === 'ai_secret' ? (challengeTheme.trim() || null) : null
      updateRoom(await api.startGame(session, room.state_version, selectedCircles, gameMode, normalisedTheme, bars))
    } catch (cause) {
      if (cause instanceof LobbyApiError && cause.status === 409) {
        try {
          updateRoom(await api.getRoom(session))
        } catch { /* Display the original conflict and allow auto-sync to recover. */ }
      }
      handleRequestError(cause)
    } finally {
      finishMutation()
      setAction(null)
    }
  }

  async function leave() {
    if (!isLobby || loading || action || mutationInFlight.current || invalidSessionRef.current) return
    mutationInFlight.current = true
    setAction('leave')
    setError('')
    try {
      await api.leaveRoom(session)
      invalidSessionRef.current = true
      onExit()
    } catch (cause) {
      handleRequestError(cause)
    } finally {
      finishMutation()
      setAction(null)
    }
  }

  async function kick(playerId: string, name: string) {
    if (!isLobby || !me?.is_host || action || mutationInFlight.current || invalidSessionRef.current) return
    if (!window.confirm(`Remove ${name} from this room?`)) return
    mutationInFlight.current = true
    setAction('kick')
    setError('')
    try {
      updateRoom(await api.kickPlayer(session, playerId))
    } catch (cause) {
      if (cause instanceof LobbyApiError && cause.status === 404) void refreshFromEventRef.current?.()
      else handleRequestError(cause)
    } finally {
      finishMutation()
      setAction(null)
    }
  }

  async function copyCode() {
    try {
      await navigator.clipboard.writeText(session.session_code)
      setCopyFeedback('Copied')
    } catch {
      setCopyFeedback('Select the room code to copy it.')
    }
  }

  if (room && !invalidSession && endingStages.includes(room.status)) return <Endgame session={session} onExit={onExit} onPlayAgain={() => void refresh()} chatBridge={chatBridge} />

  return (
    <main className="arcade-lobby-stage" aria-labelledby="arcade-lobby-heading">
      <section className="arcade-live-lobby">
        <div className="arcade-lobby-top">
          <div>
            <div className="arcade-lobby-heading-meta">
              <span className="arcade-lobby-kicker">MULTIPLAYER LOBBY</span>
              <span className={`arcade-lobby-sync is-${syncState}`} role="status">
                <span className="arcade-lobby-sync-dot" aria-hidden="true" />
                {syncState === 'connecting' ? 'Connecting…'
                  : syncState === 'connected' ? (liveUpdates ? 'Live updates' : 'Auto-sync · 5s')
                  : syncState === 'expired' ? 'Session expired' : 'Reconnecting…'}
              </span>
            </div>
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
          {room && !invalidSession && <GameTimer session={session} room={room} now={gameNow}
            label="Time left in this round" onState={next => updateRoom(next as LobbyState)} />}
        </div>

        {copyFeedback && <p className="arcade-lobby-feedback" role="status">{copyFeedback}</p>}

        {loading ? (
          <LoadingStatus>Loading room…</LoadingStatus>
        ) : !room || invalidSession ? (
          <div className="arcade-lobby-message">
            <p role="alert">{error || syncError || 'This room is no longer available.'}</p>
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
                      {isLobby && me?.is_host && player && player.player_id !== me.player_id &&
                        <button type="button" className="arcade-secondary lobby-kick" disabled={Boolean(action)}
                          aria-label={`Kick ${player.name}`} onClick={() => void kick(player.player_id, player.name)}>Kick</button>}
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
                    {action === 'ready' ? 'Updating…' : me?.is_ready ? '✓ Ready — change' : "I'm ready"}
                  </button>
                  <p className="arcade-lobby-hint">
                    {players.length < 3
                      ? `Waiting for ${3 - players.length} more ${3 - players.length === 1 ? 'player' : 'players'}.`
                      : allReady ? 'Everyone is ready' : 'Waiting for everyone to get ready.'}
                  </p>
                  {me?.is_host && (
                    <div className="arcade-lobby-start-area">
                      <div className="arcade-lobby-field">
                        <label htmlFor="arcade-game-mode">Game mode</label>
                        <select
                          id="arcade-game-mode"
                          value={gameMode}
                          onChange={(event) => setGameMode(event.target.value as 'player_created' | 'ai_secret')}
                          disabled={!!action}
                        >
                          <option value="player_created">Player-created challenges</option>
                          <option value="ai_secret">AI-hosted secret challenges</option>
                        </select>
                      </div>
                      {gameMode === 'ai_secret' && (
                        <div className="arcade-lobby-field">
                          <label htmlFor="arcade-challenge-theme">Challenge theme</label>
                          <input
                            id="arcade-challenge-theme"
                            type="text"
                            value={challengeTheme}
                            onChange={(event) => setChallengeTheme(event.target.value)}
                            placeholder="Optional theme (leave blank for random)"
                            maxLength={100}
                            disabled={!!action}
                            aria-describedby="arcade-challenge-hint"
                          />
                          <p id="arcade-challenge-hint" className="arcade-lobby-start-hint">
                            Starting creates a secret prompt for each player. If AI is unavailable, ready-made prompts are used.
                          </p>
                        </div>
                      )}
                      <div className="arcade-lobby-field">
                        <label htmlFor="arcade-relay-circles">Relay circles</label>
                        <select
                          id="arcade-relay-circles"
                          value={selectedCircles}
                          onChange={(event) => setRelayCircles(Number(event.target.value))}
                          disabled={!!action}
                        >
                          {allowedCircles.map((circles) => (
                            <option key={circles} value={circles}>
                              {circles}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="arcade-lobby-field">
                        <label htmlFor="arcade-bars">Composition length</label>
                        <select id="arcade-bars" value={bars} disabled={!!action} aria-describedby="arcade-bars-hint"
                          onChange={(event) => setBars(Number(event.target.value))}>
                          {BAR_OPTIONS.map((option) => (
                            <option key={option} value={option}>{barsText(option)} · {option * STEPS_PER_BAR} steps</option>
                          ))}
                        </select>
                        <p id="arcade-bars-hint" className="arcade-lobby-start-hint">
                          Every player composes at this length for the whole game.
                        </p>
                      </div>
                      <MatchingSetting enabled={promptMatching} busy={!!action} onToggle={() => void togglePromptMatching()} />
                      <button
                        type="button"
                        className="arcade-lobby-start-button"
                        onClick={() => void startGame()}
                        disabled={!canStart}
                        title={!allReady ? 'Requires 3–6 players, all ready' : undefined}
                      >
                        {action === 'start' ? (gameMode === 'ai_secret' ? 'Creating secret challenges…' : 'Starting…') : 'Start game →'}
                      </button>
                      {!allReady && <p className="arcade-lobby-start-hint">3–6 players must be ready to start.</p>}
                    </div>
                  )}
                  {me && !me.is_host && <div className="arcade-lobby-start-area"><MatchingSetting enabled={promptMatching} /></div>}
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
              ) : promptsCompleteHold ? (
                <section className="round-complete-hold" role="status" aria-live="polite">
                  <p className="round-complete-kicker">All prompts submitted</p>
                  <h2>Every prompt is in</h2>
                  <p>Opening the music studio…</p>
                  <div className="round-complete-bar" aria-hidden="true"><i /></div>
                </section>
              ) : room.status === 'prompt_submission' ? (
                <PromptSubmission session={session} room={room} onState={updateRoom} now={gameNow}
                  onInvalidSession={() => handleRequestError(new LobbyApiError('Your session has expired.', 401))} />
              ) : (
                <>
                  <p className="arcade-lobby-hint">
                    {room.status === 'composing'
                        ? `Round ${room.current_round} of ${room.total_rounds} is in progress.`
                        : room.status === 'transitioning'
                          ? 'Waiting for the next round…'
                          : 'Game finished.'}
                  </p>
                  {room.status === 'composing' && (
                    <button type="button" className="arcade-primary" onClick={onOpenEditor}>Open music editor</button>
                  )}
                  <button type="button" className="arcade-secondary" onClick={() => void refresh()} disabled={!!action}>
                    {action === 'refresh' ? 'Refreshing…' : 'Refresh status'}
                  </button>
                </>
              )}
              {error && <p className="arcade-error" role="alert">{error}</p>}
              {syncState === 'reconnecting' && syncError && <p className="arcade-lobby-sync-warning" role="status">Connection lost. Trying again automatically.</p>}
            </aside>
          </div>
        )}
      </section>
      {room && !invalidSession && !isLobby && (
        <PlayerStatusSidebar
          session={session}
          room={room}
          onState={updateRoom}
          onExit={onExit}
        />
      )}
    </main>
  )
}

export default LobbyRoom
