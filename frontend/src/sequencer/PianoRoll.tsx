import { useRef, useState } from 'react'
import type { PointerEvent } from 'react'
import { defaultPitch, INSTRUMENTS, isMelodic, MAX_NOTES, setNotes, upgradePattern } from './pattern'
import type { Instrument, MusicalNote, MusicalPattern } from './pattern'
import './piano-roll.css'
import { useGridStroke } from './useGridStroke'

const noteNames = ['C','C♯','D','D♯','E','F','F♯','G','G♯','A','A♯','B']
const name = (pitch: number) => noteNames[pitch % 12] + (Math.floor(pitch / 12) - 1)
const steps = Array.from({length:16}, (_, i) => i)

interface NoteDrag {
  pointerId: number
  instrument: Instrument
  octave: number
  note: MusicalNote
  previewPitch: number
  mode: 'move' | 'start' | 'end'
  origin: HTMLButtonElement
  x: number
  y: number
  startLeft: number
  startTop: number
  stepWidth: number
  rowHeight: number
}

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
  const drag = useRef<NoteDrag | null>(null)
  const suppressClick = useRef(false)
  const [dragTarget, setDragTarget] = useState<MusicalNote | null>(null)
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
    const previewPitches = new Set<number>()
    let lastNote: typeof selected = null
    for (const { row, step: start } of cells) {
      const pitch = Number(row)
      if (next.length >= MAX_NOTES || !allowed(pitch) ||
          next.some(note => note.pitch === pitch && note.start === start)) continue
      lastNote = { pitch, start }
      next.push({ ...lastNote, duration: Math.min(duration, 16 - start) })
      previewPitches.add(pitch)
    }
    if (lastNote) {
      selectNote(lastNote)
      onChange(setNotes(pattern, track.instrument, next))
      for (const pitch of previewPitches) onPreview(track.instrument, pitch)
    }
  })
  if (!track) return null

  const current = selected && notes.find(note => note.pitch === selected.pitch && note.start === selected.start)
  function updateLength(length: number) {
    if (!current || locked) return
    onChange(setNotes(pattern, track.instrument, notes.map(note => note === current ? {...note, duration:length} : note)))
  }

  function startDrag(event: PointerEvent<HTMLButtonElement>, note: MusicalNote) {
    if (locked || event.shiftKey || !event.isPrimary || event.button !== 0) return
    const button = event.currentTarget
    const cell = button.closest('td')!
    const row = cell.parentElement!
    const column = (cell as HTMLTableCellElement).cellIndex
    const nextCell = cell.nextElementSibling ?? cell.previousElementSibling!
    const nextRow = row.nextElementSibling ?? row.previousElementSibling
    const bounds = cell.getBoundingClientRect()
    const adjacentRowCell = nextRow?.children[column]
    const mode = event.target instanceof Element && event.target.closest('.note-edge')
    drag.current = {
      pointerId: event.pointerId,
      instrument: track.instrument,
      octave,
      note,
      previewPitch: note.pitch,
      mode: mode ? (mode.classList.contains('note-edge-start') ? 'start' : 'end') : 'move',
      origin: button,
      x: event.clientX,
      y: event.clientY,
      startLeft: bounds.left,
      startTop: bounds.top,
      stepWidth: Math.abs(nextCell.getBoundingClientRect().left - bounds.left) || bounds.width || 1,
      rowHeight: Math.abs((adjacentRowCell?.getBoundingClientRect().top ?? bounds.top) - bounds.top) || bounds.height || 1,
    }
    selectNote(note)
    event.stopPropagation()
    button.setPointerCapture?.(event.pointerId)
  }

  function dragDestination(event: PointerEvent<HTMLDivElement>, gesture: NoteDrag, note: MusicalNote) {
    const bounds = gesture.origin.closest('td')!.getBoundingClientRect()
    const dx = event.clientX - gesture.x + gesture.startLeft - bounds.left
    const dy = event.clientY - gesture.y + gesture.startTop - bounds.top
    if (Math.hypot(dx, dy) < 6) return note
    suppressClick.current = true
    const offset = Math.round(dx / gesture.stepWidth)
    const limit = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value))
    const next = { ...note }
    if (gesture.mode === 'end') {
      next.duration = limit(note.duration + offset, 1, steps.length - note.start)
    } else if (gesture.mode === 'start') {
      const end = note.start + note.duration
      next.start = limit(note.start + offset, 0, end - 1)
      next.duration = end - next.start
    } else {
      next.start = limit(note.start + offset, 0, steps.length - note.duration)
      next.pitch = limit(note.pitch - Math.round(dy / gesture.rowHeight), pitches.at(-1)!, pitches[0])
    }
    if ((next.pitch !== note.pitch && !allowed(next.pitch)) ||
        notes.some(other => other !== note && other.pitch === next.pitch && other.start === next.start)) return null
    if (next.start === note.start && next.pitch === note.pitch && next.duration === note.duration) return note
    return next
  }

  function handleDrag(event: PointerEvent<HTMLDivElement>, commit: boolean) {
    const gesture = drag.current
    if (!gesture || gesture.pointerId !== event.pointerId) return
    const original = notes.find(note => note.pitch === gesture.note.pitch && note.start === gesture.note.start &&
      note.duration === gesture.note.duration)
    const next = original && !locked && gesture.instrument === track.instrument && gesture.octave === octave
      ? dragDestination(event, gesture, original) : null
    if (next && gesture.mode === 'move' && next.pitch !== gesture.previewPitch) {
      gesture.previewPitch = next.pitch
      onPreview(track.instrument, next.pitch)
    }
    if (!commit) {
      setDragTarget(next === original ? null : next)
      return
    }
    drag.current = null
    setDragTarget(null)
    if (!next || next === original) return
    selectNote(next)
    onChange(setNotes(pattern, track.instrument, notes.map(note => note === original ? next : note)))
  }

  function cancelDrag(event: PointerEvent<HTMLDivElement>) {
    if (drag.current?.pointerId !== event.pointerId) return
    drag.current = null
    setDragTarget(null)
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
    <div className="grid-scroll" tabIndex={0} role="region" aria-label="Pitched note grid"
      onPointerDown={gridStroke.onPointerDown}
      onPointerDownCapture={() => { suppressClick.current = false }}
      onPointerMove={event => {
        if (drag.current) handleDrag(event, false)
        else gridStroke.onPointerMove(event)
      }}
      onPointerUp={event => {
        if (drag.current) handleDrag(event, true)
        else gridStroke.onPointerUp(event)
      }}
      onPointerCancel={event => { cancelDrag(event); gridStroke.onPointerCancel(event) }}
      onLostPointerCapture={event => { cancelDrag(event); gridStroke.onLostPointerCapture(event) }}
      onClickCapture={event => {
        if (suppressClick.current && event.detail > 0) {
          suppressClick.current = false
          event.stopPropagation()
        } else {
          gridStroke.onClickCapture(event)
        }
      }}>
      <table className="beat-grid"><caption>Click a square to add a note and click a note to remove it. Drag a note to move it, or drag an edge to resize it. Swipe empty squares to add several notes, or Shift-drag from a note to erase several.</caption>
        <thead><tr><th scope="col">Pitch</th>{steps.map(step => <th scope="col" key={step} className={activeStep === step ? 'current-step' : ''}>{step+1}</th>)}</tr></thead>
        <tbody>{pitches.map(pitch => <tr key={pitch}><th scope="row" className={name(pitch).includes('♯') ? 'sharp-key' : undefined}>{name(pitch)}</th>{steps.map(start => {
          const note = notes.find(n => n.pitch === pitch && n.start === start)
          const sustained = notes.findLast(n => n.pitch === pitch && n.start < start && n.start+n.duration > start)
          const segment = note ?? sustained
          const target = dragTarget?.pitch === pitch && start >= dragTarget.start && start < dragTarget.start + dragTarget.duration
          return <td key={start} className={activeStep === start ? 'current-step' : undefined}><button type="button" className={`step ${note ? 'active' : sustained ? 'sustain' : ''} ${start % 4 === 0 ? 'beat-start' : ''} ${target ? 'note-drag-target' : ''}`}
            aria-label={`${name(pitch)}, step ${start+1}`} aria-pressed={!!note} disabled={locked || (!segment && !allowed(pitch))}
            data-grid-row={pitch} data-grid-step={start}
            onPointerDown={segment ? event => startDrag(event, segment) : undefined}
            // Lets keyboard players change the length of an existing note.
            onFocus={segment ? () => selectNote(segment) : undefined}
            onClick={() => {
              if (segment) {
                selectNote(null)
                onChange(setNotes(pattern, track.instrument, notes.filter(item => item !== segment)))
              } else if (notes.length < MAX_NOTES) {
                selectNote({pitch,start})
                onChange(setNotes(pattern, track.instrument, [...notes,{pitch,start,duration:Math.min(duration,16-start)}]))
                onPreview(track.instrument,pitch)
              }
            }}>
              {note && <span aria-hidden="true" className="note-edge note-edge-start" />}
              {note ? note.duration : sustained ? '—' : ''}
              {segment && segment.start + segment.duration - 1 === start &&
                <span aria-hidden="true" className="note-edge note-edge-end" />}
            </button></td>
        })}</tr>)}</tbody>
      </table>
    </div>
    {current && <div className="transport">
      <span>{name(current.pitch)} at step {current.start+1}</span>
      <label>Selected note length <select value={current.duration} disabled={locked} onChange={event => updateLength(Number(event.target.value))}>
        {Array.from({length:16-current.start},(_,i)=>i+1).map(d => <option key={d} value={d}>{d} steps</option>)}
      </select></label>
    </div>}
    {notes.length >= MAX_NOTES && <p role="status">{INSTRUMENTS[track.instrument]} is full ({MAX_NOTES} notes). Remove a note to add another one.</p>}
  </section>
}
