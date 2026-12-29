import type { SessionState } from './api'
import type { Instrument, MusicalPattern } from '../sequencer/pattern'

export type EndingStage = 'listening' | 'guessing' | 'guess_reveal' | 'prompt_reveal' | 'voting' | 'finished'
export const endingStages: string[] = ['listening', 'guessing', 'guess_reveal', 'prompt_reveal', 'voting', 'finished']
export type EndgameCommand = {
  chain_id: string
  expected_stage: EndingStage
  text?: string
  target_player_id?: string
  rating?: number
  reveal_index?: number
  slide?: number
  auto?: boolean
}
export type MusicEvent = { instrument: Instrument; pitch: number | null; start: number; duration: number | null }
// Measured by the server. Commentary is AI text only when source is "ai".
export type VersionEvolution = {
  status: 'first' | 'changed' | 'unchanged' | 'incomparable' | 'unavailable'
  chips: { kind: 'added' | 'removed' | 'changed' | 'tempo' | 'neutral'; text: string }[]
  facts: string[]
  changes: { added: MusicEvent[]; removed: MusicEvent[]; resized: (MusicEvent & { previous_duration: number })[] } | null
  summary?: string; commentary: string; musical_change: string; source: 'ai' | 'measured'
}
export type ChainStory = {
  tagline: string | null; turning_point_version: number | null; turning_point: string | null
  survivor: string | null; feel: string | null; prompt_reflection: string | null; source: 'ai' | 'measured'
  origins: { instrument: Instrument; pitch: number | null; start: number; version: number }[]; survivors: number | null
}
export type RevealStage = {
  index: number; kind: 'intro' | 'version' | 'finale'; version: number | null
  start_at: string; play_at: string | null; end_at: string
  round: number | null; player_id: string | null; player_name: string | null
}
export type RevealTimeline = { revision: number; stage_index: number; stages: RevealStage[] }
export type MusicVersion = {
  version_id: string; round: number; player_id: string; player_name: string
  pattern: MusicalPattern; automatically_generated: boolean; evolution?: VersionEvolution
}
export type RevealedChain = {
  chain_id: string; pattern: MusicalPattern
  original_prompt?: string; prompt_creator_id?: string; known_prompt?: string; known_prompt_role?: 'author' | 'composer'
  prompt_automatically_generated?: boolean; versions?: MusicVersion[]
  evolution?: { status: 'ready' | 'pending' | 'fallback'; story: ChainStory }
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

// How well each final loop fits its prompt, estimated by AI from the notes. Not related to guesses or votes.
export type MatchAspect = {
  aspect: 'pace' | 'rhythm' | 'melody' | 'harmony' | 'texture' | 'feel'; fit: number; wants: string; music_shows: string
}
export type MatchLimitation = 'silent' | 'few_notes' | 'recordings' | 'song' | 'open_prompt' | 'few_aspects'
export type PromptMatch = { chain_id: string } & (
  | { status: 'pending' }
  | { status: 'unavailable' | 'unscored'; limitations?: MatchLimitation[] }
  | { status: 'ready'; limitations: MatchLimitation[]; score: number; category: string; verdict: string; aspects: MatchAspect[] })
export type PromptMatching = { status: 'pending' | 'completed' | 'unavailable'; winner_ids: string[]; chains: PromptMatch[] }

/** Shared position in the awards show. `slide` equal to `slides` means the final results. */
export type AwardsShowState = { slide: number; auto: boolean; started_at: string; slides: number; seconds: number }

// Null is retained for pre-reveal privacy and compatibility with older servers.
export type EndgameState = {
  match_id?: string; server_time?: string; server_received_at?: string
  room: SessionState; stage: EndingStage; chain_index: number; chain_count: number
  chain?: RevealedChain; chains?: RevealedChain[]
  can_guess?: boolean; my_guess?: string | null; my_favourite?: string | null; my_rating?: number | null
  guess_progress?: Progress; voting_progress?: { favourites: Progress; ratings: Progress }
  guesses?: { player_id: string; text: string }[]; favourite_targets?: string[]
  playback_started_at?: string | null
  reveal?: RevealTimeline
  ai_evaluation: ChainAIEvaluation | null
  ended_early?: boolean
  abandon_reason?: string | null
  awards_show?: AwardsShowState
  results?: { best_tracks: TrackRanking[]; fan_favourites: FanRanking[]; ai_evaluation: MasterGuesserResult | null; prompt_matching?: PromptMatching }
}
