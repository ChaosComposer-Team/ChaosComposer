import { useEffect, useEffectEvent, useState } from 'react'
import type { ReactNode } from 'react'
import type { EndgameState } from './endgameTypes'
import { AWARD_COPY, bestTracks, fanWinners, masterWinners, playerName, promptAuthor } from './awards'
import { MasterMessage } from './EndgameAI'
import { PromptMatchSlide } from './PromptMatch'
import { Avatar } from './reveal/Avatar'
import './awards-show.css'

function Winners({ state, ids, children }: { state: EndgameState; ids: string[]; children: ReactNode }) {
  return <div className="show-winners">
    <div className="show-winner-names">{ids.map(id => <div key={id} className="show-winner">
      <Avatar state={state} playerId={id} name={playerName(state, id)} /><strong>{playerName(state, id)}</strong></div>)}</div>
    {children}
  </div>
}

function Opening({ state }: { state: EndgameState }) {
  const versions = state.chains?.flatMap(chain => chain.versions ?? []) ?? []
  const notes = state.chains?.flatMap(chain => chain.pattern.tracks).reduce((total, track) =>
    total + (track.notes?.length || track.steps.filter(Boolean).length), 0) ?? 0
  return <div className="show-card is-opening">
    <div className="show-title"><h2>That’s a wrap!</h2><p>{state.awards_show?.slides === 5 ? 'Four' : 'Three'} awards are coming up. First, look at what this room made.</p></div>
    <dl className="show-numbers">
      {[[state.chain_count, 'tracks'], [versions.length, 'versions'], [notes, 'notes in the final loops']].map(([value, label]) =>
        <div key={label}><dd>{value}</dd><dt>{label}</dt></div>)}
    </dl>
  </div>
}

function Card({ award, children }: { award: keyof typeof AWARD_COPY; children: ReactNode }) {
  return <div className={`show-card is-${award}`}>
    <div className="show-title"><h2>{AWARD_COPY[award].name}</h2><p>{AWARD_COPY[award].description}</p></div>
    <div className="show-reveal">{children}</div>
  </div>
}

function FanFavourite({ state }: { state: EndgameState }) {
  const winners = fanWinners(state)
  const guess = winners.length === 1 ? winners[0].most_popular_guess : null
  return <Card award="fans">{winners.length ? <Winners state={state} ids={winners.map(row => row.player_id)}>
    <p className="show-score">{winners[0].votes} {winners[0].votes === 1 ? 'vote' : 'votes'}{winners.length > 1 && ' each'}</p>
    {guess && <blockquote>“{guess.text}”</blockquote>}
  </Winners> : <p className="show-none">Nobody voted for a guess this time.</p>}</Card>
}

function MasterGuesserSlide({ state }: { state: EndgameState }) {
  const winners = masterWinners(state)
  return <Card award="master">{winners.length ? <Winners state={state} ids={winners.map(row => row.player_id)}>
    <p className="show-score">{winners[0].average_similarity?.toFixed(1)}% match</p>
  </Winners> : <p className="show-none"><MasterMessage state={state} /></p>}</Card>
}

function BestTrack({ state }: { state: EndgameState }) {
  const podium = bestTracks(state)
  return <Card award="track">{podium.length ? <ol className="show-podium">{podium.map(({ row, chain }) =>
    <li key={row.chain_id} className={`place-${row.rank}`}>
      <span className="show-place">#{row.rank}</span>
      <div className="show-winner">{chain?.prompt_creator_id &&
        <Avatar state={state} playerId={chain.prompt_creator_id} name={playerName(state, chain.prompt_creator_id)} />}
        <strong>{promptAuthor(state, chain)}</strong></div>
      <blockquote>“{chain?.original_prompt}”</blockquote>
      <span className="show-score">★ {row.average!.toFixed(1)}</span>
    </li>)}</ol> : <p className="show-none">No track was rated this time.</p>}</Card>
}

type SlideEntry = { name: string; Slide: (props: { state: EndgameState }) => ReactNode }
const SLIDES: SlideEntry[] = [
  { name: 'Opening', Slide: Opening }, { name: AWARD_COPY.fans.name, Slide: FanFavourite },
  { name: AWARD_COPY.master.name, Slide: MasterGuesserSlide }, { name: AWARD_COPY.track.name, Slide: BestTrack },
]
// Only in games with AI prompt matching. The server then counts five slides.
const WITH_MATCH: SlideEntry[] = SLIDES.toSpliced(3, 0, { name: AWARD_COPY.match.name, Slide: PromptMatchSlide })

/** Full-screen awards for the whole room, one card at a time. The host sets the pace. */
export function AwardsShow({ state, slide, isHost, busy, error, now, control, onSkip }: {
  state: EndgameState; slide: number; isHost: boolean; busy: boolean; error?: string; now: () => number
  control: (slide: number, auto: boolean) => void; onSkip: () => void
}) {
  const show = state.awards_show!
  const last = show.slides - 1
  const slides = (show.slides === WITH_MATCH.length ? WITH_MATCH : SLIDES).slice(0, show.slides)
  // Joining in the middle of an automatic slide continues its progress bar.
  const [mountedAt] = useState(now)
  const passed = Math.max(0, mountedAt - Date.parse(show.started_at)) / 1000 - (slide - show.slide) * show.seconds
  const onKey = useEffectEvent((event: KeyboardEvent) => {
    if (!isHost || busy || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    if (event.target instanceof Element && event.target.closest('input, textarea, select')) return
    if (event.key === 'ArrowRight') control(slide + 1, show.auto)
    else if (event.key === 'ArrowLeft' && slide > 0) control(slide - 1, show.auto)
  })
  useEffect(() => {
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  return <main className="awards-show" aria-label="The Chaos Awards">
    <h1 className="ending-announcement">The Chaos Awards</h1>
    <ol className="show-progress" aria-label="Awards">{slides.map(({ name }, index) =>
      <li key={name} aria-label={name} aria-current={index === slide ? 'step' : undefined}
        className={index < slide || (index === slide && !show.auto) ? 'is-full' : ''}>
        {index === slide && show.auto && <i key={`${show.started_at}:${slide}`}
          style={{ animationDuration: `${show.seconds}s`, animationDelay: `${-Math.min(show.seconds, Math.max(0, passed))}s` }} />}</li>)}</ol>
    <div className="show-window">
      <div className="show-strip" aria-live="polite" style={{ transform: `translateX(${-100 * slide}%)` }}>{slides.map(({ name, Slide }, index) =>
        // Later winners stay out of the page until the room gets there.
        <section key={name} aria-label={name} aria-hidden={index !== slide} inert={index !== slide}>
          {index <= slide && <Slide state={state} />}</section>)}</div>
    </div>
    <footer className="show-controls">
      {isHost ? <>
        <button type="button" className="arcade-secondary" disabled={busy || slide === 0} onClick={() => control(slide - 1, show.auto)}>← Back</button>
        <button type="button" className="arcade-secondary" aria-pressed={show.auto} disabled={busy} onClick={() => control(slide, !show.auto)}>
          {show.auto ? 'Ⅱ Stop autoplay' : '▶ Autoplay'}</button>
        <button type="button" className="arcade-primary" disabled={busy} onClick={() => control(slide + 1, show.auto)}>
          {slide === last ? 'Final results →' : slide === 0 ? 'First award →' : 'Next award →'}</button>
        {slide < last && <button type="button" className="show-skip" disabled={busy} onClick={() => control(show.slides, false)}>Skip to results</button>}
      </> : <><span>{show.auto ? 'Sit back and enjoy' : 'The host reveals the next award'}</span>
        <button type="button" className="show-skip" onClick={onSkip}>Skip to results</button></>}
      {error && <p role="alert">{error}</p>}
    </footer>
  </main>
}
