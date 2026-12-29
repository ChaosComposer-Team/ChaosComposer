import type { PlayerSession, SessionState } from '../game/api'

export type LobbyState = SessionState & { max_players: number }

type CreatedSession = PlayerSession
type JoinedPlayer = Pick<PlayerSession, 'player_id' | 'player_token'>

export class LobbyApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'LobbyApiError'
    this.status = status
  }
}

export function normaliseRoomCode(value: string): string {
  const code = value.trim().toUpperCase()
  if (!/^[A-HJ-NP-Z2-9]{4}$/.test(code)) {
    throw new LobbyApiError('Enter a valid four-character room code.', 422)
  }
  return code
}

type HttpMethod = 'GET' | 'POST' | 'PUT' | 'DELETE'

export class LobbyApi {
  private readonly baseUrl: string

  constructor(baseUrl = import.meta.env.VITE_API_BASE_URL || '/api') {
    this.baseUrl = baseUrl.replace(/\/+$/, '')
  }

  private async request<T>(
    method: HttpMethod,
    path: string,
    options: { body?: unknown; token?: string; signal?: AbortSignal } = {},
  ): Promise<T> {
    const { body, token, signal } = options
    let response: Response
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers: {
          Accept: 'application/json',
          ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
          ...(token ? { 'X-Player-Token': token } : {}),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal,
        redirect: 'error',
      })
    } catch (error) {
      if (error instanceof Error && error.name === 'AbortError') throw error
      throw new LobbyApiError('Cannot reach the game server. Check that the backend is running.', 0)
    }

    if (!response.ok) {
      let detail = response.status === 501
        ? 'This game endpoint has not been implemented yet.'
        : `Request failed (${response.status}).`
      try {
        const data: unknown = await response.json()
        if (data && typeof data === 'object' && 'detail' in data &&
            typeof data.detail === 'string') detail = data.detail
      } catch { /* ignore */ }
      throw new LobbyApiError(detail, response.status)
    }

    try {
      return (await response.json()) as T
    } catch {
      throw new LobbyApiError('The server returned an invalid response.', response.status)
    }
  }

  createRoom(playerName: string, maxPlayers = 6, signal?: AbortSignal): Promise<PlayerSession> {
    return this.request<CreatedSession>('POST', '/sessions', {
      body: { player_name: playerName.trim(), max_players: maxPlayers }, signal,
    })
  }

  async joinRoom(roomCode: string, playerName: string, signal?: AbortSignal): Promise<PlayerSession> {
    const code = normaliseRoomCode(roomCode)
    const credentials = await this.request<JoinedPlayer>(
      'POST', `/sessions/${code}/players`,
      { body: { player_name: playerName.trim() }, signal },
    )
    return { session_code: code, ...credentials }
  }

  getRoom(session: PlayerSession, signal?: AbortSignal): Promise<LobbyState> {
    return this.request<LobbyState>(
      'GET', `/sessions/${normaliseRoomCode(session.session_code)}`,
      { token: session.player_token, signal },
    )
  }

  setReady(session: PlayerSession, isReady: boolean, signal?: AbortSignal): Promise<LobbyState> {
    return this.request<LobbyState>(
      'PUT', `/sessions/${normaliseRoomCode(session.session_code)}/players/me/ready`,
      { token: session.player_token, body: { is_ready: isReady }, signal },
    )
  }

  setPromptMatching(session: PlayerSession, enabled: boolean): Promise<LobbyState> {
    return this.request<LobbyState>(
      'PUT', `/sessions/${normaliseRoomCode(session.session_code)}/settings`,
      { token: session.player_token, body: { prompt_matching: enabled } },
    )
  }

  async startGame(
    session: PlayerSession,
    expectedStateVersion: number,
    relayCircles = 1,
    gameMode: 'player_created' | 'ai_secret' = 'player_created',
    challengeTheme: string | null = null,
    bars = 1,
    signal?: AbortSignal,
  ): Promise<LobbyState> {
    try {
      return await this.request<LobbyState>(
        'POST', `/sessions/${normaliseRoomCode(session.session_code)}/start`,
        {
          token: session.player_token,
          body: {
            expected_state_version: expectedStateVersion,
            relay_circles: relayCircles,
            ...(gameMode === 'ai_secret'
              ? { game_mode: gameMode, challenge_theme: challengeTheme }
              : {}),
            ...(bars > 1 ? { bars } : {}),
          },
          signal,
        },
      )
    } catch (error) {
      if (error instanceof LobbyApiError && error.status === 501) {
        throw new LobbyApiError('Starting games is not enabled on the backend yet.', 501)
      }
      if (
        error instanceof LobbyApiError &&
        error.status === 422 &&
        error.message.includes('extra_forbidden') &&
        error.message.includes('relay_circles')
      ) {
        throw new LobbyApiError(
          'The backend rejected relay_circles because it is running an outdated deployment. Redeploy the Azure Functions backend from main.',
          422,
        )
      }
      throw error
    }
  }

  leaveRoom(session: PlayerSession, signal?: AbortSignal): Promise<LobbyState> {
    return this.request<LobbyState>(
      'DELETE', `/sessions/${normaliseRoomCode(session.session_code)}/players/me`,
      { token: session.player_token, signal },
    )
  }

  kickPlayer(session: PlayerSession, playerId: string): Promise<LobbyState> {
    return this.request<LobbyState>(
      'POST', `/sessions/${normaliseRoomCode(session.session_code)}/players/${encodeURIComponent(playerId)}/kick`,
      { token: session.player_token },
    )
  }
}
