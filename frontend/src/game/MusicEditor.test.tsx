// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MusicEditor from './MusicEditor'
import { createPattern } from '../sequencer/pattern'
import type { Assignment, PatternSubmission, SessionState } from './api'

const previewInstrument = vi.fn(async () => {})
const startPlayback = vi.fn<(pattern: ReturnType<typeof createPattern>) => Promise<boolean>>(async () => true)
vi.mock('./Endgame', () => ({ default: () => <h1>Shared musical ending</h1> }))
vi.mock('../lobby/realtime', () => ({
  connectLobbyRealtime: () => () => {},
}))

vi.mock('../sequencer/audio', () => ({
  SequencerPlayer: class {
    updatePattern() {}
    preview = previewInstrument
    start = startPlayback
    stop() {}
    dispose() {}
  },
}))

const session = { session_code: 'BEAT', player_id: 'sam', player_token: 'private-token' }
let room: SessionState
let assignment: Assignment
let posts: PatternSubmission[]
let responseStatus: number
let loseResponse: boolean
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>

beforeEach(() => {
  previewInstrument.mockClear()
  startPlayback.mockClear()
  localStorage.clear()
  sessionStorage.clear()
  room = {
    session_code: 'BEAT', status: 'composing', state_version: 4,
    current_round: 1, total_rounds: 4, max_players: 6, round_deadline: null,
    players: ['sam', 'alex', 'jo', 'riley'].map((player_id) => ({ player_id, name: player_id, is_host: player_id === 'sam', is_ready: true })),
    submitted_player_ids: [], prompted_player_ids: ['sam', 'alex', 'jo', 'riley'],
  }
  assignment = { kind: 'prompt', chain_id: 'chain-a', round: 1, prompt: 'A robot in a haunted arcade' }
  posts = []
  responseStatus = 200
  loseResponse = false
  fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    expect(init?.headers).toMatchObject({ 'X-Player-Token': 'private-token' })
    const url = String(input)
    if (url.endsWith('/submissions')) {
      posts.push(JSON.parse(String(init?.body)))
      if (loseResponse) throw new TypeError('Connection lost')
      if (responseStatus !== 200) return new Response(JSON.stringify({ detail: 'Submission rejected' }), { status: responseStatus })
      room = { ...room, submitted_player_ids: ['sam'], state_version: room.state_version + 1 }
    }
    return new Response(JSON.stringify(url.endsWith('/assignment') ? { assignment } : room), { status: 200 })
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function openEditor() {
  const view = render(<MusicEditor session={session} apiBaseUrl="https://game.example/api" />)
  await act(async () => {})
  await screen.findByRole('button', { name: 'Submit pattern' })
  return view
}

describe('music editor API integration', () => {
  it('holds the first prompt open for 3.5 seconds and reveals controls after docking', async () => {
    vi.useFakeTimers()
    const animate = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'animate')
    let finishDocking!: () => void
    const dock = vi.fn(() => ({
      finished: new Promise<void>(resolve => { finishDocking = resolve }),
      cancel: vi.fn(),
    }))
    Object.defineProperty(HTMLElement.prototype, 'animate', { configurable: true, value: dock })
    try {
      const { container } = render(<MusicEditor session={session} apiBaseUrl="https://game.example/api" />)
      await act(async () => {})
      const editor = container.querySelector('.music-editor')!
      const card = screen.getByRole('region', { name: 'Your assignment' })
      vi.spyOn(card, 'getBoundingClientRect')
        .mockReturnValueOnce(new DOMRect(30, 30, 900, 700))
        .mockReturnValueOnce(new DOMRect(20, 80, 920, 110))
      expect(card.classList.contains('is-expanded')).toBe(true)
      expect(editor.classList.contains('is-intro-active')).toBe(true)
      expect(screen.queryByRole('button', { name: 'Submit pattern' })).toBeNull()
      await act(async () => { await vi.advanceTimersByTimeAsync(3499) })
      expect(dock).not.toHaveBeenCalled()
      await act(async () => { await vi.advanceTimersByTimeAsync(1) })
      expect(card.classList.contains('is-expanded')).toBe(false)
      expect(editor.classList.contains('is-intro-active')).toBe(true)
      expect(dock).toHaveBeenCalledOnce()
      expect(screen.queryByRole('button', { name: 'Submit pattern' })).toBeNull()
      await act(async () => finishDocking())
      expect(editor.classList.contains('is-intro-active')).toBe(false)
      expect(editor.classList.contains('has-revealed-intro')).toBe(true)
      expect(screen.getByRole('button', { name: 'Submit pattern' })).toBeTruthy()
    } finally {
      if (animate) Object.defineProperty(HTMLElement.prototype, 'animate', animate)
      else Reflect.deleteProperty(HTMLElement.prototype, 'animate')
    }
  })

  it('shows the overall prompt theme for 3 seconds before the first prompt when a challenge theme is set', async () => {
    vi.useFakeTimers()
    room = { ...room, game_mode: 'ai_secret', challenge_theme: 'Space Opera' }
    const animate = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'animate')
    let finishDocking!: () => void
    const dock = vi.fn(() => ({
      finished: new Promise<void>(resolve => { finishDocking = resolve }),
      cancel: vi.fn(),
    }))
    Object.defineProperty(HTMLElement.prototype, 'animate', { configurable: true, value: dock })
    try {
      render(<MusicEditor session={session} apiBaseUrl="https://game.example/api" />)
      await act(async () => {})
      expect(screen.getByRole('region', { name: 'Overall prompt theme' }).textContent).toContain('Space Opera')
      expect(screen.queryByRole('region', { name: 'Your assignment' })).toBeNull()
      await act(async () => { await vi.advanceTimersByTimeAsync(2999) })
      expect(screen.getByRole('region', { name: 'Overall prompt theme' })).toBeTruthy()
      await act(async () => { await vi.advanceTimersByTimeAsync(1) })
      expect(screen.queryByRole('region', { name: 'Overall prompt theme' })).toBeNull()
      const card = screen.getByRole('region', { name: 'Your assignment' })
      vi.spyOn(card, 'getBoundingClientRect')
        .mockReturnValueOnce(new DOMRect(30, 30, 900, 700))
        .mockReturnValueOnce(new DOMRect(20, 80, 920, 110))
      expect(card.classList.contains('is-expanded')).toBe(true)
      await act(async () => { await vi.advanceTimersByTimeAsync(3500) })
      expect(dock).toHaveBeenCalledOnce()
      await act(async () => finishDocking())
      expect(screen.getByRole('button', { name: 'Submit pattern' })).toBeTruthy()
    } finally {
      if (animate) Object.defineProperty(HTMLElement.prototype, 'animate', animate)
      else Reflect.deleteProperty(HTMLElement.prototype, 'animate')
    }
  })

  it('adds and plays a starter beat without replacing edits or submitting it', async () => {
    await openEditor()
    expect(screen.getByText('Your turn · Round 1')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('Kick, step 2'))
    fireEvent.click(screen.getByRole('button', { name: 'Add and play starter beat' }))
    await screen.findByText('Playing')
    expect(startPlayback).toHaveBeenCalledOnce()
    const [played] = startPlayback.mock.calls[0]
    expect(played.tracks.find(track => track.instrument === 'kick')?.steps.slice(0, 5))
      .toEqual([true, true, false, false, true])
    expect(screen.getByLabelText('Kick, step 1').getAttribute('aria-pressed')).toBe('true')
    expect(posts).toHaveLength(0)
  })

  it('previews the instrument only when a grid step is switched on', async () => {
    await openEditor()
    const step = screen.getByLabelText('Snare, step 3')

    fireEvent.click(step)
    expect(step.getAttribute('aria-pressed')).toBe('true')
    expect(previewInstrument).toHaveBeenCalledExactlyOnceWith('snare')

    fireEvent.click(step)
    expect(step.getAttribute('aria-pressed')).toBe('false')
    expect(previewInstrument).toHaveBeenCalledOnce()
  })

  it('counts down to the server deadline and waits without submitting or advancing', async () => {
    vi.useFakeTimers()
    room.round_deadline = new Date(Date.now() + 2000).toISOString()
    let resolveAssignment!: (response: Response) => void
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify(room)))
    fetchMock.mockImplementationOnce(() => new Promise(resolve => { resolveAssignment = resolve }))
    render(<MusicEditor session={session} apiBaseUrl="https://game.example/api" />)
    await act(async () => {})
    expect(screen.getByText('Loading your turn…')).toBeTruthy()
    expect(screen.getByRole('timer').textContent).toBe('00:02')
    await act(async () => resolveAssignment(new Response(JSON.stringify({ assignment }))))

    expect(screen.getByRole('timer').textContent).toBe('00:02')
    await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
    expect(screen.getByRole('timer').textContent).toBe('00:01')
    await act(async () => { await vi.advanceTimersByTimeAsync(1000) })

    expect(screen.getByRole('timer').textContent).toBe('00:00')
    expect(screen.getByText(/time’s up.*waiting for the server/i).getAttribute('role')).toBe('status')
    expect(screen.getByText('Round 1 of 4')).toBeTruthy()
    expect((screen.getByLabelText('Kick, step 1') as HTMLButtonElement).disabled).toBe(true)
    const submit = screen.getByRole<HTMLButtonElement>('button', { name: 'Submit pattern' })
    expect(submit.disabled).toBe(true)
    fireEvent.click(submit)
    expect(posts).toHaveLength(0)
    expect(fetchMock.mock.calls.every(([url]) => !String(url).endsWith('/advance'))).toBe(true)
  })

  it('shows the round-one prompt and posts the edited pattern using authenticated server assignment', async () => {
    await openEditor()
    expect(screen.getByText('A robot in a haunted arcade')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('Kick, step 1'))
    fireEvent.change(screen.getByLabelText('Tempo BPM'), { target: { value: '150' } })
    fireEvent.click(screen.getByRole('button', { name: 'Submit pattern' }))
    await screen.findByText('Pattern submitted. Waiting for the other players.')
    expect(posts).toHaveLength(1)
    expect(posts[0]).toMatchObject({ chain_id: 'chain-a', expected_round: 1, pattern: { tempo: 150 } })
    expect(posts[0].pattern.tracks[0].steps[0]).toBe(true)
    expect(posts[0].submission_id).toBeTruthy()
    expect(JSON.stringify(posts[0])).not.toContain('private-token')
  })

  it('loads later-round notes and tempo, hides the original prompt and adds a missing instrument', async () => {
    room.current_round = 2
    const pattern = createPattern()
    pattern.tempo = 90
    pattern.tracks = [pattern.tracks[0]]
    pattern.tracks[0].steps[3] = true
    assignment = { kind: 'pattern', chain_id: 'chain-b', round: 2, previous_version_id: 'v1', pattern }
    // Even an accidental extra prompt field from the API must stay hidden.
    Object.assign(assignment, { prompt: 'Secret original prompt' })
    await openEditor()
    expect(screen.queryByText('Secret original prompt')).toBeNull()
    expect(screen.getByLabelText('Kick, step 4').getAttribute('aria-pressed')).toBe('true')
    expect((screen.getByLabelText('Tempo BPM') as HTMLInputElement).value).toBe('90')
    fireEvent.change(screen.getByLabelText('Add instrument'), { target: { value: 'bass' } })
    fireEvent.click(screen.getByLabelText('Bass, step 1'))
    fireEvent.click(screen.getByRole('button', { name: 'Submit pattern' }))
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0].pattern.tracks.map((track) => track.instrument)).toEqual(['kick', 'bass'])
    expect(posts[0].pattern.tracks[1].steps[0]).toBe(true)
  })

  it('polls room progress and keeps edits without refetching the assignment until the round changes', async () => {
    vi.useFakeTimers()
    room.round_deadline = new Date(Date.now() + 60_000).toISOString()
    const assignmentRequests = () => fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/assignment'))
    const view = render(<MusicEditor session={session} apiBaseUrl="https://game.example/api" />)
    await act(async () => {})
    expect(assignmentRequests()).toHaveLength(1)
    fireEvent.click(screen.getByLabelText('Kick, step 1'))
    room = { ...room, submitted_player_ids: ['alex'], state_version: 5 }
    await act(async () => { await vi.advanceTimersByTimeAsync(58_000) })
    expect(screen.getByText('1 of 4 submitted')).toBeTruthy()
    expect(assignmentRequests()).toHaveLength(1)
    expect(fetchMock).toHaveBeenCalledTimes(31)
    expect(screen.getByLabelText('Kick, step 1').getAttribute('aria-pressed')).toBe('true')
    view.rerender(<MusicEditor session={session} apiBaseUrl="https://game.example/api" onEnding={vi.fn()} />)
    await act(async () => {})
    expect(assignmentRequests()).toHaveLength(1)
    const pattern = createPattern()
    pattern.tempo = 85
    pattern.tracks[1].steps[7] = true
    room = { ...room, current_round: 2, submitted_player_ids: [], state_version: 6,
      round_deadline: new Date(Date.now() + 62_000).toISOString() }
    assignment = { kind: 'pattern', chain_id: 'chain-b', round: 2, previous_version_id: 'v2', pattern }
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000) })
    expect(assignmentRequests()).toHaveLength(2)
    expect(screen.queryByText('A robot in a haunted arcade')).toBeNull()
    expect(screen.getByLabelText('Kick, step 1').getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByLabelText('Snare, step 8').getAttribute('aria-pressed')).toBe('true')
    expect((screen.getByLabelText('Tempo BPM') as HTMLInputElement).value).toBe('85')
  })

  it('replaces an unsent draft when the server rotates the assignment after timeout', async () => {
    vi.useFakeTimers()
    room.round_deadline = new Date(Date.now() + 2000).toISOString()
    render(<MusicEditor session={session} apiBaseUrl="https://game.example/api" />)
    await act(async () => {})
    fireEvent.click(screen.getByLabelText('Kick, step 1'))
    fireEvent.change(screen.getByLabelText('Tempo BPM'), { target: { value: '150' } })

    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    expect(screen.getByText(/waiting for the server/i)).toBeTruthy()
    expect(screen.getByLabelText('Kick, step 1').getAttribute('aria-pressed')).toBe('true')

    const pattern = createPattern()
    pattern.tempo = 85
    pattern.tracks[1].steps[7] = true
    room = { ...room, current_round: 2, state_version: 5, round_deadline: new Date(Date.now() + 60_000).toISOString() }
    assignment = { kind: 'pattern', chain_id: 'chain-b', round: 2, previous_version_id: 'v2', pattern }
    Object.assign(assignment, { prompt: 'A robot in a haunted arcade' })

    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    expect(screen.getByText('Round 2 of 4')).toBeTruthy()
    expect(screen.queryByText(/waiting for the server/i)).toBeNull()
    expect(screen.queryByText('A robot in a haunted arcade')).toBeNull()
    expect(screen.getByRole('timer').textContent).toBe('00:58')
    expect(screen.getByLabelText('Kick, step 1').getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByLabelText('Snare, step 8').getAttribute('aria-pressed')).toBe('true')
    expect((screen.getByLabelText('Tempo BPM') as HTMLInputElement).value).toBe('85')
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Submit pattern' }).disabled).toBe(false)
    expect(posts).toHaveLength(0)
  })

  it('retries an identical submission after network failure and after reloading the editor', async () => {
    const view = await openEditor()
    loseResponse = true
    fireEvent.click(screen.getByLabelText('Kick, step 5'))
    fireEvent.click(screen.getByRole('button', { name: 'Submit pattern' }))
    await screen.findByText('Connection lost')
    expect((screen.getByLabelText('Kick, step 1') as HTMLButtonElement).disabled).toBe(true)
    view.unmount()
    render(<MusicEditor session={session} apiBaseUrl="https://game.example/api" />)
    await screen.findByRole('button', { name: 'Retry submission' })
    expect(screen.getByLabelText('Kick, step 5').getAttribute('aria-pressed')).toBe('true')
    loseResponse = false
    fireEvent.click(screen.getByRole('button', { name: 'Retry submission' }))
    await screen.findByText('Pattern submitted. Waiting for the other players.')
    expect(posts).toHaveLength(2)
    expect(posts[1]).toEqual(posts[0])
  })

  it('unlocks a pattern rejected by validation so the player can correct and resubmit it', async () => {
    await openEditor()
    responseStatus = 422
    fireEvent.click(screen.getByRole('button', { name: 'Submit pattern' }))
    await screen.findByText('Submission rejected')
    expect((screen.getByLabelText('Kick, step 1') as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(screen.getByLabelText('Kick, step 1'))
    responseStatus = 200
    fireEvent.click(screen.getByRole('button', { name: 'Submit pattern' }))
    await screen.findByText('Pattern submitted. Waiting for the other players.')
    expect(posts[1].submission_id).not.toBe(posts[0].submission_id)
    expect(posts[1].pattern.tracks[0].steps[0]).toBe(true)
  })

  it('shows the backend 501 blocker and retries only when requested', async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation(async () => new Response('{}', { status: 501 }))
    render(<MusicEditor session={session} apiBaseUrl="https://game.example/api" />)
    await act(async () => {})
    expect(screen.getByText(/The game API is not implemented yet/)).toBeTruthy()
    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Retry connection' }))
    await act(async () => {})
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('shows waiting, enters the shared ending and never offers an early client-side advance', async () => {
    vi.useFakeTimers()
    room.submitted_player_ids = ['sam']
    render(<MusicEditor session={session} apiBaseUrl="https://game.example/api" />)
    await act(async () => {})
    expect(screen.getByText('Pattern submitted. Waiting for the other players.')).toBeTruthy()
    room = { ...room, status: 'listening', state_version: 6 }
    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    expect(screen.getByText('All patterns submitted')).toBeTruthy()
    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    expect(screen.getByText('Shared musical ending')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Submit pattern' })).toBeNull()
    expect(fetchMock.mock.calls.every(([url]) => !String(url).endsWith('/advance'))).toBe(true)
  })
})
