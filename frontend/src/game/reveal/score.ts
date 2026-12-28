import { INSTRUMENTS, isMelodic, upgradePattern } from '../../sequencer/pattern'
import type { Instrument } from '../../sequencer/pattern'
import type { ChainStory, MusicVersion } from '../endgameTypes'

export type NoteState = 'kept' | 'added' | 'removed' | 'resized'
export type ScoreNote = {
  key: string; pitch: number | null; start: number; duration: number
  state: NoteState; previousDuration?: number; origin?: number
}
export type ScoreRow = { instrument: Instrument; name: string; melodic: boolean; notes: ScoreNote[]; low: number; high: number }

const NOTE_NAMES = ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B']
export const pitchName = (pitch: number) => NOTE_NAMES[pitch % 12] + (Math.floor(pitch / 12) - 1)
export const isBlackKey = (pitch: number) => NOTE_NAMES[pitch % 12].length > 1

// The server uses the same identity: saved notes have no IDs.
const keyOf = (instrument: string, pitch: number | null, start: number) => `${instrument}:${pitch ?? 'hit'}:${start}`

/**
 * Rows for one saved version. `changes` marks measured differences from the version before,
 * including removed notes as ghosts. `story` labels each note with the version it dates back to.
 */
export function scoreRows(version: MusicVersion, { changes = false, story }: { changes?: boolean; story?: ChainStory | null } = {}): ScoreRow[] {
  const diff = changes ? version.evolution?.changes : null
  const added = new Set(diff?.added.map(item => keyOf(item.instrument, item.pitch, item.start)))
  const resized = new Map(diff?.resized.map(item => [keyOf(item.instrument, item.pitch, item.start), item.previous_duration]))
  const origins = new Map(story?.origins.map(item => [keyOf(item.instrument, item.pitch, item.start), item.version]))
  const tracks = new Map(upgradePattern(version.pattern).tracks.map(track => [track.instrument, track]))
  return (Object.keys(INSTRUMENTS) as Instrument[]).flatMap(instrument => {
    const melodic = isMelodic(instrument)
    const track = tracks.get(instrument)
    const events = melodic ? track?.notes ?? []
      : track?.steps.flatMap((active, start) => active ? [{ pitch: null, start, duration: 1 }] : []) ?? []
    const notes: ScoreNote[] = events.map(event => {
      const key = keyOf(instrument, event.pitch, event.start)
      const previousDuration = resized.get(key)
      return { ...event, key, previousDuration, origin: origins.get(key),
        state: added.has(key) ? 'added' : previousDuration === undefined ? 'kept' : 'resized' }
    })
    for (const gone of diff?.removed ?? []) {
      if (gone.instrument === instrument) notes.push({ pitch: gone.pitch, start: gone.start, duration: gone.duration ?? 1,
        key: keyOf(instrument, gone.pitch, gone.start), state: 'removed' })
    }
    if (!notes.length) return []
    const pitches = notes.flatMap(note => note.pitch === null ? [] : [note.pitch])
    // Give narrow melodies some room, so that small intervals still look like steps.
    let low = melodic ? Math.min(...pitches) : 0, high = melodic ? Math.max(...pitches) : 0
    if (melodic) while (high - low < 7) { if (low > 0) low--; if (high - low < 7 && high < 127) high++ }
    return [{ instrument, name: INSTRUMENTS[instrument], melodic, notes, low, high }]
  })
}

export function describeScore(rows: ScoreRow[], tempo: number): string {
  const present = rows.map(row => ({ ...row, notes: row.notes.filter(note => note.state !== 'removed') })).filter(row => row.notes.length)
  if (!present.length) return `Silent bar at ${tempo} BPM.`
  return `One bar at ${tempo} BPM. ${present.map(row => row.melodic
    ? `${row.name}: ${row.notes.map(note => `${pitchName(note.pitch!)} at step ${note.start + 1}`).join(', ')}`
    : `${row.name} on ${row.notes.length === 1 ? 'step' : 'steps'} ${row.notes.map(note => note.start + 1).join(', ')}`).join('. ')}.`
}
