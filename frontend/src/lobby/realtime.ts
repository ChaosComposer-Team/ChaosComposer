import { HubConnectionBuilder, LogLevel } from '@microsoft/signalr'
import type { HubConnection } from '@microsoft/signalr'
import type { PlayerSession } from '../game/api'

type RoomEvent = { session_code?: string; state_version?: number; reason?: string }
type Handlers = {
  onRoomChanged: () => void
  onConnectedChange: (connected: boolean) => void
  onStatusChange?: (status: 'connecting' | 'connected' | 'reconnecting' | 'polling') => void
  onChatMessage?: (message: unknown) => void
}

const RETRY_INTERVAL_MS = 15_000
const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '')

export function connectLobbyRealtime(session: PlayerSession, handlers: Handlers, apiBaseUrl = API_BASE): () => void {
  const roomCode = encodeURIComponent(session.session_code)
  const apiBase = apiBaseUrl.replace(/\/+$/, '')
  const base = `${apiBase}/sessions/${roomCode}/realtime`
  const abort = new AbortController()
  let stopped = false
  let connection: HubConnection | null = null
  let retryTimer: number | undefined
  let connecting = false
  let lastNotifiedRevision = -1

  function setConnected(online: boolean) {
    if (!stopped) handlers.onConnectedChange(online)
  }

  function status(value: 'connecting' | 'connected' | 'reconnecting' | 'polling') {
    if (!stopped) handlers.onStatusChange?.(value)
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
      signal: AbortSignal.any([abort.signal, AbortSignal.timeout(10000)]),
      redirect: 'error',
    })
    if (!response.ok) throw new Error(`SignalR room subscription failed (${response.status})`)
  }

  function handleEvent(payload: RoomEvent | null | undefined) {
    if (!stopped && payload?.session_code === session.session_code) {
      if (Number.isInteger(payload.state_version)) {
        if (payload.state_version! <= lastNotifiedRevision) return
        lastNotifiedRevision = payload.state_version!
      }
      handlers.onRoomChanged()
    }
  }

  async function connect() {
    if (stopped || connecting) return
    connecting = true
    status('connecting')
    try {
      // When local SignalR isn't configured, don't generate repeated 500/502
      // negotiate errors. The existing 5-second lobby polling simply continues.
      const response = await fetch(`${apiBase}/realtime/status`, {
        signal: AbortSignal.any([abort.signal, AbortSignal.timeout(10000)]),
        cache: 'no-store',
      })
      if (!response.ok) throw new Error('Real-time status unavailable')
      const config = (await response.json()) as { enabled?: boolean }
      if (stopped) return
      if (!config.enabled) {
        setConnected(false)
        status('polling')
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
      const notify = (payload: RoomEvent | null | undefined) => { if (connection === conn) handleEvent(payload) }
      conn.on('roomChanged', notify)
      // Game progression broadcasts use 'stateChanged'; lobby updates use 'roomChanged'.
      conn.on('stateChanged', notify)
      conn.on('chatMessage', (payload: unknown) => {
        if (connection === conn && !stopped) handlers.onChatMessage?.(payload)
      })
      conn.onreconnecting(() => { if (connection === conn) { setConnected(false); status('reconnecting') } })
      conn.onreconnected(() => {
        void (async () => {
          try {
            if (stopped || connection !== conn) return
            await subscribe()
            if (stopped || connection !== conn) return
            setConnected(true)
            status('connected')
            handlers.onRoomChanged()
          } catch {
            if (stopped || connection !== conn) return
            setConnected(false)
            status('polling')
            connection = null
            try { await conn.stop() } catch { /* Polling stays available. */ }
            scheduleRetry()
          }
        })()
      })
      conn.onclose(() => {
        if (stopped || connection !== conn) return
        connection = null
        setConnected(false)
        status('polling')
        if (!stopped) scheduleRetry()
      })

      await conn.start()
      if (stopped || connection !== conn) {
        await conn.stop()
        return
      }
      await subscribe()
      if (stopped || connection !== conn) {
        await conn.stop()
        return
      }
      setConnected(true)
      status('connected')
      handlers.onRoomChanged() // Close join/subscribe race with a fresh GET.
    } catch {
      setConnected(false)
      status('polling')
      if (connection) {
        const previous = connection
        connection = null
        try { await previous.stop() } catch { /* Already disconnected. */ }
      }
      scheduleRetry()
    } finally {
      connecting = false
    }
  }

  void connect()
  return () => {
    stopped = true
    abort.abort()
    if (retryTimer !== undefined) window.clearTimeout(retryTimer)
    if (connection) void connection.stop().catch(() => {})
  }
}
