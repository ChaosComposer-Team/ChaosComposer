import type { Instrument, MusicalPattern } from './pattern'
import { STEP_COUNT } from './pattern'

export const PERCUSSION_PRESETS = {
  'Four on the floor': {kick:[0,4,8,12], clap:[4,12], hihat:[2,6,10,14]},
  'Backbeat': {kick:[0,6,8,11], snare:[4,12], hihat:[0,2,4,6,8,10,12,14]},
  'Syncopated': {kick:[0,3,7,10], snare:[4,12], hihat:[0,2,5,8,11,14]},
} satisfies Record<string, Partial<Record<Instrument, number[]>>>

export function insertPercussionPreset(pattern: MusicalPattern, preset: keyof typeof PERCUSSION_PRESETS): MusicalPattern {
  const tracks = pattern.tracks.map(track => ({...track, steps:[...track.steps]}))
  for (const [id, hits] of Object.entries(PERCUSSION_PRESETS[preset])) {
    const instrument = id as Instrument
    const track = tracks.find(t => t.instrument === instrument)
    if (track) track.steps = track.steps.map((active,i) => active || hits.includes(i))
    else tracks.push({instrument,steps:Array.from({length:STEP_COUNT},(_,i)=>hits.includes(i)),
      ...(pattern.schema_version === '2.0' ? {notes:[]} : {})})
  }
  return {...pattern,tracks}
}
