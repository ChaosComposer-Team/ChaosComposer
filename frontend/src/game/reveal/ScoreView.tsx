import { memo } from 'react'
import type { CSSProperties, Ref } from 'react'
import { STEP_COUNT } from '../../sequencer/pattern'
import { isBlackKey, pitchName } from '../../sequencer/pitch'
import { describeScore } from './score'
import type { ScoreNote, ScoreRow } from './score'

const STATE_LABEL = { kept: '', added: 'new', removed: 'removed', resized: 'length changed' }
const STATE_MARK = { kept: '', added: '+', removed: '×', resized: '↔' }

// Notes by one contributor use the colour of that player's avatar.
type Origins = (string | undefined)[]
const originOf = (note: ScoreNote | undefined, origins?: Origins) =>
  (note?.origin && origins?.[note.origin - 1] ? { '--origin': origins[note.origin - 1] } : {}) as CSSProperties

function Hits({ row, step, origins }: { row: ScoreRow; step: number | null; origins?: Origins }) {
  const hits = new Map(row.notes.map(note => [note.start, note]))
  return <div className="score-grid">{Array.from({ length: STEP_COUNT }, (_, index) => {
    const note = hits.get(index)
    return <i key={index} style={originOf(note, origins)}
      className={`score-cell ${note ? `is-${note.state}` : ''} ${index === step ? 'is-playing' : ''}`}>
      {note && <b key={note.state}>{STATE_MARK[note.state]}</b>}</i>
  })}</div>
}

function Note({ note, row, step, origins }: { note: ScoreNote; row: ScoreRow; step: number | null; origins?: Origins }) {
  const range = row.high - row.low + 1
  const style = (duration: number) => ({
    left: `${note.start / STEP_COUNT * 100}%`, width: `${duration / STEP_COUNT * 100}%`,
    top: `${(row.high - note.pitch!) / range * 100}%`, height: `${100 / range}%`,
  })
  const playing = step !== null && note.state !== 'removed' && step >= note.start && step < note.start + note.duration
  const title = `${pitchName(note.pitch!)}, step ${note.start + 1}${STATE_LABEL[note.state] && `, ${STATE_LABEL[note.state]}`}`
  return <>
    {note.previousDuration !== undefined && note.previousDuration > note.duration &&
      <span className="score-note is-previous" style={style(note.previousDuration)} />}
    <span className={`score-note is-${note.state} ${playing ? 'is-playing' : ''}`} style={{ ...style(note.duration), ...originOf(note, origins) }} title={title}>
      <b>{STATE_MARK[note.state]}{note.duration > 1 && ` ${pitchName(note.pitch!)}`}</b></span>
  </>
}

const lanePitches = (row: ScoreRow) => Array.from({ length: row.high - row.low + 1 }, (_, index) => row.high - index)

function Keys({ row }: { row: ScoreRow }) {
  const used = row.notes.map(note => note.pitch!)
  const labelled = new Set([Math.max(...used), Math.min(...used)])
  return <span className="score-keys">{lanePitches(row).map(pitch => <i key={pitch} className={isBlackKey(pitch) ? 'is-black' : ''}>
    {labelled.has(pitch) && <span>{pitchName(pitch)}</span>}</i>)}</span>
}

function PianoRoll({ row, step, origins }: { row: ScoreRow; step: number | null; origins?: Origins }) {
  return <div className="score-roll">
    {lanePitches(row).map(pitch => <i key={pitch} className={isBlackKey(pitch) ? 'is-black' : ''} />)}
    {row.notes.map(note => <Note key={note.key} note={note} row={row} step={step} origins={origins} />)}
  </div>
}

/**
 * The saved score: a beat grid for percussion and one piano roll for each melodic instrument.
 * All rows share the same 16 steps and one playhead (`playheadRef`, positioned by the caller).
 */
export const ScoreView = memo(function ScoreView({ rows, tempo, step, playheadRef, legend = false, origins }: {
  rows: ScoreRow[]; tempo: number; step: number | null; playheadRef?: Ref<HTMLSpanElement>; legend?: boolean; origins?: Origins
}) {
  const states = new Set(rows.flatMap(row => row.notes.map(note => note.state)))
  return <figure className={`score ${origins ? 'is-origin' : ''}`}>
    <div className="score-body" role="img" aria-label={describeScore(rows, tempo)}>
      <div className="score-row score-ruler"><span /><div>{[1, 2, 3, 4].map(beat => <span key={beat}>{beat}</span>)}</div></div>
      {rows.map(row => <div className={`score-row ${row.melodic ? 'is-melodic' : ''}`} key={row.instrument} data-instrument={row.instrument}
        style={{ '--lane-rows': row.high - row.low + 1 } as CSSProperties}>
        <span className="score-name"><span>{row.name}</span>{row.melodic && <Keys row={row} />}</span>
        {row.melodic ? <PianoRoll row={row} step={step} origins={origins} /> : <Hits row={row} step={step} origins={origins} />}
      </div>)}
      {!rows.some(row => row.notes.some(note => note.state !== 'removed')) &&
        <p className="score-silence">{rows.length ? 'Then… silence.' : 'Sixteen steps of silence.'}</p>}
      <div className="score-playhead" aria-hidden="true"><span ref={playheadRef} hidden /></div>
    </div>
    {legend && <figcaption className="score-legend">
      {(['added', 'removed', 'resized', 'kept'] as const).filter(state => states.has(state)).map(state => <span key={state}>
        <i className={`score-swatch is-${state}`}>{STATE_MARK[state]}</i>
        {{ added: 'New', removed: 'Removed', resized: 'Length changed', kept: 'Kept' }[state]}</span>)}
    </figcaption>}
  </figure>
})
