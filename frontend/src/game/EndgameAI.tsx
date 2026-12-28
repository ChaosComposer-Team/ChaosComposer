import type { EndgameState } from './endgameTypes'
import { AWARD_COPY, masterWinners, playerName } from './awards'
import { Avatar } from './reveal/Avatar'

/** The AI score of one guess. The reasoning stays folded until someone asks for it. */
export function GuessAIScore({ state, playerId }: { state: EndgameState; playerId: string }) {
  if (state.stage !== 'prompt_reveal' && state.stage !== 'voting') return null
  const evaluation = state.ai_evaluation
  if (evaluation?.status === 'pending' || evaluation?.status === 'processing') return <p className="ending-ai-score" role="status">AI is scoring…</p>
  if (evaluation?.status === 'failed' || evaluation?.status === 'unavailable') return <p className="ending-ai-score">No AI score</p>
  const result = evaluation?.status === 'completed' && evaluation.results.find(row => row.player_id === playerId)
  if (!result) return null
  return <div className="ending-ai-score">
    <strong>{result.score.toFixed(1)}%</strong> <span>{result.classification.replaceAll('_', ' ')}</span>
    {result.explanation && <details><summary>Why this score?</summary><p>{result.explanation}</p></details>}
  </div>
}

export function MasterMessage({ state }: { state: EndgameState }) {
  const status = state.results?.ai_evaluation?.status ?? 'not_requested'
  return status === 'pending' ? 'AI is still scoring the guesses…'
    : status === 'partial' ? 'Partial results — no winner declared.'
      : status === 'unavailable' ? 'AI results unavailable.'
        : status === 'not_requested' ? 'AI evaluation not requested.' : 'No qualifying Master Guesser this match.'
}

export function MasterGuesser({ state }: { state: EndgameState }) {
  const evaluation = state.results?.ai_evaluation
  const winners = masterWinners(state)
  return <section className="ending-panel ending-award is-master" aria-label="Master Guesser" aria-busy={evaluation?.status === 'pending'}>
    <h2>{AWARD_COPY.master.name}</h2><p className="ending-muted">{AWARD_COPY.master.description}</p>
    {!winners.length && <p role="status"><MasterMessage state={state} /></p>}
    {Boolean(evaluation?.rankings.length) && <ol>{evaluation?.rankings.map(row => <li key={row.player_id} className={row.rank === 1 && winners.length ? 'is-winner' : ''}>
      <span className="ending-rank">{row.rank === null ? '—' : `#${row.rank}`}</span>
      <Avatar state={state} playerId={row.player_id} name={playerName(state, row.player_id)} />
      <strong>{playerName(state, row.player_id)}</strong>
      <span className="ending-award-value">{row.average_similarity === null ? 'Not scored' : `${row.average_similarity.toFixed(1)}%`}
        {!row.award_eligible && <small>{row.eligible_chains ? 'Missed a guess' : 'Nothing to guess'}</small>}</span>
    </li>)}</ol>}
  </section>
}
