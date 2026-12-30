import { useCallback, useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { LoadingStatus, PhaseNotice } from './PhaseStatus'
import { GameTimer } from './GameTimer'
import { connectLobbyRealtime } from '../lobby/realtime'
import type { ChatBridge } from '../lobby/chat'
import { GameApi, GameApiError } from './api'
import type { PlayerSession } from './api'
import type { EndgameCommand, EndgameState, EndingStage, Progress } from './endgameTypes'
import CompositionPlayer from './CompositionPlayer'
import type { AudioPreferences } from './CompositionPlayer'
import { PlaybackClock } from './playbackClock'
import { useGameClock } from './useServerClock'
import { AwardsShow } from './AwardsShow'
import { PromptMatchDetails, PromptMatchPanel } from './PromptMatch'
import { AWARD_COPY, bestTracks, fanWinners, playerName, promptAuthor, useAwardsSlide } from './awards'
import { Avatar } from './reveal/Avatar'
import { ChainExplorer } from './reveal/ChainExplorer'
import { RevealTheatre } from './reveal/RevealTheatre'
import { GuessAIScore, MasterGuesser } from './EndgameAI'
import PlayerStatusSidebar from './PlayerStatusSidebar'
import './endgame.css'
import './prompt-card.css'

const stageTitles = {
  listening: 'Listen to the chaos.', guessing: 'What inspired this track?',
  guess_reveal: 'The room has theories.', prompt_reveal: 'The original inspiration.',
  voting: 'Give out some love.', finished: 'The Chaos Awards',
}

const stageNotices = {
  listening: ['Listening is open', 'Guessing opens next'],
  guessing: ['Guessing is open', 'Theories reveal when time runs out'],
  guess_reveal: ['The room’s theories are revealed', 'Next: how this track came to be'],
  prompt_reveal: ['The original prompt is revealed', 'Voting opens next'],
  voting: ['Voting is open', 'The vote closes when time runs out'],
  finished: ['The results are ready', ''],
} as const

export function Endgame({ session, apiBaseUrl, onExit, onPlayAgain, chatBridge }: {
  session: PlayerSession; apiBaseUrl?: string; onExit?: () => void; onPlayAgain?: () => void; chatBridge?: ChatBridge
}) {
  const [state, setState] = useState<EndgameState | null>(null)
  const [error, setError] = useState('')
  const [actionError, setActionError] = useState<{ message: string; stage: string; index: number } | null>(null)
  const [busy, setBusy] = useState(false)
  const [connected, setConnected] = useState(false)
  const [hasRestarted, setHasRestarted] = useState(false)
  const [connectionStatus, setConnectionStatus] = useState('Polling fallback')
  const [audioPreferences, setAudioPreferences] = useState<AudioPreferences>({ enabled: false, volume: 1, muted: false })
  const [guessingTransition, setGuessingTransition] = useState(0)
  const previousStage = useRef<string | null>(null)
  const clock = useRef(new PlaybackClock())
  const serverNow = useCallback(() => clock.current.now(), [])
  const gameNow = useGameClock(serverNow, state?.room.paused_at)
  const awardsSlide = useAwardsSlide(state?.awards_show, serverNow)
  const [showSkipped, setShowSkipped] = useState(false)
  const revision = useRef(-1)
  const restarted = useRef(false)
  const deadline = useRef(Infinity)
  const remember = useCallback((latest: EndgameState) => {
    if (restarted.current || latest.room.session_code !== session.session_code || latest.room.state_version < revision.current) return false
    revision.current = latest.room.state_version
    const parsedDeadline = Date.parse(latest.room.round_deadline ?? '')
    deadline.current = Number.isFinite(parsedDeadline) && !latest.room.paused_at ? parsedDeadline : Infinity
    return true
  }, [session.session_code])
  const refresh = useRef<() => void>(() => {})
  const requestState = useCallback(() => refresh.current(), [])
  const mutation = useRef<AbortController | null>(null)
  const stageTransition = useRef<ViewTransition | null>(null)

  const applyLatest = useCallback((latest: EndgameState) => {
    const commit = () => setState(previous => previous && previous.room.state_version > latest.room.state_version ? previous : latest)
    const nextStage = latest.stage ?? latest.room.status
    const prevStage = previousStage.current
    const canMorph = typeof document.startViewTransition === 'function' &&
      !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    if (prevStage && nextStage !== prevStage && canMorph) {
      stageTransition.current?.skipTransition()
      const transition = document.startViewTransition(() => flushSync(commit))
      stageTransition.current = transition
      void transition.finished.finally(() => {
        if (stageTransition.current === transition) stageTransition.current = null
      })
      return
    }
    commit()
  }, [])

  useEffect(() => {
    if (hasRestarted) return
    const controller = new AbortController()
    const api = new GameApi(session, apiBaseUrl)
    let reading = false
    let queued = false
    let online = false
    let lastStarted = -Infinity
    async function sync(fromEvent = false) {
      if (reading) { if (fromEvent) queued = true; return }
      reading = true
      lastStarted = performance.now()
      try {
        const latest = await api.getEndgame(AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]))
        if (!controller.signal.aborted && remember(latest)) {
          clock.current.observe(latest.server_time, lastStarted, performance.now(), latest.server_received_at)
          applyLatest(latest)
          setError('')
        }
      } catch (cause) {
        if (!controller.signal.aborted) {
          if (cause instanceof GameApiError && cause.status === 409) {
            setError(cause.message || 'This game has ended.')
            onPlayAgain?.()
            return
          }
          setError(cause instanceof Error ? cause.message : 'Connection lost. Reconnecting…')
        }
      } finally {
        reading = false
        if (queued && !controller.signal.aborted) { queued = false; void sync() }
      }
    }
    refresh.current = () => void sync()
    const stopRealtime = connectLobbyRealtime(session, {
      onRoomChanged: () => void sync(true),
      onConnectedChange: value => { online = value; setConnected(value); chatBridge?.onLive(value); void sync(true) },
      onChatMessage: message => chatBridge?.onMessage(message),
      onStatusChange: value => setConnectionStatus({ connecting: 'Connecting', connected: 'Connected', reconnecting: 'Reconnecting', polling: 'Polling fallback' }[value]),
    }, apiBaseUrl)
    // Keep deadline/missed-event reconciliation even with a healthy socket.
    const interval = window.setInterval(() => {
      if (!online || performance.now() - lastStarted >= 5000 || serverNow() >= deadline.current) void sync()
    }, 2000)
    const resume = () => { if (!document.hidden) void sync() }
    document.addEventListener('visibilitychange', resume)
    window.addEventListener('online', resume)
    void sync()
    return () => {
      controller.abort(); mutation.current?.abort(); stageTransition.current?.skipTransition(); stopRealtime(); chatBridge?.onLive(false); window.clearInterval(interval)
      document.removeEventListener('visibilitychange', resume); window.removeEventListener('online', resume)
    }
  }, [session, apiBaseUrl, onPlayAgain, remember, serverNow, hasRestarted, chatBridge, applyLatest])

  async function submit(action: string, fields: Partial<EndgameCommand> = {}) {
    const chainId = state?.chain?.chain_id ?? state?.chains?.[0]?.chain_id
    if (!state || !chainId || mutation.current) return false
    const controller = new AbortController()
    mutation.current = controller
    setBusy(true); setActionError(null)
    try {
      const latest = await new GameApi(session, apiBaseUrl).endgameAction(action, {
        chain_id: chainId, expected_stage: state.stage, ...fields,
      }, AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]))
      if (controller.signal.aborted) return false
      if (remember(latest)) applyLatest(latest)
      return true
    } catch (cause) {
      if (!controller.signal.aborted) {
        setActionError({ message: cause instanceof Error ? cause.message : 'Submission failed. Please retry.',
          stage: state.stage, index: state.chain_index })
        if (cause instanceof GameApiError && cause.status === 409) refresh.current()
      }
      return false
    } finally {
      if (mutation.current === controller) { mutation.current = null; setBusy(false) }
    }
  }

  async function handlePlayAgain() {
    if (mutation.current) return
    const controller = new AbortController()
    mutation.current = controller
    setBusy(true); setError('')
    try {
      await new GameApi(session, apiBaseUrl).playAgain(AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]))
      if (!controller.signal.aborted) { restarted.current = true; setHasRestarted(true); setState(null); onPlayAgain?.() }
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not reset room.')
    } finally {
      if (mutation.current === controller) { mutation.current = null; setBusy(false) }
    }
  }

  const currentStage = state ? (state.stage ?? (state as unknown as { endgame?: { stage?: EndgameState['stage'] } }).endgame?.stage ?? state.room.status) : null

  useEffect(() => {
    const prev = previousStage.current
    previousStage.current = currentStage
    if (prev === 'listening' && currentStage === 'guessing') {
      setGuessingTransition(value => value + 1)
    }
  }, [currentStage])

  useEffect(() => {
    if (!guessingTransition) return
    const timer = window.setTimeout(() => setGuessingTransition(0), 3100)
    return () => window.clearTimeout(timer)
  }, [guessingTransition])

  if (!state) return <main className="ending-shell">{hasRestarted
    ? <p role="status">Match restarted. Return to the room to play again.</p>
    : error ? null : <LoadingStatus>Setting the stage…</LoadingStatus>}
    {hasRestarted && onExit && <button className="arcade-primary" onClick={onExit}>Back to rooms →</button>}
    {error && <div className="ending-panel" role="alert">
      <h2>Game ended</h2>
      <p>{error}</p>
      <div className="ending-actions">
        <button className="arcade-secondary" onClick={() => refresh.current()}>Retry connection</button>
        {onExit && <button className="arcade-primary" onClick={onExit}>Back to rooms →</button>}
      </div>
    </div>}</main>

  const stage = currentStage!
  // The prompt arrives with the finale of the shared musical reveal.
  const evolving = Boolean(state.reveal) && stage === 'prompt_reveal' && !state.chain?.original_prompt
  const endedEarly = Boolean(state.ended_early || state.room.ended_early)
  const abandonReason = state.abandon_reason ?? state.room.abandon_reason
  const isHost = Boolean(state.room.players.find(player => player.player_id === session.player_id)?.is_host)
  const visibleError = (actionError && actionError.stage === stage && actionError.index === state.chain_index ? actionError.message : '') || error
  const inShow = stage === 'finished' && !endedEarly && awardsSlide !== null && awardsSlide < state.awards_show!.slides
  // Leaving the show early only counts for this run. A replay is for everyone.
  if (showSkipped && !inShow) setShowSkipped(false)
  const controlShow = (slide: number, auto: boolean) => void submit('awards', { slide, auto })
  if (inShow && !showSkipped) return <AwardsShow state={state} slide={awardsSlide} isHost={isHost} busy={busy} error={visibleError} now={serverNow}
    control={controlShow} onSkip={() => setShowSkipped(true)} />
  const withSidebar = stage !== 'finished' || endedEarly
  const [noticeTitle, noticeNext] = stageNotices[stage as EndingStage] ?? ['Updating match state', '']
  return <main className={`ending-shell ending-${stage}${withSidebar ? ' gameplay-with-sidebar' : ''}${guessingTransition ? ' is-transitioning-guessing' : ''}`}>
    <div className="gameplay-with-sidebar-main">
    {guessingTransition > 0 && <div className="ending-phase-curtain" key={`curtain-${guessingTransition}`} aria-hidden="true">
      <div className="ending-phase-curtain-card">
        <span className="ending-kicker">ROUND STAGE</span>
        <strong>Guessing begins</strong>
      </div>
    </div>}
    <header className="ending-heading">
      <div className="ending-heading-row"><div><div className="ending-eyebrow"><span>{stage === 'finished' ? (endedEarly ? 'MATCH STOPPED' : 'EVERY NOTE LED HERE') : `TRACK ${String(state.chain_index + 1).padStart(2, '0')} / ${String(state.chain_count).padStart(2, '0')}`}</span>
        <span className="ending-sync" role="status">● {error ? 'Disconnected · retrying' : connected ? 'Connected' : connectionStatus} · Room {session.session_code}</span></div>
      <h1 key={`${stage}:${evolving}`} className="ending-stage-title" tabIndex={-1}>{endedEarly && stage === 'finished' ? (abandonReason === 'not_enough_players' ? 'Game Abandoned' : 'Game Ended Early') : evolving ? 'One loop, many hands.' : (stageTitles[stage as EndingStage] ?? 'Game ended')}</h1></div>
        {stage !== 'finished' && <ol className="ending-steps" aria-label="Track stages">
        {(['listening', 'guessing', 'guess_reveal', 'prompt_reveal', 'voting'] as const).map((stepStage, index) =>
          <li key={stepStage} aria-current={stage === stepStage ? 'step' : undefined}>
            <span>{index + 1}</span>{['Listen', 'Guess', 'Theories', 'Reveal', 'Vote'][index]}</li>)}
        </ol>}
        {stage !== 'finished' ? <GameTimer session={session} room={state.room} apiBaseUrl={apiBaseUrl} now={gameNow}
          label="Time left in this stage" warn={stage === 'guessing' || stage === 'voting'} onState={requestState} />
          : !endedEarly && <div className="ending-actions">
            {isHost && state.awards_show && <button className="arcade-secondary" disabled={busy} onClick={() => controlShow(0, false)}>↻ Replay awards</button>}
            {onExit && <button className="arcade-secondary" onClick={onExit}>Back to rooms</button>}
            {isHost && <button className="arcade-primary" disabled={busy} onClick={() => void handlePlayAgain()}>Play again →</button>}
          </div>}
      </div>
      {withSidebar && <PhaseNotice key={`${state.chain_index}:${stage}:${state.room.round_deadline}`} title={evolving ? 'The musical evolution is playing' : noticeTitle}
        next={evolving ? 'The original prompt comes last' : noticeNext} deadline={state.room.round_deadline} paused={Boolean(state.room.paused_at)} now={gameNow} />}
    </header>
    {visibleError && <div className="ending-error" role="alert">{visibleError}
      <button className="arcade-secondary" onClick={() => refresh.current()}>Retry connection</button></div>}
    {stage === 'finished' ? (
      endedEarly ? (
        <section className="ending-panel" role="status">
          <span className="ending-kicker">{abandonReason === 'not_enough_players' ? 'NOT ENOUGH PLAYERS' : 'ENDED BY HOST'}</span>
          <h2>{abandonReason === 'not_enough_players' ? 'This match was abandoned.' : 'The host ended this match early.'}</h2>
          <p>{abandonReason === 'not_enough_players'
            ? 'A match needs at least 3 players to continue. Return to the lobby to invite more players or go back to rooms.'
            : 'All players have been moved out of the active round.'}</p>
          <div className="ending-actions">
            {isHost && <button className="arcade-primary" type="button" disabled={busy} onClick={() => void handlePlayAgain()}>Play again →</button>}
            {onExit && <button className="arcade-secondary" type="button" onClick={onExit}>Back to rooms</button>}
          </div>
        </section>
      ) : (
        <Awards state={state} session={session} apiBaseUrl={apiBaseUrl} />
      )
    ) : state.chain &&
      <TrackCeremony key={`${state.match_id ?? session.session_code}:${state.chain.chain_id}`} state={state} session={session} apiBaseUrl={apiBaseUrl} busy={busy} submit={submit} refresh={requestState}
        serverNow={gameNow} audioPreferences={audioPreferences} onAudioPreferences={setAudioPreferences} />}
    </div>
    {withSidebar && <PlayerStatusSidebar
      session={session}
      room={state.room}
      apiBaseUrl={apiBaseUrl}
      onState={() => refresh.current()}
      onExit={onExit}
    />}
  </main>
}

type Submit = (action: string, fields?: Partial<EndgameCommand>) => Promise<boolean>

function TrackCeremony({ state, session, apiBaseUrl, busy, submit, refresh, serverNow, audioPreferences, onAudioPreferences }: {
  state: EndgameState; session: PlayerSession; apiBaseUrl?: string; busy: boolean; submit: Submit; refresh: () => void
  serverNow: () => number; audioPreferences: AudioPreferences; onAudioPreferences: (preferences: AudioPreferences) => void
}) {
  const chain = state.chain!
  const me = state.room.players.find(player => player.player_id === session.player_id)
  const paused = Boolean(state.room.paused_at)
  const showPrompt = state.stage === 'prompt_reveal' || state.stage === 'voting'
  const credit = state.room.game_mode === 'ai_secret' ? promptAuthor(state, chain)
    : chain.prompt_automatically_generated ? 'Automatic fallback prompt' : `Dreamed up by ${playerName(state, chain.prompt_creator_id)}`

  if (state.reveal && state.stage === 'prompt_reveal') return <RevealTheatre state={state} session={session} apiBaseUrl={apiBaseUrl} busy={busy} submit={submit}
    serverNow={serverNow} paused={paused} audioPreferences={audioPreferences} onAudioPreferences={onAudioPreferences} refresh={refresh}
    promptCredit={credit} />

  return <>
    {showPrompt && <section className="ending-prompt prompt-card" key={chain.chain_id} aria-label="Original prompt">
      <span className="prompt-card-label">THE ORIGINAL PROMPT</span>
      <h2 className="prompt-card-quote">“{chain.original_prompt}”</h2>
      <p>{credit}</p>
    </section>}
    <div className={`ending-track-layout ${state.stage === 'listening' ? 'is-listening' : ''}`}>
      <div>
        {showPrompt ? <ChainExplorer state={state} chain={chain} session={session} apiBaseUrl={apiBaseUrl} compact
          serverNow={serverNow} audioPreferences={audioPreferences} onAudioPreferences={onAudioPreferences} />
          : <CompositionPlayer pattern={chain.pattern} session={session} chainId={chain.chain_id} apiBaseUrl={apiBaseUrl}
            matchId={state.match_id} serverNow={serverNow} audioPreferences={audioPreferences} onAudioPreferences={onAudioPreferences}
            sharedStart={state.stage === 'listening' && !paused ? state.playback_started_at : null}
            sharedEnd={state.stage === 'listening' ? state.room.round_deadline : null} />}
        {state.stage === 'listening' && me?.is_host && <div className="ending-actions ending-listening-actions">
          {!state.playback_started_at && <button className="arcade-secondary" disabled={busy} onClick={() => void submit('play')}>▶ Play together</button>}
          <button className="arcade-primary" disabled={busy} onClick={() => void submit('advance')}>Start guessing →</button>
        </div>}
      </div>
      <div className="ending-participation">
        {state.stage === 'guessing' && <GuessForm key={chain.chain_id} state={state} busy={busy} submit={submit} />}
        {state.stage === 'guess_reveal' && <GuessCards state={state} />}
        {state.stage === 'prompt_reveal' && <GuessCards state={state} />}
        {state.stage === 'voting' && <><FavouriteVote state={state} busy={busy} submit={submit} /><MusicRating state={state} busy={busy} submit={submit} /></>}
      </div>
    </div>
  </>
}

function SubmissionProgress({ value, label }: { value?: Progress; label: string }) {
  return value && <div className="ending-progress"><span>{label}: {value.submitted} of {value.eligible} submitted</span>
    <progress max={Math.max(1, value.eligible)} value={value.eligible ? value.submitted : 1} aria-label={label} /></div>
}

function GuessForm({ state, busy, submit }: { state: EndgameState; busy: boolean; submit: Submit }) {
  const [text, setText] = useState('')
  const [pendingText, setPendingText] = useState<string | null>(null)
  const [accepted, setAccepted] = useState(false)
  const submitted = Boolean(state.my_guess) || accepted
  const role = state.chain?.known_prompt_role
  if (!state.can_guess) return <section className="ending-panel ending-known">
    {state.chain?.known_prompt ? <h2 aria-label="The prompt you already knew">
      <span>{role === 'author' ? 'This was your prompt' : role === 'composer' ? 'You composed the first version of' : 'You already know this prompt'}:</span>
      “{state.chain.known_prompt}”</h2> : <h2>You know this one</h2>}
    <p>You already knew this prompt. Join the voting when it opens.</p>
    <SubmissionProgress value={state.guess_progress} label="Guesses" />
  </section>
  return <section className="ending-panel">
    <h2>Your secret theory</h2>
    {submitted ? <div role="status"><p className="ending-saved">✓ Guess saved</p><blockquote>“{state.my_guess ?? pendingText}”</blockquote><p>Waiting for the other guesses…</p></div>
        : <form onSubmit={event => {
          event.preventDefault()
          const guess = pendingText ?? text.trim()
          setPendingText(guess)
          void submit('guess', { text: guess }).then(ok => { if (ok) setAccepted(true) })
        }}>
          <label htmlFor="ending-guess">What was the original inspiration?</label>
          <textarea id="ending-guess" value={pendingText ?? text} onChange={event => setText(event.target.value)}
            disabled={busy || pendingText !== null} maxLength={500} required rows={4} placeholder="An alien nightclub? A haunted disco?" />
          <small>{(pendingText ?? text).length} / 500 · Private until everyone is done</small>
          <button className="arcade-primary" disabled={busy || !(pendingText ?? text).trim()} type="submit">
            {busy ? 'Saving…' : pendingText ? 'Retry same guess' : 'Submit guess →'}</button>
        </form>}
    <SubmissionProgress value={state.guess_progress} label="Guesses" />
  </section>
}

function PlayerIdentity({ state, playerId }: { state: EndgameState; playerId: string }) {
  return <div className="ending-identity"><Avatar state={state} playerId={playerId} name={playerName(state, playerId)} />
    <strong>{playerName(state, playerId)}</strong></div>
}

function GuessCards({ state, selected, choose, disabled = false }: {
  state: EndgameState; selected?: string | null; choose?: (id: string) => void; disabled?: boolean
}) {
  return <section aria-label="The room's guesses">
    <h2>{choose ? 'Pick your favourite guess' : 'The room’s theories'}</h2>
    {!state.guesses?.length && <p>No guesses this time. The music still gets its moment.</p>}
    <div className="ending-guess-grid">{state.guesses?.map(guess => {
      const own = !state.favourite_targets?.includes(guess.player_id)
      const content = <><PlayerIdentity state={state} playerId={guess.player_id} /><blockquote>“{guess.text}”</blockquote></>
      return <article key={guess.player_id} className={`ending-guess-card${selected === guess.player_id ? ' is-selected' : ''}${choose && own ? ' is-own' : ''}`}>
        {choose ? <button type="button" aria-pressed={selected === guess.player_id} disabled={disabled || own} onClick={() => choose(guess.player_id)}>
          {content}{own && <small>Your guess</small>}</button> : content}
        <GuessAIScore state={state} playerId={guess.player_id} />
      </article>
    })}</div>
  </section>
}

function FavouriteVote({ state, busy, submit }: { state: EndgameState; busy: boolean; submit: Submit }) {
  const [target, setTarget] = useState<string | null>(null)
  const [attempt, setAttempt] = useState<string | null>(null)
  const [accepted, setAccepted] = useState(false)
  const saved = Boolean(state.my_favourite) || accepted
  return <section className="ending-panel ending-favourite">
    <GuessCards state={state} selected={state.my_favourite ?? attempt ?? target} choose={setTarget} disabled={busy || saved || attempt !== null} />
    <div className="ending-vote-row">
      {!state.favourite_targets?.length ? <p role="status">Favourite vote unavailable — no other guess to choose.</p>
        : saved ? <p className="ending-saved" role="status">✓ Favourite guess saved</p>
          : <button className="arcade-primary" disabled={busy || !(attempt ?? target)} onClick={() => {
            const choice = attempt ?? target!
            setAttempt(choice)
            void submit('favourite', { target_player_id: choice }).then(ok => { if (ok) setAccepted(true) })
          }}>{busy ? 'Saving…' : attempt ? 'Retry favourite vote' : 'Submit favourite guess'}</button>}
      <SubmissionCount value={state.voting_progress?.favourites} />
    </div>
  </section>
}

function MusicRating({ state, busy, submit }: { state: EndgameState; busy: boolean; submit: Submit }) {
  const [stars, setStars] = useState(0)
  const [attempt, setAttempt] = useState<number | null>(null)
  const [accepted, setAccepted] = useState(false)
  const saved = Boolean(state.my_rating) || accepted
  const value = state.my_rating ?? attempt ?? stars
  return <section className="ending-panel ending-rating">
    <h2>Rate the music</h2>
    <div className="ending-vote-row">
      <div className="ending-stars" role="group" aria-label="Composition star rating">{[1, 2, 3, 4, 5].map(star => <button
        type="button" key={star} aria-label={`${star} ${star === 1 ? 'star' : 'stars'}`} aria-pressed={value === star}
        disabled={busy || saved || attempt !== null} className={star <= value ? 'is-lit' : ''} onClick={() => setStars(star)}>★</button>)}</div>
      {saved ? <p className="ending-saved" role="status">✓ Composition rating saved</p>
        : <button className="arcade-primary" disabled={busy || !(attempt ?? stars)} onClick={() => {
          const rating = attempt ?? stars
          setAttempt(rating)
          void submit('rating', { rating }).then(ok => { if (ok) setAccepted(true) })
        }}>{busy ? 'Saving…' : attempt ? 'Retry composition rating' : 'Submit music rating'}</button>}
      <SubmissionCount value={state.voting_progress?.ratings} />
    </div>
  </section>
}

function SubmissionCount({ value }: { value?: Progress }) {
  return value && <span className="ending-muted">{value.submitted} of {value.eligible} in</span>
}

/** Awards on one side and the music on the other. */
function Awards({ state, session, apiBaseUrl }: { state: EndgameState; session: PlayerSession; apiBaseUrl?: string }) {
  const rankings = state.results?.best_tracks ?? []
  const fans = state.results?.fan_favourites ?? []
  const [selectedId, setSelectedId] = useState(rankings[0]?.chain_id)
  const selected = state.chains?.find(chain => chain.chain_id === selectedId)
  const podium = bestTracks(state)
  return <div className="ending-awards">
    <div className="ending-awards-side">
      <section className="ending-panel ending-best"><h2>{AWARD_COPY.track.name}</h2><p className="ending-muted">{AWARD_COPY.track.description}</p>
        {podium.length ? <div className="ending-podium">{podium.map(({ row, chain }) => <button key={row.chain_id} type="button"
          className={`ending-podium-place place-${row.rank}`} onClick={() => setSelectedId(row.chain_id)}>
          <span className="ending-place">#{row.rank}</span>
          {chain?.prompt_creator_id && <Avatar state={state} playerId={chain.prompt_creator_id} name={playerName(state, chain.prompt_creator_id)} />}
          <strong className="ending-podium-creator">{promptAuthor(state, chain)}</strong>
          <span className="ending-podium-prompt">“{chain?.original_prompt}”</span>
          <span className="ending-podium-rating">★ {row.average!.toFixed(2)}</span>
        </button>)}</div> : <p>No submitted ratings. Every track is still here to enjoy.</p>}
      </section>
      <div className="ending-award-pair">
        <section className="ending-panel ending-award is-fans" aria-label="Fan Favourite">
          <h2>{AWARD_COPY.fans.name}</h2><p className="ending-muted">{AWARD_COPY.fans.description}</p>
          {fanWinners(state).length ? <ol>{fans.map(row => <li key={row.player_id} className={row.rank === 1 ? 'is-winner' : ''}>
            <span className="ending-rank">#{row.rank}</span>
            <Avatar state={state} playerId={row.player_id} name={playerName(state, row.player_id)} />
            <strong>{playerName(state, row.player_id)}</strong>
            <span className="ending-award-value">{row.votes} {row.votes === 1 ? 'vote' : 'votes'}</span>
            {row.rank === 1 && row.most_popular_guess && <blockquote>“{row.most_popular_guess.text}”</blockquote>}
          </li>)}</ol> : <p>No favourite votes were submitted.</p>}
        </section>
        <MasterGuesser state={state} />
      </div>
      <PromptMatchPanel state={state} selectedId={selectedId} onSelect={setSelectedId} />
    </div>
    <section className="ending-listen" aria-label="Listen to every track">
      <h2>Listen again</h2>
      <div className="ending-track-picker" role="group" aria-label="Tracks">{rankings.map(row => {
        const chain = state.chains?.find(item => item.chain_id === row.chain_id)
        return <button key={row.chain_id} type="button" aria-pressed={selectedId === row.chain_id} onClick={() => setSelectedId(row.chain_id)}>
          <strong>{chain?.original_prompt}</strong>
          <span>{promptAuthor(state, chain)} · {row.average === null ? 'Unrated' : `★ ${row.average.toFixed(2)}`}</span></button>
      })}</div>
      <PromptMatchDetails row={state.results?.prompt_matching?.chains.find(row => row.chain_id === selectedId)} />
      {selected && <ChainExplorer key={selected.chain_id} state={state} chain={selected} session={session} apiBaseUrl={apiBaseUrl} />}
    </section>
  </div>
}

export default Endgame
