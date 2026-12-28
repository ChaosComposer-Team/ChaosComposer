// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RoundTimer } from './RoundTimer'
import { timerState } from './timerState'

const START = Date.parse('2026-01-01T12:00:00Z')
const at = (seconds: number) => new Date(START + seconds * 1000).toISOString()
const arc = () => Number((document.querySelector('.round-timer-arc') as SVGElement).style.getPropertyValue('--left'))
const level = () => document.querySelector('.round-timer')!.className

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(START) })
afterEach(() => { cleanup(); vi.useRealTimers() })

describe('timerState', () => {
  it.each([
    [0, '04:00', 1, 'high'], [120, '02:00', .5, 'high'], [144, '01:36', .4, 'middle'],
    [204, '00:36', .15, 'low'], [239.2, '00:01', .8 / 240, 'low'], [240, '00:00', 0, 'over'],
    // Never negative, and never more than the stage length when a clock is behind.
    [300, '00:00', 0, 'over'], [-9, '04:00', 1, 'high'],
  ])('after %s seconds of 240', (seconds, text, fraction, expected) => {
    const state = timerState(START, START + 240_000, START + seconds * 1000)
    expect(state.text).toBe(text)
    expect(state.fraction).toBeCloseTo(fraction, 5)
    expect(state.level).toBe(expected)
  })
})

describe('RoundTimer', () => {
  it('drives the digits, arc and colour from one deadline', () => {
    render(<RoundTimer startedAt={at(0)} deadline={at(60)} label="Time left" />)
    expect(screen.getByRole('timer', { name: 'Time left' }).textContent).toBe('01:00')
    expect(document.querySelector('svg')!.textContent).toBe('')
    act(() => { vi.advanceTimersByTime(30_000) })
    expect([screen.getByRole('timer').textContent, arc(), level()]).toEqual(['00:30', .5, 'round-timer is-high'])
    act(() => { vi.advanceTimersByTime(24_000) })
    expect(level()).toContain('is-low')
    expect(screen.getByRole('status').textContent).toBe('Time running out')
    act(() => { vi.advanceTimersByTime(60_000) })
    expect([screen.getByRole('timer').textContent, arc()]).toEqual(['00:00', 0])
    expect(screen.getByRole('status').textContent).toBe('')
  })

  it('starts partly used after a reload and full again in the next stage', () => {
    vi.setSystemTime(START + 45_000)
    const { rerender } = render(<RoundTimer startedAt={at(0)} deadline={at(60)} label="Time left" />)
    expect(arc()).toBe(.25)
    rerender(<RoundTimer startedAt={at(45)} deadline={at(65)} label="Time left" />)
    expect([screen.getByRole('timer').textContent, arc()]).toEqual(['00:20', 1])
  })

  it('uses the server clock, not the local clock', () => {
    render(<RoundTimer startedAt={at(0)} deadline={at(60)} label="Time left" now={() => START + 10_000} />)
    expect(screen.getByRole('timer').textContent).toBe('00:50')
  })

  it('shows nothing without a deadline and still works without a start time', () => {
    const { rerender } = render(<RoundTimer deadline={null} label="Time left" />)
    expect(screen.queryByRole('timer')).toBeNull()
    rerender(<RoundTimer deadline={at(8)} label="Time left" warn={false} />)
    expect([screen.getByRole('timer').textContent, arc()]).toEqual(['00:08', 1])
    expect(screen.queryByRole('status')).toBeNull()
  })
})
