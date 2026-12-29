import type { CSSProperties } from 'react'
import type { EndgameState, MatchAspect, MatchLimitation, PromptMatch } from './endgameTypes'
import { AWARD_COPY, playerName, promptAuthor } from './awards'
import { Avatar } from './reveal/Avatar'
import './prompt-match.css'

const ASPECTS: Record<MatchAspect['aspect'], string> = {
  pace: 'Pace', rhythm: 'Rhythm', melody: 'Melody', harmony: 'Harmony', texture: 'Instruments', feel: 'Overall feel',
}
const LIMITATIONS: Record<MatchLimitation, string> = {
  silent: 'The final loop is silent, so there is nothing to compare.',
  few_notes: 'The final loop has too few notes to compare.',
  recordings: 'Recordings in this loop were not assessed.',
  song: 'The prompt names a song or an artist. The AI only reads notes and cannot recognise songs.',
  open_prompt: 'Almost any loop would fit this prompt.',
  few_aspects: 'Only part of this prompt could be compared, so the score is less certain.',
}
// A rating above this is a match, so the award does not call it far away.
const FAR = 6
const NOTE = 'AI estimate from the written notes. The AI did not listen to the music.'

/** One bar of the sequencer. The lit steps show the score. */
function Meter({ score }: { score: number }) {
  return <span className="match-meter" aria-hidden="true">{Array.from({ length: 16 }, (_, step) =>
    <i key={step} className={step < Math.round(score / 6.25) ? 'is-lit' : ''} style={{ '--step': step } as CSSProperties} />)}</span>
}

function Score({ score }: { score: number }) {
  return <p className="match-score"><span className="match-number" style={{ '--score': score } as CSSProperties} aria-hidden="true" />
    <small aria-hidden="true">/ 100</small><span className="match-spoken">{score} out of 100</span></p>
}

function byFit(aspects: MatchAspect[]) {
  const ranked = [...aspects].sort((a, b) => b.fit - a.fit)
  return { best: ranked[0], worst: ranked[ranked.length - 1] }
}

export function PromptMatchSlide({ state }: { state: EndgameState }) {
  const matching = state.results?.prompt_matching
  const winners = matching?.chains.filter(row => row.status === 'ready' && matching.winner_ids.includes(row.chain_id)) ?? []
  const only = winners.length === 1 && winners[0].status === 'ready' ? winners[0] : null
  const { best, worst } = only ? byFit(only.aspects) : { best: null, worst: null }
  return <div className="show-card is-match">
    <div className="show-title"><h2>{AWARD_COPY.match.name}</h2><p>{AWARD_COPY.match.description}</p></div>
    <div className="show-reveal">{winners.length ? <div className="match-winners">{winners.map(row => {
      const chain = state.chains?.find(item => item.chain_id === row.chain_id)
      return row.status === 'ready' && <article key={row.chain_id} className="match-winner">
        <blockquote>“{chain?.original_prompt}”</blockquote>
        <p className="match-author">{chain?.prompt_creator_id &&
          <Avatar state={state} playerId={chain.prompt_creator_id} name={playerName(state, chain.prompt_creator_id)} />}{promptAuthor(state, chain)}</p>
        <div className="match-dial"><Score score={row.score} /><Meter score={row.score} /></div>
        {only && <p className="match-verdict">{row.verdict}</p>}
        {best && worst && <dl className="match-notes">
          <div><dt>Closest: {ASPECTS[best.aspect]}</dt><dd>{best.music_shows}</dd></div>
          {worst.fit <= FAR && worst.fit < best.fit && <div><dt>Furthest: {ASPECTS[worst.aspect]}</dt><dd>{worst.music_shows}</dd></div>}
        </dl>}
      </article>
    })}</div> : <p className="show-none">{matching?.status === 'pending' ? 'The AI is still reading the loops. Its scores will appear in the results.'
      : matching?.status === 'completed' ? 'No loop stayed close enough to its prompt. Chaos wins!' : 'The AI scores are not available this time.'}</p>}</div>
  </div>
}

function shortScore(row: PromptMatch) {
  return row.status === 'ready' ? `${row.score} / 100` : row.status === 'pending' ? 'Reading…' : row.status === 'unscored' ? 'No score' : 'Unavailable'
}

/** Every track with its estimate. Choosing one opens its evaluation next to the music. */
export function PromptMatchPanel({ state, selectedId, onSelect }: { state: EndgameState; selectedId?: string; onSelect: (chainId: string) => void }) {
  const matching = state.results?.prompt_matching
  if (!matching) return null
  const rows = [...matching.chains].sort((a, b) => (b.status === 'ready' ? b.score : -1) - (a.status === 'ready' ? a.score : -1))
  return <section className="ending-panel match-panel" aria-label={AWARD_COPY.match.name} aria-busy={matching.status === 'pending'}>
    <h2>{AWARD_COPY.match.name}</h2><p className="ending-muted">{AWARD_COPY.match.description}</p>
    <ul>{rows.map(row => <li key={row.chain_id}>
      <button type="button" aria-pressed={row.chain_id === selectedId} className={matching.winner_ids.includes(row.chain_id) ? 'is-winner' : ''}
        onClick={() => onSelect(row.chain_id)}>
        <span>“{state.chains?.find(chain => chain.chain_id === row.chain_id)?.original_prompt}”</span>
        <strong>{shortScore(row)}</strong>
        {row.status === 'ready' && <Meter score={row.score} />}
      </button></li>)}</ul>
  </section>
}

/** The full evaluation of one track. */
export function PromptMatchDetails({ row }: { row?: PromptMatch }) {
  if (!row) return null
  return <section className="ending-panel match-details" aria-label="How well it fits the prompt" aria-busy={row.status === 'pending'}>
    <h3>How well it fits the prompt</h3>
    {row.status === 'pending' && <p role="status">The AI is still reading this loop…</p>}
    {row.status === 'unavailable' && <p>There is no AI score for this track this time.</p>}
    {row.status === 'unscored' && <p>The AI gave no score.</p>}
    {row.status === 'ready' && <>
      <div className="match-summary"><div className="match-dial"><Score score={row.score} /><Meter score={row.score} /></div>
        <p className="match-verdict">{row.verdict}</p></div>
      <details><summary>Why this score</summary>
        <ul className="match-aspects">{row.aspects.map(item => <li key={item.aspect}>
          <strong>{ASPECTS[item.aspect]}</strong><span className="match-fit">{item.fit} / 10</span>
          <p><b>Prompt:</b> {item.wants}</p><p><b>Loop:</b> {item.music_shows}</p></li>)}</ul></details>
    </>}
    {row.status !== 'pending' && row.limitations?.map(name => <p key={name} className="match-limit">{LIMITATIONS[name]}</p>)}
    {row.status === 'ready' && <p className="ending-muted">{NOTE}</p>}
  </section>
}
