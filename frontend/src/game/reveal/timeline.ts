import type { RevealStage, RevealTimeline } from '../endgameTypes'
import { STEPS_PER_BAR } from '../../sequencer/pattern'

// Everything on screen follows from the shared schedule and the server clock.
export function stageAt(reveal: RevealTimeline, now: number): number {
  let index = 0
  reveal.stages.forEach((stage, position) => { if (Date.parse(stage.start_at) <= now) index = position })
  return index
}

/** Position inside the pattern from 0 to 1, or null while nothing plays. */
export function loopPosition(stage: Pick<RevealStage, 'play_at' | 'end_at'>, tempo: number, now: number, stepCount = STEPS_PER_BAR): number | null {
  const start = Date.parse(stage.play_at ?? '')
  if (!Number.isFinite(start) || now < start || now >= Date.parse(stage.end_at)) return null
  const loop = 15_000 / tempo * stepCount
  return ((now - start) % loop) / loop
}

export function stepOf(position: number | null, stepCount = STEPS_PER_BAR): number | null {
  return position === null ? null : Math.min(stepCount - 1, Math.floor(position * stepCount + 1e-6))
}
