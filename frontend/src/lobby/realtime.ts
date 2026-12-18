import { HubConnectionBuilder, LogLevel } from '@microsoft/signalr'
import type { HubConnection } from '@microsoft/signalr'
import type { PlayerSession } from '../game/api'

type RoomEvent = { session_code?: string; state_version?: number; reason?: string }
type Handlers = {
  onRoomChanged: () => void
  onConnectedChange: (connected: boolean) => void
}

const RETRY_INTERVAL_MS = 15_000
const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '')

export function connectLobbyRealtime(session: PlayerSession, handlers: Handlers): () => void {
  const roomCode = encodeURIComponent(session.session_code)
  const base = `${API_BASE}/sessions/${roomCode}/realtime`
  const abort = new AbortController()
  let stopped = false
  let connection: HubConnection | null = null
  let retryTimer: number | undefined

  function setConnected(online: boolean) {
    if (!stopped) handlers.onConnectedChange(online)
  }

  function scheduleRetry() {
    if (stopped || retryTimer !== undefined) return
    retryTimer = window.setTimeout(() => {
      retryTimer = undefined
      void connect()
    }, RETRY_INTERVAL_MS)
  }

  async function subscribe() {
    const response = await fetch(`${base}/subscribe`, {
      method: 'POST',
      headers: { 'X-Player-Token': session.player_token },
      signal: abort.signal,
      redirect: 'error',
    })
    if (!response.ok) throw new Error(`SignalR room subscription failed (${response.status})`)
  }

  function handleEvent(payload: RoomEvent | null | undefined) {
    if (!stopped && payload?.session_code === session.session_code) {
      handlers.onRoomChanged()
    }
  }

  async function connect() {
    if (stopped) return
    try {
      // When local SignalR isn't configured, don't generate repeated 500/502
      // negotiate errors. The existing 5-second lobby polling simply continues.
      const response = await fetch(`${API_BASE}/realtime/status`, {
        signal: abort.signal,
        cache: 'no-store',
      })
      if (!response.ok) throw new Error('Real-time status unavailable')
      const config = (await response.json()) as { enabled?: boolean }
      if (stopped) return
      if (!config.enabled) {
        scheduleRetry()
        return
      }

      // Azure Functions uses query.player_id to set the SignalR user ID,
      // but only returns an access token after authenticating X-Player-Token.
      const conn = new HubConnectionBuilder()
        .withUrl(`${base}?player_id=${encodeURIComponent(session.player_id)}`, {
          headers: { 'X-Player-Token': session.player_token },
          withCredentials: false,
        })
        .withAutomaticReconnect([0, 2000, 5000, 10000])
        .configureLogging(LogLevel.Error)
        .build()
      connection = conn
      conn.on('roomChanged', handleEvent)
      // Person 4 already sends this event for game progression.
      conn.on('stateChanged', handleEvent)
      conn.onreconnecting(() => setConnected(false))
      conn.onreconnected(() => {
        void (async () => {
          try {
            await subscribe()
            if (stopped) return
            setConnected(true)
            handlers.onRoomChanged()
          } catch {
            setConnected(false)
            await conn.stop()
          }
        })()
      })
      conn.onclose(() => {
        setConnected(false)
        if (!stopped) scheduleRetry()
      })

      await conn.start()
      if (stopped) {
        await conn.stop()
        return
      }
      await subscribe()
      if (stopped) {
        await conn.stop()
        return
      }
      setConnected(true)
      handlers.onRoomChanged() // Close join/subscribe race with a fresh GET.
    } catch {
      setConnected(false)
      if (connection) {
        const previous = connection
        connection = null
        try { await previous.stop() } catch { /* Already disconnected. */ }
      }
      scheduleRetry()
    }
  }

  void connect()
  return () => {
    stopped = true
    abort.abort()
    if (retryTimer !== undefined) window.clearTimeout(retryTimer)
    if (connection) void connection.stop()
  }
}
