import type { PlayerSession } from '../game/api'

const STORAGE_KEY = 'chaoscomposer.lobby.session.v1'
const CODE = /^[A-HJ-NP-Z2-9]{4}$/

export function readLobbySession(): PlayerSession | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return null
    const value: unknown = JSON.parse(raw)
    if (!value || typeof value !== 'object') return null
    const data = value as Record<string, unknown>
    if (typeof data.session_code !== 'string' || !CODE.test(data.session_code) ||
        typeof data.player_id !== 'string' || !data.player_id ||
        typeof data.player_token !== 'string' || !data.player_token) return null
    return {
      session_code: data.session_code,
      player_id: data.player_id,
      player_token: data.player_token,
    }
  } catch {
    // Storage may be unavailable in a privacy-restricted browser.
    return null
  }
}

export function saveLobbySession(session: PlayerSession): void {
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(session))
  } catch {
    // The current tab can still play if browser storage is unavailable.
  }
}

export function clearLobbySession(): void {
  try {
    window.sessionStorage.removeItem(STORAGE_KEY)
  } catch {
    // Ignore unavailable storage.
  }
}
