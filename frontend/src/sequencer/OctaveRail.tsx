import { useId } from 'react'
import { INSTRUMENTS } from './pattern'
import type { Instrument, MusicalNote } from './pattern'
import { MAX_OCTAVE, MIN_OCTAVE, octaveOf, OCTAVES } from './pitch'

/** Moves the piano roll between octaves and marks the octaves that already hold notes. */
export default function OctaveRail({ instrument, notes, octave, onChange }: {
  instrument: Instrument; notes: MusicalNote[]; octave: number; onChange: (octave: number) => void
}) {
  const group = useId()
  return <div className="octave-rail" role="group" aria-label="Octave navigation">
    <button type="button" aria-label="Octave up" title="Octave up" disabled={octave >= MAX_OCTAVE}
      onClick={() => onChange(octave + 1)}><span aria-hidden="true">▲</span></button>
    <div className="octave-segments" role="radiogroup" aria-label="Octaves">
      {OCTAVES.map(value => {
        const total = notes.filter(note => octaveOf(note.pitch) === value).length
        const holds = total ? `${total} ${INSTRUMENTS[instrument]} note${total === 1 ? '' : 's'}` : 'empty'
        return <label key={value} title={`Octave ${value}: ${holds}`}
          className={`${octave === value ? 'is-current' : ''} ${total ? 'has-notes' : ''}`}>
          <input type="radio" name={group} checked={octave === value}
            aria-label={`Octave ${value}, ${holds}`} onChange={() => onChange(value)} />
          <span aria-hidden="true">{value}</span>
        </label>
      })}
    </div>
    <button type="button" aria-label="Octave down" title="Octave down" disabled={octave <= MIN_OCTAVE}
      onClick={() => onChange(octave - 1)}><span aria-hidden="true">▼</span></button>
  </div>
}
