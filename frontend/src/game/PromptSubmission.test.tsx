// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useState } from 'react'
import PromptSubmission from './PromptSubmission'
import type { PlayerSession, SessionState } from './api'
import { readPendingPrompt } from '../lobby/session'

const session: PlayerSession = { session_code: 'K7QX', player_id: 'p1', player_token: 'test-token' }
let room: SessionState
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>
let posts: string[]
let invalid: () => void

function response(state: SessionState) {
  return new Response(JSON.stringify(state), { status: 200 })
}

function Harness() {
  const [state, setState] = useState(room)
  return <PromptSubmission room={state} session={session} onState={setState} onInvalidSession={invalid} />
}

function change(value: string) {
  fireEvent.change(screen.getByLabelText('Your prompt'), { target: { value } })
}

function accept() {
  room = { ...room, state_version: room.state_version + 1, prompted_player_ids: ['p1', 'p2'] }
  return response(room)
}

beforeEach(() => {
  sessionStorage.clear()
  posts = []
  invalid = vi.fn()
  room = {
    session_code: 'K7QX', status: 'prompt_submission', state_version: 1,
    current_round: 0, total_rounds: 4, max_players: 6,
    round_deadline: new Date(Date.now() + 60_000).toISOString(),
    players: ['p1', 'p2', 'p3', 'p4'].map(player_id => ({ player_id, name: player_id, is_host: player_id === 'p1', is_ready: true })),
    prompted_player_ids: ['p2'], submitted_player_ids: [],
  }
  fetchMock = vi.fn<typeof fetch>(async (url, init) => {
    expect(init?.headers).toMatchObject({ 'X-Player-Token': session.player_token })
    if (String(url).endsWith('/prompts')) {
      posts.push(JSON.parse(String(init?.body)).prompt)
      return accept()
    }
    return response(room)
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('prompt submission', () => {
  it('trims text, submits once and confirms authoritative progress', async () => {
    render(<Harness />)
    change('  Underwater adventure  ')
    fireEvent.click(screen.getByRole('button', { name: 'Submit prompt' }))
    expect(await screen.findByText('Prompt submitted!')).toBeTruthy()
    expect(screen.getByText('2 / 4 players submitted')).toBeTruthy()
    expect(posts).toEqual(['Underwater adventure'])
    await waitFor(() => expect(readPendingPrompt(session)).toBe(''))
  })

  it('rejects blank text and overlength input without a request', () => {
    render(<Harness />)
    const button = screen.getByRole('button', { name: 'Submit prompt' }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    change('    ')
    expect(button.disabled).toBe(true)
    change('a'.repeat(501))
    expect(button.disabled).toBe(true)
    expect(screen.getByText('501 / 500 characters')).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
    change('🎵'.repeat(500))
    expect(button.disabled).toBe(false)
  })

  it('locks duplicate requests while submitting', async () => {
    let resolve!: (value: Response) => void
    fetchMock.mockImplementationOnce(() => new Promise(done => { resolve = done }))
    render(<Harness />)
    change('Night sky')
    const button = screen.getByRole('button', { name: 'Submit prompt' })
    const form = button.closest('form')!
    fireEvent.submit(form)
    fireEvent.submit(form)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect((screen.getByRole('button', { name: 'Submitting…' }) as HTMLButtonElement).disabled).toBe(true)
    await act(async () => resolve(accept()))
    expect(screen.getByText('Prompt submitted!')).toBeTruthy()
  })

  it('checks room state after a lost response and confirms an accepted prompt', async () => {
    fetchMock.mockImplementationOnce(async () => { accept(); throw new TypeError('lost response') })
    render(<Harness />)
    change('Night sky')
    fireEvent.click(screen.getByRole('button', { name: 'Submit prompt' }))
    expect(await screen.findByText('Prompt submitted!')).toBeTruthy()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(readPendingPrompt(session)).toBe('')
  })

  it('preserves an unresolved exact retry across a refresh', async () => {
    fetchMock.mockImplementationOnce(async () => { throw new TypeError('offline') })
    const view = render(<Harness />)
    change('  Night sky  ')
    fireEvent.click(screen.getByRole('button', { name: 'Submit prompt' }))
    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(readPendingPrompt(session)).toBe('Night sky')
    view.unmount()
    render(<Harness />)
    expect((screen.getByLabelText('Your prompt') as HTMLTextAreaElement).readOnly).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Retry submission' }))
    expect(await screen.findByText('Prompt submitted!')).toBeTruthy()
    expect(posts).toEqual(['Night sky'])
  })

  it('allows editing after validation rejection and expires an invalid session', async () => {
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 422 }))
    render(<Harness />)
    change('Rejected')
    fireEvent.click(screen.getByRole('button', { name: 'Submit prompt' }))
    await screen.findByRole('alert')
    expect((screen.getByLabelText('Your prompt') as HTMLTextAreaElement).readOnly).toBe(false)
    expect(readPendingPrompt(session)).toBe('')
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 401 }))
    fireEvent.click(screen.getByRole('button', { name: 'Submit prompt' }))
    await waitFor(() => expect(invalid).toHaveBeenCalledOnce())
  })

  it.each([409, 503])('retains the submitted text and refreshes state on HTTP %s', async (status) => {
    fetchMock.mockResolvedValueOnce(new Response('{}', { status }))
    render(<Harness />)
    change('Original prompt')
    fireEvent.click(screen.getByRole('button', { name: 'Submit prompt' }))
    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(readPendingPrompt(session)).toBe('Original prompt')
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect((screen.getByLabelText('Your prompt') as HTMLTextAreaElement).readOnly).toBe(true)
  })

  it('reports an unauthorised submission without replacing the pending text', async () => {
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 403 }))
    render(<Harness />)
    change('A forest')
    fireEvent.click(screen.getByRole('button', { name: 'Submit prompt' }))
    expect((await screen.findByRole('alert')).textContent).toContain('not authorised')
    expect(readPendingPrompt(session)).toBe('A forest')
  })

  it('shows accepted status when reloaded and never displays the form again', () => {
    accept()
    render(<Harness />)
    expect(screen.getByText('Prompt submitted!')).toBeTruthy()
    expect(screen.queryByLabelText('Your prompt')).toBeNull()
  })

  it('counts down the server deadline without making a progression request', async () => {
    vi.useFakeTimers()
    room.round_deadline = new Date(Date.now() + 2000).toISOString()
    render(<Harness />)
    expect(screen.getByRole('timer').textContent).toContain('0:02')
    await act(async () => vi.advanceTimersByTimeAsync(2000))
    expect(screen.getByRole('timer').textContent).toContain('Time is up')
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
