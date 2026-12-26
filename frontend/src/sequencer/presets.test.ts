import { expect, it } from 'vitest'
import { createPattern, toggleStep, upgradePattern, parsePattern, serializePattern } from './pattern'
import { insertPercussionPreset } from './presets'

it('adds a preset without replacing user hits, and preserves the v2 contract', () => {
  const original = upgradePattern(toggleStep(createPattern(),'kick',1))
  const next = insertPercussionPreset(original,'Four on the floor')
  expect(next.tracks[0].steps.slice(0,5)).toEqual([true,true,false,false,true])
  expect(original.tracks[0].steps[0]).toBe(false)
  expect(parsePattern(serializePattern(next))).toEqual(next)
})
