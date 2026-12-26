// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PromptSubmission from './PromptSubmission'
import type { PlayerSession, PromptSuggestions, SessionState } from './api'

const session: PlayerSession = { session_code: 'K7QX', player_id: 'p1', player_token: 'test-token' }
const aiIdeas: PromptSuggestions = {
  source: 'ai',
  suggestions: [
    { text: 'A penguin walking into a nightclub', category: 'scenario' },
    { text: 'Dancing Queen by ABBA', category: 'song' },
    { text: 'Creeping dread in a dark corridor', category: 'emotion' },
  ],
}
const readyMade: PromptSuggestions = { source: 'fallback', suggestions: [{ text: 'A snow globe storm', category: 'creative' }] }

let room: SessionState
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>
let suggestions: () => Promise<Response>
let bodies: Record<string, unknown>[]
let submitted: string[]
let onState: (state: SessionState) => void
let invalid: () => void

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status })
const prompt = () => screen.getByLabelText('Your prompt') as HTMLTextAreaElement
const type = (value: string) => fireEvent.change(prompt(), { target: { value } })
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))

function open() {
  const view = render(<PromptSubmission room={room} session={session} onState={onState} onInvalidSession={invalid} />)
  click('Generate prompt with AI')
  return view
}

beforeEach(() => {
  sessionStorage.clear()
  bodies = []; submitted = []; onState = vi.fn(); invalid = vi.fn()
  suggestions = async () => json(aiIdeas)
  room = {
    session_code: 'K7QX', status: 'prompt_submission', state_version: 1,
    current_round: 0, total_rounds: 3, max_players: 6, round_deadline: null,
    players: ['p1', 'p2', 'p3'].map(player_id => ({ player_id, name: player_id, is_host: player_id === 'p1', is_ready: true })),
    prompted_player_ids: [], submitted_player_ids: [],
  }
  fetchMock = vi.fn<typeof fetch>(async (url, init) => {
    expect(init?.headers).toMatchObject({ 'X-Player-Token': 'test-token' })
    if (String(url).endsWith('/prompt-suggestions')) {
      bodies.push(JSON.parse(String(init?.body)))
      return suggestions()
    }
    submitted.push(JSON.parse(String(init?.body)).prompt)
    return json(room)
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('AI prompt ideas', () => {
  it('makes no request until asked and keeps the typed draft', () => {
    render(<PromptSubmission room={room} session={session} onState={onState} onInvalidSession={invalid} />)
    type('My own idea')
    const toggle = screen.getByRole('button', { name: 'Generate prompt with AI' })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByRole('button', { name: 'Get three ideas' })).toBeNull()
    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(prompt().value).toBe('My own idea')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('fills the editable field without submitting, then submits the edited text', async () => {
    open()
    click('Get three ideas')
    await screen.findByText(/^AI ideas\./)
    expect(bodies).toEqual([{ mode: 'random', category: 'any', exclude: [] }])
    click(/A penguin/)
    expect(prompt().value).toBe('A penguin walking into a nightclub')
    expect(document.activeElement).toBe(prompt())
    expect(submitted).toEqual([])
    type('A penguin leaving a nightclub')
    click('Submit prompt')
    await waitFor(() => expect(submitted).toEqual(['A penguin leaving a nightclub']))
  })

  it('sends guidance and prompt type, and requires guidance for inspiration', async () => {
    open()
    fireEvent.click(screen.getByLabelText('Give me inspiration'))
    click('Get three ideas')
    expect(screen.getByRole('alert').textContent).toContain('Describe the kind of prompt')
    expect(fetchMock).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('What are you in the mood for?'), { target: { value: ' 2000s pop ' } })
    fireEvent.change(screen.getByLabelText('Prompt type'), { target: { value: 'genre' } })
    click('Get three ideas')
    await screen.findByText(/^AI ideas\./)
    expect(bodies).toEqual([{ mode: 'guided', category: 'genre', guidance: '2000s pop', exclude: [] }])
  })

  it('excludes the ideas on screen when asked for different ones', async () => {
    open()
    click('Get three ideas')
    await screen.findByText(/^AI ideas\./)
    click('Get different ideas')
    await waitFor(() => expect(bodies).toHaveLength(2))
    expect(bodies[1].exclude).toEqual(aiIdeas.suggestions.map(idea => idea.text))
    await screen.findByText(/^AI ideas\./)
  })

  it('asks before replacing text the player wrote, but swaps unedited ideas freely', async () => {
    open()
    type('My own idea')
    click('Get three ideas')
    await screen.findByText(/^AI ideas\./)
    click(/A penguin/)
    expect(prompt().value).toBe('My own idea')
    click('Keep my text')
    expect(prompt().value).toBe('My own idea')
    expect(document.activeElement).toBe(prompt())
    click(/A penguin/)
    click('Replace my text')
    expect(prompt().value).toBe('A penguin walking into a nightclub')
    click(/Dancing Queen/)
    expect(prompt().value).toBe('Dancing Queen by ABBA')
    type('Dancing Queen, but slow')
    click(/Creeping dread/)
    expect(prompt().value).toBe('Dancing Queen, but slow')
    expect(screen.getByRole('button', { name: 'Replace my text' })).toBeTruthy()
  })

  it('sends one request for repeated clicks and never overwrites typing while waiting', async () => {
    let finish!: (value: Response) => void
    suggestions = () => new Promise(resolve => { finish = resolve })
    open()
    const button = screen.getByRole('button', { name: 'Get three ideas' })
    const form = button.closest('form')!
    fireEvent.submit(form)
    fireEvent.submit(form)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect((screen.getByRole('button', { name: 'Finding ideas…' }) as HTMLButtonElement).disabled).toBe(true)
    type('Typed while waiting')
    expect((screen.getByRole('button', { name: 'Submit prompt' }) as HTMLButtonElement).disabled).toBe(false)
    await act(async () => finish(json(aiIdeas)))
    expect(prompt().value).toBe('Typed while waiting')
  })

  it('labels ready-made ideas and never calls them AI ideas', async () => {
    suggestions = async () => json(readyMade)
    open()
    fireEvent.click(screen.getByLabelText('Give me inspiration'))
    fireEvent.change(screen.getByLabelText('What are you in the mood for?'), { target: { value: 'opera' } })
    click('Get three ideas')
    expect((await screen.findByText(/ready-made ideas/)).textContent).toContain('may not match your request')
    expect(screen.queryByText(/^AI ideas\./)).toBeNull()
  })

  it.each([
    [503, /Could not get ideas/], [422, /guidance cannot be used/], [409, /no longer available/],
  ])('keeps manual entry working after HTTP %s and allows a retry', async (status, message) => {
    suggestions = async () => json({ detail: 'x' }, status)
    open()
    type('My own idea')
    click('Get three ideas')
    expect((await screen.findByRole('alert')).textContent).toMatch(message)
    expect(prompt().value).toBe('My own idea')
    suggestions = async () => json(aiIdeas)
    click('Get three ideas')
    await screen.findByText(/^AI ideas\./)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('reports an invalid session and rejects malformed responses', async () => {
    suggestions = async () => json({ suggestions: [], source: 'ai' })
    open()
    click('Get three ideas')
    await screen.findByRole('alert')
    suggestions = async () => json({}, 401)
    click('Get three ideas')
    await waitFor(() => expect(invalid).toHaveBeenCalledOnce())
  })

  it('cancels a pending request when the player submits their own prompt', async () => {
    suggestions = () => new Promise(() => {})
    const view = open()
    click('Get three ideas')
    const signal = fetchMock.mock.calls[0][1]?.signal
    view.rerender(<PromptSubmission room={{ ...room, prompted_player_ids: ['p1'] }} session={session}
      onState={onState} onInvalidSession={invalid} />)
    expect(screen.getByText('Prompt submitted!')).toBeTruthy()
    expect(signal?.aborted).toBe(true)
  })
})
