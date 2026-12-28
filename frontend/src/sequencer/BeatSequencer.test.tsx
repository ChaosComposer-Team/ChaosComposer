// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import BeatSequencer from './BeatSequencer'
import { createPattern, toggleStep } from './pattern'

const { start, preview } = vi.hoisted(() => ({
  start: vi.fn(async () => true),
  preview: vi.fn(async () => {}),
}))

vi.mock('./audio', () => ({
  SequencerPlayer: class {
    start = start
    preview = preview
    stop: () => void

    constructor(...[, onStop]: [unknown, () => void]) {
      this.stop = onStop
    }
    updatePattern() {}
    dispose() {}
  },
}))

afterEach(() => {
  cleanup()
  start.mockClear()
  preview.mockClear()
})

it('loads a generated starter into the editor as soon as it is ready', async () => {
  const starter = { ...toggleStep(createPattern(), 'snare', 3), tempo: 144 }
  const onPatternChange = vi.fn()
  render(<BeatSequencer onGenerateStarter={async () => starter} onPatternChange={onPatternChange} />)

  fireEvent.click(screen.getByRole('button', { name: 'Generate AI starter' }))
  await screen.findByText('Starter loaded. You can now edit every note.')
  expect(screen.getByRole('spinbutton', { name: 'Tempo BPM' })).toHaveProperty('value', '144')
  expect(screen.getByLabelText('Snare, step 4').getAttribute('aria-pressed')).toBe('true')
  expect(onPatternChange).toHaveBeenCalledExactlyOnceWith(starter)
})

it('keeps edits made while a starter is generating until the player chooses to replace them', async () => {
  const starter = toggleStep(createPattern(), 'snare', 3)
  let finish!: (pattern: typeof starter) => void
  render(<BeatSequencer onGenerateStarter={() => new Promise(resolve => { finish = resolve })} />)

  fireEvent.click(screen.getByRole('button', { name: 'Generate AI starter' }))
  fireEvent.click(screen.getByLabelText('Kick, step 1'))
  finish(starter)
  const replace = await screen.findByRole('button', { name: 'Replace with starter' })
  expect(screen.getByLabelText('Kick, step 1').getAttribute('aria-pressed')).toBe('true')
  fireEvent.click(replace)
  expect(screen.getByLabelText('Kick, step 1').getAttribute('aria-pressed')).toBe('false')
  expect(screen.getByLabelText('Snare, step 4').getAttribute('aria-pressed')).toBe('true')
})

it('shows an inline rate-limit warning when generating a starter too rapidly', async () => {
  const err = Object.assign(new Error('Too many requests.'), { status: 429, retryAfter: 60 })
  render(<BeatSequencer onGenerateStarter={async () => { throw err }} />)

  fireEvent.click(screen.getByRole('button', { name: 'Generate AI starter' }))
  const alert = await screen.findByRole('alert')
  expect(alert.textContent).toContain("You're clicking too rapidly")
  expect(alert.textContent).toContain('60s')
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

it('adds or erases crossed beat steps based on the starting cell', () => {
  render(<BeatSequencer />)
  const cells = [1, 2, 3].map(step => screen.getByRole('button', { name: `Kick, step ${step}` }))
  const grid = screen.getByRole('region', { name: /Beat grid/ })
  const hitTest = Object.getOwnPropertyDescriptor(document, 'elementFromPoint')
  Object.defineProperty(document, 'elementFromPoint', {
    configurable: true,
    value: (x: number) => cells[Math.min(2, Math.floor(x / 40))],
  })
  try {
    const pointer = { pointerId: 1, pointerType: 'mouse', isPrimary: true, clientY: 10 }
    fireEvent.pointerDown(cells[0], { ...pointer, button: 0, clientX: 10 })
    fireEvent.pointerMove(grid, { ...pointer, clientX: 90 })
    expect(preview).toHaveBeenCalledWith('kick')
    fireEvent.pointerMove(grid, { ...pointer, clientX: 10 })
    fireEvent.pointerUp(grid, { ...pointer, clientX: 90 })
    fireEvent.click(cells[0], { detail: 1 })
    expect(cells.map(cell => cell.getAttribute('aria-pressed'))).toEqual(['true', 'true', 'true'])

    fireEvent.click(cells[1], { detail: 0 })
    expect(cells[1].getAttribute('aria-pressed')).toBe('false')

    fireEvent.pointerDown(cells[0], { ...pointer, button: 0, clientX: 10 })
    fireEvent.pointerMove(grid, { ...pointer, clientX: 90 })
    fireEvent.pointerMove(grid, { ...pointer, clientX: 10 })
    fireEvent.pointerUp(grid, { ...pointer, clientX: 90 })
    fireEvent.click(cells[0], { detail: 1 })
    expect(cells.map(cell => cell.getAttribute('aria-pressed'))).toEqual(['false', 'false', 'false'])
    expect(preview).toHaveBeenCalledTimes(1)
  } finally {
    if (hitTest) Object.defineProperty(document, 'elementFromPoint', hitTest)
    else Reflect.deleteProperty(document, 'elementFromPoint')
  }
})
