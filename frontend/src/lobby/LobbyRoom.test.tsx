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

it.each([['1', undefined], ['3', 3]])('lets the host start a game with %s bars', async (choice, sent) => {
  state = { ...state, status: 'lobby', state_version: 2 }
  let body: Record<string, unknown> = {}
  fetchMock.mockImplementation(async (url, init) => {
    if (String(url).endsWith('/start')) {
      body = JSON.parse(String(init?.body))
      state = { ...state, status: 'prompt_submission', state_version: 3, bars: Number(choice), prompted_player_ids: [] }
    }
    return new Response(JSON.stringify(state))
  })
  render(<LobbyRoom session={session} onExit={vi.fn()} onOpenEditor={vi.fn()} />)
  const length = await screen.findByLabelText<HTMLSelectElement>('Composition length')
  expect(length.value).toBe('1')
  expect(Array.from(length.options, option => option.text)).toEqual(['1 bar · 16 steps', '2 bars · 32 steps', '3 bars · 48 steps', '4 bars · 64 steps'])
  fireEvent.change(length, { target: { value: choice } })
  fireEvent.click(screen.getByRole('button', { name: /Start game/ }))
  expect((await screen.findByText(/^Every composition in this game/)).textContent)
    .toBe(`Every composition in this game is ${choice === '1' ? '1 bar' : '3 bars'} long.`)
  // An older API without this setting still starts one-bar games.
  expect(body.bars).toBe(sent)
})

it('does not offer the length to players who are not the host', async () => {
  state = { ...state, status: 'lobby' }
  render(<LobbyRoom session={{ ...session, player_id: 'p2' }} onExit={vi.fn()} onOpenEditor={vi.fn()} />)
  await screen.findByText('Your status')
  expect(screen.queryByLabelText('Composition length')).toBeNull()
})

const MATCHING = 'Musical Chain Prompt Matching'

it('lets the host turn prompt matching off and on again, and is on by default', async () => {
  state = { ...state, status: 'lobby' }
  const sent: unknown[] = []
  fetchMock.mockImplementation(async (url, init) => {
    if (String(url).endsWith('/settings')) {
      expect(init?.method).toBe('PUT')
      sent.push(JSON.parse(String(init?.body)))
      state = { ...state, state_version: state.state_version + 1, ...sent.at(-1) as object }
    }
    return new Response(JSON.stringify(state))
  })
  render(<LobbyRoom session={session} onExit={vi.fn()} onOpenEditor={vi.fn()} />)
  const toggle = await screen.findByRole('switch', { name: MATCHING })
  expect(toggle.getAttribute('aria-checked')).toBe('true')
  expect(screen.getByText('AI evaluates how closely the final musical chain matches its original prompt. Song recognition is not supported.')).toBeTruthy()
  fireEvent.click(toggle)
  await waitFor(() => expect(toggle.getAttribute('aria-checked')).toBe('false'))
  fireEvent.click(toggle)
  await waitFor(() => expect(toggle.getAttribute('aria-checked')).toBe('true'))
  expect(sent).toEqual([{ prompt_matching: false }, { prompt_matching: true }])
})

it('keeps the saved setting when the change fails', async () => {
  state = { ...state, status: 'lobby' }
  fetchMock.mockImplementation(async url => String(url).endsWith('/settings')
    ? new Response(JSON.stringify({ detail: 'Room storage is unavailable.' }), { status: 503 }) : new Response(JSON.stringify(state)))
  render(<LobbyRoom session={session} onExit={vi.fn()} onOpenEditor={vi.fn()} />)
  const toggle = await screen.findByRole('switch', { name: MATCHING })
  fireEvent.click(toggle)
  expect((await screen.findByRole('alert')).textContent).toBe('Room storage is unavailable.')
  expect(toggle.getAttribute('aria-checked')).toBe('true')
})

it('shows the setting live to other players without a switch, and nothing once the game starts', async () => {
  state = { ...state, status: 'lobby' }
  render(<LobbyRoom session={{ ...session, player_id: 'p2' }} onExit={vi.fn()} onOpenEditor={vi.fn()} />)
  const label = await screen.findByText(MATCHING)
  expect(screen.queryByRole('switch')).toBeNull()
  expect(label.parentElement?.textContent).toBe(`${MATCHING}On`)
  state = { ...state, state_version: 4, prompt_matching: false }
  await act(async () => { realtime.online(true); realtime.callback() })
  expect(screen.getByText(MATCHING).parentElement?.textContent).toBe(`${MATCHING}Off`)
  state = { ...state, state_version: 5, status: 'prompt_submission' }
  await act(async () => realtime.callback())
  expect(screen.queryByText(MATCHING)).toBeNull()
})
