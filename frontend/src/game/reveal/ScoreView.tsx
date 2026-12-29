import { memo, useEffect, useRef } from 'react'
import type { CSSProperties, Ref } from 'react'
import { stepLabel, STEPS_PER_BAR } from '../../sequencer/pattern'
import { isBlackKey, pitchName } from '../../sequencer/pitch'
import { describeScore } from './score'
import type { ScoreNote, ScoreRow } from './score'

const STATE_LABEL = { kept: '', added: 'new', removed: 'removed', resized: 'length changed' }
const STATE_MARK = { kept: '', added: '+', removed: '×', resized: '↔' }

// Notes by one contributor use the colour of that player's avatar.
type Origins = (string | undefined)[]
const originOf = (note: ScoreNote | undefined, origins?: Origins) =>
  (note?.origin && origins?.[note.origin - 1] ? { '--origin': origins[note.origin - 1] } : {}) as CSSProperties

function Hits({ row, bars, step, origins }: { row: ScoreRow; bars: number; step: number | null; origins?: Origins }) {
  const hits = new Map(row.notes.map(note => [note.start, note]))
  return <div className="score-grid">{Array.from({ length: bars * STEPS_PER_BAR }, (_, index) => {
    const note = hits.get(index)
    return <i key={index} style={originOf(note, origins)}
      className={`score-cell ${note ? `is-${note.state}` : ''} ${index === step ? 'is-playing' : ''}`}>
      {note && <b key={note.state}>{STATE_MARK[note.state]}</b>}</i>
  })}</div>
}

function Note({ note, row, bars, step, origins }: { note: ScoreNote; row: ScoreRow; bars: number; step: number | null; origins?: Origins }) {
  const range = row.high - row.low + 1, total = bars * STEPS_PER_BAR
  const style = (duration: number) => ({
    left: `${note.start / total * 100}%`, width: `${duration / total * 100}%`,
    top: `${(row.high - note.pitch!) / range * 100}%`, height: `${100 / range}%`,
  })
  const playing = step !== null && note.state !== 'removed' && step >= note.start && step < note.start + note.duration
  const title = `${pitchName(note.pitch!)}, ${stepLabel(note.start, bars)}${STATE_LABEL[note.state] && `, ${STATE_LABEL[note.state]}`}`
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

function PianoRoll({ row, bars, step, origins }: { row: ScoreRow; bars: number; step: number | null; origins?: Origins }) {
  return <div className="score-roll">
    {lanePitches(row).map(pitch => <i key={pitch} className={isBlackKey(pitch) ? 'is-black' : ''} />)}
    {row.notes.map(note => <Note key={note.key} note={note} row={row} bars={bars} step={step} origins={origins} />)}
  </div>
}

/**
 * The saved score: a beat grid for percussion and one piano roll for each melodic instrument.
 * All rows share the same steps and one playhead (`playheadRef`, positioned by the caller).
 * Several bars scroll sideways where they do not fit, and the view follows the music.
 */
export const ScoreView = memo(function ScoreView({ rows, tempo, bars = 1, step, playheadRef, legend = false, origins }: {
  rows: ScoreRow[]; tempo: number; bars?: number; step: number | null; playheadRef?: Ref<HTMLSpanElement>; legend?: boolean; origins?: Origins
}) {
  const states = new Set(rows.flatMap(row => row.notes.map(note => note.state)))
  const scroller = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = scroller.current
    if (step === null || !element || element.scrollWidth <= element.clientWidth) return
    const label = element.querySelector<HTMLElement>('.score-ruler > div')?.offsetLeft ?? 0
    const width = (element.scrollWidth - label) / (bars * STEPS_PER_BAR), left = step * width
    if (left < element.scrollLeft || left + width > element.scrollLeft + element.clientWidth - label) element.scrollLeft = left
  }, [step, bars])
  return <figure className={`score ${origins ? 'is-origin' : ''} ${bars > 1 ? 'is-long' : ''} ${bars > 2 ? 'is-dense' : ''}`} style={{ '--bars': bars } as CSSProperties}>
    <div className="score-scroll" ref={scroller}>
    <div className="score-body" role="img" aria-label={describeScore(rows, tempo, bars)}>
      <div className="score-row score-ruler"><span className="score-name" /><div>{bars === 1 ? [1, 2, 3, 4].map(beat => <span key={beat}>{beat}</span>)
        : Array.from({ length: bars }, (_, bar) => <span key={bar} className={step !== null && Math.floor(step / STEPS_PER_BAR) === bar ? 'is-playing' : ''}>Bar {bar + 1}</span>)}</div></div>
      {rows.map(row => <div className={`score-row ${row.melodic ? 'is-melodic' : ''}`} key={row.instrument} data-instrument={row.instrument}
        style={{ '--lane-rows': row.high - row.low + 1 } as CSSProperties}>
        <span className="score-name"><span>{row.name}</span>{row.melodic && <Keys row={row} />}</span>
        {row.melodic ? <PianoRoll row={row} bars={bars} step={step} origins={origins} /> : <Hits row={row} bars={bars} step={step} origins={origins} />}
      </div>)}
      {!rows.some(row => row.notes.some(note => note.state !== 'removed')) &&
        <p className="score-silence">{rows.length ? 'Then… silence.' : bars === 1 ? 'Sixteen steps of silence.' : `${bars} bars of silence.`}</p>}
      <div className="score-playhead" aria-hidden="true"><span ref={playheadRef} hidden /></div>
    </div></div>
    {legend && <figcaption className="score-legend">
      {(['added', 'removed', 'resized', 'kept'] as const).filter(state => states.has(state)).map(state => <span key={state}>
        <i className={`score-swatch is-${state}`}>{STATE_MARK[state]}</i>
        {{ added: 'New', removed: 'Removed', resized: 'Length changed', kept: 'Kept' }[state]}</span>)}
    </figcaption>}
  </figure>
})
