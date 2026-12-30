import { useCallback, useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import BeatSequencer from '../sequencer/BeatSequencer'
import { barCount, barsText, createPattern, parsePattern } from '../sequencer/pattern'
import type { MusicalPattern } from '../sequencer/pattern'
import { GameApi, GameApiError } from './api'
import type { Assignment, PatternSubmission, PlayerSession, SessionState } from './api'
import Endgame from './Endgame'
import { LoadingStatus } from './PhaseStatus'
import { GameTimer } from './GameTimer'
import { useGameClock, useServerClock } from './useServerClock'
import { connectLobbyRealtime } from '../lobby/realtime'
import type { ChatBridge } from '../lobby/chat'
import PlayerStatusSidebar from './PlayerStatusSidebar'
import { endingStages } from './endgameTypes'
import './prompt-card.css'

interface MusicEditorProps {
  session: PlayerSession
  apiBaseUrl?: string
  chatBridge?: ChatBridge
  onExit?: () => void
  onEnding?: () => void
  onPlayAgain?: () => void
}

const ENDING_HOLD_MS = 2000

// The lobby can mount this page directly with the credentials returned by create/join.
export default function MusicEditor({ session, apiBaseUrl, chatBridge, onExit, onEnding, onPlayAgain }: MusicEditorProps) {
  const [room, setRoom] = useState<SessionState | null>(null)
  const [assignment, setAssignment] = useState<Assignment | null>(null)
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [introActive, setIntroActive] = useState(false)
  const [introRevealed, setIntroRevealed] = useState(false)
  const [patternsCompleteHold, setPatternsCompleteHold] = useState(false)
  const previousStatus = useRef<string | null>(null)
  const holdTimer = useRef<number | null>(null)
  const clock = useServerClock()
  const gameNow = useGameClock(clock.now, room?.paused_at)
  const [now, setNow] = useState(clock.now)
  const loadedAssignment = useRef<{ session: PlayerSession; apiBaseUrl?: string; round: number } | null>(null)

  useEffect(() => () => {
    if (holdTimer.current !== null) window.clearTimeout(holdTimer.current)
  }, [])

  const handleIntroActiveChange = useCallback((active: boolean) => {
    setIntroActive(active)
    if (!active) setIntroRevealed(true)
  }, [])

  const transitionToEnding = useCallback(() => {
    if (holdTimer.current !== null) return
    setPatternsCompleteHold(true)
    holdTimer.current = window.setTimeout(() => {
      holdTimer.current = null
      setPatternsCompleteHold(false)
      onEnding?.()
    }, ENDING_HOLD_MS)
  }, [onEnding])

  useEffect(() => {
    const interval = window.setInterval(() => setNow(gameNow()), 250)
    return () => window.clearInterval(interval)
  }, [gameNow])

  useEffect(() => {
    const controller = new AbortController()
    const api = new GameApi(session, apiBaseUrl)
    let timer: ReturnType<typeof setTimeout>
    let online = false
    let reading = false
    let queued = false
    let lastVersion = -1
    const cached = loadedAssignment.current
    let loadedRound = cached?.session === session && cached.apiBaseUrl === apiBaseUrl ? cached.round : undefined
    function scheduleSync() {
      if (controller.signal.aborted) return
      clearTimeout(timer)
      const delay = online ? 15000 + Math.floor(Math.random() * 5000) : 2000
      timer = setTimeout(() => void sync(), delay)
    }
    async function sync() {
      if (reading) {
        queued = true
        return
      }
      reading = true
      let shouldSchedule = true
      try {
        const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])
        const sentAt = performance.now()
        const state = await api.getSession(signal)
        if (controller.signal.aborted) return
        clock.observe(state, sentAt)
        if (state.state_version >= lastVersion) {
          lastVersion = state.state_version
          const wasComposing = previousStatus.current === 'composing'
          previousStatus.current = state.status
          setRoom((previous) => !previous || state.state_version >= previous.state_version ? state : previous)
          if (endingStages.includes(state.status)) {
            shouldSchedule = false
            if (wasComposing) transitionToEnding()
            else onEnding?.()
            return
          }
          // The assignment is fixed for this player within a round.
          if (state.status === 'composing' && state.current_round !== loadedRound &&
              !state.submitted_player_ids.includes(session.player_id)) {
            const incoming = await api.getAssignment(signal)
            if (controller.signal.aborted) return
            if (incoming.round === state.current_round) {
              loadedRound = incoming.round
              loadedAssignment.current = { session, apiBaseUrl, round: incoming.round }
              setAssignment((previous) => previous?.round === incoming.round && previous.chain_id === incoming.chain_id
                ? previous : incoming)
            }
          }
        }
        setError('')
      } catch (cause) {
        if (controller.signal.aborted) return
        setError(cause instanceof Error ? cause.message : 'Unable to connect to the game.')
        // Authentication and unimplemented endpoints need action before another attempt.
        if (cause instanceof GameApiError && [401, 403, 404, 501].includes(cause.status)) {
          shouldSchedule = false
          return
        }
      } finally {
        reading = false
        if (queued && !controller.signal.aborted && shouldSchedule) {
          queued = false
          void sync()
        }
      }
      if (shouldSchedule) scheduleSync()
    }
    const stopRealtime = connectLobbyRealtime(session, {
      onRoomChanged: () => void sync(),
      onChatMessage: message => chatBridge?.onMessage(message),
      onConnectedChange: value => {
        online = value
        chatBridge?.onLive(value)
        scheduleSync()
        if (value) void sync()
      },
    }, apiBaseUrl)
    void sync()
    return () => {
      controller.abort()
      stopRealtime()
      chatBridge?.onLive(false)
      clearTimeout(timer)
    }
  }, [session, apiBaseUrl, refresh, onEnding, clock, transitionToEnding, chatBridge])

  function updateRoom(next: SessionState) {
    const wasComposing = previousStatus.current === 'composing'
    previousStatus.current = next.status
    setRoom(previous => previous && previous.state_version > next.state_version ? previous : next)
    if (endingStages.includes(next.status)) {
      if (wasComposing) transitionToEnding()
      else onEnding?.()
    }
  }

  const submitted = room?.submitted_player_ids.includes(session.player_id)
  const currentAssignment = room?.status === 'composing' && assignment?.round === room.current_round ? assignment : null
  const deadline = room?.status === 'composing' && room.round_deadline ? Date.parse(room.round_deadline) : NaN
  const secondsLeft = Number.isFinite(deadline) ? Math.max(0, Math.ceil((deadline - now) / 1000)) : null
  const timeUp = secondsLeft === 0

  if (room && endingStages.includes(room.status)) {
    if (patternsCompleteHold) {
      return (
        <div className="music-editor">
          <section className="round-complete-hold" role="status" aria-live="polite">
            <p className="round-complete-kicker">All patterns submitted</p>
            <h1>Every beat is locked in</h1>
            <p>Setting the stage for the reveal…</p>
            <div className="round-complete-bar" aria-hidden="true"><i /></div>
          </section>
        </div>
      )
    }
    return <Endgame session={session} apiBaseUrl={apiBaseUrl} onExit={onExit} onPlayAgain={onPlayAgain} />
  }

  const showSidebar = Boolean(room && room.status !== 'lobby')
  const editorClass = [
    'music-editor',
    showSidebar ? 'gameplay-with-sidebar' : '',
    introActive ? 'is-intro-active' : '',
    introRevealed && !introActive ? 'has-revealed-intro' : '',
  ].filter(Boolean).join(' ')

  return (
    <div className={editorClass}>
      <div className={showSidebar ? 'gameplay-with-sidebar-main' : undefined}>
      <section className="round-status" aria-label="Game progress">
        <strong>Room {session.session_code}</strong>
        {room && <span>Round {room.current_round} of {room.total_rounds}</span>}
        {room && room.status !== 'lobby' && <span>Length: {barsText(room.bars ?? 1)}</span>}
        {room?.status === 'composing' && <span>{room.submitted_player_ids.length} of {room.players.length} submitted</span>}
        {room?.status === 'composing' && <GameTimer session={session} room={room} apiBaseUrl={apiBaseUrl} now={gameNow}
          label="Time left in this round" onState={updateRoom} />}
      </section>
      {error && <div className="connection-error" role="alert">
        <p>{error}</p>
        <button onClick={() => setRefresh((value) => value + 1)}>Retry connection</button>
      </div>}
      {!room && <LoadingStatus>Connecting to your room…</LoadingStatus>}
      {room?.status === 'lobby' && <p role="status">Waiting for the host to start the game.</p>}
      {room?.status === 'prompt_submission' && <p role="status">Waiting for all players to submit their starting prompts.</p>}
      {room?.status === 'transitioning' && <LoadingStatus>Preparing the next round…</LoadingStatus>}
      {room?.status === 'composing' && submitted && <section className="assignment round-waiting" aria-labelledby="round-waiting-title">
        <div className="round-waiting-header">
          <div className="round-waiting-status">
            <LoadingStatus>Pattern submitted. Waiting for the other players.</LoadingStatus>
          </div>
          <h1 id="round-waiting-title">Your pattern is in</h1>
        </div>
        <div className="round-waiting-progress">
          <div className="round-waiting-meta">
            <span>Round {room.current_round} of {room.total_rounds}</span>
            <strong>{room.submitted_player_ids.length} of {room.players.length} submitted</strong>
          </div>
          <progress aria-label="Patterns submitted" value={room.submitted_player_ids.length} max={room.players.length} />
        </div>
      </section>}
      {timeUp && !submitted && <p role="status">Time’s up. Waiting for the server to advance.</p>}
      {room?.status === 'composing' && !timeUp && !submitted && !currentAssignment && <LoadingStatus>Loading your turn…</LoadingStatus>}
      {currentAssignment && !submitted && <RoundEditor
        key={`${session.session_code}:${session.player_id}:${currentAssignment.round}:${currentAssignment.chain_id}`}
        session={session} apiBaseUrl={apiBaseUrl} assignment={currentAssignment}
        challengeTheme={room?.challenge_theme?.trim() || null}
        secondsLeft={secondsLeft} timeUp={timeUp} connectionError={Boolean(error)}
        onIntroActiveChange={handleIntroActiveChange}
        onSubmitted={() => setRefresh((value) => value + 1)}
      />}
      </div>
      {showSidebar && room && (
        <PlayerStatusSidebar
          session={session}
          room={room}
          apiBaseUrl={apiBaseUrl}
          onState={updateRoom}
          onExit={onExit}
        />
      )}
    </div>
  )
}

function RoundEditor({ session, apiBaseUrl, assignment, challengeTheme, secondsLeft, timeUp, connectionError, onIntroActiveChange, onSubmitted }: MusicEditorProps & {
  assignment: Assignment
  challengeTheme: string | null
  secondsLeft: number | null
  timeUp: boolean
  connectionError: boolean
  onIntroActiveChange: (active: boolean) => void
  onSubmitted: () => void
}) {
  const storageKey = `chaoscomposer.submission:${session.session_code}:${session.player_id}:${assignment.round}:${assignment.chain_id}`
  const [attempt, setAttempt] = useState<PatternSubmission | null>(() => {
    try {
      const saved = sessionStorage.getItem(storageKey)
      if (!saved) return null
      const value = JSON.parse(saved) as PatternSubmission
      if (value.chain_id !== assignment.chain_id || value.expected_round !== assignment.round ||
          typeof value.submission_id !== 'string' || !value.submission_id) return null
      return { ...value, pattern: parsePattern(JSON.stringify(value.pattern)) }
    } catch { return null }
  })
  const [busy, setBusy] = useState(false)
  const [accepted, setAccepted] = useState(false)
  const [error, setError] = useState('')
  const request = useRef<AbortController | null>(null)
  const [pattern, setPattern] = useState<MusicalPattern>(() => attempt?.pattern ??
    (assignment.kind === 'pattern' ? assignment.pattern : createPattern(assignment.bars)))
  const [showIntro] = useState(() => assignment.round === 1 && assignment.kind === 'prompt' && !attempt &&
    !timeUp && (secondsLeft === null || secondsLeft > 5) && typeof HTMLElement.prototype.animate === 'function')
  const [showTheme] = useState(() => showIntro && Boolean(challengeTheme) && (secondsLeft === null || secondsLeft > 8))
  const [intro, setIntro] = useState<'theme' | 'expanded' | 'docking' | 'ready'>(
    showIntro ? (showTheme ? 'theme' : 'expanded') : 'ready',
  )
  const promptCard = useRef<HTMLElement>(null)
  const dockCleanup = useRef<(() => void) | null>(null)

  useEffect(() => {
    onIntroActiveChange(intro !== 'ready')
  }, [intro, onIntroActiveChange])

  useEffect(() => () => {
    request.current?.abort()
    dockCleanup.current?.()
  }, [])

  useEffect(() => () => {
    onIntroActiveChange(false)
  }, [onIntroActiveChange])

  useEffect(() => {
    if (intro !== 'theme') return
    const timer = window.setTimeout(() => setIntro('expanded'), 3000)
    return () => window.clearTimeout(timer)
  }, [intro])

  useEffect(() => {
    if (!showIntro || intro !== 'expanded') return
    let disposed = false
    let animation: Animation | undefined
    let transition: ViewTransition | undefined
    const reveal = () => { if (!disposed) setIntro('ready') }
    dockCleanup.current = () => {
      disposed = true
      transition?.skipTransition()
      animation?.cancel()
    }
    const timer = window.setTimeout(() => {
      if (typeof document.startViewTransition === 'function') {
        transition = document.startViewTransition(() => {
          if (!disposed) flushSync(() => setIntro('docking'))
        })
        void transition.finished.then(reveal, reveal)
        return
      }

      const card = promptCard.current
      if (!card) { reveal(); return }
      const expanded = card.getBoundingClientRect()
      flushSync(() => setIntro('docking'))
      const docked = card.getBoundingClientRect()
      if (!docked.width || !docked.height) { reveal(); return }
      animation = card.animate([
        { transform: `translate(${expanded.left - docked.left}px, ${expanded.top - docked.top}px) scale(${expanded.width / docked.width}, ${expanded.height / docked.height})` },
        { transform: 'none' },
      ], { duration: 620, easing: 'cubic-bezier(.22, 1, .36, 1)' })
      void animation.finished.then(reveal, reveal)
    }, 3500)
    return () => window.clearTimeout(timer)
  }, [showIntro, intro])

  async function submit() {
    if (request.current || accepted || timeUp) return
    const submission = attempt ?? {
      chain_id: assignment.chain_id,
      expected_round: assignment.round,
      submission_id: crypto.randomUUID(),
      pattern,
    }
    try {
      // Persist before sending so a reload or uncertain response retries the same payload.
      sessionStorage.setItem(storageKey, JSON.stringify(submission))
    } catch {
      setError('Browser session storage is unavailable. Enable it before submitting. You can export your pattern for safekeeping.')
      return
    }
    setAttempt(submission)
    setBusy(true)
    setError('')
    const controller = new AbortController()
    request.current = controller
    try {
      await new GameApi(session, apiBaseUrl).submitPattern(submission,
        AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]))
      if (controller.signal.aborted) return
      setAccepted(true)
      onSubmitted()
    } catch (cause) {
      if (controller.signal.aborted) return
      if (cause instanceof GameApiError && [422, 501].includes(cause.status)) {
        sessionStorage.removeItem(storageKey)
        setAttempt(null)
      }
      setError(cause instanceof Error ? cause.message : 'Submission failed. Retry to check or save this same pattern.')
    } finally {
      if (!controller.signal.aborted) {
        request.current = null
        setBusy(false)
      }
    }
  }

  return (
    <>
      {(intro === 'theme' || intro === 'expanded') && <div className="first-round-backdrop" aria-hidden="true" />}
      {intro === 'theme' && challengeTheme && <section className="assignment turn-assignment prompt-card first-round-prompt first-round-theme is-expanded"
        aria-label="Overall prompt theme">
        <div className="turn-heading">
          <p className="turn-label" role="status">{`Round ${assignment.round} theme`}</p>
        </div>
        <h1 className="prompt-card-label first-round-theme-kicker">The overall prompt theme</h1>
        <p className="prompt-card-quote first-round-theme-quote">{challengeTheme}</p>
        <p className="first-round-theme-next">Your prompt is coming up next…</p>
      </section>}
      <section ref={promptCard} hidden={intro === 'theme'} className={`assignment turn-assignment${assignment.kind === 'prompt' ? ' prompt-card' : ''}${showIntro ? ' first-round-prompt' : ''}${intro === 'expanded' ? ' is-expanded' : ''}`}
        aria-label="Your assignment">
        <div className="turn-heading">
          <p className="turn-label" role="status">{timeUp ? 'Turn ended' : accepted ? 'Submitted' : attempt ? 'Submission pending' : `Your turn · Round ${assignment.round}`}</p>
        </div>
        {assignment.kind === 'prompt' ? <>
          <h1 className="prompt-card-label">Compose the prompt</h1>
          <p className="prompt-card-quote">{assignment.prompt}</p>
        </> : <h1>Remix the incoming beat</h1>}
      </section>
      {!timeUp && !attempt && !accepted && <div hidden={intro !== 'ready'} className={`turn-guide${showIntro && intro === 'ready' ? ' first-round-guide' : ''}`}>
        <p>Everyone works on their own assignment at the same time. The round moves on when everyone submits or time runs out.</p>
        <p>{assignment.kind === 'prompt'
          ? 'Try the starter beat below, then click an empty square in the Kick row to add a drum hit.'
          : 'Press Play to hear the incoming beat. Then click a square in an instrument row to add or remove a sound.'}
          {' '}One small edit is enough. Choose <strong>Submit pattern</strong> when you’re ready.</p>
      </div>}
      <div hidden={intro !== 'ready'} className={showIntro && intro === 'ready' ? 'first-round-sequencer' : undefined}>
        <BeatSequencer initialPattern={pattern} bars={barCount(pattern)}
          showStarterBeat={assignment.kind === 'prompt'}
          onGenerateStarter={assignment.kind === 'prompt' ? signal => new GameApi(session,apiBaseUrl).generateStarter(signal) : undefined} locked={Boolean(attempt) || accepted || timeUp}
          onPatternChange={setPattern}
          onSubmit={() => void submit()} submitDisabled={connectionError || busy || accepted || timeUp}
          submitLabel={busy ? 'Submitting…' : accepted ? 'Submitted' : attempt ? 'Retry submission' : 'Submit pattern'} />
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {!timeUp && (accepted || attempt) && <p role="status">{accepted
        ? 'Pattern saved. Waiting for the room to advance.'
        : 'This pattern is held for submission. Retry sends the same version to prevent duplicates.'}</p>}
    </>
  )
}
