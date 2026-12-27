// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ChatPanel from './ChatPanel'
import { addChatMessage, parseChatMessage } from './chat'
import type { ChatMessage } from './chat'

const session = { session_code: 'K7QX', player_id: 'p1', player_token: 'secret' }
const msg = (id: string, text = 'hi', player = 'p2', name = 'Alex'): ChatMessage =>
  ({ id, session_code: 'K7QX', player_id: player, player_name: name, text, sent_at: '2026-12-24T10:00:00Z' })

let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>
beforeEach(() => {
  fetchMock = vi.fn<typeof fetch>()
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function Harness({ initial = [] as ChatMessage[], live = true }) {
  const [messages, setMessages] = useState(initial)
  return (
    <>
      <ChatPanel session={session} messages={messages} live={live} apiBaseUrl="https://game.example/api"
        onSent={(m) => setMessages((prev) => addChatMessage(prev, m, 'K7QX'))} />
      <button type="button" onClick={() => setMessages((prev) => addChatMessage(prev, msg('live-1', 'incoming'), 'K7QX'))}>
        simulate-incoming
      </button>
    </>
  )
}

const open = () => fireEvent.click(screen.getByRole('button', { name: /Chat/ }))

describe('room chat', () => {
  it('is collapsed by default so it does not crowd the game', () => {
    render(<Harness />)
    expect(screen.queryByRole('log')).toBeNull()
    expect(screen.getByRole('button', { name: 'Chat' }).getAttribute('aria-expanded')).toBe('false')
  })

  it('sends a trimmed message with the player token and shows it once', async () => {
    fetchMock.mockImplementation(async () => new Response(JSON.stringify(msg('m1', 'hello', 'p1', 'Sam')), { status: 201 }))
    render(<Harness />)
    open()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: '  hello  ' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })) })

    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toBe('https://game.example/api/sessions/K7QX/chat')
    expect(JSON.parse(String(init?.body))).toEqual({ text: 'hello' })
    expect((init?.headers as Record<string, string>)['X-Player-Token']).toBe('secret')
    expect(await screen.findByText('hello')).toBeTruthy()
    expect((screen.getByLabelText('Message') as HTMLInputElement).value).toBe('')
  })

  it('does not call the server for an empty message', async () => {
    render(<Harness />)
    open()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })) })
    expect(screen.getByRole('alert').textContent).toBe('Type a message first.')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it.each([
    [422, 'That message was blocked. Please rephrase it.'],
    [429, 'You are sending messages too quickly. Wait a moment.'],
    [503, 'Chat is temporarily unavailable.'],
  ])('shows the server message for a %i response and keeps the draft', async (status, detail) => {
    fetchMock.mockImplementation(async () => new Response(JSON.stringify({ code: 'x', detail }), { status }))
    render(<Harness />)
    open()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'no way' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })) })
    expect((await screen.findByRole('alert')).textContent).toBe(detail)
    expect((screen.getByLabelText('Message') as HTMLInputElement).value).toBe('no way')
  })

  it('shows a friendly message when the server cannot be reached', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    render(<Harness />)
    open()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'hey' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })) })
    expect((await screen.findByRole('alert')).textContent)
      .toBe('Cannot reach the game server. Check that the backend is running.')
  })

  it('counts unread messages while collapsed and clears them on opening', async () => {
    render(<Harness />)
    fireEvent.click(screen.getByText('simulate-incoming'))
    expect(screen.getByLabelText('1 unread messages')).toBeTruthy()
    open()
    expect(screen.queryByLabelText('1 unread messages')).toBeNull()
    expect(screen.getByText('incoming')).toBeTruthy()
  })

  it('renders names and text as plain text, never as HTML', () => {
    render(<Harness initial={[msg('x1', '<img src=x onerror=alert(1)>', 'p2', '<b>Eve</b>')]} />)
    open()
    expect(document.querySelector('.chat-log img')).toBeNull()
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeTruthy()
    expect(screen.getByText('<b>Eve</b>')).toBeTruthy()
  })

  it('pauses sending when live updates are down', () => {
    render(<Harness live={false} />)
    open()
    expect(screen.getByRole('status').textContent).toContain('paused')
    expect((screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement).disabled).toBe(true)
    expect(fetchMock).not.toHaveBeenCalled()
  })
})

describe('chat message handling', () => {
  it('ignores malformed messages and messages for another room', () => {
    expect(parseChatMessage(null, 'K7QX')).toBeNull()
    expect(parseChatMessage({ id: 1 }, 'K7QX')).toBeNull()
    expect(parseChatMessage({ ...msg('a'), session_code: 'ZZZZ' }, 'K7QX')).toBeNull()
  })

  it('deduplicates by id and keeps only the latest 50', () => {
    let list: ChatMessage[] = []
    list = addChatMessage(list, msg('a'), 'K7QX')
    list = addChatMessage(list, msg('a'), 'K7QX')
    expect(list).toHaveLength(1)
    for (let i = 0; i < 60; i++) list = addChatMessage(list, msg(`n${i}`), 'K7QX')
    expect(list).toHaveLength(50)
    expect(list[49].id).toBe('n59')
  })
})