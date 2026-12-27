import type { PlayerSession } from '../game/api'
import { LobbyApiError } from './api'

export const MAX_CHAT_LENGTH = 200
const MAX_KEPT_MESSAGES = 50

export interface ChatMessage {
  id: string
  session_code: string
  player_id: string
  player_name: string
  text: string
  sent_at: string
}

export function parseChatMessage(data: unknown, sessionCode: string): ChatMessage | null {
  if (!data || typeof data !== 'object') return null
  const m = data as Record<string, unknown>
  if (typeof m.id !== 'string' || typeof m.player_id !== 'string' || typeof m.player_name !== 'string' ||
      typeof m.text !== 'string' || typeof m.sent_at !== 'string' || m.session_code !== sessionCode) return null
  return { id: m.id, session_code: m.session_code, player_id: m.player_id,
    player_name: m.player_name, text: m.text, sent_at: m.sent_at }
}

export function addChatMessage(list: ChatMessage[], data: unknown, sessionCode: string): ChatMessage[] {
  const message = parseChatMessage(data, sessionCode)
  if (!message || list.some((existing) => existing.id === message.id)) return list
  return [...list, message].slice(-MAX_KEPT_MESSAGES)
}

export async function sendChatMessage(
  session: PlayerSession,
  text: string,
  signal?: AbortSignal,
  baseUrl: string = import.meta.env.VITE_API_BASE_URL || '/api',
): Promise<ChatMessage> {
  let response: Response
  try {
    response = await fetch(`${baseUrl.replace(/\/+$/, '')}/sessions/${encodeURIComponent(session.session_code)}/chat`, {
      method: 'POST',
      headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-Player-Token': session.player_token },
      body: JSON.stringify({ text }),
      signal,
      redirect: 'error',
    })
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') throw error
    throw new LobbyApiError('Cannot reach the game server. Check that the backend is running.', 0)
  }
  let body: unknown = null
  try { body = await response.json() } catch { /* some errors have no JSON body */ }
  if (!response.ok) {
    const detail = body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string'
      ? body.detail : `Message not sent (${response.status}).`
    throw new LobbyApiError(detail, response.status)
  }
  const message = parseChatMessage(body, session.session_code)
  if (!message) throw new LobbyApiError('The server returned an invalid response.', response.status)
  return message
}

export interface ChatBridge {
  onMessage: (data: unknown) => void
  onLive: (live: boolean) => void
}