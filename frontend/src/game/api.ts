import { parsePattern } from '../sequencer/pattern'
import type { MusicalPattern } from '../sequencer/pattern'
import type { EndgameCommand, EndgameState } from './endgameTypes'

export interface PlayerSession {
  session_code: string
  player_id: string
  player_token: string
}

export interface SessionState {
  session_code: string
  status: 'lobby' | 'prompt_submission' | 'composing' | 'transitioning' | 'listening' | 'guessing' | 'guess_reveal' | 'prompt_reveal' | 'voting' | 'finished'
  state_version: number
  current_round: number
  total_rounds: number
  max_players: number
  relay_circles?: number
  game_mode?: 'player_created' | 'ai_secret'
  challenge_theme?: string | null
  /** Length of every composition in this game. Missing in rooms from before this setting: 1. */
  bars?: number
  round_deadline: string | null
  round_started_at?: string | null
  /** Set while the host holds the timer. */
  paused_at?: string | null
  /** The server clock when the response was sent. Only GET responses have it. */
  server_time?: string | null
  players: { player_id: string; name: string; is_host: boolean; is_ready: boolean }[]
  prompted_player_ids: string[]
  submitted_player_ids: string[]
  guessed_player_ids?: string[]
  voted_player_ids?: string[]
  ended_early?: boolean
  abandon_reason?: string | null
}

export type Assignment = {
  kind: 'prompt'; chain_id: string; round: 1; prompt: string; bars?: number
} | {
  kind: 'pattern'; chain_id: string; round: number
  previous_version_id: string; pattern: MusicalPattern
}

export interface PatternSubmission {
  chain_id: string
  expected_round: number
  submission_id: string
  pattern: MusicalPattern
}

export const PROMPT_CATEGORIES = ['song', 'creative', 'genre', 'emotion', 'scenario'] as const
export type PromptCategory = typeof PROMPT_CATEGORIES[number]

export interface PromptIdea { text: string; category: PromptCategory }

export interface PromptSuggestionRequest {
  mode: 'random' | 'guided'
  category: PromptCategory | 'any'
  guidance?: string
  exclude: string[]
}

export interface PromptSuggestions {
  suggestions: PromptIdea[]
  /** 'fallback' means ready-made ideas, not AI output. */
  source: 'ai' | 'fallback'
}

export class GameApiError extends Error {
  readonly status: number
  readonly code?: string
  readonly retryAfter?: number

  constructor(message: string, status: number, code?: string, retryAfter?: number) {
    super(message)
    this.status = status
    this.code = code
    this.retryAfter = retryAfter
  }
}

export class GameApi {
  private readonly session: PlayerSession
  private readonly baseUrl: string

  constructor(session: PlayerSession, baseUrl = import.meta.env.VITE_API_BASE_URL || '/api') {
    this.session = session
    this.baseUrl = baseUrl.replace(/\/$/, '')
  }

  private async request<T>(path: string, signal: AbortSignal, body?: unknown): Promise<T> {
    const response = await fetch(`${this.baseUrl}/sessions/${encodeURIComponent(this.session.session_code)}${path}`, {
      method: body === undefined ? 'GET' : 'POST',
      headers: {
        'X-Player-Token': this.session.player_token,
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
      // Keep credentials on the configured API origin if it redirects.
      redirect: 'error',
    })
    if (!response.ok) {
      if (response.status === 501) {
        throw new GameApiError('The game API is not implemented yet. The backend team must enable this endpoint.', 501)
      }
      let detail = `Game request failed (${response.status}).`
      let code: string | undefined
      try {
        const error = await response.json()
        if (typeof error.detail === 'string') detail = error.detail
        if (typeof error.code === 'string') code = error.code
      } catch { /* An upstream service may return an HTML error page. */ }
      const rawRetry = response.headers.get('Retry-After')
      const parsedRetry = rawRetry ? Number(rawRetry) : NaN
      const retryAfter = Number.isFinite(parsedRetry) && parsedRetry > 0 ? Math.ceil(parsedRetry) : undefined
      throw new GameApiError(detail, response.status, code, retryAfter)
    }
    return response.json()
  }

  getSession(signal: AbortSignal): Promise<SessionState> {
    return this.request('', signal)
  }

  getEndgame(signal: AbortSignal): Promise<EndgameState> {
    return this.request('/endgame', signal)
  }

  endgameAction(action: string, command: EndgameCommand, signal: AbortSignal): Promise<EndgameState> {
    return this.request(`/endgame/${encodeURIComponent(action)}`, signal, command)
  }

  submitPrompt(prompt: string, signal: AbortSignal): Promise<SessionState> {
    return this.request('/prompts', signal, { prompt: prompt.trim() })
  }

  async suggestPrompts(options: PromptSuggestionRequest, signal: AbortSignal): Promise<PromptSuggestions> {
    const result = await this.request<PromptSuggestions>('/prompt-suggestions', signal, options)
    if (!Array.isArray(result.suggestions) || !result.suggestions.length ||
        !result.suggestions.every(idea => typeof idea?.text === 'string' && idea.text)) {
      throw new Error('The API returned invalid suggestions.')
    }
    return result
  }

  async getAssignment(signal: AbortSignal): Promise<Assignment> {
    // Assignment has a different response shape from room state.
    const result = await this.request<{ assignment: Assignment }>('/assignment', signal)
    const assignment = result.assignment
    if (!assignment || typeof assignment.chain_id !== 'string' || !assignment.chain_id ||
        !Number.isInteger(assignment.round)) throw new Error('The API returned an invalid assignment.')
    if (assignment.kind === 'prompt' && assignment.round === 1 && typeof assignment.prompt === 'string') return assignment
    if (assignment.kind === 'pattern' && assignment.round >= 2 && typeof assignment.previous_version_id === 'string') {
      // Rebuild the response so hidden prompt fields can never enter the editor.
      return {
        kind: 'pattern', chain_id: assignment.chain_id, round: assignment.round,
        previous_version_id: assignment.previous_version_id,
        pattern: parsePattern(JSON.stringify(assignment.pattern)),
      }
    }
    throw new Error('The API returned an invalid assignment.')
  }

  async uploadRecording(blob: Blob, signal: AbortSignal): Promise<string> {
    const response = await fetch(`${this.baseUrl}/sessions/${encodeURIComponent(this.session.session_code)}/recordings`, {
      method: 'POST', headers: {'X-Player-Token': this.session.player_token,'Content-Type':blob.type},
      body: blob, signal, redirect:'error',
    })
    if (!response.ok) throw new GameApiError('Recording upload failed. Check storage configuration and try again.', response.status)
    const result = await response.json()
    if (typeof result.recording_id !== 'string' || !/^[0-9a-f]{32}$/.test(result.recording_id)) throw new Error('Invalid recording response.')
    return result.recording_id
  }

  async getRecording(chain: string, id: string, signal: AbortSignal): Promise<Blob> {
    const response = await fetch(`${this.baseUrl}/sessions/${encodeURIComponent(this.session.session_code)}/recordings/${encodeURIComponent(chain)}/${encodeURIComponent(id)}`, {
      headers: {'X-Player-Token':this.session.player_token}, signal, redirect:'error',
    })
    if (!response.ok) throw new GameApiError('Recording unavailable.', response.status)
    return response.blob()
  }

  async generateStarter(signal: AbortSignal): Promise<MusicalPattern> {
    return parsePattern(JSON.stringify(await this.request('/starter-composition', signal, {})))
  }

  submitPattern(submission: PatternSubmission, signal: AbortSignal): Promise<SessionState> {
    return this.request('/submissions', signal, submission)
  }

  playAgain(signal: AbortSignal): Promise<SessionState> {
    return this.request<SessionState>('/play-again', signal, {})
  }

  endGame(expectedStateVersion: number, signal: AbortSignal): Promise<SessionState> {
    return this.request<SessionState>('/end', signal, { expected_state_version: expectedStateVersion })
  }

  advanceGame(expectedStateVersion: number, signal: AbortSignal): Promise<SessionState> {
    return this.request<SessionState>('/advance', signal, { expected_state_version: expectedStateVersion })
  }

  setPaused(paused: boolean, signal: AbortSignal): Promise<SessionState> {
    return this.request<SessionState>('/pause', signal, { paused })
  }

  async leaveGame(signal: AbortSignal): Promise<SessionState> {
    const response = await fetch(`${this.baseUrl}/sessions/${encodeURIComponent(this.session.session_code)}/players/me`, {
      method: 'DELETE',
      headers: { 'X-Player-Token': this.session.player_token },
      signal,
      redirect: 'error',
    })
    if (!response.ok) {
      let detail = `Leave request failed (${response.status}).`
      try {
        const error = await response.json()
        if (typeof error.detail === 'string') detail = error.detail
      } catch { /* non-json error */ }
      throw new GameApiError(detail, response.status)
    }
    return response.json()
  }
}
