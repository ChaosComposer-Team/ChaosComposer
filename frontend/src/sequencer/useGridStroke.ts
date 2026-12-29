import { useRef } from 'react'
import type { MouseEvent, PointerEvent } from 'react'

const CELL_SELECTOR = 'button[data-grid-row][data-grid-step]:enabled'
const DRAG_THRESHOLD = 6
const SAMPLE_SPACING = 8

export interface GridCell {
  row: string
  step: number
}

/** The cell of an event inside a grid body, or null when it is disabled or the event is elsewhere. */
export function eventCell(target: EventTarget) {
  const button = target instanceof Element ? target.closest<HTMLButtonElement>(CELL_SELECTOR) : null
  return button && { button, row: button.dataset.gridRow!, step: Number(button.dataset.gridStep) }
}

interface Stroke {
  pointerId: number
  x: number
  y: number
  origin: HTMLButtonElement
  visited: Set<HTMLButtonElement>
  dragging: boolean
  active: boolean
}

export function useGridStroke(apply: (cells: GridCell[], active: boolean) => void) {
  const stroke = useRef<Stroke | null>(null)
  const suppressClick = useRef(false)

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (!event.isPrimary || event.button !== 0 || !(event.target instanceof Element)) return

    suppressClick.current = false
    stroke.current = null
    const origin = event.target.closest<HTMLButtonElement>(CELL_SELECTOR)
    if (!origin) return

    stroke.current = {
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      origin,
      visited: new Set(),
      dragging: false,
      active: origin.getAttribute('aria-pressed') !== 'true',
    }
    origin.setPointerCapture?.(event.pointerId)
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    const current = stroke.current
    if (!current || event.pointerId !== current.pointerId) return

    const dx = event.clientX - current.x
    const dy = event.clientY - current.y
    const distance = Math.hypot(dx, dy)
    if (!current.dragging && (distance < DRAG_THRESHOLD ||
        (event.pointerType === 'touch' && Math.abs(dy) > Math.abs(dx)))) return

    current.dragging = true
    suppressClick.current = true
    const grid = event.currentTarget
    const cells: GridCell[] = []
    const { visited } = current
    function visit(button: HTMLButtonElement | null) {
      if (!button || button.disabled || !grid.contains(button) || visited.has(button)) return
      const { gridRow, gridStep } = button.dataset
      if (gridRow === undefined || gridStep === undefined) return
      visited.add(button)
      cells.push({ row: gridRow, step: Number(gridStep) })
    }

    visit(current.origin)
    // Sample the path between events so a fast swipe still reaches the cells it crosses.
    const count = Math.ceil(distance / SAMPLE_SPACING)
    for (let index = 1; index <= count; index++) {
      const x = current.x + dx * index / count
      const y = current.y + dy * index / count
      const target = grid.ownerDocument.elementFromPoint(x, y)
      visit(target?.closest<HTMLButtonElement>(CELL_SELECTOR) ?? null)
    }
    current.x = event.clientX
    current.y = event.clientY
    if (cells.length) apply(cells, current.active)
  }

  function end(event: PointerEvent<HTMLDivElement>) {
    if (stroke.current?.pointerId === event.pointerId) stroke.current = null
  }

  return {
    onPointerDown,
    onPointerMove,
    onPointerUp(event: PointerEvent<HTMLDivElement>) {
      onPointerMove(event)
      end(event)
    },
    onPointerCancel: end,
    onLostPointerCapture: end,
    onClickCapture(event: MouseEvent<HTMLDivElement>) {
      if (!suppressClick.current || event.detail === 0) return
      suppressClick.current = false
      event.preventDefault()
      event.stopPropagation()
    },
  }
}
