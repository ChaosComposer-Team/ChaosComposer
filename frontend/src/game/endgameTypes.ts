import type { SessionState } from './api'
import type { MusicalPattern } from '../sequencer/pattern'

export type EndingStage = 'listening' | 'guessing' | 'guess_reveal' | 'prompt_reveal' | 'voting' | 'finished'
export const endingStages: string[] = ['listening', 'guessing', 'guess_reveal', 'prompt_reveal', 'voting', 'finished']
export type EndgameCommand = {
  chain_id: string
  expected_stage: EndingStage
  text?: string
  target_player_id?: string
  rating?: number
}
export type MusicVersion = {
  version_id: string; round: number; player_id: string; player_name: string
  pattern: MusicalPattern; automatically_generated: boolean
}
export type RevealedChain = {
  chain_id: string; pattern: MusicalPattern
  original_prompt?: string; prompt_creator_id?: string
  prompt_automatically_generated?: boolean; versions?: MusicVersion[]
}
export type Progress = { submitted: number; eligible: number }
export type TrackRanking = {
  chain_id: string; rating_total: number; rating_count: number; average: number | null; rank: number | null
}
export type FanRanking = {
  player_id: string; votes: number; rank: number
  most_popular_guess: { chain_id: string; text: string; votes: number } | null
}

// AI integration: replace null with the agreed evaluation contract in both
// project_ending/calculate_results and these types. Human awards stay separate.
export type EndgameState = {
  room: SessionState; stage: EndingStage; chain_index: number; chain_count: number
  chain?: RevealedChain; chains?: RevealedChain[]
  can_guess?: boolean; my_guess?: string | null; my_favourite?: string | null; my_rating?: number | null
  guess_progress?: Progress; voting_progress?: { favourites: Progress; ratings: Progress }
  guesses?: { player_id: string; text: string }[]; favourite_targets?: string[]
  playback_started_at?: string | null
  ai_evaluation: null
  results?: { best_tracks: TrackRanking[]; fan_favourites: FanRanking[]; ai_evaluation: null }
}
