// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useState } from 'react'
import PianoRoll from './PianoRoll'
import { createPattern, MAX_NOTES, setNotes, toggleStep, upgradePattern } from './pattern'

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
