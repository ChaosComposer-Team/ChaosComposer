import type { EndgameState, MusicVersion } from '../endgameTypes'

// Same order as .arcade-avatar-0 to .arcade-avatar-5 in lobby.css.
const AVATAR_COLOURS = ['var(--arcade-lilac)', 'var(--arcade-blue)', 'var(--arcade-coral)', 'var(--arcade-lime)', '#febed1', '#8fe6bf']

export function playerIndex(state: EndgameState, playerId: string | null): number {
  return Math.max(0, state.room.players.findIndex(player => player.player_id === playerId)) % 6
}

export function versionColours(state: EndgameState, versions: MusicVersion[]): string[] {
  return versions.map(version => AVATAR_COLOURS[playerIndex(state, version.player_id)])
}
