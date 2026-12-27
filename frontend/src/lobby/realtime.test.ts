// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { connectLobbyRealtime } from './realtime'

const signalr = vi.hoisted(() => ({
  start: vi.fn(async () => {}), stop: vi.fn(async () => {}),
  listeners: new Map<string, (event: { session_code: string }) => void>(),
  onReconnect: (() => {}) as () => void,
  onReconnecting: (() => {}) as () => void,
  onClose: (() => {}) as () => void,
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
        onreconnecting: (callback: () => void) => { signalr.onReconnecting = callback },
        onclose: (callback: () => void) => { signalr.onClose = callback },
        onreconnected: (callback: () => void) => { signalr.onReconnect = callback },
      }
    }
  },
}))

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.clearAllMocks(); signalr.listeners.clear() })
beforeEach(() => { signalr.start.mockReset().mockResolvedValue(); signalr.stop.mockReset().mockResolvedValue() })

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

it('resubscribes after connection loss, recovers state and never claims connected before subscription', async () => {
  vi.useFakeTimers()
  const fetchMock = vi.fn<typeof fetch>(async url => new Response(String(url).endsWith('/status') ? '{"enabled":true}' : '{}'))
  vi.stubGlobal('fetch', fetchMock)
  const onRoomChanged = vi.fn(), onConnectedChange = vi.fn(), onStatusChange = vi.fn()
  const stop = connectLobbyRealtime({session_code:'K7QX',player_id:'p1',player_token:'token'}, {onRoomChanged,onConnectedChange,onStatusChange})
  await vi.advanceTimersByTimeAsync(0)
  signalr.onReconnecting()
  expect(onConnectedChange).toHaveBeenLastCalledWith(false)
  expect(onStatusChange).toHaveBeenLastCalledWith('reconnecting')
  signalr.onReconnect()
  expect(onConnectedChange).toHaveBeenLastCalledWith(false)
  await vi.advanceTimersByTimeAsync(0)
  expect(onConnectedChange).toHaveBeenLastCalledWith(true)
  expect(onRoomChanged).toHaveBeenCalledTimes(2)
  expect(signalr.start).toHaveBeenCalledOnce()
  stop()
})

it('retries failed connections without overlapping starts and ignores callbacks after cleanup', async () => {
  vi.useFakeTimers()
  vi.stubGlobal('fetch', vi.fn(async url => new Response(String(url).endsWith('/status') ? '{"enabled":true}' : '{}')))
  signalr.start.mockRejectedValueOnce(new Error('offline'))
  const onRoomChanged = vi.fn(), onConnectedChange = vi.fn()
  const stop = connectLobbyRealtime({session_code:'K7QX',player_id:'p1',player_token:'token'}, {onRoomChanged,onConnectedChange})
  await vi.advanceTimersByTimeAsync(0)
  expect(onConnectedChange).toHaveBeenLastCalledWith(false)
  await vi.advanceTimersByTimeAsync(15000)
  expect(signalr.start).toHaveBeenCalledTimes(2)
  stop()
  const count = onRoomChanged.mock.calls.length
  signalr.onClose(); signalr.onReconnect(); signalr.onReconnecting()
  await vi.advanceTimersByTimeAsync(30000)
  expect(signalr.start).toHaveBeenCalledTimes(2)
  expect(onRoomChanged).toHaveBeenCalledTimes(count)
})

it('coalesces duplicate/outdated revisions across both event names and honours API overrides', async () => {
  vi.useFakeTimers()
  const fetchMock = vi.fn(async url => new Response(String(url).endsWith('/status') ? '{"enabled":true}' : '{}'))
  vi.stubGlobal('fetch', fetchMock)
  const onRoomChanged = vi.fn()
  const stop = connectLobbyRealtime({session_code:'K7QX',player_id:'p1',player_token:'token'}, {onRoomChanged,onConnectedChange:vi.fn()}, 'https://api.example.test/api/')
  await vi.advanceTimersByTimeAsync(0)
  onRoomChanged.mockClear()
  const event = signalr.listeners.get('stateChanged')!
  event({session_code:'K7QX',state_version:8} as {session_code:string})
  signalr.listeners.get('roomChanged')?.({session_code:'K7QX',state_version:8} as {session_code:string})
  event({session_code:'K7QX',state_version:7} as {session_code:string})
  event({session_code:'OTHER',state_version:100} as {session_code:string})
  expect(onRoomChanged).toHaveBeenCalledOnce()
  expect(fetchMock.mock.calls[0][0]).toBe('https://api.example.test/api/realtime/status')
  stop()
})
