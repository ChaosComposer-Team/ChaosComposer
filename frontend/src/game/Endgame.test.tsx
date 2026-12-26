// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Endgame from './Endgame'
import CompositionPlayer from './CompositionPlayer'
import LobbyRoom from '../lobby/LobbyRoom'
import { createPattern } from '../sequencer/pattern'
import type { EndgameState, EndingStage } from './endgameTypes'

const realtime = vi.hoisted(() => ({ event: () => {}, online: (() => {}) as (online: boolean) => void, stop: vi.fn() }))
const audio = vi.hoisted(() => ({ start: vi.fn(async () => true), stop: vi.fn(), dispose: vi.fn() }))
vi.mock('../lobby/realtime', () => ({ connectLobbyRealtime: (_: unknown, handlers: { onRoomChanged: () => void; onConnectedChange: (online: boolean) => void }) => {
  realtime.event = handlers.onRoomChanged; realtime.online = handlers.onConnectedChange
  return realtime.stop
} }))
vi.mock('../sequencer/audio', () => ({ SequencerPlayer: class {
  onStep: (step: number | null) => void
  onStop: () => void
  constructor(onStep: (step: number | null) => void, onStop: () => void) { this.onStep = onStep; this.onStop = onStop }
  start = audio.start
  stop() { audio.stop(); this.onStep(null); this.onStop() }
  dispose() { audio.dispose() }
} }))

const session = { session_code: 'K7QX', player_id: 'p2', player_token: 'private-token' }
let state: EndgameState
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>
let rejectAction = false
let commands: { action: string; fields: Record<string, unknown> }[]
const pattern = createPattern()

function setStage(stage: EndingStage) {
  state = { ...state, stage, room: { ...state.room, status: stage, state_version: state.room.state_version + 1 } }
}

function reveal() {
  state.guesses = [{ player_id: 'p2', text: 'Aliens at a rave' }, { player_id: 'p3', text: 'Ghosts on roller skates' }]
}

function revealPrompt() {
  state.chain = { ...state.chain!, original_prompt: 'An alien at a disco', prompt_creator_id: 'p1',
    versions: [1, 2, 3, 4].map(round => ({ version_id: `v${round}`, round, player_id: `p${round}`, player_name: ['Earl', 'Paul', 'Adrian', 'Tharun'][round - 1], pattern: { ...pattern, tempo: 90 + round }, automatically_generated: false })) }
}

beforeEach(() => {
  vi.clearAllMocks()
  audio.start.mockResolvedValue(true)
  rejectAction = false; commands = []
  state = {
    room: { session_code: 'K7QX', status: 'listening', state_version: 20, current_round: 4, total_rounds: 4, max_players: 6,
      round_deadline: new Date(Date.now() + 45000).toISOString(), prompted_player_ids: ['p1', 'p2', 'p3', 'p4'], submitted_player_ids: [],
      players: ['Earl', 'Paul', 'Adrian', 'Tharun'].map((name, index) => ({ player_id: `p${index + 1}`, name, is_host: index === 0, is_ready: true })) },
    stage: 'listening', chain_index: 0, chain_count: 4, chain: { chain_id: 'chain_1', pattern },
    can_guess: true, my_guess: null, my_favourite: null, my_rating: null,
    guess_progress: { submitted: 0, eligible: 2 },
    voting_progress: { favourites: { submitted: 0, eligible: 4 }, ratings: { submitted: 0, eligible: 4 } },
    ai_evaluation: null,
  }
  fetchMock = vi.fn<typeof fetch>(async (url, init) => {
    expect(init?.headers).toMatchObject({ 'X-Player-Token': 'private-token' })
    if (init?.method === 'POST') {
      const fields = JSON.parse(String(init.body))
      const action = String(url).split('/').pop()!
      commands.push({ action, fields })
      if (rejectAction) throw new Error('Network unavailable. Retry your submission.')
      if (action === 'guess') state.my_guess = fields.text
      if (action === 'favourite') state.my_favourite = fields.target_player_id
      if (action === 'rating') state.my_rating = fields.rating
      state.room.state_version++
    }
    return new Response(JSON.stringify(String(url).includes('/endgame') ? state : state.room), { status: 200 })
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals() })
async function open() { const view = render(<Endgame session={session} />); await act(async () => {}); return view }
async function sync() { await act(async () => realtime.event()) }

describe('shared musical ceremony', () => {
  it('restores the ending through the lobby and releases its old real-time subscription', async () => {
    render(<LobbyRoom session={session} onExit={vi.fn()} onOpenEditor={vi.fn()} />)
    await act(async () => {})
    expect(screen.getByRole('heading', { name: 'Listen to the chaos.' })).toBeTruthy()
    expect(realtime.stop).toHaveBeenCalledOnce()
  })

  it('returns to rooms through the supported end-of-session action', async () => {
    setStage('finished'); state.results = { best_tracks: [], fan_favourites: [], ai_evaluation: null }
    const exit = vi.fn()
    render(<Endgame session={session} onExit={exit} />)
    await act(async () => {})
    fireEvent.click(screen.getByRole('button', { name: /Back to rooms/ }))
    expect(exit).toHaveBeenCalledOnce()
    expect(screen.getByText('AI results not available yet')).toBeTruthy()
  })

  it('credits secret challenges to the game instead of a player or a fallback', async () => {
    state.room.game_mode = 'ai_secret'
    revealPrompt()
    state.chain = { ...state.chain!, prompt_creator_id: undefined, prompt_automatically_generated: true }
    setStage('prompt_reveal')
    await open()
    expect(screen.getByText('Secret challenge from the game')).toBeTruthy()
    expect(screen.queryByText('Automatic fallback prompt')).toBeNull()
  })

  it('plays actual saved data, pauses, replays and disposes on leaving', async () => {
    const view = await open()
    expect(screen.getByText('TRACK 01 / 04')).toBeTruthy()
    expect(screen.queryByText('An alien at a disco')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Enable audio & play/ }))
    await act(async () => {})
    expect(audio.start).toHaveBeenLastCalledWith(pattern, 0)
    fireEvent.click(screen.getByRole('button', { name: /Pause/ }))
    expect(audio.stop).toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: /Replay/ }))
    await act(async () => {})
    expect(audio.start).toHaveBeenLastCalledWith(pattern, 0)
    expect(screen.getByRole('progressbar', { name: 'Audio progress' })).toBeTruthy()
    view.unmount(); expect(audio.dispose).toHaveBeenCalled(); expect(realtime.stop).toHaveBeenCalled()
  })

  it('submits a private guess and shows a waiting state with submission progress', async () => {
    setStage('guessing'); await open()
    fireEvent.change(screen.getByLabelText('What was the original inspiration?'), { target: { value: 'Aliens at a rave' } })
    fireEvent.click(screen.getByRole('button', { name: /Submit guess/ }))
    await act(async () => {})
    expect(commands[0]).toEqual({ action: 'guess', fields: { chain_id: 'chain_1', expected_stage: 'guessing', text: 'Aliens at a rave' } })
    expect(screen.getByText('✓ Guess saved')).toBeTruthy()
    expect(screen.getByText('Waiting for the other guesses…')).toBeTruthy()
    expect(screen.queryByText('Ghosts on roller skates')).toBeNull()
    expect(screen.getByText('Guesses: 0 of 2 submitted')).toBeTruthy()
  })

  it('retains the same guess for a safe retry after a network error', async () => {
    setStage('guessing'); rejectAction = true; await open()
    fireEvent.change(screen.getByLabelText('What was the original inspiration?'), { target: { value: 'Alien theory' } })
    fireEvent.click(screen.getByRole('button', { name: /Submit guess/ }))
    await act(async () => {})
    expect(screen.getByRole('alert').textContent).toContain('Network unavailable')
    expect(screen.getByLabelText('What was the original inspiration?').hasAttribute('disabled')).toBe(true)
    rejectAction = false
    fireEvent.click(screen.getByRole('button', { name: 'Retry same guess' }))
    await act(async () => {})
    expect(commands[0]).toEqual(commands[1])
    expect(screen.getByText('✓ Guess saved')).toBeTruthy()
  })

  it('restores submitted guesses and excludes players who knew the prompt', async () => {
    setStage('guessing'); state.my_guess = 'Saved before refresh'; const view = await open()
    expect(screen.getByText(/Saved before refresh/)).toBeTruthy()
    expect(screen.queryByRole('textbox')).toBeNull()
    view.unmount(); state.my_guess = null; state.can_guess = false
    await open()
    expect(screen.getByText(/You already knew this prompt/)).toBeTruthy()
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('synchronizes guess reveal before the original prompt and shows real player identities', async () => {
    setStage('guessing'); await open()
    setStage('guess_reveal'); reveal(); await sync()
    expect(screen.getByText('“Aliens at a rave”')).toBeTruthy()
    expect(screen.getByText('Paul')).toBeTruthy()
    expect(screen.getByText('Adrian')).toBeTruthy()
    expect(screen.queryByRole('region', { name: 'Original prompt' })).toBeNull()
    expect(screen.getByText('AI guess evaluation')).toBeTruthy()
    expect(screen.getByText('Coming soon')).toBeTruthy()
    expect(screen.queryByText(/\d+%/)).toBeNull()
    setStage('prompt_reveal'); revealPrompt(); await sync()
    expect(screen.getByRole('region', { name: 'Original prompt' }).textContent).toContain('An alien at a disco')
    expect(screen.getByText('Dreamed up by Earl')).toBeTruthy()
  })

  it('plays an attributed historical version without sending shared state mutations', async () => {
    setStage('prompt_reveal'); reveal(); revealPrompt(); await open()
    fireEvent.click(screen.getByRole('button', { name: /ROUND 2.*Paul/ }))
    fireEvent.click(screen.getByRole('button', { name: /Replay/ }))
    await act(async () => {})
    expect(audio.start).toHaveBeenLastCalledWith(state.chain!.versions![1].pattern, 0)
    expect(screen.getByRole('region', { name: 'Round 2 · Paul' })).toBeTruthy()
    expect(commands).toHaveLength(0)
  })

  it('submits favourite and star rating independently, excludes self and restores both', async () => {
    setStage('voting'); reveal(); revealPrompt(); state.favourite_targets = ['p3']; await open()
    const own = screen.getByRole('button', { name: /Paul.*Aliens/ })
    expect(own.hasAttribute('disabled')).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: /Adrian.*Ghosts/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Submit favourite guess' }))
    await act(async () => {})
    expect(screen.getByText('✓ Favourite guess saved')).toBeTruthy()
    expect(screen.queryByText('✓ Composition rating saved')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '4 stars' }))
    expect(screen.getByText('4 of 5 stars selected')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Submit music rating' }))
    await act(async () => {})
    expect(screen.getByText('All your votes are in. Waiting for the room…')).toBeTruthy()
    expect(commands.map(command => command.action)).toEqual(['favourite', 'rating'])
    cleanup(); await open()
    expect(screen.getByText('✓ Favourite guess saved')).toBeTruthy()
    expect(screen.getByText('✓ Composition rating saved')).toBeTruthy()
    expect(screen.queryByText(/average/i)).toBeNull()
  })

  it('marks a favourite vote unavailable when there is no alternative', async () => {
    setStage('voting'); state.favourite_targets = []; reveal(); await open()
    expect(screen.getByText(/Favourite vote unavailable/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Submit favourite guess' })).toBeNull()
    expect(screen.getByRole('button', { name: '5 stars' })).toBeTruthy()
  })

  it('recovers authoritative state on reconnection and ignores older events', async () => {
    setStage('guessing'); await open()
    setStage('guess_reveal'); reveal()
    await act(async () => realtime.online(true))
    expect(screen.getByText('The room’s theories')).toBeTruthy()
    expect(screen.getByText(/Live · Room/)).toBeTruthy()
    state = { ...state, stage: 'guessing', room: { ...state.room, state_version: 0 } }
    await sync()
    expect(screen.getByText('The room’s theories')).toBeTruthy()
  })

  it('polls when real-time is unavailable and stops old-track audio', async () => {
    vi.useFakeTimers(); await open()
    state = { ...state, chain_index: 1, chain: { chain_id: 'chain_2', pattern: { ...pattern, tempo: 143 } }, room: { ...state.room, state_version: 22 } }
    await act(async () => vi.advanceTimersByTimeAsync(2000))
    expect(screen.getByText('TRACK 02 / 04')).toBeTruthy()
    expect(audio.dispose).toHaveBeenCalled()
    expect(screen.queryByText(/An alien at a disco/)).toBeNull()
  })

  it('renders actual rankings, joint places, unrated tracks and the AI award placeholder', async () => {
    revealPrompt(); const chain = state.chain!
    setStage('finished')
    state.chains = [chain, { ...chain, chain_id: 'chain_2', original_prompt: 'Ghost disco' }, { ...chain, chain_id: 'chain_3', original_prompt: 'Silent stars' }]
    state.results = {
      best_tracks: [{ chain_id: 'chain_1', average: 4.5, rating_count: 4, rating_total: 18, rank: 1 },
        { chain_id: 'chain_2', average: 4.5, rating_count: 2, rating_total: 9, rank: 1 },
        { chain_id: 'chain_3', average: null, rating_count: 0, rating_total: 0, rank: null }],
      fan_favourites: [{ player_id: 'p2', votes: 5, rank: 1, most_popular_guess: { chain_id: 'chain_1', text: 'Aliens at a rave', votes: 3 } }],
      ai_evaluation: null,
    }
    await open()
    expect(screen.getByRole('heading', { name: 'The Chaos Awards' })).toBeTruthy()
    expect(screen.getByText('Unrated')).toBeTruthy()
    expect(screen.getByText('5 favourite-guess votes')).toBeTruthy()
    expect(screen.getByText('Master Guesser')).toBeTruthy()
    expect(screen.getByText('AI results not available yet')).toBeTruthy()
    expect(screen.getAllByText('#1').length).toBeGreaterThan(2)
    expect(screen.queryByText(/\d+%/)).toBeNull()
  })
})

describe('browser audio restrictions and shared starts', () => {
  it('unlocks through a gesture and joins a later shared start without duplicate starts', async () => {
    const view = render(<CompositionPlayer pattern={pattern} />)
    fireEvent.click(screen.getByRole('button', { name: /Enable audio/ }))
    await act(async () => {})
    const stamp = new Date().toISOString()
    view.rerender(<CompositionPlayer pattern={pattern} sharedStart={stamp} />)
    await act(async () => {})
    const count = audio.start.mock.calls.length
    expect(count).toBe(2)
    view.rerender(<CompositionPlayer pattern={{ ...pattern }} sharedStart={stamp} />)
    await act(async () => {})
    expect(audio.start.mock.calls.length).toBe(count)
  })

  it('offers audio recovery when the browser rejects playback', async () => {
    audio.start.mockRejectedValueOnce(new Error('Browser blocked audio'))
    render(<CompositionPlayer pattern={pattern} />)
    fireEvent.click(screen.getByRole('button', { name: /Enable audio/ }))
    await act(async () => {})
    expect(screen.getByRole('alert').textContent).toContain('Browser blocked audio')
    fireEvent.click(screen.getByRole('button', { name: /Enable audio/ }))
    await act(async () => {})
    expect(screen.getByRole('button', { name: /Pause/ })).toBeTruthy()
  })
})
