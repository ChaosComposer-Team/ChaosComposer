import { useCallback, useEffect, useRef, useState } from 'react'
import { LoadingStatus, PhaseNotice } from './PhaseStatus'
import { RoundTimer } from './RoundTimer'
import { connectLobbyRealtime } from '../lobby/realtime'
import type { ChatBridge } from '../lobby/chat'
import { GameApi, GameApiError } from './api'
import type { PlayerSession } from './api'
import type { EndgameCommand, EndgameState, Progress, RevealedChain } from './endgameTypes'
import CompositionPlayer from './CompositionPlayer'
import type { AudioPreferences } from './CompositionPlayer'
import { PlaybackClock } from './playbackClock'
import { ChainExplorer } from './reveal/ChainExplorer'
import { RevealTheatre } from './reveal/RevealTheatre'
import { ChainAIStatus, GuessAIScore, MasterGuesser } from './EndgameAI'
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
  const revision = useRef(-1)
  const restarted = useRef(false)
  const deadline = useRef(Infinity)
  const remember = useCallback((latest: EndgameState) => {
    if (restarted.current || latest.room.session_code !== session.session_code || latest.room.state_version < revision.current) return false
    revision.current = latest.room.state_version
    const parsedDeadline = Date.parse(latest.room.round_deadline ?? '')
    deadline.current = Number.isFinite(parsedDeadline) ? parsedDeadline : Infinity
    return true
  }, [session.session_code])
  const refresh = useRef<() => void>(() => {})
  const requestState = useCallback(() => refresh.current(), [])
  const mutation = useRef<AbortController | null>(null)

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
          setState(previous => previous && previous.room.state_version > latest.room.state_version ? previous : latest)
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
      controller.abort(); mutation.current?.abort(); stopRealtime(); chatBridge?.onLive(false); window.clearInterval(interval)
      document.removeEventListener('visibilitychange', resume); window.removeEventListener('online', resume)
    }
  }, [session, apiBaseUrl, onPlayAgain, remember, serverNow, hasRestarted, chatBridge])

  async function submit(action: string, fields: Partial<EndgameCommand> = {}) {
    if (!state?.chain || mutation.current) return false
    const controller = new AbortController()
    mutation.current = controller
    setBusy(true); setActionError(null)
    try {
      const latest = await new GameApi(session, apiBaseUrl).endgameAction(action, {
        chain_id: state.chain.chain_id, expected_stage: state.stage, ...fields,
      }, AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]))
      if (controller.signal.aborted) return false
      if (remember(latest)) setState(previous => previous && previous.room.state_version > latest.room.state_version ? previous : latest)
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
  return <main className={`ending-shell ending-${stage} gameplay-with-sidebar${guessingTransition ? ' is-transitioning-guessing' : ''}`}>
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
      <h1 key={`${stage}:${evolving}`} className="ending-stage-title" tabIndex={-1}>{endedEarly && stage === 'finished' ? (abandonReason === 'not_enough_players' ? 'Game Abandoned' : 'Game Ended Early') : evolving ? 'One loop, many hands.' : stageTitles[stage]}</h1></div>
        {stage !== 'finished' && <RoundTimer startedAt={state.room.round_started_at} deadline={state.room.round_deadline} now={serverNow}
          label="Time left in this stage" warn={stage === 'guessing' || stage === 'voting'} />}</div>
      {stage !== 'finished' && <ol className="ending-steps" aria-label="Track stages">
        {(['listening', 'guessing', 'guess_reveal', 'prompt_reveal', 'voting'] as const).map((stepStage, index) =>
          <li key={stepStage} aria-current={stage === stepStage ? 'step' : undefined}>
            <span>{index + 1}</span>{['Listen', 'Guess', 'Theories', 'Reveal', 'Vote'][index]}</li>)}
      </ol>}
    </header>
    {visibleError && <div className="ending-error" role="alert">{visibleError}
      <button className="arcade-secondary" onClick={() => refresh.current()}>Retry connection</button></div>}
    <PhaseNotice key={`${state.chain_index}:${stage}:${state.room.round_deadline}`} title={evolving ? 'The musical evolution is playing' : stageNotices[stage][0]}
      next={evolving ? 'The original prompt comes last' : stageNotices[stage][1]} deadline={state.room.round_deadline} now={serverNow} />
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
        <Awards
          state={state} session={session} apiBaseUrl={apiBaseUrl}
          isHost={isHost}
          busy={busy}
          onPlayAgain={() => void handlePlayAgain()}
          onExit={onExit}
        />
      )
    ) : state.chain &&
      <TrackCeremony key={`${state.match_id ?? session.session_code}:${state.chain.chain_id}`} state={state} session={session} apiBaseUrl={apiBaseUrl} busy={busy} submit={submit} refresh={requestState}
        serverNow={serverNow} audioPreferences={audioPreferences} onAudioPreferences={setAudioPreferences} />}
    </div>
    <PlayerStatusSidebar
      session={session}
      room={state.room}
      apiBaseUrl={apiBaseUrl}
      onState={() => refresh.current()}
      onExit={onExit}
    />
  </main>
}

function promptCredit(chain: RevealedChain | undefined, room: EndgameState['room']): string {
  // Secret challenges have no player author, and may be AI or ready-made.
  if (room.game_mode === 'ai_secret') return 'Secret challenge from the game'
  const owner = room.players.find(player => player.player_id === chain?.prompt_creator_id)?.name ?? 'Player'
  return `Prompt: ${owner}${chain?.prompt_automatically_generated ? ' · Automatic fallback' : ''}`
}

type Submit = (action: string, fields?: Partial<EndgameCommand>) => Promise<boolean>

function TrackCeremony({ state, session, apiBaseUrl, busy, submit, refresh, serverNow, audioPreferences, onAudioPreferences }: {
  state: EndgameState; session: PlayerSession; apiBaseUrl?: string; busy: boolean; submit: Submit; refresh: () => void
  serverNow: () => number; audioPreferences: AudioPreferences; onAudioPreferences: (preferences: AudioPreferences) => void
}) {
  const chain = state.chain!
  const me = state.room.players.find(player => player.player_id === session.player_id)
  const showPrompt = state.stage === 'prompt_reveal' || state.stage === 'voting'
  const owner = state.room.players.find(player => player.player_id === chain.prompt_creator_id)

  const credit = state.room.game_mode === 'ai_secret' ? promptCredit(chain, state.room)
    : chain.prompt_automatically_generated ? 'Automatic fallback prompt' : `Dreamed up by ${owner?.name ?? 'a room player'}`

  if (state.reveal && state.stage === 'prompt_reveal') return <RevealTheatre state={state} session={session} apiBaseUrl={apiBaseUrl} busy={busy} submit={submit}
    serverNow={serverNow} audioPreferences={audioPreferences} onAudioPreferences={onAudioPreferences} refresh={refresh}
    promptCredit={credit} />

  return <>
    {showPrompt && <section className="ending-prompt prompt-card" key={chain.chain_id} aria-label="Original prompt">
      <span className="prompt-card-label">THE ORIGINAL PROMPT</span>
      <h2 className="prompt-card-quote">“{chain.original_prompt}”</h2>
      <p>{credit}</p>
    </section>}
    <div className={`ending-track-layout ${state.stage === 'listening' ? 'is-listening' : ''}`}>
      <div>
        {showPrompt ? <ChainExplorer state={state} chain={chain} session={session} apiBaseUrl={apiBaseUrl}
          serverNow={serverNow} audioPreferences={audioPreferences} onAudioPreferences={onAudioPreferences} />
          : <CompositionPlayer pattern={chain.pattern} session={session} chainId={chain.chain_id} apiBaseUrl={apiBaseUrl}
            matchId={state.match_id} serverNow={serverNow} audioPreferences={audioPreferences} onAudioPreferences={onAudioPreferences}
            sharedStart={state.stage === 'listening' ? state.playback_started_at : null}
            sharedEnd={state.stage === 'listening' ? state.room.round_deadline : null} />}
        {state.stage === 'listening' && <section className="ending-listening-note">
          <p>One idea. A room full of remixes. What do you hear?</p>
          {me?.is_host ? <div className="ending-actions">
            {!state.playback_started_at && <button className="arcade-secondary" disabled={busy} onClick={() => void submit('play')}>▶ Play together</button>}
            <button className="arcade-primary" disabled={busy} onClick={() => void submit('advance')}>Start guessing →</button>
          </div> : <p className="ending-muted">The host will start guessing, or the room will advance automatically.</p>}
          <p className="ending-muted">Enable audio above to join shared playback. Replay whenever you like.</p>
        </section>}
      </div>
      <div className="ending-participation">
        {state.stage === 'guessing' && <GuessForm key={chain.chain_id} state={state} busy={busy} submit={submit} />}
        {state.stage === 'guess_reveal' && <><GuessCards state={state} /><p className="ending-muted">The original prompt is up next. Stay tuned…</p></>}
        {state.stage === 'prompt_reveal' && <><GuessCards state={state} /><p className="ending-muted">Voting opens together in a moment.</p></>}
        {state.stage === 'voting' && <Voting state={state} busy={busy} submit={submit} />}
        <ChainAIStatus state={state} />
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
  return <section className="ending-panel">
    <span className="ending-kicker">FOLLOW YOUR EARS</span><h2>Your secret theory</h2>
    {!state.can_guess ? <div>
      <p>You already knew this prompt. Join the voting when it opens.</p>
      {state.chain?.known_prompt && <blockquote aria-label="The prompt you already knew">“{state.chain.known_prompt}”</blockquote>}
    </div>
      : submitted ? <div role="status"><p className="ending-saved">✓ Guess saved</p><blockquote>“{state.my_guess ?? pendingText}”</blockquote><p>Waiting for the other guesses…</p></div>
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
  const index = state.room.players.findIndex(player => player.player_id === playerId)
  const player = state.room.players[index]
  return <div className="ending-identity"><span className={`arcade-player-avatar arcade-avatar-${Math.max(0, index) % 6}`} aria-hidden="true">{player?.name.charAt(0).toUpperCase()}</span>
    <strong>{player?.name ?? 'Player'}</strong></div>
}

function GuessCards({ state, selected, choose, disabled = false }: {
  state: EndgameState; selected?: string | null; choose?: (id: string) => void; disabled?: boolean
}) {
  return <section aria-label="The room's guesses">
    <h2>{choose ? 'Favourite guess' : 'The room’s theories'}</h2>
    {!state.guesses?.length && <p>No guesses this time. The music still gets its moment.</p>}
    <div className="ending-guess-grid">{state.guesses?.map(guess => {
      const content = <><PlayerIdentity state={state} playerId={guess.player_id} /><blockquote>“{guess.text}”</blockquote>
        <GuessAIScore state={state} playerId={guess.player_id} /></>
      return choose ? <button type="button" className={`ending-guess-card ${selected === guess.player_id ? 'is-selected' : ''}`}
        key={guess.player_id} aria-pressed={selected === guess.player_id}
        disabled={disabled || !state.favourite_targets?.includes(guess.player_id)} onClick={() => choose(guess.player_id)}>
        {content}{!state.favourite_targets?.includes(guess.player_id) && <small>Your guess</small>}</button>
        : <article className="ending-guess-card" key={guess.player_id}>{content}</article>
    })}</div>
  </section>
}

function Voting({ state, busy, submit }: { state: EndgameState; busy: boolean; submit: Submit }) {
  const [target, setTarget] = useState<string | null>(null)
  const [stars, setStars] = useState(0)
  const [favouriteAttempt, setFavouriteAttempt] = useState<string | null>(null)
  const [ratingAttempt, setRatingAttempt] = useState<number | null>(null)
  const [favouriteAccepted, setFavouriteAccepted] = useState(false)
  const [ratingAccepted, setRatingAccepted] = useState(false)
  const favouriteSaved = Boolean(state.my_favourite) || favouriteAccepted
  const ratingSaved = Boolean(state.my_rating) || ratingAccepted
  return <>
    <section className="ending-panel ending-favourite">
      <p className="ending-muted">The funniest, closest or most unexpected. Pick your favourite.</p>
      <GuessCards state={state} selected={state.my_favourite ?? favouriteAttempt ?? target} choose={setTarget}
        disabled={busy || favouriteSaved || favouriteAttempt !== null} />
      {!state.favourite_targets?.length ? <p role="status">Favourite vote unavailable — no other guess to choose.</p>
        : favouriteSaved ? <p className="ending-saved" role="status">✓ Favourite guess saved</p>
          : <button className="arcade-primary" disabled={busy || !(favouriteAttempt ?? target)} onClick={() => {
            const choice = favouriteAttempt ?? target!
            setFavouriteAttempt(choice)
            void submit('favourite', { target_player_id: choice }).then(ok => { if (ok) setFavouriteAccepted(true) })
          }}>{busy ? 'Saving…' : favouriteAttempt ? 'Retry favourite vote' : 'Submit favourite guess'}</button>}
      <SubmissionProgress value={state.voting_progress?.favourites} label="Favourite votes" />
    </section>
    <section className="ending-panel ending-rating">
      <span className="ending-kicker">A COLLECTIVE CREATION</span><h2>How does it sound?</h2>
      <p>Rate the music made by the whole chain.</p>
      <div className="ending-stars" role="group" aria-label="Composition star rating">{[1, 2, 3, 4, 5].map(value => <button
        type="button" key={value} aria-label={`${value} ${value === 1 ? 'star' : 'stars'}`}
        aria-pressed={(state.my_rating ?? ratingAttempt ?? stars) === value}
        disabled={busy || ratingSaved || ratingAttempt !== null}
        className={value <= (state.my_rating ?? ratingAttempt ?? stars) ? 'is-lit' : ''} onClick={() => setStars(value)}>★</button>)}</div>
      <p>{state.my_rating ?? ratingAttempt ?? stars ? `${state.my_rating ?? ratingAttempt ?? stars} of 5 stars selected` : 'Choose 1–5 stars'}</p>
      {ratingSaved ? <p className="ending-saved" role="status">✓ Composition rating saved</p>
        : <button className="arcade-primary" disabled={busy || !(ratingAttempt ?? stars)} onClick={() => {
          const rating = ratingAttempt ?? stars
          setRatingAttempt(rating)
          void submit('rating', { rating }).then(ok => { if (ok) setRatingAccepted(true) })
        }}>{busy ? 'Saving…' : ratingAttempt ? 'Retry composition rating' : 'Submit music rating'}</button>}
      <SubmissionProgress value={state.voting_progress?.ratings} label="Music ratings" />
      {ratingSaved && (favouriteSaved || !state.favourite_targets?.length) && <p role="status">All your votes are in. Waiting for the room…</p>}
    </section>
  </>
}

function Awards({ state, session, apiBaseUrl, isHost, busy, onPlayAgain, onExit }: {
  state: EndgameState; session: PlayerSession; apiBaseUrl?: string; isHost: boolean; busy: boolean; onPlayAgain: () => void; onExit?: () => void
}) {
  const rankings = state.results?.best_tracks ?? []
  const fans = state.results?.fan_favourites ?? []
  const [selectedId, setSelectedId] = useState(rankings[0]?.chain_id)
  const selected = state.chains?.find(chain => chain.chain_id === selectedId)
  const findChain = (cid: string): RevealedChain | undefined => state.chains?.find(chain => chain.chain_id === cid)
  const name = (id?: string) => state.room.players.find(player => player.player_id === id)?.name ?? 'Player'
  const podium = rankings.filter(row => row.rank !== null && row.rank <= 3)
  return <div className="ending-awards">
    <section className="ending-best"><span className="ending-kicker">THE ROOM HAS SPOKEN</span><h2>Best Track</h2>
      <p className="ending-muted">An award for the composition and everyone who shaped it.</p>
      {podium.length ? <div className="ending-podium">{podium.map(row => <button key={row.chain_id}
        className={`ending-podium-place place-${row.rank}`} onClick={() => setSelectedId(row.chain_id)}>
        <span className="ending-medal">{row.rank === 1 ? '♛' : '♫'}</span><span className="ending-place">#{row.rank}</span>
        <strong>“{findChain(row.chain_id)?.original_prompt}”</strong>
        <span>★ {row.average!.toFixed(2)} <small>· {row.rating_count} ratings</small></span>
        <span className="ending-podium-creator">{promptCredit(findChain(row.chain_id), state.room)}</span>
        <span>▶ Listen</span>
      </button>)}</div> : <p>No submitted ratings. Every track is still here to enjoy.</p>}
      {selected && <ChainExplorer key={selected.chain_id} state={state} chain={selected} session={session} apiBaseUrl={apiBaseUrl} finalLabel={selected.original_prompt} />}
      <h3>Every track, every contributor</h3>
      <div className="ending-track-rankings">{rankings.map(row => {
        const chain = findChain(row.chain_id)
        return <article key={row.chain_id} className="ending-track-row">
          <span className="ending-rank">{row.rank === null ? '—' : `#${row.rank}`}</span>
          <div><h3>{chain?.original_prompt}</h3><p>{promptCredit(chain, state.room)}</p>
            <p>Contributors: {[...new Set(chain?.versions?.map(version => version.player_name))].join(' → ')}</p></div>
          <div className="ending-track-score"><strong>{row.average === null ? 'Unrated' : `★ ${row.average.toFixed(2)}`}</strong><small>{row.rating_count} ratings</small></div>
          <button className="arcade-secondary" onClick={() => setSelectedId(row.chain_id)}>Listen<span className="ending-announcement"> to {chain?.original_prompt}</span></button>
        </article>
      })}</div>
    </section>
    <div className="ending-award-sidebar"><section className="ending-panel ending-fans"><span className="ending-kicker">CREATIVITY GETS AN ENCORE</span><h2>Fan Favourite</h2>
      {fans[0]?.votes ? <p className="ending-fan-winner">{fans.filter(row => row.rank === 1).map(row => name(row.player_id)).join(' & ')} {fans.filter(row => row.rank === 1).length > 1 ? 'take' : 'takes'} the spotlight!</p>
        : <p>No favourite votes were submitted.</p>}
      <ol>{fans.map(row => <li key={row.player_id}><span className="ending-rank">#{row.rank}</span><div>
        <PlayerIdentity state={state} playerId={row.player_id} /><p>{row.votes} favourite-guess {row.votes === 1 ? 'vote' : 'votes'}</p>
        {row.most_popular_guess && <blockquote>“{row.most_popular_guess.text}” <small>· {row.most_popular_guess.votes} {row.most_popular_guess.votes === 1 ? 'vote' : 'votes'}</small></blockquote>}
      </div></li>)}</ol>
    </section><MasterGuesser state={state} renderIdentity={id => <PlayerIdentity state={state} playerId={id} />} />
      {isHost && (
        <button className="arcade-primary" disabled={busy} onClick={onPlayAgain}>Play again</button>
      )}
      {onExit && <button className="arcade-primary" onClick={onExit}>Back to rooms →</button>}
    </div>
  </div>
}

export default Endgame
