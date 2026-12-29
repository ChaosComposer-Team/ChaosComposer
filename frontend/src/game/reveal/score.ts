import { barsText, INSTRUMENTS, isMelodic, stepLabel, STEPS_PER_BAR, upgradePattern } from '../../sequencer/pattern'
import { pitchName } from '../../sequencer/pitch'
import type { Instrument } from '../../sequencer/pattern'
import type { ChainStory, MusicVersion } from '../endgameTypes'

export type NoteState = 'kept' | 'added' | 'removed' | 'resized'
export type ScoreNote = {
  key: string; pitch: number | null; start: number; duration: number
  state: NoteState; previousDuration?: number; origin?: number
}
export type ScoreRow = { instrument: Instrument; name: string; melodic: boolean; notes: ScoreNote[]; low: number; high: number }

// The server uses the same identity: saved notes have no IDs.
const keyOf = (instrument: string, pitch: number | null, start: number) => `${instrument}:${pitch ?? 'hit'}:${start}`

/**
 * Rows for one saved version. `changes` marks measured differences from the version before,
 * including removed notes as ghosts. `story` labels each note with the version it dates back to.
 */
export function scoreRows(version: Pick<MusicVersion, 'pattern' | 'evolution'>, { changes = false, story }: { changes?: boolean; story?: ChainStory | null } = {}): ScoreRow[] {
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

function hitSteps(notes: ScoreNote[], bars: number): string {
  const list = (starts: number[]) => `${starts.length === 1 ? 'step' : 'steps'} ${starts.map(start => start % STEPS_PER_BAR + 1).join(', ')}`
  if (bars === 1) return list(notes.map(note => note.start))
  return Array.from({ length: bars }, (_, bar) => ({ bar, starts: notes.map(note => note.start).filter(start => Math.floor(start / STEPS_PER_BAR) === bar) }))
    .filter(({ starts }) => starts.length).map(({ bar, starts }) => `bar ${bar + 1} ${list(starts)}`).join('; ')
}

export function describeScore(rows: ScoreRow[], tempo: number, bars = 1): string {
  const length = bars === 1 ? 'bar' : barsText(bars)
  const present = rows.map(row => ({ ...row, notes: row.notes.filter(note => note.state !== 'removed') })).filter(row => row.notes.length)
  if (!present.length) return `Silent ${length} at ${tempo} BPM.`
  return `${bars === 1 ? 'One bar' : length} at ${tempo} BPM. ${present.map(row => row.melodic
    ? `${row.name}: ${row.notes.map(note => `${pitchName(note.pitch!)} at ${stepLabel(note.start, bars)}`).join(', ')}`
    : `${row.name} on ${hitSteps(row.notes, bars)}`).join('. ')}.`
}
