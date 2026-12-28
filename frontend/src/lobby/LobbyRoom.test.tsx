// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import LobbyRoom from './LobbyRoom'
import type { SessionState } from '../game/api'
import App from '../App'
import { saveLobbySession } from './session'

const realtime = vi.hoisted(() => ({ callback: () => {}, online: (() => {}) as (online: boolean) => void, stop: vi.fn(), connect: vi.fn() }))
vi.mock('./realtime', () => ({
  connectLobbyRealtime: (_: unknown, handlers: { onRoomChanged: () => void; onConnectedChange: (online: boolean) => void }) => {
    realtime.connect()
    realtime.callback = handlers.onRoomChanged
    realtime.online = handlers.onConnectedChange
    return realtime.stop
  },
}))
vi.mock('../game/MusicEditor', () => ({ default: () => <h1>Music editor connected</h1> }))

const session = { session_code: 'K7QX', player_id: 'p1', player_token: 'test-token' }
let state: SessionState
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>

beforeEach(() => {
  sessionStorage.clear()
  vi.clearAllMocks()
  state = { session_code: 'K7QX', status: 'prompt_submission', state_version: 3, current_round: 0, total_rounds: 4, max_players: 6,
    round_deadline: null, players: ['p1', 'p2', 'p3', 'p4'].map(player_id => ({ player_id, name: player_id, is_host: player_id === 'p1', is_ready: true })),
    prompted_player_ids: ['p1'], submitted_player_ids: [] }
  fetchMock = vi.fn<typeof fetch>(async () => new Response(JSON.stringify(state)))
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers() })

it('lets the host confirm a kick and refreshes the roster', async () => {
  state = { ...state, status: 'lobby' }
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  try {
    fetchMock.mockImplementation(async (url, init) => {
      if (String(url).endsWith('/players/p2/kick')) {
        expect(init?.method).toBe('POST')
        expect(init?.headers).toMatchObject({ 'X-Player-Token': session.player_token })
        state = { ...state, state_version: 4, players: state.players.filter(player => player.player_id !== 'p2') }
      }
      return new Response(JSON.stringify(state))
    })
    render(<LobbyRoom session={session} onExit={vi.fn()} onOpenEditor={vi.fn()} />)
    expect(screen.queryByRole('button', { name: 'Kick p1' })).toBeNull()
    fireEvent.click(await screen.findByRole('button', { name: 'Kick p2' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Kick p2' })).toBeNull())
    expect(confirm).toHaveBeenCalledWith('Remove p2 from this room?')
  } finally {
    confirm.mockRestore()
  }
})

it('uses existing realtime refresh, ignores stale state and opens the editor after the 2s hold when composing begins', async () => {
  vi.useFakeTimers()
  const openEditor = vi.fn()
  const view = render(<LobbyRoom session={session} onExit={vi.fn()} onOpenEditor={openEditor} />)
  await act(async () => {})
  expect(screen.getByText('1 / 4 players submitted')).toBeTruthy()
  state = { ...state, state_version: 4, prompted_player_ids: ['p1', 'p2'] }
  await act(async () => { realtime.online(true); realtime.callback() })
  expect(screen.getByText('2 / 4 players submitted')).toBeTruthy()
  state = { ...state, state_version: 3, prompted_player_ids: [] }
  await act(async () => realtime.callback())
  expect(screen.getByText('2 / 4 players submitted')).toBeTruthy()
  state = { ...state, state_version: 5, status: 'composing', current_round: 1 }
  await act(async () => realtime.callback())
  expect(screen.getByText('All prompts submitted')).toBeTruthy()
  expect(openEditor).not.toHaveBeenCalled()
  await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
  expect(openEditor).toHaveBeenCalledOnce()
  expect(realtime.connect).toHaveBeenCalledTimes(1)
  view.unmount()
  expect(realtime.stop).toHaveBeenCalledTimes(1)
})

it('polls while SignalR is unavailable and transitions after the final prompt hold', async () => {
  vi.useFakeTimers()
  const openEditor = vi.fn()
  render(<LobbyRoom session={session} onExit={vi.fn()} onOpenEditor={openEditor} />)
  await act(async () => {})
  expect(screen.getByText('Prompt submitted!')).toBeTruthy()
  state = { ...state, state_version: 4, status: 'composing', current_round: 1 }
  await act(async () => vi.advanceTimersByTimeAsync(5000))
  expect(screen.getByText('All prompts submitted')).toBeTruthy()
  expect(openEditor).not.toHaveBeenCalled()
  await act(async () => vi.advanceTimersByTimeAsync(2000))
  expect(openEditor).toHaveBeenCalledOnce()
  expect(fetchMock).toHaveBeenCalledTimes(2)
})

it('restores an accepted prompt on app refresh and mounts the existing editor after the hold when composing begins', async () => {
  vi.useFakeTimers()
  saveLobbySession(session)
  render(<App />)
  await act(async () => {})
  expect(screen.getByText('Prompt submitted!')).toBeTruthy()
  state = { ...state, status: 'composing', current_round: 1, state_version: 4 }
  await act(async () => realtime.callback())
  expect(screen.getByText('All prompts submitted')).toBeTruthy()
  await act(async () => vi.advanceTimersByTimeAsync(2000))
  expect(screen.getByRole('heading', { name: 'Music editor connected' })).toBeTruthy()
  expect(realtime.stop).toHaveBeenCalledOnce()
})
