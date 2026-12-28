import type { EndgameState } from '../endgameTypes'
import { playerIndex } from './players'

/** The same colour and initial as in the lobby. Players who left still get an avatar. */
export function Avatar({ state, playerId, name }: { state: EndgameState; playerId: string | null; name: string | null }) {
  return <span className={`arcade-player-avatar arcade-avatar-${playerIndex(state, playerId)}`} aria-hidden="true">
    {(name ?? '?').charAt(0).toUpperCase()}</span>
}
