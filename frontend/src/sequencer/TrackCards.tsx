import { useId } from 'react'
import { INSTRUMENTS } from './pattern'
import type { Instrument, PatternTrack } from './pattern'
import { octaveOf } from './pitch'

const count = (value: number, unit: string) => `${value} ${unit}${value === 1 ? '' : 's'}`

/** Chooses which melodic track the piano roll shows. Every track keeps its notes and still plays. */
export default function TrackCards({ tracks, selected, activeStep, onSelect }: {
  tracks: PatternTrack[]; selected: Instrument; activeStep: number | null
  onSelect: (instrument: Instrument) => void
}) {
  const group = useId()
  return <div className="track-cards" role="radiogroup" aria-label="Instrument to edit">
    {tracks.map(({ instrument, notes = [] }) => {
      const octaves = new Set(notes.map(note => octaveOf(note.pitch))).size
      const summary = notes.length ? `${count(notes.length, 'note')} · ${count(octaves, 'octave')}` : 'No notes yet'
      const sounding = activeStep !== null && notes.some(note =>
        note.start <= activeStep && activeStep < note.start + note.duration)
      return <label key={instrument} data-instrument={instrument}
        className={`track-card ${selected === instrument ? 'is-selected' : ''} ${sounding ? 'is-sounding' : ''}`}>
        <input type="radio" name={group} checked={selected === instrument}
          aria-label={`${INSTRUMENTS[instrument]}, ${summary.replace(' · ', ' in ')}`}
          onChange={() => onSelect(instrument)} />
        <span className="track-card-name"><i aria-hidden="true" />{INSTRUMENTS[instrument]}
          {selected === instrument && <b>Editing</b>}</span>
        <span className="track-card-notes">{summary}</span>
      </label>
    })}
  </div>
}
