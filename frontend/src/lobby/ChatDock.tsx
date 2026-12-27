import { useEffect, useSyncExternalStore } from 'react'
import type { PlayerSession } from '../game/api'
import ChatPanel from './ChatPanel'
import type { ChatStore } from './chatStore'
import { connectLobbyRealtime } from './realtime'

type ChatDockProps = {
  session: PlayerSession
  store: ChatStore
  ownConnection: boolean
}

export default function ChatDock({ session, store, ownConnection }: ChatDockProps) {
  const chat = useSyncExternalStore(store.subscribe, store.getSnapshot)
  const { bridge } = store

  useEffect(() => {
    if (!ownConnection) return
    const stop = connectLobbyRealtime(session, {
      onRoomChanged: () => {},
      onConnectedChange: bridge.onLive,
      onChatMessage: bridge.onMessage,
    })
    return () => {
      stop()
      bridge.onLive(false)
    }
  }, [session, ownConnection, bridge])

  return (
    <div className="chat-dock">
      <ChatPanel session={session} messages={chat.messages} live={chat.live} onSent={bridge.onMessage} />
    </div>
  )
}