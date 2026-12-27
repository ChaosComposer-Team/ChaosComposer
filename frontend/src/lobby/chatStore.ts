import { useMemo } from 'react'
import type { PlayerSession } from '../game/api'
import { addChatMessage } from './chat'
import type { ChatBridge, ChatMessage } from './chat'

export interface ChatSnapshot {
  messages: ChatMessage[]
  live: boolean
}

export interface ChatStore {
  bridge: ChatBridge
  subscribe: (listener: () => void) => () => void
  getSnapshot: () => ChatSnapshot
}

export function createChatStore(sessionCode: string): ChatStore {
  let snapshot: ChatSnapshot = { messages: [], live: false }
  const listeners = new Set<() => void>()
  const update = (next: ChatSnapshot) => {
    snapshot = next
    listeners.forEach((listener) => listener())
  }
  return {
    bridge: {
      onMessage: (data) => {
        const messages = addChatMessage(snapshot.messages, data, sessionCode)
        if (messages !== snapshot.messages) update({ ...snapshot, messages })
      },
      onLive: (live) => {
        if (live !== snapshot.live) update({ ...snapshot, live })
      },
    },
    subscribe: (listener) => {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    getSnapshot: () => snapshot,
  }
}

export function useChatStore(session: PlayerSession | null): ChatStore | null {
  const code = session?.session_code ?? ''
  const playerId = session?.player_id ?? ''
  return useMemo(() => (code && playerId ? createChatStore(code) : null), [code, playerId])
}