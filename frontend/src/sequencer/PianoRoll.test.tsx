// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { useState } from 'react'
import PianoRoll from './PianoRoll'
import { createPattern } from './pattern'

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
  fireEvent.click(screen.getByRole('button',{name:'Remove note'}))
  expect(screen.getByLabelText('E4, step 1').getAttribute('aria-pressed')).toBe('false')
})

it('swipes to add and erase piano notes and clears erased selections', () => {
  function Editor() {
    const [pattern, setPattern] = useState(createPattern())
    return <PianoRoll pattern={pattern} locked={false} activeStep={null} onChange={setPattern} onPreview={() => {}} />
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
    fireEvent.pointerUp(grid, { ...pointer, clientX: 90 })
    expect(cells.map(cell => cell.textContent)).toEqual(['4', '4', '4'])
    expect(screen.getByText('C4 at step 3')).toBeTruthy()

    fireEvent.pointerDown(cells[2], { ...pointer, button: 0, clientX: 90 })
    fireEvent.pointerMove(grid, { ...pointer, clientX: 10 })
    fireEvent.pointerUp(grid, { ...pointer, clientX: 10 })
    fireEvent.click(cells[2], { detail: 1 })
    expect(cells.map(cell => cell.getAttribute('aria-pressed'))).toEqual(['false', 'false', 'false'])
    expect(screen.queryByLabelText('Selected note length')).toBeNull()
  } finally {
    if (hitTest) Object.defineProperty(document, 'elementFromPoint', hitTest)
    else Reflect.deleteProperty(document, 'elementFromPoint')
  }
})
