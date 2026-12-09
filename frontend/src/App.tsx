import { useState } from 'react'
import './App.css'
import './lobby/lobby.css'
import BeatSequencer from './sequencer/BeatSequencer'
import MusicEditor from './game/MusicEditor'
import type { PlayerSession } from './game/api'
import LobbyEntry from './lobby/LobbyEntry'
import { LobbyApi } from './lobby/api'

type Screen = 'home' | 'room' | 'studio' | 'editor'
const lobbyApi = new LobbyApi()

function App() {
  const [screen, setScreen] = useState<Screen>('home')
  const [session, setSession] = useState<PlayerSession | null>(null)
  const [leaving, setLeaving] = useState(false)
  const [leaveError, setLeaveError] = useState('')
  const [copyMessage, setCopyMessage] = useState('')

  function onJoined(next: PlayerSession) {
    setSession(next)
    setLeaveError('')
    setCopyMessage('')
    setScreen('room')
  }

  async function copyRoomCode() {
    if (!session) return
    try {
      await navigator.clipboard.writeText(session.session_code)
      setCopyMessage('Room code copied!')
    } catch {
      setCopyMessage('Copy the code above to invite friends.')
    }
  }

  async function leaveRoom() {
    if (!session || leaving) return
    setLeaving(true)
    setLeaveError('')
    try {
      await lobbyApi.leaveRoom(session)
      setSession(null)
      setScreen('home')
    } catch (cause) {
      setLeaveError(cause instanceof Error ? cause.message : 'Could not leave the room. Please retry.')
    } finally {
      setLeaving(false)
    }
  }

  return (
    <div className="arcade-app">
      <header className="arcade-header">
        <button
          type="button"
          className="arcade-brand"
          onClick={() => setScreen(session ? 'room' : 'home')}
          aria-label="ChaosComposer home"
        >
          <span className="arcade-brand-symbol" aria-hidden="true">♫</span>
          <span>Chaos<span className="arcade-brand-highlight">Composer</span></span>
        </button>
        <nav className="arcade-nav" aria-label="Main navigation">
          <button
            type="button"
            className={screen !== 'studio' ? 'arcade-nav-active' : ''}
            onClick={() => setScreen(session ? 'room' : 'home')}
          >
            Rooms
          </button>
          <button
            type="button"
            className={screen === 'studio' ? 'arcade-nav-active' : ''}
            onClick={() => setScreen('studio')}
          >
            Beat lab
          </button>
        </nav>
      </header>

      {screen === 'home' && <LobbyEntry onJoined={onJoined} />}

      {screen === 'room' && session && (
        <main className="arcade-room-stage" aria-labelledby="arcade-room-heading">
          <section className="arcade-room">
            <span className="arcade-room-icon" aria-hidden="true">♫</span>
            <h1 id="arcade-room-heading">You're in!</h1>
            <p>Share this code to invite your friends.</p>
            <div className="arcade-room-code">
              <span>Room code</span>
              <strong>{session.session_code}</strong>
            </div>
            <button type="button" className="arcade-copy" onClick={() => void copyRoomCode()}>
              Copy room code
            </button>
            {copyMessage && <p className="arcade-copy-message" role="status">{copyMessage}</p>}
            <div className="arcade-room-actions">
              <button type="button" className="arcade-primary" onClick={() => setScreen('editor')}>
                Open music editor
              </button>
              <button type="button" className="arcade-secondary" onClick={() => void leaveRoom()} disabled={leaving}>
                {leaving ? 'Leaving…' : 'Leave room'}
              </button>
            </div>
            {leaveError && <p role="alert" className="arcade-error">{leaveError}</p>}
          </section>
        </main>
      )}

      {screen === 'studio' && (
        <main className="container arcade-legacy">
          <div className="arcade-legacy-heading">
            <h1>Beat lab</h1>
            <p>Try the sequencer.</p>
          </div>
          <BeatSequencer />
          {!session && (
            <details className="arcade-developer-connect">
              <summary>Developer tools: connect using existing room credentials</summary>
              <form className="connect-form" onSubmit={(event) => {
                event.preventDefault()
                const data = new FormData(event.currentTarget)
                setSession({
                  session_code: String(data.get('room')).trim().toUpperCase(),
                  player_id: String(data.get('player')).trim(),
                  player_token: String(data.get('token')).trim(),
                })
                setScreen('editor')
              }}>
                <label>Room code<input name="room" required minLength={4} maxLength={4} pattern="[A-Za-z0-9]{4}" autoComplete="off" /></label>
                <label>Player ID<input name="player" required autoComplete="off" /></label>
                <label>Player token<input name="token" type="password" required autoComplete="off" /></label>
                <button type="submit" className="primary">Connect to editor</button>
              </form>
            </details>
          )}
        </main>
      )}

      {screen === 'editor' && session && (
        <main className="container arcade-legacy">
          <button type="button" className="arcade-back" onClick={() => setScreen('room')}>
            ← Back to room
          </button>
          <MusicEditor session={session} />
        </main>
      )}
    </div>
  )
}

export default App
