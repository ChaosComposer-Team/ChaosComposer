export type TimerLevel = 'high' | 'middle' | 'low' | 'over'

/** Digits, arc and colour all come from the same remaining time. */
export function timerState(start: number, end: number, now: number): { text: string; fraction: number; level: TimerLevel } {
  const total = Math.max(0, end - start)
  const left = Math.min(Math.max(0, end - now), total)
  const seconds = Math.ceil(left / 1000)
  const fraction = total ? left / total : 0
  return {
    text: `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`,
    fraction, level: !left ? 'over' : fraction <= .15 ? 'low' : fraction <= .4 ? 'middle' : 'high',
  }
}
