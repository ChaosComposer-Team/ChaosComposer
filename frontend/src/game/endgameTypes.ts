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
  original_prompt?: string; prompt_creator_id?: string; known_prompt?: string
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

export type AIStatus = 'not_requested' | 'pending' | 'processing' | 'completed' | 'failed' | 'unavailable'
export type GuessEvaluation = {
  player_id: string; guess: string; score: number
  classification: 'exact_match' | 'very_close' | 'related' | 'weakly_related' | 'unrelated'
  evaluation_method: 'exact_match' | 'song_match' | 'embedding_cosine'
  raw_similarity: number | null; rank: number; explanation: string
}
export type ChainAIEvaluation = {
  status: AIStatus; scoring_version: string | null; results: GuessEvaluation[]
}
export type MasterGuesserResult = {
  status: 'not_requested' | 'pending' | 'completed' | 'partial' | 'unavailable'
  winner_ids: string[]
  rankings: {
    player_id: string; average_similarity: number | null; rank: number | null
    evaluated_guesses: number; submitted_guesses: number; eligible_chains: number; award_eligible: boolean
  }[]
}

// Null is retained for pre-reveal privacy and compatibility with older servers.
export type EndgameState = {
  match_id?: string; server_time?: string; server_received_at?: string
  room: SessionState; stage: EndingStage; chain_index: number; chain_count: number
  chain?: RevealedChain; chains?: RevealedChain[]
  can_guess?: boolean; my_guess?: string | null; my_favourite?: string | null; my_rating?: number | null
  guess_progress?: Progress; voting_progress?: { favourites: Progress; ratings: Progress }
  guesses?: { player_id: string; text: string }[]; favourite_targets?: string[]
  playback_started_at?: string | null
  ai_evaluation: ChainAIEvaluation | null
  ended_early?: boolean
  abandon_reason?: string | null
  results?: { best_tracks: TrackRanking[]; fan_favourites: FanRanking[]; ai_evaluation: MasterGuesserResult | null }
}
