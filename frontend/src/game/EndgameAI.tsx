import type { ReactNode } from 'react'
import type { EndgameState } from './endgameTypes'

function revealed(state: EndgameState) {
  return state.stage === 'prompt_reveal' || state.stage === 'voting'
}

export function GuessAIScore({ state, playerId }: { state: EndgameState; playerId: string }) {
  if (!revealed(state) || state.ai_evaluation?.status !== 'completed') return null
  const result = state.ai_evaluation.results.find(row => row.player_id === playerId)
  if (!result) return <p className="ending-muted">AI score unavailable.</p>
  return <div className="ending-ai-score">
    <strong>AI similarity score: {result.score.toFixed(1)}%</strong>
    <span>{result.classification.replaceAll('_', ' ')}</span>
    {result.explanation && <p>{result.explanation}</p>}
  </div>
}

export function ChainAIStatus({ state }: { state: EndgameState }) {
  if (!revealed(state)) return null
  const evaluation = state.ai_evaluation
  const status = evaluation?.status ?? 'not_requested'
  const waiting = status === 'pending' || status === 'processing'
  const message = waiting ? 'AI similarity scores are processing…'
    : status === 'completed' ? evaluation?.results.length ? 'Text similarity scores, not probabilities of correctness.' : 'No eligible guesses to evaluate.'
      : status === 'not_requested' ? 'AI evaluation not requested.' : 'AI evaluation unavailable. Voting stays open.'
  return <aside className="ending-ai" aria-label="AI guess evaluation" aria-busy={waiting}>
    <span aria-hidden="true">✧</span><div><strong>AI guess evaluation</strong><p role="status">{message}</p></div>
  </aside>
}

export function MasterGuesser({ state, renderIdentity }: { state: EndgameState; renderIdentity: (id: string) => ReactNode }) {
  if (state.stage !== 'finished') return null
  const evaluation = state.results?.ai_evaluation
  const status = evaluation?.status ?? 'not_requested'
  const names = evaluation?.winner_ids.map(id => state.room.players.find(player => player.player_id === id)?.name ?? 'Player') ?? []
  const message = status === 'pending' ? 'AI rankings are processing…'
    : status === 'partial' ? 'Partial results — no winner declared.'
      : status === 'unavailable' ? 'AI results unavailable.'
        : status === 'not_requested' ? 'AI evaluation not requested.'
          : names.length ? `${names.join(' & ')} ${names.length > 1 ? 'share' : 'wins'} Master Guesser!` : 'No qualifying Master Guesser this match.'
  return <section className="ending-panel ending-master" aria-label="Master Guesser" aria-busy={status === 'pending'}>
    <span className="ending-kicker">AI EVALUATED</span><h2>Master Guesser</h2>
    <p role="status">{message}</p>
    {Boolean(evaluation?.rankings.length) && <ol>{evaluation?.rankings.map(row => <li key={row.player_id}>
      <span className="ending-rank">{row.rank === null ? '—' : `#${row.rank}`}</span><div>
        {renderIdentity(row.player_id)}
        <p>{row.average_similarity === null ? 'Not evaluated' : `AI similarity score: ${row.average_similarity.toFixed(2)}%`}</p>
        <small>{row.evaluated_guesses} evaluated · {row.eligible_chains} eligible chains</small>
        {!row.award_eligible && <p className="ending-muted">{row.eligible_chains ? 'Incomplete participation' : 'No eligible chains'}</p>}
        {row.award_eligible && row.evaluated_guesses < row.eligible_chains && <p className="ending-muted">Awaiting evaluations</p>}
      </div>
    </li>)}</ol>}
  </section>
}
