// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { connectLobbyRealtime } from './realtime'

const signalr = vi.hoisted(() => ({
  start: vi.fn(async () => {}), stop: vi.fn(async () => {}),
  listeners: new Map<string, (event: { session_code: string }) => void>(),
  onReconnect: (() => {}) as () => void,
  options: vi.fn(),
}))

vi.mock('@microsoft/signalr', () => ({
  LogLevel: { Error: 4 },
  HubConnectionBuilder: class {
    withUrl(url: string, options: unknown) { signalr.options(url, options); return this }
    withAutomaticReconnect() { return this }
    configureLogging() { return this }
    build() {
      return {
        start: signalr.start, stop: signalr.stop,
        on: (name: string, callback: (event: { session_code: string }) => void) => signalr.listeners.set(name, callback),
        onreconnecting: vi.fn(), onclose: vi.fn(),
        onreconnected: (callback: () => void) => { signalr.onReconnect = callback },
      }
    }
  },
}))

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.clearAllMocks(); signalr.listeners.clear() })

it('retries disabled SignalR, subscribes to the authenticated room, filters events and stops on cleanup', async () => {
  vi.useFakeTimers()
  const fetchMock = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(new Response('{"enabled":false}'))
    .mockResolvedValueOnce(new Response('{"enabled":true}'))
    .mockResolvedValue(new Response('{"subscribed":true}'))
  vi.stubGlobal('fetch', fetchMock)
  const onRoomChanged = vi.fn()
  const onConnectedChange = vi.fn()
  const stop = connectLobbyRealtime({ session_code: 'K7QX', player_id: 'p1', player_token: 'test-token' }, { onRoomChanged, onConnectedChange })
  await vi.advanceTimersByTimeAsync(0)
  expect(signalr.start).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(15000)
  expect(signalr.start).toHaveBeenCalledOnce()
  expect(signalr.options).toHaveBeenCalledWith('/api/sessions/K7QX/realtime?player_id=p1', { headers: { 'X-Player-Token': 'test-token' }, withCredentials: false })
  expect(fetchMock).toHaveBeenLastCalledWith('/api/sessions/K7QX/realtime/subscribe', expect.objectContaining({ headers: { 'X-Player-Token': 'test-token' } }))
  expect(onConnectedChange).toHaveBeenLastCalledWith(true)
  onRoomChanged.mockClear()
  signalr.listeners.get('stateChanged')?.({ session_code: 'ABCD' })
  expect(onRoomChanged).not.toHaveBeenCalled()
  signalr.listeners.get('stateChanged')?.({ session_code: 'K7QX' })
  expect(onRoomChanged).toHaveBeenCalledOnce()
  signalr.onReconnect()
  await vi.advanceTimersByTimeAsync(0)
  expect(fetchMock).toHaveBeenCalledTimes(4)
  stop()
  expect(signalr.stop).toHaveBeenCalledOnce()
  signalr.listeners.get('stateChanged')?.({ session_code: 'K7QX' })
  expect(onRoomChanged).toHaveBeenCalledTimes(2)
})
