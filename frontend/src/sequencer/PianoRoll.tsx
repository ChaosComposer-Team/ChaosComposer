import { useState } from 'react'
import { defaultPitch, INSTRUMENTS, isMelodic, setNotes, upgradePattern } from './pattern'
import type { Instrument, MusicalPattern } from './pattern'
import { useGridStroke } from './useGridStroke'

const noteNames = ['C','C♯','D','D♯','E','F','F♯','G','G♯','A','A♯','B']
const name = (pitch: number) => noteNames[pitch % 12] + (Math.floor(pitch / 12) - 1)
const steps = Array.from({length:16}, (_, i) => i)

export default function PianoRoll({pattern, locked, activeStep, onChange, onPreview}: {
  pattern: MusicalPattern; locked: boolean; activeStep: number | null
  onChange: (pattern: MusicalPattern) => void
  onPreview: (instrument: Instrument, pitch: number) => void
}) {
  const [instrument, selectInstrument] = useState<Instrument>('piano')
  const [octave, setOctave] = useState(4)
  const [scale, setScale] = useState('chromatic')
  const [root, setRoot] = useState(0)
  const [duration, setDuration] = useState(1)
  const [selected, selectNote] = useState<{pitch:number;start:number} | null>(null)
  const tracks = upgradePattern(pattern).tracks.filter(track => isMelodic(track.instrument))
  const track = tracks.find(track => track.instrument === instrument) ?? tracks[0]
  const notes = track?.notes ?? []
  const pitches = Array.from({length:12}, (_, i) => (octave + 1) * 12 + 11 - i).filter(pitch => pitch <= 127)
  const allowed = (pitch: number) => scale === 'chromatic' ||
    (scale === 'major' ? [0,2,4,5,7,9,11] : [0,2,3,5,7,8,10]).includes((pitch - root + 12) % 12)
  const gridStroke = useGridStroke((cells, active) => {
    if (locked || !track) return

    if (!active) {
      const erased = new Set(cells.map(({ row, step }) => `${row}:${step}`))
      const remaining = notes.filter(({ pitch, start }) => !erased.has(`${pitch}:${start}`))
      if (remaining.length === notes.length) return
      if (selected && erased.has(`${selected.pitch}:${selected.start}`)) selectNote(null)
      onChange(setNotes(pattern, track.instrument, remaining))
      return
    }
    const next = [...notes]
    let lastNote: typeof selected = null
    for (const { row, step: start } of cells) {
      const pitch = Number(row)
      if (next.length >= 128 || !allowed(pitch) ||
          next.some(note => note.pitch === pitch && note.start === start)) continue
      lastNote = { pitch, start }
      next.push({ ...lastNote, duration: Math.min(duration, 16 - start) })
    }
    if (lastNote) {
      selectNote(lastNote)
      onChange(setNotes(pattern, track.instrument, next))
    }
  })
  if (!track) return null

  const current = selected && notes.find(note => note.pitch === selected.pitch && note.start === selected.start)
  function updateLength(length: number) {
    if (!current || locked) return
    onChange(setNotes(pattern, track.instrument, notes.map(note => note === current ? {...note, duration:length} : note)))
  }
  return <section className="piano-roll" aria-label="Piano roll">
    <h2>Piano roll</h2>
    <div className="transport">
      <label>Melodic instrument <select value={track.instrument} onChange={event => {
        const next = event.target.value as Instrument
        selectInstrument(next); setOctave(Math.floor(defaultPitch(next) / 12) - 1); selectNote(null)
      }}>{tracks.map(t => <option value={t.instrument} key={t.instrument}>{INSTRUMENTS[t.instrument]}</option>)}</select></label>
      <label>Octave <select value={octave} onChange={event => setOctave(Number(event.target.value))}>
        {Array.from({length:11}, (_, i) => i - 1).map(o => <option key={o}>{o}</option>)}
      </select></label>
      <label>Scale <select value={scale} onChange={event => setScale(event.target.value)}>
        <option value="chromatic">All notes</option><option value="major">Major</option><option value="minor">Natural minor</option>
      </select></label>
      {scale !== 'chromatic' && <label>Root <select value={root} onChange={event => setRoot(Number(event.target.value))}>
        {noteNames.map((n,i) => <option key={n} value={i}>{n}</option>)}
      </select></label>}
      <label>New note length <select value={duration} disabled={locked} onChange={event => setDuration(Number(event.target.value))}>
        {[1,2,3,4,6,8,12,16].map(d => <option value={d} key={d}>{d} steps</option>)}
      </select></label>
    </div>
    <div className="grid-scroll" tabIndex={0} role="region" aria-label="Pitched note grid" {...gridStroke}>
      <table className="beat-grid"><caption>Drag from an empty cell to add notes, or from a note to erase. Select a note to change its length or remove it.</caption>
        <thead><tr><th scope="col">Pitch</th>{steps.map(step => <th scope="col" key={step} className={activeStep === step ? 'current-step' : ''}>{step+1}</th>)}</tr></thead>
        <tbody>{pitches.map(pitch => <tr key={pitch}><th scope="row" className={name(pitch).includes('♯') ? 'sharp-key' : undefined}>{name(pitch)}</th>{steps.map(start => {
          const note = notes.find(n => n.pitch === pitch && n.start === start)
          const sustained = notes.some(n => n.pitch === pitch && n.start < start && n.start+n.duration > start)
          return <td key={start} className={activeStep === start ? 'current-step' : undefined}><button type="button" className={`step ${note ? 'active' : sustained ? 'sustain' : ''} ${start % 4 === 0 ? 'beat-start' : ''}`}
            aria-label={`${name(pitch)}, step ${start+1}`} aria-pressed={!!note} disabled={locked || (!note && !allowed(pitch))}
            data-grid-row={pitch} data-grid-step={start}
            onClick={() => {
              selectNote({pitch,start})
              if (!note && notes.length < 128) {
                onChange(setNotes(pattern, track.instrument, [...notes,{pitch,start,duration:Math.min(duration,16-start)}]))
                onPreview(track.instrument,pitch)
              }
            }}>{note ? note.duration : sustained ? '—' : ''}</button></td>
        })}</tr>)}</tbody>
      </table>
    </div>
    {current && <div className="transport">
      <span>{name(current.pitch)} at step {current.start+1}</span>
      <label>Selected note length <select value={current.duration} disabled={locked} onChange={event => updateLength(Number(event.target.value))}>
        {Array.from({length:16-current.start},(_,i)=>i+1).map(d => <option key={d} value={d}>{d} steps</option>)}
      </select></label>
      <button disabled={locked} onClick={() => { onChange(setNotes(pattern,track.instrument,notes.filter(n=>n!==current))); selectNote(null) }}>Remove note</button>
    </div>}
  </section>
}
