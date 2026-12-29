import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { GameApi, GameApiError } from './api'
import type { PlayerSession, SessionState } from './api'
import { barsText } from '../sequencer/pattern'
import PromptIdeas from './PromptIdeas'
import { clearPendingPrompt, readPendingPrompt, savePendingPrompt } from '../lobby/session'

const MAX_LENGTH = 500

type Props = {
  session: PlayerSession
  room: SessionState
  onState: (state: SessionState) => void
  onInvalidSession: () => void
  now?: () => number
}

export default function PromptSubmission({ session, room, onState, onInvalidSession, now = Date.now }: Props) {
  const [pending, setPending] = useState(() => readPendingPrompt(session))
  const [text, setText] = useState(pending)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [time, setTime] = useState(now)
  const request = useRef<AbortController | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const accepted = room.prompted_player_ids.includes(session.player_id)
  const length = Array.from(text.trim()).length
  const timeUp = Boolean(room.round_deadline) && time >= Date.parse(room.round_deadline!)

  useEffect(() => {
    const interval = window.setInterval(() => setTime(now()), 250)
    return () => window.clearInterval(interval)
  }, [now])

  useEffect(() => () => request.current?.abort(), [])

  useEffect(() => {
    if (accepted) clearPendingPrompt(session)
    else if (!pending) input.current?.focus()
  }, [accepted, session, pending])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (request.current || accepted) return
    const prompt = pending || text.trim()
    if (!prompt || Array.from(prompt).length > MAX_LENGTH) {
      setError('Enter a musical prompt between 1 and 500 characters.')
      input.current?.focus()
      return
    }
    const controller = new AbortController()
    request.current = controller
    const api = new GameApi(session)
    setBusy(true)
    setError('')
    setPending(prompt)
    savePendingPrompt(session, prompt)
    function publishState(latest: SessionState) {
      const confirmed = latest.prompted_player_ids.includes(session.player_id)
      if (confirmed) clearPendingPrompt(session)
      onState(latest)
      return confirmed
    }
    try {
      const latest = await api.submitPrompt(prompt, AbortSignal.any([controller.signal, AbortSignal.timeout(60000)]))
      if (!controller.signal.aborted) publishState(latest)
    } catch (cause) {
      if (controller.signal.aborted) return
      const status = cause instanceof GameApiError ? cause.status : 0
      const code = cause instanceof GameApiError ? cause.code : undefined
      if (status === 401 || status === 404) { onInvalidSession(); return }
      try {
        const latest = await api.getSession(AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]))
        if (controller.signal.aborted) return
        const confirmed = publishState(latest)
        if (latest.status !== 'prompt_submission' || confirmed) return
      } catch (refreshError) {
        if (controller.signal.aborted) return
        if (refreshError instanceof GameApiError && [401, 404].includes(refreshError.status)) {
          onInvalidSession()
          return
        }
      }
      if (status === 429) {
        const retryAfter = cause instanceof GameApiError ? cause.retryAfter : undefined
        setPending('')
        clearPendingPrompt(session)
        setError(`You're submitting too rapidly — please wait ${retryAfter ? `${retryAfter}s` : 'a moment'} and try again.`)
      } else if (status === 422 || (status === 503 && code?.startsWith('prompt_check_'))) {
        setPending('')
        clearPendingPrompt(session)
        setError(code === 'prompt_rejected' || code === 'prompt_filtered' || code?.startsWith('prompt_check_')
          ? (cause as GameApiError).message : 'The prompt was rejected. Check the text and try again.')
      } else if (status === 403) {
        setError('You are not authorised to submit a prompt for this game.')
      } else {
        setError('Submission could not be confirmed. Retry the same prompt to check its status.')
      }
    } finally {
      request.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  function applyIdea(idea: string) {
    setText(idea)
    setError('')
    input.current?.focus()
  }

  return (
    <section className="arcade-prompt" aria-labelledby="prompt-heading">
      <h2 id="prompt-heading">Write a musical prompt</h2>
      <p className="phase-status" role="status">Prompt writing is open
        <span>{room.prompted_player_ids.length} / {room.players.length} players submitted</span>
      </p>
      {timeUp && <p className="arcade-prompt-timer" role="status">Time is up. Waiting for the server…</p>}
      {accepted ? <div role="status" className="arcade-prompt-confirmation">
        <strong>Prompt submitted!</strong>
        <p>Waiting for the other players. The music editor will open automatically.</p>
      </div> : <><form onSubmit={event => void submit(event)} noValidate aria-busy={busy}>
        <p>Imagine a scene, mood or story for another player to turn into music.</p>
        <p className="arcade-prompt-length">Every composition in this game is <strong>{barsText(room.bars ?? 1)}</strong> long.</p>
        <small>Your prompt is sent to Azure AI for a safety check before submission.</small>
        <label htmlFor="musical-prompt">Your prompt</label>
        <textarea id="musical-prompt" ref={input} value={text} rows={4}
          onChange={event => { setText(event.target.value); setError('') }}
          readOnly={Boolean(pending) || busy} aria-describedby="prompt-limit" aria-invalid={length > MAX_LENGTH} required />
        <span id="prompt-limit" className="arcade-prompt-counter">{length} / {MAX_LENGTH} characters</span>
        <button type="submit" className="arcade-primary" disabled={busy || !length || length > MAX_LENGTH}>
          {busy ? 'Checking prompt…' : pending ? 'Retry submission' : 'Submit prompt'}
        </button>
        {pending && !busy && !error && <p role="status">Checking an unresolved submission. You can safely retry it.</p>}
        {error && <p className="arcade-error" role="alert">{error}</p>}
      </form>
      <PromptIdeas session={session} draft={text} disabled={busy || Boolean(pending)}
        onUse={applyIdea} onInvalidSession={onInvalidSession} /></>}
    </section>
  )
}
