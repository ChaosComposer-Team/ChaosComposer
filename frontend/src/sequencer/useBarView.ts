import { useCallback, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { STEPS_PER_BAR } from './pattern'

const SETTLED_MS = 150

function measure(grid: HTMLElement) {
  const heads = grid.querySelectorAll<HTMLElement>('[data-bar]')
  const barWidth = heads.length > 1 ? heads[1].offsetLeft - heads[0].offsetLeft : 0
  return { barWidth, view: grid.clientWidth - (heads[0]?.offsetLeft ?? 0) }
}

/** Keeps the beat grid and the piano roll on the same part of a composition with several bars. */
export function useBarView(grids: RefObject<HTMLElement | null>[], bars: number) {
  const [bar, setBar] = useState(0)
  // While one grid scrolls, it leads and the others only copy it.
  const leader = useRef<HTMLElement | null>(null)
  const release = useRef(0)

  const lead = useCallback((grid: HTMLElement) => {
    leader.current = grid
    window.clearTimeout(release.current)
    release.current = window.setTimeout(() => { leader.current = null }, SETTLED_MS)
  }, [])

  function onScroll(grid: HTMLElement) {
    if (bars === 1 || (leader.current && leader.current !== grid)) return
    const { barWidth, view } = measure(grid)
    if (!barWidth) return
    lead(grid)
    const position = grid.scrollLeft / barWidth
    for (const { current: other } of grids) {
      if (!other || other === grid) continue
      const target = position * measure(other).barWidth
      if (Math.abs(other.scrollLeft - target) > 1) other.scrollTo(target, 0)
    }
    setBar(Math.max(0, Math.min(bars - 1, Math.floor(position + view / barWidth / 2))))
  }

  function scrollToStep(step: number) {
    const grid = grids[0].current
    const { barWidth } = grid ? measure(grid) : { barWidth: 0 }
    if (!grid || !barWidth) { setBar(Math.floor(step / STEPS_PER_BAR)); return }
    lead(grid)
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    grid.scrollTo({ left: step / STEPS_PER_BAR * barWidth, behavior: still ? 'auto' : 'smooth' })
  }

  /** Move only when the playing step is outside the visible part. */
  function follow(step: number) {
    const grid = grids[0].current
    if (!grid) return
    const { barWidth, view } = measure(grid)
    const width = barWidth / STEPS_PER_BAR, left = step * width - grid.scrollLeft
    if (!barWidth || (left >= -1 && left + width <= view + 1)) return
    scrollToStep(Math.floor(step / 4) * 4)
  }

  return { bar, onScroll, follow, goToBar: (next: number) => scrollToStep(next * STEPS_PER_BAR) }
}
