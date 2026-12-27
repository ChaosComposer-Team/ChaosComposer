// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Endgame } from '../game/Endgame'
import ChatDock from './ChatDock'
import LobbyRoom from './LobbyRoom'
import type { ChatBridge } from './chat'
import { useChatStore } from './chatStore'

type Handlers = { onConnectedChange: (live: boolean) => void; onChatMessage?: (data: unknown) => void }
const hub = vi.hoisted(() => ({ open: 0, opened: 0, handlers: [] as unknown[] }))
vi.mock('./realtime', () => ({
  connectLobbyRealtime: (_session: unknown, handlers: unknown) => {
    hub.open++
    hub.opened++
    hub.handlers.push(handlers)
    return () => { hub.open-- }
  },
}))

const first = { session_code: 'K7QX', player_id: 'p1', player_token: 'secret' }
const second = { session_code: 'ZZZZ', player_id: 'p9', player_token: 'secret' }
const message = { id: 'm1', session_code: 'K7QX', player_id: 'p2', player_name: 'Alex', text: 'hello all', sent_at: 'now' }
const latest = () => hub.handlers[hub.handlers.length - 1] as Handlers

beforeEach(() => {
  hub.open = 0
  hub.opened = 0
  hub.handlers = []
  vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(() => {})))
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function Harness() {
  const [session, setSession] = useState(first)
  const [own, setOwn] = useState(true)
  const store = useChatStore(session)!
  return (
    <>
      <ChatDock session={session} store={store} ownConnection={own} />
      <button type="button" onClick={() => setOwn((value) => !value)}>switch-screen</button>
      <button type="button" onClick={() => setSession(second)}>other-room</button>
    </>
  )
}

describe('chat across screens', () => {
  it('opens its own connection only when the screen has none', () => {
    render(<Harness />)
    expect(hub.open).toBe(1)
    fireEvent.click(screen.getByText('switch-screen'))
    expect(hub.open).toBe(0)
    fireEvent.click(screen.getByText('switch-screen'))
    expect(hub.open).toBe(1)
  })

  it('keeps messages when the screen changes and drops them in another room', async () => {
    render(<Harness />)
    await act(async () => { latest().onChatMessage?.(message) })
    fireEvent.click(screen.getByText('switch-screen'))
    fireEvent.click(screen.getByRole('button', { name: /Chat/ }))
    expect(screen.getByText('hello all')).toBeTruthy()
    fireEvent.click(screen.getByText('other-room'))
    expect(screen.queryByText('hello all')).toBeNull()
  })

  it('chat traffic never re-renders the component that owns the store', async () => {
    let renders = 0
    function Owner() {
      renders++
      const store = useChatStore(first)!
      return <ChatDock session={first} store={store} ownConnection />
    }
    render(<Owner />)
    const before = renders
    await act(async () => { latest().onConnectedChange(true) })
    await act(async () => { latest().onChatMessage?.(message) })
    await act(async () => { latest().onConnectedChange(false) })
    expect(renders).toBe(before)
    expect(hub.opened).toBe(1)
  })

  it.each([
    ['lobby', (bridge: ChatBridge) =>
      <LobbyRoom session={first} onExit={() => {}} onOpenEditor={() => {}} chatBridge={bridge} />],
    ['endgame', (bridge: ChatBridge) =>
      <Endgame session={first} chatBridge={bridge} />],
  ])('the %s screen feeds chat through its one connection', (_name, view) => {
    const bridge = { onMessage: vi.fn(), onLive: vi.fn() }
    const rendered = render(view(bridge))
    expect(hub.opened).toBe(1)
    latest().onChatMessage?.(message)
    latest().onConnectedChange(true)
    expect(bridge.onMessage).toHaveBeenCalledWith(message)
    expect(bridge.onLive).toHaveBeenLastCalledWith(true)
    rendered.unmount()
    expect(hub.open).toBe(0)
    expect(bridge.onLive).toHaveBeenLastCalledWith(false)
  })
})