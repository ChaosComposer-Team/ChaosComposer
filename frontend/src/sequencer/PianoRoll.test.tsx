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
