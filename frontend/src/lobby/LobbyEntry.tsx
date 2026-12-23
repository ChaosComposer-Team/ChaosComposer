import { useEffect, useRef, useState } from 'react'
import type { SubmitEvent } from 'react'
import type { PlayerSession } from '../game/api'
import { LobbyApi } from './api'

const api = new LobbyApi()
type EntryMode = 'create' | 'join'

type LobbyEntryProps = {
  onJoined: (session: PlayerSession) => void
}

export default function LobbyEntry({ onJoined }: LobbyEntryProps) {
  const [mode, setMode] = useState<EntryMode>('create')
  const [name, setName] = useState('')
  const [roomCode, setRoomCode] = useState('')
  const [capacity, setCapacity] = useState(6)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const requestRef = useRef<AbortController | null>(null)

  useEffect(() => () => requestRef.current?.abort(), [])

  function changeMode(next: EntryMode) {
    if (busy) return
    setMode(next)
    setError('')
  }

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const playerName = name.trim()
    if (!playerName) {
      setError('Enter your name to continue.')
      return
    }
    const controller = new AbortController()
    requestRef.current = controller
    setBusy(true)
    setError('')
    try {
      const session = mode === 'create'
        ? await api.createRoom(playerName, capacity, controller.signal)
        : await api.joinRoom(roomCode, playerName, controller.signal)
      if (!controller.signal.aborted) onJoined(session)
    } catch (cause) {
      if (!controller.signal.aborted) {
        setError(cause instanceof Error ? cause.message : 'Could not connect to the room.')
      }
    } finally {
      if (requestRef.current === controller) requestRef.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return (
    <main className="arcade-entry-layout">
      <section className="arcade-hero" aria-labelledby="arcade-hero-heading">
        <h1 id="arcade-hero-heading">
          Make a beat.<br /><span>Pass it on.</span>
        </h1>
        <p>Create a short track, pass it along, and hear how it changes.</p>

        <div className="arcade-art" aria-hidden="true">
          <div className="arcade-spark arcade-spark-one" />
          <div className="arcade-spark arcade-spark-two" />
          <div className="arcade-spark arcade-spark-three" />
          <div className="arcade-pixel-note arcade-note-one">♫</div>
          <div className="arcade-pixel-note arcade-note-two">♪</div>
          <div className="arcade-console">
            <div className="arcade-console-top">
              <span className="arcade-console-light" />
              <span className="arcade-console-dots" />
            </div>
            <div className="arcade-console-screen">
              <span className="arcade-eq"><i /><i /><i /><i /><i /><i /><i /><i /><i /></span>
            </div>
            <div className="arcade-console-bottom">
              <span className="arcade-console-key" /><span className="arcade-console-key" />
              <span className="arcade-console-key" /><span className="arcade-console-key" />
              <span className="arcade-console-speaker" />
            </div>
          </div>
        </div>
      </section>

      <section className="arcade-entry-panel" aria-labelledby="arcade-entry-heading">
        <h2 id="arcade-entry-heading">{mode === 'create' ? 'Set up your room' : 'Join a room'}</h2>
        <div className="arcade-tabs" role="group" aria-label="Room action">
          <button type="button" className={mode === 'create' ? 'active' : ''} aria-pressed={mode === 'create'} disabled={busy} onClick={() => changeMode('create')}>Create</button>
          <button type="button" className={mode === 'join' ? 'active' : ''} aria-pressed={mode === 'join'} disabled={busy} onClick={() => changeMode('join')}>Join</button>
        </div>

        <form className="arcade-form" onSubmit={(event) => void submit(event)}>
          <label htmlFor="arcade-player-name">Your name</label>
          <input id="arcade-player-name" name="player_name" placeholder="Enter your name" value={name} onChange={(event) => setName(event.target.value)} maxLength={24} required autoComplete="nickname" disabled={busy} />
          {mode === 'create' ? (
            <>
              <span className="arcade-field-label" id="arcade-capacity-label">Players</span>
              <div className="arcade-capacity-options" role="group" aria-labelledby="arcade-capacity-label">
                {[3, 4, 5, 6].map((count) => (
                  <button
                    key={count}
                    type="button"
                    className={capacity === count ? 'arcade-capacity-selected' : ''}
                    aria-pressed={capacity === count}
                    disabled={busy}
                    onClick={() => setCapacity(count)}
                  >
                    {count}
                  </button>
                ))}
              </div>
            </>
          ) : (
            <>
              <label htmlFor="arcade-room-code-field">Room code</label>
              <input id="arcade-room-code-field" className="arcade-code-field" name="room_code" placeholder="e.g. K7QX" value={roomCode} onChange={(event) => setRoomCode(event.target.value.toUpperCase().replace(/\s/g, ''))} minLength={4} maxLength={4} pattern="[A-HJ-NP-Z2-9]{4}" title="Enter four characters: letters excluding I and O, and digits 2–9" required autoComplete="off" disabled={busy} />
            </>
          )}
          {error && <p className="arcade-error" role="alert">{error}</p>}
          <button type="submit" className="arcade-primary arcade-form-submit" disabled={busy}>
            {busy ? 'Connecting…' : mode === 'create' ? 'Create room' : 'Join room'}
            {!busy && <span aria-hidden="true">→</span>}
          </button>
        </form>
      </section>
    </main>
  )
}
