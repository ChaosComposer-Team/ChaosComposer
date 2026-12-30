import { describe, expect, it } from 'vitest'
import backendExample from '../../../backend/schemas/sample_pattern.json?raw'
import { createPattern, fitPattern, INSTRUMENTS, MAX_NOTES, parsePattern, serializePattern, stepLabel, toggleStep } from './pattern'

describe('pattern contract and editing', () => {
  it('loads and exports the backend fixture without adding tracks or changing notes', () => {
    expect(JSON.parse(serializePattern(parsePattern(backendExample)))).toEqual(JSON.parse(backendExample))
  })

  it('toggles only the requested note without mutating the prior version', () => {
    const original = createPattern()
    const edited = toggleStep(original, 'snare', 4)
    expect(original.tracks.every((track) => track.steps.every((step) => !step))).toBe(true)
    expect(edited.tracks.flatMap((track) => track.steps).filter(Boolean)).toHaveLength(1)
    expect(edited.tracks.find((track) => track.instrument === 'snare')?.steps[4]).toBe(true)
    expect(toggleStep(edited, 'snare', 4)).toEqual(original)
  })

  it('round-trips all supported instruments and a fractional tempo', () => {
    const pattern = createPattern()
    pattern.tempo = 123.5
    pattern.tracks.forEach((track, index) => { track.steps[index] = true })
    expect(pattern.tracks.map((track) => track.instrument)).toEqual(Object.keys(INSTRUMENTS))
    expect(parsePattern(serializePattern(pattern))).toEqual(pattern)
  })

  it('accepts backend defaults and case-insensitive instrument IDs', () => {
    const pattern = JSON.parse(backendExample)
    delete pattern.schema_version
    delete pattern.step_count
    pattern.tracks[0].instrument = ' KICK '
    expect(parsePattern(JSON.stringify(pattern))).toEqual(JSON.parse(backendExample))
  })

  it.each([null, [], 'invalid', {}, { ...createPattern(), unexpected: true },
    { ...createPattern(), schema_version: '2.0' }, { ...createPattern(), step_count: 32 },
    { ...createPattern(), tempo: '120' }, { ...createPattern(), tempo: 29 },
    { ...createPattern(), tempo: 301 }, { ...createPattern(), tracks: [] },
  ])('rejects invalid pattern data %j', (value) => {
    expect(() => parsePattern(JSON.stringify(value))).toThrow()
  })

  it('rejects invalid JSON', () => {
    expect(() => parsePattern('{broken')).toThrow('not valid JSON')
  })

  it.each(['unknown', '__proto__', 'constructor'])('rejects an unsupported instrument %s', (instrument) => {
    const pattern = createPattern()
    expect(() => parsePattern(JSON.stringify({ ...pattern, tracks: [{ ...pattern.tracks[0], instrument }] }))).toThrow('Unsupported instrument')
  })

  it('rejects duplicates after normalizing IDs, as the backend does', () => {
    const pattern = createPattern()
    const track = pattern.tracks[0]
    expect(() => parsePattern(JSON.stringify({ ...pattern, tracks: [track, { ...track, instrument: ' KICK ' }] }))).toThrow('Duplicate instrument')
  })

  it.each([Array(15).fill(false), Array(17).fill(false), Array(16).fill('false'), Array(16).fill(0)])(
    'rejects invalid step arrays %j', (steps) => {
      expect(() => parsePattern(JSON.stringify({ ...createPattern(), tracks: [{ instrument: 'kick', steps }] }))).toThrow('16 true/false steps')
    },
  )

  it('rejects unknown track fields instead of losing them on export', () => {
    const track = { ...createPattern().tracks[0], notes: [60] }
    expect(() => parsePattern(JSON.stringify({ ...createPattern(), tracks: [track] }))).toThrow('unsupported fields')
  })
})

import pitchedExample from '../../../backend/schemas/sample_pattern_v2.json?raw'
import { upgradePattern, setNotes } from './pattern'
import { insertPercussionPreset } from './presets'

describe('pitched pattern contract', () => {
  it('adds a preset without replacing user hits, and preserves the v2 contract', () => {
    const original = upgradePattern(toggleStep(createPattern(), 'kick', 1))
    const next = insertPercussionPreset(original, 'Four on the floor')
    expect(next.tracks[0].steps.slice(0, 5)).toEqual([true, true, false, false, true])
    expect(original.tracks[0].steps[0]).toBe(false)
    expect(parsePattern(serializePattern(next))).toEqual(next)
  })

  it('round-trips the shared v2 fixture', () => {
    expect(JSON.parse(serializePattern(parsePattern(pitchedExample)))).toEqual(JSON.parse(pitchedExample))
  })
  it('converts legacy melodic hits and supports chords without mutating history', () => {
    const legacy = toggleStep(createPattern(), 'piano', 0)
    const upgraded = upgradePattern(legacy)
    expect(upgraded.tracks.find(track => track.instrument === 'piano')?.notes).toEqual([{pitch:60,start:0,duration:1}])
    const chord = setNotes(upgraded, 'piano', [{pitch:60,start:0,duration:4},{pitch:64,start:0,duration:2}])
    expect(parsePattern(serializePattern(chord))).toEqual(chord)
    expect(legacy.schema_version).toBe('1.0')
  })
})

describe('compositions of one to four bars', () => {
  it.each([1, 2, 3, 4])('creates, saves and reloads %i bars with notes up to the last step', bars => {
    const last = bars * 16 - 1
    let pattern = toggleStep(createPattern(bars), 'kick', last)
    pattern = setNotes(pattern, 'piano', [{ pitch: 60, start: 0, duration: bars * 16 }, { pitch: 64, start: last, duration: 1 }])
    expect(pattern.step_count).toBe(bars * 16)
    expect(pattern.tracks.every(track => track.steps.length === bars * 16)).toBe(true)
    expect(parsePattern(serializePattern(pattern))).toEqual(pattern)
    const tooLong = setNotes(pattern, 'piano', [{ pitch: 60, start: last, duration: 2 }])
    expect(() => parsePattern(serializePattern(tooLong))).toThrow('Invalid pitch, start or duration.')
  })

  it('rejects other lengths and tracks that do not match', () => {
    const two = createPattern(2)
    expect(() => parsePattern(JSON.stringify({ ...two, step_count: 24 }))).toThrow('16, 32, 48 or 64')
    expect(() => parsePattern(JSON.stringify({ ...two, step_count: 80 }))).toThrow('16, 32, 48 or 64')
    expect(() => parsePattern(JSON.stringify({ ...two, step_count: 48 }))).toThrow('needs exactly 48')
  })

  it('loads shorter music into bar 1 and never cuts longer music', () => {
    const one = setNotes(toggleStep(createPattern(), 'kick', 4), 'bass', [{ pitch: 40, start: 2, duration: 3 }])
    const fitted = fitPattern(one, 3)
    expect(parsePattern(serializePattern(fitted)).step_count).toBe(48)
    expect(fitted.tracks.find(track => track.instrument === 'kick')!.steps.flatMap((on, step) => on ? [step] : [])).toEqual([4])
    expect(fitted.tracks.find(track => track.instrument === 'bass')!.notes).toEqual([{ pitch: 40, start: 2, duration: 3 }])
    expect(() => fitPattern(fitted, 1)).toThrow('This pattern has 3 bars, but this game uses 1 bar.')
    expect(fitPattern(one, 1)).toBe(one)
  })

  it('repeats percussion presets in every bar', () => {
    const kick = insertPercussionPreset(createPattern(2), 'Four on the floor').tracks.find(track => track.instrument === 'kick')!
    expect(kick.steps.flatMap((on, step) => on ? [step] : [])).toEqual([0, 4, 8, 12, 16, 20, 24, 28])
  })

  it('names a step the way the editor numbers it', () => {
    expect([stepLabel(4, 1), stepLabel(4, 2), stepLabel(20, 2)]).toEqual(['step 5', 'bar 1 step 5', 'bar 2 step 5'])
  })

  it('does not add melodic notes beyond MAX_NOTES via toggleStep', () => {
    const fullNotes = Array.from({ length: MAX_NOTES }, (_, index) => ({
      pitch: 48 + (index % 32),
      start: Math.floor(index / 32),
      duration: 1,
    }))
    const full = setNotes(createPattern(2), 'piano', fullNotes)
    expect(toggleStep(full, 'piano', 16)).toBe(full)
  })
})
