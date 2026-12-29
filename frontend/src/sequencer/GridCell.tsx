import { memo } from 'react'
import { stepLabel, STEPS_PER_BAR } from './pattern'

/**
 * One step in the beat grid or the piano roll. The grid body handles its events, so every property is a
 * plain value and playback only redraws two columns, even with hundreds of cells.
 */
export default memo(function GridCell({ row, name, step, bars, state = '', text = '', edges = '', pressed, playing, disabled }: {
  row: string | number; name: string; step: number; bars: number; state?: string; text?: string | number
  /** Which ends of a held note this cell shows: 'start', 'end' or both. */
  edges?: string; pressed: boolean; playing: boolean; disabled: boolean
}) {
  return <td className={`${playing ? 'current-step' : ''} ${step && step % STEPS_PER_BAR === 0 ? 'bar-start' : ''}`}>
    <button type="button" className={`step ${state} ${step % 4 === 0 ? 'beat-start' : ''}`} aria-label={`${name}, ${stepLabel(step, bars)}`}
      aria-pressed={pressed} disabled={disabled} data-grid-row={row} data-grid-step={step}>
      {edges.includes('start') && <span aria-hidden="true" className="note-edge note-edge-start" />}
      {text}
      {edges.includes('end') && <span aria-hidden="true" className="note-edge note-edge-end" />}
    </button>
  </td>
})
