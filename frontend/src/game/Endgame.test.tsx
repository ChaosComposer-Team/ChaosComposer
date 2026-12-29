// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Endgame from './Endgame'
import CompositionPlayer from './CompositionPlayer'
import LobbyRoom from '../lobby/LobbyRoom'
import { createPattern } from '../sequencer/pattern'
import type { EndgameState, EndingStage, MatchLimitation, PromptMatch, PromptMatching } from './endgameTypes'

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
  setVolume = vi.fn()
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
  it('announces guessing with a countdown and reminds a player of a prompt they already know', async () => {
    vi.useFakeTimers()
    await open()
    expect(screen.getByText('Listening is open')).toBeTruthy()
    setStage('guessing')
    state.can_guess = false
    state.chain = { ...state.chain!, known_prompt: 'An alien at a disco', known_prompt_role: 'author' }
    state.room.round_started_at = new Date(Date.now() - 225_000).toISOString()
    state.room.round_deadline = new Date(Date.now() + 15_000).toISOString()
    await sync()
    expect(screen.getByText('Guessing is open')).toBeTruthy()
    expect(screen.getByText('Guessing begins')).toBeTruthy()
    expect(screen.getByRole('timer', { name: 'Time left in this stage' }).textContent).toBe('00:15')
    expect(screen.getByText('Theories reveal when time runs out')).toBeTruthy()
    expect(screen.getByText('Time running out')).toBeTruthy()
    expect(screen.getByLabelText('The prompt you already knew').textContent).toBe('This was your prompt:“An alien at a disco”')
    setStage('guess_reveal')
    state.room.round_deadline = new Date(Date.now() + 3_000).toISOString()
    await sync()
    expect(screen.getByText('The room’s theories are revealed')).toBeTruthy()
    expect(screen.getByRole('timer').textContent).toBe('00:03')
    expect(screen.getByText('Next: how this track came to be')).toBeTruthy()
    expect(screen.queryByText('Time running out')).toBeNull()
    setStage('prompt_reveal')
    revealPrompt()
    state.room.round_deadline = new Date(Date.now() + 10_000).toISOString()
    await sync()
    expect(screen.getByText('The original prompt is revealed')).toBeTruthy()
    expect(screen.getAllByRole('timer')).toHaveLength(1)
    expect(screen.getByText('Voting opens next')).toBeTruthy()
    expect(screen.queryByText('Time running out')).toBeNull()
  })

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
    expect(screen.getByText('AI evaluation not requested.')).toBeTruthy()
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

  it('plays actual saved data, pauses and disposes on leaving', async () => {
    const view = await open()
    expect(screen.getByText('TRACK 01 / 04')).toBeTruthy()
    expect(screen.queryByText('An alien at a disco')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Enable audio & play/ }))
    await act(async () => {})
    expect(audio.start).toHaveBeenLastCalledWith(pattern, 0)
    fireEvent.click(screen.getByRole('button', { name: /Pause/ }))
    expect(audio.stop).toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /Replay/ })).toBeNull()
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

  it('allows retrying a guess after a polling restart cancels its request', async () => {
    setStage('guessing')
    const view = await open()
    fetchMock.mockImplementationOnce((_url, init) => new Promise((_resolve, reject) => {
      init?.signal?.addEventListener('abort', () => reject(init.signal?.reason), { once: true })
    }))
    fireEvent.change(screen.getByLabelText('What was the original inspiration?'), { target: { value: 'Alien theory' } })
    fireEvent.click(screen.getByRole('button', { name: /Submit guess/ }))
    expect(screen.getByRole('button', { name: 'Saving…' })).toHaveProperty('disabled', true)

    view.rerender(<Endgame session={session} onPlayAgain={vi.fn()} />)
    await act(async () => {})
    fireEvent.click(screen.getByRole('button', { name: 'Retry same guess' }))
    await act(async () => {})
    expect(commands[0]?.fields.text).toBe('Alien theory')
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
    expect(screen.getAllByText('Paul').length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText('Adrian').length).toBeGreaterThanOrEqual(1)
    expect(screen.queryByRole('region', { name: 'Original prompt' })).toBeNull()
    expect(screen.queryByText('AI guess evaluation')).toBeNull()
    expect(screen.queryByText('Coming soon')).toBeNull()
    expect(screen.queryByText(/\d+%/)).toBeNull()
    setStage('prompt_reveal'); revealPrompt(); await sync()
    expect(screen.getByRole('region', { name: 'Original prompt' }).textContent).toContain('An alien at a disco')
    expect(screen.getByText('Dreamed up by Earl')).toBeTruthy()
  })

  it('plays an attributed historical version without sending shared state mutations', async () => {
    setStage('prompt_reveal'); reveal(); revealPrompt(); await open()
    fireEvent.click(screen.getByRole('button', { name: /Version 2, Paul/ }))
    fireEvent.click(screen.getByRole('button', { name: /play/i }))
    await act(async () => {})
    expect(audio.start).toHaveBeenLastCalledWith(state.chain!.versions![1].pattern, 0)
    expect(screen.getByRole('region', { name: 'Version 2 · Paul' })).toBeTruthy()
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
    expect(screen.getByRole('button', { name: '4 stars' }).getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(screen.getByRole('button', { name: 'Submit music rating' }))
    await act(async () => {})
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
    expect(screen.getByText(/Connected · Room/)).toBeTruthy()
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

  it('renders human awards independently when AI has not been requested', async () => {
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
    expect(screen.getByText(/Unrated/)).toBeTruthy()
    expect(screen.getByText('5 votes')).toBeTruthy()
    expect(screen.queryByLabelText('Player completion status')).toBeNull()
    expect(screen.getByText('Master Guesser')).toBeTruthy()
    expect(screen.getByText('AI evaluation not requested.')).toBeTruthy()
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

describe('AI results from the authoritative endgame response', () => {
  function completedScores() {
    state.ai_evaluation = {
      status: 'completed', scoring_version: 'guess-v2', results: [
        { player_id: 'p2', guess: 'Aliens at a rave', score: 84.134, classification: 'very_close',
          evaluation_method: 'embedding_cosine', raw_similarity: 0.84134, rank: 1, explanation: 'Measured text cosine 0.84134.' },
        { player_id: 'p3', guess: 'Ghosts on roller skates', score: 21.06, classification: 'unrelated',
          evaluation_method: 'embedding_cosine', raw_similarity: 0.2106, rank: 2, explanation: 'Measured text cosine 0.2106.' },
      ],
    }
  }

  it('hides AI scores and the secret prompt during guess reveal, even if a premature score payload arrives', async () => {
    reveal(); completedScores(); setStage('guess_reveal')
    await open()
    expect(screen.getByText('“Aliens at a rave”')).toBeTruthy()
    expect(screen.queryByText(/84\.1%/)).toBeNull()
    expect(screen.queryByText(/Measured text cosine/)).toBeNull()
    expect(screen.queryByText('An alien at a disco')).toBeNull()
  })

  it('displays stored scores, classifications and explanations after prompt reveal and restores them on refresh', async () => {
    reveal(); revealPrompt(); completedScores(); setStage('prompt_reveal')
    const view = await open()
    expect(screen.getByText('84.1%')).toBeTruthy()
    expect(screen.getByText('very close')).toBeTruthy()
    expect(screen.getByText('Measured text cosine 0.84134.').closest('details')?.open).toBe(false)
    expect(screen.queryByText(/not probabilities of correctness/)).toBeNull()
    expect(screen.getAllByText('Paul').length).toBeGreaterThan(0)
    view.unmount()
    await open()
    expect(screen.getByText('84.1%')).toBeTruthy()
  })

  it('receives asynchronous AI completion through the existing real-time refresh', async () => {
    reveal(); revealPrompt(); setStage('prompt_reveal')
    state.ai_evaluation = { status: 'processing', scoring_version: null, results: [] }
    await open()
    expect(screen.getAllByText('AI is scoring…')).toHaveLength(2)
    completedScores(); state.room.state_version++
    await sync()
    expect(screen.getByText('84.1%')).toBeTruthy()
    expect(screen.queryByText('AI is scoring…')).toBeNull()
  })

  it('recovers completed results through polling when SignalR is unavailable', async () => {
    vi.useFakeTimers(); reveal(); revealPrompt(); setStage('prompt_reveal')
    state.ai_evaluation = { status: 'pending', scoring_version: null, results: [] }
    await open()
    completedScores(); state.room.state_version++
    await act(async () => vi.advanceTimersByTimeAsync(2000))
    expect(screen.getByText('84.1%')).toBeTruthy()
  })

  it('keeps voting usable during unavailable AI without displaying zero scores', async () => {
    reveal(); revealPrompt(); setStage('voting')
    state.ai_evaluation = { status: 'failed', scoring_version: null, results: [] }
    state.favourite_targets = ['p3']
    await open()
    expect(screen.getAllByText('No AI score')).toHaveLength(2)
    expect(screen.queryByText(/0\.0%/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /5 stars/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Submit music rating' }))
    await act(async () => {})
    expect(commands.at(-1)?.action).toBe('rating')
  })

  function awards(status: 'completed' | 'partial' | 'pending' | 'unavailable' = 'completed') {
    setStage('finished')
    state.results = {
      best_tracks: [], fan_favourites: [{ player_id: 'p3', votes: 2, rank: 1, most_popular_guess: null }],
      ai_evaluation: { status, winner_ids: status === 'completed' ? ['p2', 'p3'] : [], rankings: [
        { player_id: 'p2', average_similarity: 81.23456, evaluated_guesses: 2, submitted_guesses: 2, eligible_chains: 2, award_eligible: true, rank: 1 },
        { player_id: 'p3', average_similarity: 81.23456, evaluated_guesses: 2, submitted_guesses: 2, eligible_chains: 2, award_eligible: true, rank: 1 },
        { player_id: 'p1', average_similarity: 100, evaluated_guesses: 1, submitted_guesses: 1, eligible_chains: 2, award_eligible: false, rank: null },
        { player_id: 'p4', average_similarity: null, evaluated_guesses: 0, submitted_guesses: 2, eligible_chains: 2, award_eligible: true, rank: null },
      ] },
    }
  }

  it('displays backend Master Guesser ties, coverage and incomplete participation separately from human awards', async () => {
    awards()
    await open()
    const master = screen.getByRole('region', { name: 'Master Guesser' })
    expect(Array.from(master.querySelectorAll('.is-winner strong')).map(item => item.textContent)).toEqual(['Paul', 'Adrian'])
    expect(screen.getAllByText('81.2%')).toHaveLength(2)
    expect(screen.getByText('Missed a guess')).toBeTruthy()
    expect(screen.getByText('Not scored')).toBeTruthy()
    expect(screen.getByText(/came closest to the real prompts/)).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Fan Favourite' })).toBeTruthy()
    expect(screen.getByText('2 votes')).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Best Track' })).toBeTruthy()
  })

  it.each(['partial', 'pending', 'unavailable'] as const)('does not announce a definitive winner for %s results', async status => {
    awards(status)
    await open()
    const messages = {
      partial: 'Partial results — no winner declared.', pending: 'AI is still scoring the guesses…', unavailable: 'AI results unavailable.',
    }
    expect(screen.getByText(messages[status])).toBeTruthy()
    expect(document.querySelector('.is-master .is-winner')).toBeNull()
  })
})

it('reduces polling while SignalR is healthy but reconciles missed events and falls back on loss',async()=>{
  vi.useFakeTimers()
  const monotonic=vi.spyOn(performance,'now').mockImplementation(()=>Date.now())
  try {
    await open();await act(async()=>realtime.online(true))
    const count=fetchMock.mock.calls.length
    await act(async()=>vi.advanceTimersByTimeAsync(4000))
    expect(fetchMock).toHaveBeenCalledTimes(count)
    setStage('guessing') // No notification delivered.
    await act(async()=>vi.advanceTimersByTimeAsync(2000))
    expect(screen.getByRole('heading',{name:'What inspired this track?'})).toBeTruthy()
    const healthy=fetchMock.mock.calls.length
    await act(async()=>realtime.online(false))
    await act(async()=>vi.advanceTimersByTimeAsync(2000))
    expect(fetchMock.mock.calls.length).toBeGreaterThan(healthy)
  } finally {monotonic.mockRestore()}
})

it('renders Game Ended Early screen instead of infinite loading', async () => {
  setStage('finished')
  state.ended_early = true
  state.room.ended_early = true
  await open()
  expect(screen.getByRole('heading', { name: 'Game Ended Early' })).toBeTruthy()
  expect(screen.getByText('The host ended this match early.')).toBeTruthy()
  expect(screen.queryByText('Setting the stage…')).toBeNull()
})

it('renders Game Abandoned screen when fewer than 3 players remain', async () => {
  setStage('finished')
  state.ended_early = true
  state.abandon_reason = 'not_enough_players'
  state.room.ended_early = true
  state.room.abandon_reason = 'not_enough_players'
  await open()
  expect(screen.getByRole('heading', { name: 'Game Abandoned' })).toBeTruthy()
  expect(screen.getByText('This match was abandoned.')).toBeTruthy()
  expect(screen.queryByText('Setting the stage…')).toBeNull()
})

describe('host pause', () => {
  it('lets the host hold the timer, and freezes it for everyone else without a button', async () => {
    vi.useFakeTimers()
    setStage('guessing')
    state.room.round_deadline = new Date(Date.now() + 90_000).toISOString()
    const view = render(<Endgame session={{ ...session, player_id: 'p1' }} />)
    await act(async () => {})
    fireEvent.click(screen.getByRole('button', { name: /Pause timer for everyone/ }))
    await act(async () => {})
    expect(commands.at(-1)).toEqual({ action: 'pause', fields: { paused: true } })
    view.unmount()

    state.room.paused_at = new Date(Date.now()).toISOString()
    state.room.state_version++
    await open()
    await act(async () => vi.advanceTimersByTimeAsync(20_000))
    expect(screen.getByRole('timer').textContent).toBe('01:30')
    expect(screen.getByText('The host paused the game')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /timer for everyone/ })).toBeNull()
    expect(screen.getByRole('button', { name: /Submit guess/ })).toBeTruthy()
  })

  it('stops shared listening while paused and joins the moved timeline afterwards', async () => {
    const start = Date.now()
    state.playback_started_at = new Date(start).toISOString()
    await open()
    fireEvent.click(screen.getByRole('button', { name: /Enable audio/ }))
    await act(async () => {})
    audio.stop.mockClear()
    state.room.paused_at = new Date().toISOString(); state.room.state_version++
    await sync()
    expect(audio.stop).toHaveBeenCalled()
    state.room.paused_at = null; state.playback_started_at = new Date(start + 60_000).toISOString(); state.room.state_version++
    await sync()
    expect(audio.start).toHaveBeenLastCalledWith(expect.anything(), 0, undefined, expect.objectContaining({ startAtMs: start + 60_000 }))
  })
})

describe('awards show', () => {
  const host = { ...session, player_id: 'p1' }
  function finishedShow(slide = 0, auto = false) {
    revealPrompt()
    state.chains = [{ ...state.chain!, chain_id: 'chain_1' }]
    state.chain = undefined
    setStage('finished')
    state.awards_show = { slide, auto, started_at: new Date().toISOString(), slides: 4, seconds: 9 }
    state.results = {
      best_tracks: [{ chain_id: 'chain_1', average: 4.5, rating_count: 4, rating_total: 18, rank: 1 }],
      fan_favourites: [{ player_id: 'p2', votes: 3, rank: 1, most_popular_guess: { chain_id: 'chain_1', text: 'Aliens at a rave', votes: 3 } }],
      ai_evaluation: { status: 'completed', winner_ids: ['p3'], rankings: [
        { player_id: 'p3', average_similarity: 81.25, evaluated_guesses: 2, submitted_guesses: 2, eligible_chains: 2, award_eligible: true, rank: 1 }] },
    }
  }

  it('reveals one award at a time for the room and never puts later winners in the page', async () => {
    finishedShow()
    await open()
    expect(screen.getByRole('heading', { name: 'That’s a wrap!' })).toBeTruthy()
    expect(document.body.textContent).not.toContain('Adrian')
    expect(screen.queryByRole('button', { name: /First award|Autoplay/ })).toBeNull()
    state.awards_show!.slide = 1; state.room.state_version++
    state.awards_show = { ...state.awards_show! }
    await sync()
    expect(screen.getByRole('heading', { name: 'Fan Favourite' })).toBeTruthy()
    expect(screen.getByText('The player whose guesses got the most votes.')).toBeTruthy()
    expect(screen.getByText('“Aliens at a rave”')).toBeTruthy()
    expect(document.body.textContent).not.toContain('Adrian')
  })

  it('gives the host buttons and arrow keys, and ends on the final results', async () => {
    finishedShow(2)
    render(<Endgame session={host} />)
    await act(async () => {})
    fireEvent.click(screen.getByRole('button', { name: 'Next award →' }))
    await act(async () => {})
    expect(commands.at(-1)).toEqual({ action: 'awards', fields: { chain_id: 'chain_1', expected_stage: 'finished', slide: 3, auto: false } })
    fireEvent.keyDown(window, { key: 'ArrowLeft' })
    await act(async () => {})
    expect(commands.at(-1)?.fields.slide).toBe(1)
    fireEvent.click(screen.getByRole('button', { name: /Autoplay/ }))
    await act(async () => {})
    expect(commands.at(-1)?.fields).toMatchObject({ slide: 2, auto: true })
    state.awards_show = { ...state.awards_show!, slide: 4 }; state.room.state_version++
    await sync()
    expect(screen.getByRole('heading', { name: 'The Chaos Awards' })).toBeTruthy()
    expect(screen.getByRole('button', { name: /Replay awards/ })).toBeTruthy()
  })

  it('moves by itself on the shared clock and goes straight to the results after a late refresh', async () => {
    vi.useFakeTimers()
    finishedShow(1, true)
    const view = await open()
    expect(screen.getByRole('heading', { name: 'Fan Favourite' })).toBeTruthy()
    await act(async () => vi.advanceTimersByTimeAsync(9300))
    expect(screen.getByRole('heading', { name: 'Master Guesser' })).toBeTruthy()
    await act(async () => vi.advanceTimersByTimeAsync(18_000))
    expect(screen.getByRole('region', { name: 'Listen to every track' })).toBeTruthy()
    view.unmount()
    await open()
    expect(screen.queryByRole('heading', { name: 'That’s a wrap!' })).toBeNull()
    expect(screen.getByRole('region', { name: 'Listen to every track' })).toBeTruthy()
  })

  it('lets a player leave the show early, but a replay is for everyone again', async () => {
    finishedShow(1)
    await open()
    fireEvent.click(screen.getByRole('button', { name: 'Skip to results' }))
    expect(screen.getByRole('region', { name: 'Listen to every track' })).toBeTruthy()
    for (const slide of [2, 4, 0]) { state.awards_show = { ...state.awards_show!, slide }; state.room.state_version++; await sync() }
    expect(screen.getByRole('heading', { name: 'That’s a wrap!' })).toBeTruthy()
  })
})

describe('AI prompt matching', () => {
  const ready = (chain_id: string, score: number, limitations: MatchLimitation[] = []): PromptMatch => ({
    chain_id, status: 'ready', score, category: 'theme', limitations, verdict: `The kick of ${chain_id} races ahead.`,
    aspects: [
      { aspect: 'pace', fit: 9, wants: 'very fast', music_shows: 'The tempo is 168 BPM.' },
      { aspect: 'texture', fit: 3, wants: 'few instruments', music_shows: 'Five instruments play.' },
    ],
  })
  function finished(chains: PromptMatch[], winner_ids: string[], slide = 5, status: PromptMatching['status'] = 'completed') {
    revealPrompt()
    const chain = state.chain!
    state.chains = [{ ...chain, chain_id: 'chain_1', original_prompt: 'A neon chase' }, { ...chain, chain_id: 'chain_2', original_prompt: 'A sleepy whale' }]
    state.chain = undefined
    setStage('finished')
    state.awards_show = { slide, auto: false, started_at: new Date().toISOString(), slides: 5, seconds: 9 }
    state.results = {
      best_tracks: ['chain_1', 'chain_2'].map((chain_id, index) => ({ chain_id, average: 4 - index, rating_count: 4, rating_total: 16, rank: index + 1 })),
      fan_favourites: [], ai_evaluation: null, prompt_matching: { status, winner_ids, chains },
    }
  }

  it('has its own award between Master Guesser and Best Track, hidden until the room gets there', async () => {
    finished([ready('chain_1', 84), ready('chain_2', 31)], ['chain_1'], 2)
    await open()
    expect(document.body.textContent).not.toContain('races ahead')
    expect(Array.from(document.querySelectorAll('.show-progress li')).map(item => item.getAttribute('aria-label')))
      .toEqual(['Opening', 'Fan Favourite', 'Master Guesser', 'True to the Prompt', 'Best Track'])
    state.awards_show = { ...state.awards_show!, slide: 3 }; state.room.state_version++
    await sync()
    const slide = screen.getByRole('region', { name: 'True to the Prompt' })
    expect(within(slide).getByText('“A neon chase”')).toBeTruthy()
    expect(within(slide).getByText('84 out of 100')).toBeTruthy()
    expect(within(slide).getByText('The kick of chain_1 races ahead.')).toBeTruthy()
    expect(within(slide).getByText('Closest: Pace')).toBeTruthy()
    expect(within(slide).getByText('Furthest: Instruments')).toBeTruthy()
    expect(slide.querySelectorAll('.match-meter .is-lit')).toHaveLength(13)
    expect(slide.textContent).not.toContain('sleepy whale')
  })

  it('does not call a good rating far away', async () => {
    const row = ready('chain_1', 95)
    if (row.status === 'ready') row.aspects[1].fit = 8
    finished([row, ready('chain_2', 31)], ['chain_1'], 3)
    await open()
    expect(screen.getByText('Closest: Pace')).toBeTruthy()
    expect(screen.queryByText(/^Furthest/)).toBeNull()
  })

  it.each([
    ['pending', 'The AI is still reading the loops. Its scores will appear in the results.'],
    ['completed', 'No loop stayed close enough to its prompt. Chaos wins!'],
    ['unavailable', 'The AI scores are not available this time.'],
  ] as const)('explains a missing winner when the AI is %s', async (status, text) => {
    finished([{ chain_id: 'chain_1', status: 'unavailable' }, { chain_id: 'chain_2', status: 'unavailable' }], [], 3, status)
    await open()
    expect(screen.getByText(text)).toBeTruthy()
    expect(document.querySelector('.match-score')).toBeNull()
  })

  it('shows every track in the results and opens the evaluation of the chosen one', async () => {
    finished([ready('chain_1', 31), ready('chain_2', 84, ['recordings'])], ['chain_2'])
    await open()
    const panel = screen.getByRole('region', { name: 'True to the Prompt' })
    expect(within(panel).getAllByRole('button').map(button => button.textContent)).toEqual(['“A sleepy whale”84 / 100', '“A neon chase”31 / 100'])
    const details = () => screen.getByRole('region', { name: 'How well it fits the prompt' })
    expect(within(details()).getByText('31 out of 100')).toBeTruthy()
    fireEvent.click(within(panel).getByRole('button', { name: /sleepy whale/ }))
    expect(within(details()).getByText('84 out of 100')).toBeTruthy()
    expect(within(details()).getByText('Recordings in this loop were not assessed.')).toBeTruthy()
    expect(within(details()).getByText(/did not listen to the music/)).toBeTruthy()
    expect(within(details()).getByText('The tempo is 168 BPM.')).toBeTruthy()
  })

  it('gives reasons instead of a score', async () => {
    finished([{ chain_id: 'chain_1', status: 'unscored', limitations: ['song'] }, { chain_id: 'chain_2', status: 'unavailable', limitations: [] }], [])
    await open()
    const details = screen.getByRole('region', { name: 'How well it fits the prompt' })
    expect(details.textContent).toContain('cannot recognise songs')
    expect(details.textContent).not.toMatch(/\d/)
    fireEvent.click(within(screen.getByRole('region', { name: 'True to the Prompt' })).getByRole('button', { name: /sleepy whale/ }))
    expect(screen.getByText('There is no AI score for this track this time.')).toBeTruthy()
  })

  it('shows nothing about prompt matching in games without it', async () => {
    finished([], [])
    state.awards_show = { ...state.awards_show!, slides: 4, slide: 0 }
    delete state.results!.prompt_matching
    await open()
    expect(screen.getByText(/^Three awards are coming up/)).toBeTruthy()
    expect(document.querySelectorAll('.show-progress li')).toHaveLength(4)
    fireEvent.click(screen.getByRole('button', { name: 'Skip to results' }))
    expect(document.body.textContent).not.toContain('True to the Prompt')
    expect(screen.queryByRole('region', { name: 'How well it fits the prompt' })).toBeNull()
  })
})
