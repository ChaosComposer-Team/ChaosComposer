// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useState } from 'react'
import PianoRoll from './PianoRoll'
import { createPattern, MAX_NOTES, setNotes, toggleStep, upgradePattern } from './pattern'
import type { MusicalPattern } from './pattern'

afterEach(cleanup)
it('adds a chord, adjusts a selected duration and removes one note', () => {
  function Editor() {
    const [pattern,setPattern] = useState(createPattern())
    return <PianoRoll pattern={pattern} locked={false} activeStep={null} onChange={setPattern} onPreview={()=>{}}/>
  }
  render(<Editor/>)
  fireEvent.click(screen.getByLabelText('C4, step 1'))
  fireEvent.click(screen.getByLabelText('E4, step 1'))
  fireEvent.change(screen.getByLabelText('Selected note length'),{target:{value:'4'}})
  expect(screen.getByLabelText('E4, step 1').textContent).toBe('4')
  expect(screen.getByLabelText('C4, step 1').getAttribute('aria-pressed')).toBe('true')
  // Any part of a note removes it, also the held steps.
  fireEvent.click(screen.getByLabelText('E4, step 3'))
  expect(screen.getByLabelText('E4, step 1').getAttribute('aria-pressed')).toBe('false')
})

it('swipes to add and erase piano notes and clears erased selections', () => {
  const preview = vi.fn()
  function Editor() {
    const [pattern, setPattern] = useState(createPattern())
    return <PianoRoll pattern={pattern} locked={false} activeStep={null} onChange={setPattern} onPreview={preview} />
  }
  render(<Editor />)
  fireEvent.change(screen.getByLabelText('New note length'), { target: { value: '4' } })
  const cells = [1, 2, 3].map(step => screen.getByLabelText(`C4, step ${step}`))
  const grid = screen.getByRole('region', { name: 'Pitched note grid' })
  const hitTest = Object.getOwnPropertyDescriptor(document, 'elementFromPoint')
  Object.defineProperty(document, 'elementFromPoint', {
    configurable: true,
    value: (x: number) => cells[Math.min(2, Math.floor(x / 40))],
  })
  try {
    const pointer = { pointerId: 1, pointerType: 'touch', isPrimary: true, clientY: 10 }
    fireEvent.pointerDown(cells[0], { ...pointer, button: 0, clientX: 10 })
    fireEvent.pointerMove(grid, { ...pointer, clientX: 90 })
    expect(preview).toHaveBeenCalledWith('piano', 60)
    fireEvent.pointerUp(grid, { ...pointer, clientX: 90 })
    expect(cells.map(cell => cell.textContent)).toEqual(['4', '4', '4'])
    expect(screen.getByText('C4 at step 3')).toBeTruthy()

    fireEvent.pointerDown(cells[2], { ...pointer, button: 0, clientX: 90, shiftKey: true })
    fireEvent.pointerMove(grid, { ...pointer, clientX: 10 })
    fireEvent.pointerUp(grid, { ...pointer, clientX: 10 })
    fireEvent.click(cells[2], { detail: 1 })
    expect(cells.map(cell => cell.getAttribute('aria-pressed'))).toEqual(['false', 'false', 'false'])
    expect(screen.queryByLabelText('Selected note length')).toBeNull()
    expect(preview).toHaveBeenCalledTimes(1)
  } finally {
    if (hitTest) Object.defineProperty(document, 'elementFromPoint', hitTest)
    else Reflect.deleteProperty(document, 'elementFromPoint')
  }
})

it('moves a note across pitch and time, then resizes it from both edges', () => {
  const preview = vi.fn()
  function Editor() {
    const [pattern, setPattern] = useState(() => toggleStep(createPattern(), 'piano', 1))
    return <PianoRoll pattern={pattern} locked={false} activeStep={null} onChange={setPattern} onPreview={preview} />
  }
  render(<Editor />)
  const grid = screen.getByRole('region', { name: 'Pitched note grid' })
  const cell = (pitch: string, step: number) => screen.getByLabelText(`${pitch}, step ${step}`)
  const rows = Array.from(grid.querySelectorAll<HTMLTableRowElement>('tbody tr'))
  rows.forEach((row, index) => Array.from(row.cells).forEach((td, column) => {
    td.getBoundingClientRect = () => new DOMRect(column * 40, index * 30, 36, 26)
  }))
  const pointer = { pointerId: 1, pointerType: 'mouse', isPrimary: true }
  function drag(from: Element, dx: number, dy = 0) {
    fireEvent.pointerDown(from, { ...pointer, button: 0, clientX: 100, clientY: 100 })
    fireEvent.pointerMove(grid, { ...pointer, clientX: 100 + dx, clientY: 100 + dy })
    fireEvent.pointerUp(grid, { ...pointer, clientX: 100 + dx, clientY: 100 + dy })
  }

  fireEvent.pointerDown(cell('C4', 2), { ...pointer, button: 0, clientX: 100, clientY: 100 })
  fireEvent.pointerMove(grid, { ...pointer, clientX: 140, clientY: 70 })
  fireEvent.pointerMove(grid, { ...pointer, clientX: 180, clientY: 40 })
  expect(preview.mock.calls).toEqual([['piano', 61], ['piano', 62]])
  fireEvent.pointerUp(grid, { ...pointer, clientX: 180, clientY: 40 })
  fireEvent.click(cell('C4', 2), { detail: 1 })
  expect(cell('C4', 2).getAttribute('aria-pressed')).toBe('false')
  expect(cell('D4', 4).textContent?.trim()).toBe('1')
  expect(preview).toHaveBeenCalledTimes(2)

  drag(cell('D4', 4).querySelector('.note-edge-end')!, 80)
  expect(cell('D4', 4).textContent?.trim()).toBe('3')
  drag(cell('D4', 6).querySelector('.note-edge-end')!, -40)
  expect(cell('D4', 4).textContent?.trim()).toBe('2')
  drag(cell('D4', 4).querySelector('.note-edge-start')!, -40)
  expect(cell('D4', 3).textContent?.trim()).toBe('3')
  expect(cell('D4', 4).getAttribute('aria-pressed')).toBe('false')

  fireEvent.click(cell('D4', 1))
  drag(cell('D4', 3), -80)
  expect(cell('D4', 1).textContent?.trim()).toBe('1')
  expect(cell('D4', 3).textContent?.trim()).toBe('3')
})

it('removes a note with a plain click but not after dragging it', () => {
  function Editor() {
    const [pattern, setPattern] = useState(() => toggleStep(createPattern(), 'piano', 1))
    return <PianoRoll pattern={pattern} locked={false} activeStep={null} onChange={setPattern} onPreview={() => {}} />
  }
  render(<Editor />)
  const note = screen.getByLabelText('C4, step 2')
  const pointer = { pointerId: 1, pointerType: 'mouse', isPrimary: true, clientX: 100, clientY: 100 }
  fireEvent.pointerDown(note, { ...pointer, button: 0 })
  fireEvent.pointerUp(note, pointer)
  expect(note.getAttribute('aria-pressed')).toBe('true')
  fireEvent.click(note, { detail: 1 })
  expect(note.getAttribute('aria-pressed')).toBe('false')
  expect(screen.queryByRole('button', { name: 'Remove note' })).toBeNull()
})

it('accepts more than 128 notes and says when an instrument is full', () => {
  const full = { ...upgradePattern(createPattern()) }
  const notes = Array.from({ length: MAX_NOTES - 1 }, (_, index) => ({ pitch: 72 + Math.floor(index / 16), start: index % 16, duration: 1 }))
  function Editor() {
    const [pattern, setPattern] = useState(() => setNotes(full, 'piano', notes))
    return <PianoRoll pattern={pattern} locked={false} activeStep={null} onChange={setPattern} onPreview={() => {}} />
  }
  render(<Editor />)
  expect(screen.queryByText(/is full/)).toBeNull()
  fireEvent.click(screen.getByLabelText('C4, step 1'))
  expect(screen.getByLabelText('C4, step 1').getAttribute('aria-pressed')).toBe('true')
  expect(screen.getByRole('status').textContent).toContain('Piano is full (512 notes)')
  fireEvent.click(screen.getByLabelText('C4, step 2'))
  expect(screen.getByLabelText('C4, step 2').getAttribute('aria-pressed')).toBe('false')
})

/** Notes for all three melodic instruments, over several octaves. */
function layered(): MusicalPattern {
  let pattern = setNotes(createPattern(), 'piano', [
    { pitch: 60, start: 0, duration: 4 }, { pitch: 64, start: 0, duration: 4 }, { pitch: 84, start: 8, duration: 2 }])
  pattern = setNotes(pattern, 'bass', [{ pitch: 36, start: 0, duration: 8 }])
  return setNotes(pattern, 'synth', [])
}

function renderEditor(initial = layered()) {
  const saved = { pattern: initial }
  const preview = vi.fn()
  function Editor() {
    const [pattern, setPattern] = useState(initial)
    return <PianoRoll pattern={pattern} locked={false} activeStep={null} onPreview={preview}
      onChange={next => { saved.pattern = next; setPattern(next) }} />
  }
  render(<Editor />)
  return { saved, preview }
}
const card = (name: RegExp) => screen.getByRole<HTMLInputElement>('radio', { name })
const octaveSegment = (octave: number) => screen.getByRole<HTMLInputElement>('radio', { name: new RegExp(`^Octave ${octave},`) })
const octaveSelect = () => screen.getByLabelText<HTMLSelectElement>('Octave')
const editing = () => document.querySelector('.editing-label')!.textContent

it('shows the notes and octaves of every instrument and updates them after an edit', () => {
  renderEditor()
  expect(card(/^Piano/).getAttribute('aria-label')).toBe('Piano, 3 notes in 2 octaves')
  expect(card(/^Bass/).getAttribute('aria-label')).toBe('Bass, 1 note in 1 octave')
  expect(card(/^Synth/).getAttribute('aria-label')).toBe('Synth, No notes yet')
  expect(card(/^Piano/).checked).toBe(true)
  expect(editing()).toBe('Editing Piano | Octave 4')
  expect(screen.getByText('All tracks play together')).toBeTruthy()

  fireEvent.click(screen.getByLabelText('D4, step 5'))
  expect(card(/^Piano/).getAttribute('aria-label')).toBe('Piano, 4 notes in 2 octaves')
  fireEvent.click(octaveSegment(6))
  fireEvent.click(screen.getByLabelText('C6, step 9'))
  expect(card(/^Piano/).getAttribute('aria-label')).toBe('Piano, 3 notes in 1 octave')
})

it('keeps every note when the instrument or octave view changes', () => {
  const { saved } = renderEditor()
  const before = structuredClone(saved.pattern)
  fireEvent.click(card(/^Bass/))
  expect(editing()).toBe('Editing Bass | Octave 2')
  expect(screen.getByLabelText('C2, step 1').getAttribute('aria-pressed')).toBe('true')
  fireEvent.click(octaveSegment(5))
  fireEvent.click(card(/^Piano/))
  fireEvent.click(screen.getByRole('button', { name: 'Octave up' }))
  expect(saved.pattern).toEqual(before)

  // An edit in one view leaves the other instruments and octaves alone.
  fireEvent.click(screen.getByLabelText('G5, step 3'))
  const notes = (name: string) => saved.pattern.tracks.find(track => track.instrument === name)!.notes
  expect(notes('piano')).toHaveLength(4)
  expect(notes('bass')).toEqual([{ pitch: 36, start: 0, duration: 8 }])
  // Each instrument returns to the octave it was left in.
  fireEvent.click(card(/^Bass/))
  expect(editing()).toBe('Editing Bass | Octave 5')
})

it('keeps the dropdown, arrows and segments on the same octave and marks octaves with notes', () => {
  renderEditor()
  fireEvent.click(screen.getByRole('button', { name: 'Octave up' }))
  expect(octaveSelect().value).toBe('5')
  expect(octaveSegment(5).checked).toBe(true)
  fireEvent.change(octaveSelect(), { target: { value: '2' } })
  expect(octaveSegment(2).checked).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Octave down' }))
  expect(octaveSelect().value).toBe('1')
  expect(editing()).toBe('Editing Piano | Octave 1')
  expect(octaveSegment(4).getAttribute('aria-label')).toBe('Octave 4, 2 Piano notes')
  expect(octaveSegment(6).getAttribute('aria-label')).toBe('Octave 6, 1 Piano note')
  expect(octaveSegment(5).getAttribute('aria-label')).toBe('Octave 5, empty')
  fireEvent.click(card(/^Bass/))
  expect(octaveSegment(4).getAttribute('aria-label')).toBe('Octave 4, empty')
  expect(octaveSegment(2).getAttribute('aria-label')).toBe('Octave 2, 1 Bass note')
})

it('stops at the MIDI limits and shows the short top octave', () => {
  renderEditor()
  fireEvent.change(octaveSelect(), { target: { value: '9' } })
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Octave up' }).disabled).toBe(true)
  const keys = () => screen.getAllByRole('button', { name: /^Play / }).map(key => key.getAttribute('aria-label'))
  expect(keys()).toHaveLength(8)
  expect(keys()[0]).toBe('Play G9')
  fireEvent.click(octaveSegment(-1))
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Octave down' }).disabled).toBe(true)
  expect(keys()).toHaveLength(12)
  expect(keys().at(-1)).toBe('Play C-1')
})

it('previews a piano key with the selected instrument without adding a note', () => {
  const { saved, preview } = renderEditor()
  const before = saved.pattern
  fireEvent.click(screen.getByRole('button', { name: 'Play F♯4' }))
  fireEvent.click(card(/^Bass/))
  fireEvent.click(screen.getByRole('button', { name: 'Play C2' }))
  expect(preview.mock.calls).toEqual([['piano', 66], ['bass', 36]])
  expect(saved.pattern).toBe(before)
})

it('lines up one key with each pitch row and keeps the scale and note length controls', () => {
  const { saved } = renderEditor()
  document.querySelectorAll('.piano-roll tbody tr').forEach(row => {
    const pitch = row.querySelector('.piano-key')!.textContent
    expect(row.querySelector('td button')!.getAttribute('aria-label')).toBe(`${pitch}, step 1`)
  })
  fireEvent.change(screen.getByLabelText('Scale'), { target: { value: 'major' } })
  expect(screen.getByLabelText<HTMLButtonElement>('C♯4, step 1').disabled).toBe(true)
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Play C♯4' }).disabled).toBe(false)
  fireEvent.change(screen.getByLabelText('New note length'), { target: { value: '6' } })
  fireEvent.click(screen.getByLabelText('F4, step 14'))
  expect(saved.pattern.tracks.find(track => track.instrument === 'piano')!.notes)
    .toContainEqual({ pitch: 65, start: 13, duration: 3 })
})

it('edits notes in any bar, across bar lines and never past the end', () => {
  const { saved } = renderEditor(setNotes(createPattern(3), 'piano', []))
  const piano = () => saved.pattern.tracks.find(track => track.instrument === 'piano')!
  const cell = (label: string) => screen.getByLabelText(label)
  expect(screen.getAllByRole('columnheader', { name: /^Bar / }).map(head => head.textContent)).toEqual(['Bar 1', 'Bar 2', 'Bar 3'])
  fireEvent.change(screen.getByLabelText('New note length'), { target: { value: '8' } })
  fireEvent.click(cell('C4, bar 1 step 13'))
  fireEvent.click(cell('E4, bar 3 step 15'))
  expect(piano().notes).toEqual([{ pitch: 60, start: 12, duration: 8 }, { pitch: 64, start: 46, duration: 2 }])
  expect(piano().steps).toHaveLength(48)
  expect(cell('C4, bar 2 step 4').textContent).toContain('—')
  expect(cell('C4, bar 2 step 5').textContent).toBe('')
  // The longest choice for the last note stops at the end of bar 3.
  expect(Array.from(screen.getByLabelText<HTMLSelectElement>('Selected note length').options, option => option.value)).toEqual(['1', '2'])
  // The held part in bar 2 still belongs to the note that starts in bar 1.
  fireEvent.click(cell('C4, bar 2 step 2'))
  expect(piano().notes).toEqual([{ pitch: 64, start: 46, duration: 2 }])
})

it('offers only note lengths that fit the composition', () => {
  const { unmount } = render(<PianoRoll pattern={createPattern()} locked={false} activeStep={null} onChange={() => {}} onPreview={() => {}} />)
  const lengths = () => Array.from(screen.getByLabelText<HTMLSelectElement>('New note length').options, option => option.value)
  expect(lengths().at(-1)).toBe('16')
  unmount()
  render(<PianoRoll pattern={createPattern(4)} locked={false} activeStep={null} onChange={() => {}} onPreview={() => {}} />)
  expect(lengths().at(-1)).toBe('64')
})
