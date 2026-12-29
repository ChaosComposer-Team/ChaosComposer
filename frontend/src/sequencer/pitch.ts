export const NOTE_NAMES = ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B']
export const MIN_OCTAVE = -1
export const MAX_OCTAVE = 9
const MAX_PITCH = 127

export const pitchName = (pitch: number) => NOTE_NAMES[pitch % 12] + octaveOf(pitch)
export const isBlackKey = (pitch: number) => NOTE_NAMES[pitch % 12].length > 1
export const octaveOf = (pitch: number) => Math.floor(pitch / 12) - 1

/** The MIDI pitches of one octave, highest first. Octave 9 stops at G9 (127). */
export function octavePitches(octave: number): number[] {
  return Array.from({ length: 12 }, (_, index) => (octave + 1) * 12 + 11 - index)
    .filter(pitch => pitch >= 0 && pitch <= MAX_PITCH)
}

/** Highest first, the same direction as the piano roll. */
export const OCTAVES = Array.from({ length: MAX_OCTAVE - MIN_OCTAVE + 1 }, (_, index) => MAX_OCTAVE - index)
