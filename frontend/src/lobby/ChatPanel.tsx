import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import type { PlayerSession } from '../game/api'
import { MAX_CHAT_LENGTH, sendChatMessage } from './chat'
import type { ChatMessage } from './chat'
import './chat.css'

type ChatPanelProps = {
  session: PlayerSession
  messages: ChatMessage[]
  onSent: (message: ChatMessage) => void
  live: boolean
  apiBaseUrl?: string
}

export default function ChatPanel({ session, messages, onSent, live, apiBaseUrl }: ChatPanelProps) {
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const [seenId, setSeenId] = useState<string | null>(null)
  const logRef = useRef<HTMLDivElement | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  useEffect(() => () => {
    abortRef.current?.abort()
  }, [])

  const lastId = messages.length ? messages[messages.length - 1].id : null
  useEffect(() => {
    const log = logRef.current
    if (open && log) log.scrollTop = log.scrollHeight
  }, [open, lastId])

  const seenIndex = seenId === null ? -1 : messages.findIndex((message) => message.id === seenId)
  const unread = open ? 0 : messages.length - (seenIndex + 1)

  async function submit(event: FormEvent) {
    event.preventDefault()
    const text = draft.trim()
    if (!text) { setError('Type a message first.'); return }
    if (sending) return
    setSending(true)
    setError('')
    const controller = new AbortController()
    abortRef.current = controller
    try {
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])
      const sent = await sendChatMessage(session, text, signal, apiBaseUrl)
      if (controller.signal.aborted) return
      onSent(sent)
      setDraft('')
    } catch (cause) {
      if (controller.signal.aborted) return
      setError(cause instanceof Error ? cause.message : 'Message not sent.')
    } finally {
      if (abortRef.current === controller) abortRef.current = null
      if (!controller.signal.aborted) setSending(false)
    }
  }

  return (
    <section className="chat-panel" aria-label="Room chat">
      <button type="button" className="arcade-secondary chat-toggle" aria-expanded={open}
        onClick={() => { setSeenId(lastId); setOpen((value) => !value) }}>
        {open ? 'Hide chat' : 'Chat'}
        {!open && unread > 0 && <span className="chat-unread" aria-label={`${unread} unread messages`}>{unread}</span>}
      </button>
      {open && (
        <div className="chat-body">
          <div className="chat-log" ref={logRef} role="log" aria-live="polite" aria-label="Chat messages">
            {messages.length === 0 && <p className="chat-empty">No messages yet.</p>}
            {messages.map((message) => (
              <p key={message.id} className={message.player_id === session.player_id ? 'chat-line is-mine' : 'chat-line'}>
                <strong>{message.player_name}</strong>
                <span>{message.text}</span>
              </p>
            ))}
          </div>
          {!live && <p className="chat-hint" role="status">Chat needs live updates and is paused while reconnecting.</p>}
          <form className="chat-form" onSubmit={(event) => void submit(event)}>
            <label className="chat-label" htmlFor="chat-input">Message</label>
            <input id="chat-input" value={draft} maxLength={MAX_CHAT_LENGTH} autoComplete="off"
              onChange={(event) => setDraft(event.target.value)} disabled={!live} />
            <button type="submit" className="arcade-primary" disabled={sending || !live}>{sending ? 'Sending…' : 'Send'}</button>
          </form>
          <p className="chat-count" aria-hidden="true">{draft.length}/{MAX_CHAT_LENGTH}</p>
          {error && <p className="arcade-error" role="alert">{error}</p>}
        </div>
      )}
    </section>
  )
}