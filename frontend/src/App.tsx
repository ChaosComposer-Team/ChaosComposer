import { useState } from 'react'
import './App.css'
import './lobby/lobby.css'
import './sequencer/studio.css'
import BeatSequencer from './sequencer/BeatSequencer'
import MusicEditor from './game/MusicEditor'
import Endgame from './game/Endgame'
import type { PlayerSession } from './game/api'
import LobbyEntry from './lobby/LobbyEntry'
import LobbyRoom from './lobby/LobbyRoom'
import ChatDock from './lobby/ChatDock'
import { useChatStore } from './lobby/chatStore'
import { clearLobbySession, clearPendingPrompt, readLobbySession, saveLobbySession } from './lobby/session'

type Screen = 'home' | 'room' | 'studio' | 'editor' | 'ending'

function App() {
  const [session, setSession] = useState<PlayerSession | null>(readLobbySession)
  const [screen, setScreen] = useState<Screen>(session ? 'room' : 'home')
  const [autoOpenEditor, setAutoOpenEditor] = useState(true)
  const chatStore = useChatStore(session)

  function onJoined(next: PlayerSession) {
    saveLobbySession(next)
    setSession(next)
    setAutoOpenEditor(true)
    setScreen('room')
  }

  function exitRoom() {
    if (session) clearPendingPrompt(session)
    clearLobbySession()
    setSession(null)
    setScreen('home')
  }

  function openRoom() {
    if (screen === 'editor') setAutoOpenEditor(false)
    setScreen(session ? 'room' : 'home')
  }

  return (
    <div className={screen === 'editor' ? 'arcade-app studio-app' : 'arcade-app'}>
      <header className="arcade-header">
        <button
          type="button"
          className="arcade-brand"
          onClick={openRoom}
          aria-label="ChaosComposer home"
        >
          <span className="arcade-brand-symbol" aria-hidden="true">♫</span>
          <span>Chaos<span className="arcade-brand-highlight">Composer</span></span>
        </button>
        <nav className="arcade-nav" aria-label="Main navigation">
          <button
            type="button"
            className={screen !== 'studio' ? 'arcade-nav-active' : ''}
            onClick={openRoom}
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
        <LobbyRoom
          key={`${session.session_code}:${session.player_id}`}
          session={session}
          onExit={exitRoom}
          onOpenEditor={() => setScreen('editor')}
          autoOpenEditor={autoOpenEditor}
          chatBridge={chatStore?.bridge}
        />
      )}

      {screen === 'studio' && (
        <main className="container arcade-legacy">
          <div className="arcade-legacy-heading">
            <h1>Beat lab</h1>
            <p>Try the sequencer.</p>
          </div>
          <BeatSequencer focusOnMount />
          {!session && (
            <details className="arcade-developer-connect">
              <summary>Developer tools: connect using existing room credentials</summary>
              <form className="connect-form" onSubmit={(event) => {
                event.preventDefault()
                const data = new FormData(event.currentTarget)
                onJoined({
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
        <main className="studio">
          <button type="button" className="arcade-back" onClick={openRoom}>
            ← Back to room
          </button>
          <MusicEditor
            session={session}
            chatBridge={chatStore?.bridge}
            onExit={exitRoom}
            onEnding={() => setScreen('ending')}
          />
        </main>
      )}
      {screen === 'ending' && session && (
        <Endgame
          session={session}
          chatBridge={chatStore?.bridge}
          onExit={exitRoom}
          onPlayAgain={() => {
            setAutoOpenEditor(true)
            setScreen('room')
          }}
        />
      )}
      {session && chatStore && screen !== 'home' && (
        <ChatDock
          key={`chat:${session.session_code}:${session.player_id}`}
          session={session}
          store={chatStore}
          ownConnection={screen === 'studio'}
        />
      )}
    </div>
  )
}

export default App
