import { useLayoutEffect, useState } from 'react'
import type { AwardsShowState, EndgameState, RevealedChain } from './endgameTypes'

export const AWARD_COPY = {
  track: { name: 'Best Track', description: 'The track with the highest star rating from the room.' },
  fans: { name: 'Fan Favourite', description: 'The player whose guesses got the most votes.' },
  master: { name: 'Master Guesser', description: 'The player whose guesses came closest to the real prompts, scored by AI.' },
  match: { name: 'True to the Prompt', description: 'The loop that fits its original prompt best. An AI read the notes and estimated it.' },
} as const

export function playerName(state: EndgameState, id?: string | null): string {
  return state.room.players.find(player => player.player_id === id)?.name ?? 'Player'
}

/** Secret challenges have no player author, and may be AI or ready-made. */
export function promptAuthor(state: EndgameState, chain?: RevealedChain): string {
  return state.room.game_mode === 'ai_secret' ? 'Secret challenge from the game' : playerName(state, chain?.prompt_creator_id)
}

export function bestTracks(state: EndgameState) {
  return (state.results?.best_tracks ?? []).filter(row => row.rank !== null && row.rank <= 3)
    .map(row => ({ row, chain: state.chains?.find(chain => chain.chain_id === row.chain_id) }))
}

export function fanWinners(state: EndgameState) {
  return (state.results?.fan_favourites ?? []).filter(row => row.rank === 1 && row.votes > 0)
}

export function masterWinners(state: EndgameState) {
  const evaluation = state.results?.ai_evaluation
  if (evaluation?.status !== 'completed') return []
  return evaluation.rankings.filter(row => evaluation.winner_ids.includes(row.player_id))
}

/** The slide that every browser shows now. The number of slides means that the show is over. */
export function slideAt(show: AwardsShowState, now: number): number {
  if (!show.auto) return Math.min(show.slide, show.slides)
  const passed = Math.max(0, now - Date.parse(show.started_at)) / 1000
  return Math.min(show.slides, show.slide + Math.floor(passed / show.seconds))
}

export function useAwardsSlide(show: AwardsShowState | undefined, now: () => number): number | null {
  const [time, setTime] = useState(now)
  const auto = Boolean(show?.auto)
  // Before painting, so that a refresh never flashes an earlier award.
  useLayoutEffect(() => {
    if (!auto) return
    const update = () => setTime(now())
    update()
    const timer = window.setInterval(update, 200)
    return () => window.clearInterval(timer)
  }, [auto, show?.started_at, now])
  return show ? slideAt(show, time) : null
}
