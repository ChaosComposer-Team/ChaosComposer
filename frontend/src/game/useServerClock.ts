import { useState } from 'react'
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
