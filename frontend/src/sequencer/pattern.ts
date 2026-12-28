// Matches backend/models.py and the allow-list in backend/pattern_store.py.
export const INSTRUMENTS = {
  kick: 'Kick',
  snare: 'Snare',
  hihat: 'Hi-hat',
  clap: 'Clap',
  tom: 'Tom',
  bass: 'Bass',
  synth: 'Synth',
  piano: 'Piano',
} as const

export type Instrument = keyof typeof INSTRUMENTS

export interface MusicalNote { pitch: number; start: number; duration: number }
export interface PatternTrack { instrument: Instrument; steps: boolean[]; notes?: MusicalNote[] }
/** For each instrument. The backend has the same limit. */
export const MAX_NOTES = 512
export const MELODIC_INSTRUMENTS = ['bass', 'synth', 'piano'] as const
export function isMelodic(instrument: Instrument): boolean {
  return (MELODIC_INSTRUMENTS as readonly string[]).includes(instrument)
}
export function defaultPitch(instrument: Instrument): number { return instrument === 'bass' ? 36 : 60 }
export function noteSteps(notes: MusicalNote[]): boolean[] {
  return Array.from({length: 16}, (_, step) => notes.some(note => note.start === step))
}

export interface MusicalPattern {
  schema_version: '1.0' | '2.0'
  tempo: number
  step_count: 16
  tracks: PatternTrack[]
  recordings?: string[]
}

export const MIN_TEMPO = 30
export const MAX_TEMPO = 300
export const STEP_COUNT = 16

export function isValidTempo(tempo: number): boolean {
  return Number.isFinite(tempo) && tempo >= MIN_TEMPO && tempo <= MAX_TEMPO
}

export function createPattern(): MusicalPattern {
  return {
    schema_version: '1.0',
    tempo: 120,
    step_count: STEP_COUNT,
    tracks: (Object.keys(INSTRUMENTS) as Instrument[]).map((instrument) => ({
      instrument,
      steps: Array<boolean>(STEP_COUNT).fill(false),
    })),
  }
}

export function upgradePattern(pattern: MusicalPattern): MusicalPattern {
  if (pattern.schema_version === '2.0') return pattern
  return { ...pattern, schema_version: '2.0', tracks: pattern.tracks.map(track => ({
    ...track, notes: isMelodic(track.instrument)
      ? track.steps.flatMap((active, start) => active ? [{pitch: defaultPitch(track.instrument), start, duration: 1}] : [])
      : [],
  })) }
}

export function setNotes(pattern: MusicalPattern, instrument: Instrument, notes: MusicalNote[]): MusicalPattern {
  const upgraded = upgradePattern(pattern)
  return { ...upgraded, tracks: upgraded.tracks.map(track => track.instrument === instrument
    ? { ...track, notes, steps: noteSteps(notes) } : track) }
}

export function toggleStep(pattern: MusicalPattern, instrument: Instrument, step: number): MusicalPattern {
  if (pattern.schema_version === '2.0' && isMelodic(instrument)) {
    const notes = pattern.tracks.find(track => track.instrument === instrument)?.notes ?? []
    return setNotes(pattern, instrument, notes.some(note => note.start === step)
      ? notes.filter(note => note.start !== step)
      : [...notes, { pitch: defaultPitch(instrument), start: step, duration: 1 }])
  }
  return {
    ...pattern,
    tracks: pattern.tracks.map((track) => track.instrument === instrument
      ? { ...track, steps: track.steps.map((active, index) => index === step ? !active : active) }
      : track),
  }
}

function checkedObject(value: unknown, keys: string[], label: string): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be an object.`)
  }
  if (Object.keys(value).some((key) => !keys.includes(key))) {
    throw new Error(`${label} contains unsupported fields.`)
  }
  return value as Record<string, unknown>
}

export function parsePattern(json: string): MusicalPattern {
  let parsed: unknown
  try {
    parsed = JSON.parse(json)
  } catch {
    throw new Error('This file is not valid JSON.')
  }
  const value = checkedObject(parsed, ['schema_version', 'tempo', 'step_count', 'tracks', 'recordings'], 'Pattern')
  // These two fields also have defaults in the backend model.
  if (value.schema_version !== undefined && value.schema_version !== '1.0' && value.schema_version !== '2.0') {
    throw new Error('Only pattern schemas 1.0 and 2.0 are supported.')
  }
  if (value.step_count !== undefined && value.step_count !== STEP_COUNT) {
    throw new Error('Patterns must have exactly 16 steps.')
  }
  if (typeof value.tempo !== 'number' || !isValidTempo(value.tempo)) {
    throw new Error('Tempo must be a number between 30 and 300 BPM.')
  }
  if (!Array.isArray(value.tracks) || value.tracks.length < 1 || value.tracks.length > 16) {
    throw new Error('A pattern must contain between 1 and 16 tracks.')
  }

  const version = value.schema_version === '2.0' ? '2.0' : '1.0'
  const seen = new Set<string>()
  const tracks = value.tracks.map((item, index) => {
    const track = checkedObject(item, version === '2.0' ? ['instrument', 'steps', 'notes'] : ['instrument', 'steps'], `Track ${index + 1}`)
    if (typeof track.instrument !== 'string') {
      throw new Error(`Track ${index + 1} needs an instrument ID.`)
    }
    const instrument = track.instrument.trim().toLowerCase()
    if (!Object.hasOwn(INSTRUMENTS, instrument)) {
      throw new Error(`Unsupported instrument "${track.instrument}".`)
    }
    if (seen.has(instrument)) {
      throw new Error(`Duplicate instrument "${instrument}".`)
    }
    seen.add(instrument)
    if (!Array.isArray(track.steps) || track.steps.length !== STEP_COUNT ||
        track.steps.some((step) => typeof step !== 'boolean')) {
      throw new Error(`Track ${index + 1} needs exactly 16 true/false steps.`)
    }
    const result: PatternTrack = { instrument: instrument as Instrument, steps: [...track.steps] as boolean[] }
    if (version === '2.0') {
      if (!Array.isArray(track.notes) || track.notes.length > MAX_NOTES) throw new Error('Invalid notes array.')
      const seenNotes = new Set<string>()
      result.notes = track.notes.map(item => {
        const note = checkedObject(item, ['pitch', 'start', 'duration'], 'Note')
        const {pitch, start, duration} = note
        if (typeof pitch !== 'number' || !Number.isInteger(pitch) || pitch < 0 || pitch > 127 ||
            typeof start !== 'number' || !Number.isInteger(start) || start < 0 || start >= 16 ||
            typeof duration !== 'number' || !Number.isInteger(duration) || duration < 1 || start + duration > 16) {
          throw new Error('Invalid pitch, start or duration.')
        }
        const key = pitch + ':' + start
        if (seenNotes.has(key)) throw new Error('Duplicate note.')
        seenNotes.add(key)
        return { pitch, start, duration }
      })
      if (!isMelodic(result.instrument) && result.notes.length) throw new Error('Percussion cannot contain pitched notes.')
      if (isMelodic(result.instrument) && noteSteps(result.notes).some((active, step) => active !== result.steps[step])) {
        throw new Error('Melodic steps must match note onsets.')
      }
    }
    return result
  })
  const recordings = value.recordings
  if (recordings !== undefined && (version !== '2.0' || !Array.isArray(recordings) ||
      recordings.length > 4 || recordings.some(id => typeof id !== 'string' || !/^[0-9a-f]{32}$/.test(id)) ||
      new Set(recordings).size !== recordings.length)) throw new Error('Invalid recording IDs.')
  return { schema_version: version, tempo: value.tempo, step_count: STEP_COUNT, tracks,
    ...(Array.isArray(recordings) && recordings.length ? {recordings: recordings as string[]} : {}) }
}

export function serializePattern(pattern: MusicalPattern): string {
  return JSON.stringify(pattern, null, 2)
}
