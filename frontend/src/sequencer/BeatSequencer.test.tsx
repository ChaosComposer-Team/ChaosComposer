// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import BeatSequencer from './BeatSequencer'

const { start } = vi.hoisted(() => ({ start: vi.fn(async () => true) }))

vi.mock('./audio', () => ({
  SequencerPlayer: class {
    start = start
    stop: () => void

    constructor(...[, onStop]: [unknown, () => void]) {
      this.stop = onStop
    }
    dispose() {}
  },
}))

afterEach(() => {
  cleanup()
  start.mockClear()
})

it('plays and stops with Space and ignores a held key', async () => {
  render(<BeatSequencer />)

  expect(fireEvent.keyDown(document.body, { key: ' ' })).toBe(false)
  await screen.findByText('Playing')
  expect(start).toHaveBeenCalledTimes(1)

  fireEvent.keyDown(document.body, { key: ' ', repeat: true })
  expect(screen.getByText('Playing')).toBeTruthy()

  fireEvent.keyDown(document.body, { key: ' ' })
  expect(screen.getByText('Stopped')).toBeTruthy()
})

it('preserves Space on controls and plays with Shift+Space from a grid cell', async () => {
  render(<BeatSequencer />)
  const cell = screen.getByRole('button', { name: 'Kick, step 1' })
  const tempo = screen.getByRole('spinbutton', { name: 'Tempo BPM' })

  expect(fireEvent.keyDown(cell, { key: ' ' })).toBe(true)
  expect(fireEvent.keyDown(tempo, { key: ' ', shiftKey: true })).toBe(true)
  expect(start).not.toHaveBeenCalled()

  expect(fireEvent.keyDown(cell, { key: ' ', shiftKey: true })).toBe(false)
  await screen.findByText('Playing')
  expect(cell.getAttribute('aria-pressed')).toBe('false')
})
