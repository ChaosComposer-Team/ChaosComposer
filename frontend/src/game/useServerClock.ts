import { useCallback, useState } from 'react'
import { PlaybackClock } from './playbackClock'

/** One server clock for a screen. Pass `sentAt` from performance.now() just before the request. */
export function useServerClock() {
  const [clock] = useState(() => {
    const samples = new PlaybackClock()
    return {
      now: () => samples.now(),
      observe: (response: { server_time?: string | null }, sentAt: number) => {
        samples.observe(response.server_time ?? undefined, sentAt, performance.now())
      },
    }
  })
  return clock
}

/** The game clock. It stands still while the host holds the timer. */
export function useGameClock(serverNow: () => number, pausedAt: string | null | undefined): () => number {
  return useCallback(() => {
    const held = Date.parse(pausedAt ?? '')
    return Number.isFinite(held) ? Math.min(held, serverNow()) : serverNow()
  }, [serverNow, pausedAt])
}
