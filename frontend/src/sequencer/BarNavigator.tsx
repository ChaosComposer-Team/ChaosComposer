import { useId } from 'react'
import type { CSSProperties } from 'react'
import { barCount, INSTRUMENTS, isMelodic, STEPS_PER_BAR } from './pattern'
import type { Instrument, MusicalPattern } from './pattern'

const LANES = Object.keys(INSTRUMENTS) as Instrument[]
const COLOURS: Partial<Record<Instrument, string>> = {
  bass: 'var(--arcade-lime)', synth: 'var(--arcade-lilac)', piano: 'var(--arcade-blue)',
}

/** Every note and hit as a block in its instrument's lane. Long notes continue in the next bar. */
function overview(pattern: MusicalPattern) {
  return pattern.tracks.flatMap(track => {
    const lane = LANES.indexOf(track.instrument)
    const events = isMelodic(track.instrument) && track.notes ? track.notes
      : track.steps.flatMap((active, start) => active ? [{ start, duration: 1 }] : [])
    return events.map(({ start, duration }) => ({ lane, start, end: start + duration, colour: COLOURS[track.instrument] ?? 'var(--arcade-coral)' }))
  })
}

/** An overview of the whole composition that also moves both grids to a bar. */
export default function BarNavigator({ pattern, bar, activeStep, following, onSelect, onFollow }: {
  pattern: MusicalPattern; bar: number; activeStep: number | null; following: boolean
  onSelect: (bar: number) => void; onFollow: (following: boolean) => void
}) {
  const group = useId()
  const bars = barCount(pattern), blocks = overview(pattern)
  return <div className="bar-navigator" role="group" aria-label="Bar navigation">
    <button type="button" aria-label="Previous bar" disabled={bar === 0} onClick={() => onSelect(bar - 1)}><span aria-hidden="true">◀</span></button>
    <div className="bar-overview" role="radiogroup" aria-label="Bar to edit" style={{ '--bars': bars } as CSSProperties}>
      {Array.from({ length: bars }, (_, index) => {
        const from = index * STEPS_PER_BAR, to = from + STEPS_PER_BAR
        const inside = blocks.filter(block => block.start < to && block.end > from)
        const starts = inside.filter(block => block.start >= from).length
        const playing = activeStep !== null && activeStep >= from && activeStep < to
        return <label key={index} className={`${index === bar ? 'is-current' : ''} ${playing ? 'is-playing' : ''}`}>
          <input type="radio" name={group} checked={index === bar} onChange={() => onSelect(index)}
            aria-label={`Bar ${index + 1} of ${bars}, ${starts ? `${starts} ${starts === 1 ? 'note' : 'notes'}` : 'empty'}`} />
          <span aria-hidden="true">Bar {index + 1}</span>
          <svg viewBox={`0 0 ${STEPS_PER_BAR} ${LANES.length}`} preserveAspectRatio="none" aria-hidden="true">
            {inside.map((block, key) => {
              const start = Math.max(block.start, from)
              return <rect key={key} x={start - from + .06} y={block.lane + .12} width={Math.min(block.end, to) - start - .12} height={.76} fill={block.colour} />
            })}
            {playing && <rect className="bar-overview-playhead" x={activeStep - from} y={0} width={.35} height={LANES.length} />}
          </svg>
        </label>
      })}
    </div>
    <button type="button" aria-label="Next bar" disabled={bar === bars - 1} onClick={() => onSelect(bar + 1)}><span aria-hidden="true">▶</span></button>
    <label className="bar-follow"><input type="checkbox" checked={following} onChange={event => onFollow(event.target.checked)} /> Follow playback</label>
  </div>
}
