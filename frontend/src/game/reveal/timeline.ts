import type { RevealStage, RevealTimeline } from '../endgameTypes'
import { STEP_COUNT } from '../../sequencer/pattern'

// Everything on screen follows from the shared schedule and the server clock.
export function stageAt(reveal: RevealTimeline, now: number): number {
  let index = 0
  reveal.stages.forEach((stage, position) => { if (Date.parse(stage.start_at) <= now) index = position })
  return index
}

export function barMilliseconds(tempo: number): number {
  return 240_000 / tempo
}

/** Position inside the bar from 0 to 1, or null while nothing plays. */
export function barPosition(stage: Pick<RevealStage, 'play_at' | 'end_at'>, tempo: number, now: number): number | null {
  const start = Date.parse(stage.play_at ?? '')
  if (!Number.isFinite(start) || now < start || now >= Date.parse(stage.end_at)) return null
  const bar = barMilliseconds(tempo)
  return ((now - start) % bar) / bar
}

export function stepOf(position: number | null): number | null {
  return position === null ? null : Math.min(STEP_COUNT - 1, Math.floor(position * STEP_COUNT + 1e-6))
}
