import { afterEach, expect, it, vi } from 'vitest'
import { PlaybackClock } from './playbackClock'

afterEach(() => vi.restoreAllMocks())

it('corrects different wall clocks, includes RTT and excludes server processing', () => {
  const clock = new PlaybackClock()
  // 200 ms RTT: 100 ms server work + symmetric 50 ms each-way network.
  expect(clock.observe(new Date(10_150).toISOString(), 0, 200, new Date(10_050).toISOString())).toBe(true)
  vi.spyOn(Date, 'now').mockReturnValue(9_000_000)
  expect(clock.now(200)).toBe(10_200)
  expect(clock.now(700)).toBe(10_700)
  expect(clock.synchronised).toBe(true)
})

it('uses the lowest recent network RTT and expires old samples', () => {
  const clock = new PlaybackClock()
  clock.observe(new Date(1000).toISOString(), 0, 100)
  clock.observe(new Date(1500).toISOString(), 100, 600)
  expect(clock.now(600)).toBe(1550)
  clock.observe(new Date(62_000).toISOString(), 61_000, 61_100)
  expect(clock.now(61_100)).toBe(62_050)
})

it('rejects invalid timing and has an explicit legacy wall-clock fallback', () => {
  const clock = new PlaybackClock()
  expect(clock.observe(undefined, 0, 100)).toBe(false)
  expect(clock.observe(new Date().toISOString(), 2, 1)).toBe(false)
  expect(clock.observe(new Date().toISOString(), 0, 20_000)).toBe(false)
  vi.spyOn(Date, 'now').mockReturnValue(1234)
  expect(clock.now()).toBe(1234)
  expect(clock.synchronised).toBe(false)
})
